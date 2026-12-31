"""One isolated, ephemeral Codex App Server turn per Trending Agent question."""
import json
import os
import queue
import shutil
import subprocess
import tempfile
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path

TIMEOUT = 150
CATALOG_TTL = 300
TIERS = {"standard": "default", "fast": "priority", "ultrafast": "ultrafast"}
_catalog_lock = threading.Lock()
_catalog_cache = None
LOGIN = "请先在本机 Codex 中登录 ChatGPT，再重试。"
ISOLATION = "本机 Codex 未确认只读、无工具的临时会话，请更新 Codex 后重试。"
FAILURE = "Codex 暂未完成回答，请检查网络和登录状态后重试。"


def _executable():
    # Scheduled pythonw runs don't necessarily inherit the interactive PATH.
    local = os.getenv("LOCALAPPDATA")
    if local:
        candidates = (Path(local) / "OpenAI" / "Codex" / "bin").glob("*/codex.exe")
        exe = max(candidates, key=lambda p: p.stat().st_mtime_ns, default=None)
        if exe:
            return str(exe)
    exe = shutil.which("codex.exe" if os.name == "nt" else "codex")
    if not exe:
        raise RuntimeError("未找到本机 Codex，请安装或更新 Codex 后重试。")
    return exe


def _job(process):
    """Keep only our own App Server and its helpers in a Windows job."""
    if os.name != "nt":
        return lambda: None
    import ctypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = ctypes.c_void_p
    handle = ctypes.c_void_p(kernel.CreateJobObjectW(None, None))
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    if not kernel.AssignProcessToJobObject(handle, ctypes.c_void_p(int(process._handle))):
        code = ctypes.get_last_error()
        kernel.CloseHandle(handle)
        raise ctypes.WinError(code)

    def close():
        kernel.TerminateJobObject(handle, 1)
        kernel.CloseHandle(handle)
    return close


def _read(pipe, messages):
    try:
        for line in pipe:
            msg = json.loads(line)
            if not isinstance(msg, dict):
                break
            messages.put(msg)
    except (OSError, ValueError):
        pass
    finally:
        messages.put(None)


def _failure(error):
    # Raw server errors can contain local paths or account details.
    kind = str(error.get("codexErrorInfo", "")) + " " + str(error.get("message", ""))
    kind = kind.lower()
    if any(k in kind for k in ("unauthorized", "not logged", "401", "authrequired")):
        return LOGIN
    if any(k in kind for k in ("usagelimit", "usage limit", "rate limit", "429")):
        return "Codex 暂时达到使用限额，请稍后再试。"
    if "isolated" in kind or "experimental" in kind:
        return ISOLATION
    return FAILURE


class _Stopped(Exception):
    pass


def _client(proc, cancel, deadline):
    messages = queue.Queue()
    threading.Thread(target=_read, args=(proc.stdout, messages), daemon=True).start()

    def send(method, params=None, ident=None):
        request = {"method": method}
        if params is not None:
            request["params"] = params
        if ident is not None:
            request["id"] = ident
        proc.stdin.write(json.dumps(request, ensure_ascii=False).encode() + b"\n")
        proc.stdin.flush()

    def receive():
        while not cancel.is_set():
            if time.monotonic() >= deadline:
                raise RuntimeError("回答超时，请缩小日期范围或稍后重试。")
            try:
                msg = messages.get(timeout=0.15)
            except queue.Empty:
                continue
            if msg is None:
                raise RuntimeError(FAILURE)
            # Ignore unrelated notifications, but never grant a server request.
            if "method" in msg and "id" in msg:
                raise RuntimeError(ISOLATION)
            if "error" in msg:
                raise RuntimeError(_failure(msg["error"]))
            return msg
        raise _Stopped

    def rpc(ident, method, params):
        send(method, params, ident)
        while True:
            msg = receive()
            if msg.get("id") == ident:
                return msg["result"]

    rpc(1, "initialize", {
        "clientInfo": {"name": "trending_agent", "version": "1.0.0"},
        "capabilities": {"experimentalApi": True},
    })
    send("initialized")
    account = rpc(2, "account/read", {"refreshToken": False}).get("account")
    if not account or account.get("type") != "chatgpt":
        raise RuntimeError(LOGIN)
    return rpc, send, receive


