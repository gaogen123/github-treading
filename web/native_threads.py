"""Short-lived, process-local leases on native threads. The saved chat is authoritative."""
import atexit
from collections import OrderedDict
from contextlib import contextmanager, ExitStack
from hashlib import sha256
import threading

from agent_context import model_history
import codex_bridge as bridge

_idle = OrderedDict()
_lock = threading.Lock()
_IDLE_SECONDS = 30 * 60
_MAX_IDLE = 3
# Cold restores can be larger than the model window. Compact between batches
# instead of truncating the saved messages. This bounds each RPC, not history.
_BATCH_BYTES = 128 * 1024


def _fingerprint(messages):
    return tuple(sha256(m["content"].encode()).digest() for m in messages)


def _batches(messages):
    batch, size = [], 0
    for msg in messages:
        role = msg["role"]
        kind = "input_text" if role == "user" else "output_text"
        text = msg["content"]
        while text:
            if size + 128 >= _BATCH_BYTES:
                yield batch
                batch, size = [], 0
            room = _BATCH_BYTES - size - 128
            chunk = text[:room]
            if len(chunk.encode()) > room:
                if batch:
                    yield batch
                    batch, size = [], 0
                    continue
                chunk = chunk.encode()[:room].decode("utf-8", "ignore")
            batch.append({"type": "message", "role": role, "content": [{"type": kind, "text": chunk}]})
            size += len(chunk.encode()) + 128
            text = text[len(chunk):]
    if batch:
        yield batch


class _Live:
    def __init__(self, config):
        self.config = config
        self.stack = ExitStack()
        self.proc, self.cwd = self.stack.enter_context(bridge._server())
        self.channel = bridge._Channel(self.proc)
        self.thread = self.usage = self.timer = None
        self.ids = self.fingerprint = ()

    def close(self):
        if self.timer:
            self.timer.cancel()
        self.stack.close()

    def compact(self, rpc, receive):
        rpc(6, "thread/compact/start", {"threadId": self.thread})
        while True:
            event = receive()
            params = event.get("params", {})
            if params.get("threadId") != self.thread:
                continue
            if event.get("method") == "turn/completed":
                turn = params["turn"]
                if turn.get("status") != "completed":
                    raise RuntimeError(bridge._failure(turn.get("error") or {}))
                self.compacted = True
                self.usage = None
                return

    def prepare(self, thread, history, rpc, receive):
        self.compacted = False
        if self.thread:
            self.mode = "continue"
            if self.usage and self.usage["limit"] and self.usage["used"] >= .8 * self.usage["limit"]:
                self.compact(rpc, receive)
            return
        self.thread = thread
        self.mode = "restore" if history else "start"
        for i, items in enumerate(_batches(model_history(history))):
            if i:
                self.compact(rpc, receive)
            rpc(7, "thread/inject_items", {"threadId": thread, "items": items})


def _expire(key, live, timer):
    with _lock:
        if _idle.get(key) is not live or live.timer is not timer:
            return
        del _idle[key]
    live.close()


def _release(key, live):
    timer = threading.Timer(_IDLE_SECONDS, lambda: _expire(key, live, timer))
    timer.daemon = True
    live.timer = timer
    with _lock:
        previous = _idle.pop(key, None)
        _idle[key] = live
        if len(_idle) > _MAX_IDLE:
            previous = _idle.popitem(last=False)[1]
        timer.start()
    if previous:
        previous.close()


@atexit.register
def close_all():
    with _lock:
        entries = list(_idle.values())
        _idle.clear()
    for live in entries:
        live.close()


@contextmanager
def conversation(history, question, model, instructions, notify):
    # Never accept a native thread id from a browser or persisted metadata.
    key = history.chat_id, history.branch_id
    config = model, instructions
    fingerprint = _fingerprint(model_history(history))
    with _lock:
        live = _idle.pop(key, None)
    if live:
        live.timer.cancel()
        if (live.proc.poll() is not None or live.config != config or live.ids != history.ids
                or live.fingerprint != fingerprint):
            live.close()
            live = None
    if live is None:
        live = _Live(config)
    live.output = []
    live.complete = False
    try:
        yield live
        answer = "".join(live.output)
        if not live.complete or not answer.strip():
            return
        live.ids = history.ids + (history.turn_id,)
        live.fingerprint = fingerprint + _fingerprint([{"content": question}, {"content": answer}])
        live.output.clear()
        if notify:
            notify({"type": "native", "native": {"threadId": live.thread, "turnId": live.turn,
                    "mode": live.mode, "compacted": live.compacted}})
        _release(key, live)
        live = None
    finally:
        # A cancelled/failed turn may have modified native state. Drop the
        # process and restore the last confirmed path on the next request.
        if live is not None:
            live.close()
