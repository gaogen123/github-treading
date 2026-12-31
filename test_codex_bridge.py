"""Offline regression tests for the isolated App Server request/stream protocol."""
import io
import json
import sys
import threading
import unittest
from unittest.mock import patch
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent / "web"))
import codex_bridge as bridge


def handshake(isolated=True):
    return [
        {"id": 1, "result": {}},
        {"id": 2, "result": {"account": {"type": "chatgpt"}}},
        {"id": 3, "result": {
            "thread": {"id": "t", "ephemeral": True},
            "isolatedDynamicTools": isolated, "modelProvider": "openai",
            "sandbox": {"type": "readOnly", "networkAccess": False},
            "approvalPolicy": "never",
        }},
        {"id": 4, "result": {"turn": {"id": "q"}}},
    ]


def event(method, **params):
    return {"method": method, "params": {"threadId": "t", "turnId": "q", **params}}


def process(events):
    output = "".join(json.dumps(e) + "\n" for e in events)
    return SimpleNamespace(stdin=io.BytesIO(), stdout=io.BytesIO(output.encode()))


class BridgeTests(unittest.TestCase):
    def test_catalog_paginates_and_reuses_cache(self):
        model = {
            "model": "wire", "id": "not-wire", "displayName": "Label",
            "defaultReasoningEffort": "medium",
            "supportedReasoningEfforts": [{"reasoningEffort": k} for k in ("low", "medium", "persistent")],
            "serviceTiers": [{"id": "priority"}, {"id": "ultrafast"}],
        }
        calls = []
        def rpc(ident, method, params):
            calls.append((method, params.get("cursor")))
            if "cursor" not in params:
                return {"data": [dict(model, hidden=True)], "nextCursor": "next"}
            return {"data": [dict(model, isDefault=True)], "nextCursor": None}

        with patch.object(bridge, "_catalog_cache", None):
            result = bridge._catalog(rpc, threading.Event(), float("inf"))
            self.assertEqual(bridge.list_models(), result)
            self.assertEqual(calls, [("model/list", None), ("model/list", "next")])
            self.assertEqual(result["defaultModel"], "wire")
            self.assertEqual(result["models"], [{
                "id": "wire", "label": "Label", "efforts": ["low", "medium", "persistent"],
                "defaultEffort": "medium", "fast": True, "ultrafast": True,
            }])

    def test_invalid_model_options(self):
        catalog = {"defaultModel": "allowed", "models": [
            {"id": "allowed", "defaultEffort": "low", "efforts": ["low"], "fast": False}
        ]}
        for params in [("other", None, "standard"), ("allowed", "max", "standard"),
                       (None, None, "fast"), (None, None, "ultrafast"),
                       (None, None, "priority"), (None, None, [])]:
            with self.assertRaises(RuntimeError):
                bridge._selection(catalog, *params)

    def test_speed_and_effort_wire_names_without_live_generation(self):
        catalog = {"defaultModel": "m", "models": [
            {"id": "m", "defaultEffort": "low", "efforts": ["low", "high"],
             "fast": True, "ultrafast": True}
        ]}
        for speed, tier in [("standard", "default"), ("fast", "priority"), ("ultrafast", "ultrafast")]:
            steps = handshake()
            steps[2]["result"]["model"] = "m"
            proc = process(steps + [event("turn/completed", turn={"id": "q", "status": "completed"})])
            with patch.object(bridge, "_catalog", return_value=catalog):
                list(bridge._run(proc, ".", "question", threading.Event(), None, "m", "high", speed))
            requests = [json.loads(s) for s in proc.stdin.getvalue().splitlines()]
            self.assertEqual(requests[3]["params"]["model"], "m")
            self.assertFalse(requests[3]["params"]["allowProviderModelFallback"])
            self.assertEqual(requests[4]["params"]["serviceTierForTurn"], tier)
            self.assertEqual(requests[4]["params"]["effort"], "high")

    def test_stream_is_filtered(self):
        proc = process(handshake() + [
            event("item/started", item={"id": "c", "type": "agentMessage", "phase": "commentary"}),
            event("item/agentMessage/delta", itemId="c", delta="note"),
            event("item/reasoning/textDelta", itemId="r", delta="private"),
            event("item/agentMessage/delta", threadId="other", itemId="a", delta="wrong-thread"),
            event("item/agentMessage/delta", turnId="other", itemId="a", delta="wrong-turn"),
            event("item/agentMessage/delta", itemId="a", delta="answer"),
            event("item/completed", item={"id": "a", "type": "agentMessage", "text": "answer"}),
            event("item/completed", item={"id": "b", "type": "agentMessage", "text": "!"}),
            event("turn/completed", turn={"id": "q", "status": "completed"}),
        ])
        out = list(bridge._run(proc, ".", "question", threading.Event(), "developer"))
        self.assertEqual(out, ["answer", "!"])
        requests = [json.loads(s) for s in proc.stdin.getvalue().splitlines()]
        self.assertEqual(requests[3]["params"]["developerInstructions"], "developer")
        self.assertEqual(requests[4]["params"]["input"][0]["text"], "question")

    def test_usage_snapshots_are_scoped_and_do_not_change_text(self):
        method = "thread/tokenUsage/updated"
        last = {"totalTokens": 110, "inputTokens": 100, "outputTokens": 10,
                "cachedInputTokens": 32, "reasoningOutputTokens": 5}
        usage = {"last": last, "total": dict(last, totalTokens=9999), "modelContextWindow": 512}
        updated = dict(usage, last=dict(last, totalTokens=112, outputTokens=12))
        proc = process(handshake() + [
            event(method, threadId="other", tokenUsage=usage),
            event(method, turnId="other", tokenUsage=usage),
            {"method": method, "params": {"threadId": "t", "tokenUsage": usage}},
            event(method, tokenUsage=usage),
            event("item/agentMessage/delta", itemId="a", delta="answer"),
            event(method, tokenUsage=updated),
            event("turn/completed", turn={"id": "q", "status": "completed"}),
        ])
        snapshots = []
        with patch.object(bridge, "_server") as server:
            server.return_value.__enter__.return_value = proc, "."
            out = list(bridge.stream_answer("question", threading.Event(), on_usage=snapshots.append))
        self.assertEqual(out, ["answer"])
        first = {"used": 110, "limit": 512, "input": 100, "output": 10, "cached": 32, "reasoning": 5}
        self.assertEqual(snapshots, [first, dict(first, used=112, output=12)])

    def test_missing_or_malformed_usage_is_not_invented(self):
        last = {"totalTokens": 15, "inputTokens": 15, "outputTokens": 0,
                "cachedInputTokens": 0, "reasoningOutputTokens": 0}
        for usage in [None, {"total": last}, {"last": {}}, {"last": dict(last, totalTokens=-1)},
                      {"last": dict(last, cachedInputTokens=True)},
                      {"last": dict(last, reasoningOutputTokens="private")}]:
            self.assertIsNone(bridge._usage_snapshot(usage))
        for window in [{}, {"modelContextWindow": None}, {"modelContextWindow": 0}]:
            snapshot = bridge._usage_snapshot({"last": last, **window})
            self.assertEqual(snapshot, {"used": 15, "limit": None, "input": 15,
                                        "output": 0, "cached": 0, "reasoning": 0})

    def test_failed_isolation_blocks_prompt(self):
        proc = process(handshake(False))
        with self.assertRaisesRegex(RuntimeError, "只读"):
            list(bridge._run(proc, ".", "question", threading.Event(), None))
        self.assertNotIn(b"turn/start", proc.stdin.getvalue())

    def test_server_requests_fail_closed(self):
        proc = process(handshake() + [{"id": 8, "method": "item/commandExecution/requestApproval"}])
        with self.assertRaisesRegex(RuntimeError, "只读"):
            list(bridge._run(proc, ".", "question", threading.Event(), None))
        self.assertNotIn(b"approve", proc.stdin.getvalue())

    def test_failure_redaction(self):
        proc = process(handshake() + [event("turn/completed", turn={
            "id": "q", "status": "failed", "error": {"message": "429 sensitive"}
        })])
        with self.assertRaisesRegex(RuntimeError, "限额") as caught:
            list(bridge._run(proc, ".", "question", threading.Event(), None))
        self.assertNotIn("sensitive", str(caught.exception))

    def test_running_interrupt(self):
        stop = threading.Event()
        proc = process(handshake() + [event("item/agentMessage/delta", itemId="a", delta="part")])
        stream = bridge._run(proc, ".", "question", stop, None)
        self.assertEqual(next(stream), "part")
        stop.set()
        with self.assertRaises(bridge._Stopped):
            next(stream)
        self.assertIn(b"turn/interrupt", proc.stdin.getvalue())


if __name__ == "__main__":
    unittest.main()