def _read_models(rpc):
    options = {"modelProvider": "openai", "limit": 100, "includeHidden": False}
    models, default = {}, None
    index = 0
    while True:
        page = rpc(10 + index, "model/list", options)
        for item in page["data"]:
            name = item["model"]
            if not name or item.get("hidden") or "text" not in item.get("inputModalities", ["text"]):
                continue
            efforts = [entry["reasoningEffort"] for entry in item["supportedReasoningEfforts"]]
            default_effort = item["defaultReasoningEffort"]
            if not efforts:
                efforts = [default_effort]
            tiers = {tier["id"] for tier in item.get("serviceTiers", [])}
            legacy = item.get("additionalSpeedTiers", []) if not tiers else []
            models[name] = {
                "id": name, "label": item.get("displayName") or name, "efforts": efforts,
                "defaultEffort": default_effort if default_effort in efforts else efforts[0],
                "fast": "priority" in tiers or "fast" in legacy,
                "ultrafast": "ultrafast" in tiers or "ultrafast" in legacy,
            }
            if item.get("isDefault"):
                default = name
        cursor = page.get("nextCursor")
        if not cursor:
            break
        if options.get("cursor") == cursor:
            raise RuntimeError("Codex 模型列表分页异常，请稍后重试。")
        options["cursor"] = cursor
        index += 1
    if not models:
        raise RuntimeError("当前 Codex 账号没有可用的文本模型。")
    return {"models": list(models.values()), "defaultModel": default or next(iter(models))}


def _catalog(rpc, cancel, deadline):
    global _catalog_cache
    while not _catalog_lock.acquire(timeout=0.15):
        if cancel.is_set():
            raise _Stopped
        if time.monotonic() >= deadline:
            raise RuntimeError("读取 Codex 模型列表超时。")
    try:
        if _catalog_cache is not None and time.monotonic() < _catalog_cache[0]:
            return _catalog_cache[1]
        if rpc is None:
            with _server() as (proc, _):
                result = _read_models(_client(proc, cancel, deadline)[0])
        else:
            # Reuse this question's App Server on a cache miss.
            result = _read_models(rpc)
        _catalog_cache = (time.monotonic() + CATALOG_TTL, result)
        return result
    finally:
        _catalog_lock.release()


def list_models() -> dict:
    return _catalog(None, threading.Event(), time.monotonic() + TIMEOUT)


def _selection(catalog, model, effort, speed):
    name = catalog["defaultModel"] if model is None else model
    entry = next((m for m in catalog["models"] if m["id"] == name), None)
    if not entry:
        raise RuntimeError("当前账号无法使用所选模型，请刷新模型列表。")
    if effort is None:
        effort = entry["defaultEffort"]
    if effort not in entry["efforts"]:
        raise RuntimeError("此模型不支持所选推理强度。")
    if (not isinstance(speed, str) or speed not in TIERS
            or (speed != "standard" and not entry.get(speed))):
        raise RuntimeError("此模型不支持所选速度。")
    return name, effort


def _usage_snapshot(usage):
    """Read the latest model request, not the cumulative totals across the thread."""
    last = usage.get("last") if isinstance(usage, dict) else None
    if not isinstance(last, dict):
        return None
    # Cached and reasoning counts are breakdowns, never extra tokens to add.
    counts = {
        "used": last.get("totalTokens"),
        "input": last.get("inputTokens"),
        "output": last.get("outputTokens"),
        "cached": last.get("cachedInputTokens"),
        "reasoning": last.get("reasoningOutputTokens"),
    }
    if any(type(value) is not int or value < 0 for value in counts.values()):
        return None
    limit = usage.get("modelContextWindow")
    counts["limit"] = limit if type(limit) is int and limit > 0 else None
    return counts


def _run(proc, cwd, prompt, cancel, instructions, model=None, effort=None, speed="standard",
         on_usage=None):
    deadline = time.monotonic() + TIMEOUT
    rpc, send, receive = _client(proc, cancel, deadline)
    if model is not None or effort is not None or speed != "standard":
        model, effort = _selection(_catalog(rpc, cancel, deadline), model, effort, speed)
    else:
        # Older clients inherit the configured model and use low effort.
        effort = "low"
    session = rpc(3, "thread/start", {
        "ephemeral": True, "cwd": cwd, "modelProvider": "openai",
        **({"model": model, "allowProviderModelFallback": False} if model else {}),
        "serviceTier": "default",
        "sandbox": "read-only", "approvalPolicy": "never",
        "isolatedDynamicTools": True, "dynamicTools": [], "environments": [],
        "config": {"web_search": "disabled"},
        "baseInstructions": "You analyze provided public GitHub Trending snapshots. No tools.",
        "developerInstructions": instructions or "Use only the supplied public rankings. Answer in Chinese.",
    })
    sandbox = session.get("sandbox", {})
    if not (session.get("isolatedDynamicTools") is True and session["thread"]["ephemeral"]
            and session["modelProvider"] == "openai" and session["approvalPolicy"] == "never"
            and sandbox.get("type") == "readOnly" and sandbox.get("networkAccess") is False):
        raise RuntimeError(ISOLATION)
    if model is not None and session.get("model") != model:
        raise RuntimeError("Codex 没有启用所选模型，请刷新模型列表后重试。")
    thread = session["thread"]["id"]
    if cancel.is_set():
        return
    turn = rpc(4, "turn/start", {
        "threadId": thread, "effort": effort, "serviceTierForTurn": TIERS[speed],
        "input": [{"type": "text", "text": prompt}],
    })["turn"]["id"]
    streamed = set()
    commentary = set()
    try:
        while True:
            msg = receive()
            method, params = msg.get("method"), msg.get("params", {})
            if params.get("threadId") != thread or params.get("turnId", turn) != turn:
                continue
            if method == "thread/tokenUsage/updated":
                if on_usage is not None and params.get("turnId") == turn:
                    snapshot = _usage_snapshot(params.get("tokenUsage"))
                    if snapshot is not None:
                        on_usage(snapshot)
                continue
            if method == "turn/completed" and params["turn"]["id"] == turn:
                if params["turn"]["status"] != "completed":
                    raise RuntimeError(_failure(params["turn"].get("error") or {}))
                return
            if method in ("item/started", "item/completed"):
                item = params["item"]
                if item.get("type") != "agentMessage":
                    continue
                if item.get("phase") == "commentary":
                    commentary.add(item["id"])
                elif method == "item/completed" and item["id"] not in streamed and item.get("text"):
                    yield item["text"]
            elif method == "item/agentMessage/delta" and params["itemId"] not in commentary:
                if params.get("delta"):
                    streamed.add(params["itemId"])
                    yield params["delta"]
    finally:
        if cancel.is_set() or time.monotonic() >= deadline:
            with suppress(OSError):
                send("turn/interrupt", {"threadId": thread, "turnId": turn}, 5)


@contextmanager
def _server():
    try:
        exe = _executable()
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("CODEX_", "OPENAI_"))}
        with tempfile.TemporaryDirectory(prefix="trending-agent-", ignore_cleanup_errors=True) as tmp:
            cwd = Path(tmp) / "empty"
            cwd.mkdir()
            with subprocess.Popen(
                [exe, "app-server", "--stdio", "--log-dir", tmp,
                 "-c", 'web_search="disabled"', "-c", "mcp_servers={}"],
                env=env, cwd=cwd, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            ) as proc:
                close_job = None
                try:
                    close_job = _job(proc)
                    yield proc, str(cwd)
                finally:
                    with suppress(OSError):
                        proc.stdin.close()
                    with suppress(subprocess.TimeoutExpired):
                        proc.wait(timeout=0.6)
                    if close_job:
                        close_job()
                    if proc.poll() is None:
                        proc.kill()
                    proc.wait()
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError):
        raise RuntimeError(FAILURE) from None


def stream_answer(prompt: str, cancel: threading.Event, *, instructions=None,
                  model=None, effort=None, speed="standard", on_usage=None) -> Iterator[str]:
    """Yield answer text. Each optional usage callback replaces the previous snapshot."""
    if cancel.is_set():
        return
    try:
        with _server() as (proc, cwd):
            yield from _run(proc, cwd, prompt, cancel, instructions, model, effort, speed, on_usage)
    except _Stopped:
        return
