"""Run the bundled read-only checker and relay its public NDJSON events."""
import json
from pathlib import Path
import queue
import select
import socket
import subprocess
import sys
import threading
import time

from archive_check import MAX_DAYS, MAX_SOURCES, schedule
from codex_bridge import _job
import app_store


SCRIPT = Path(__file__).resolve().with_name("archive_check.py")
FLAGS = ("-I", "-B", "-u", "-X", "utf8")
TIMEOUT = 15


def _read_lines(pipe, output):
    try:
        for raw in pipe:
            output.put(raw)
    except (OSError, ValueError):
        pass
    finally:
        output.put(None)


def _disconnected(connection):
    return bool(select.select([connection], [], [], 0)[0]) and not connection.recv(1, socket.MSG_PEEK)


def _stream(handler, sources):
    def send(event):
        handler.wfile.write(json.dumps(event, ensure_ascii=False).encode("utf-8") + b"\n")
        handler.wfile.flush()

    request = {"data": str(handler.server.data), "sources": sources}
    if app_store.enabled():
        # The isolated checker never receives DB credentials or opens a connection.
        rows = app_store.snapshot_rows()
        request["archives"] = {day: rows[day][2] for day in schedule(sources) if day in rows}
    payload = json.dumps(request, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    handler.close_connection = True
    handler.send_response(200)
    handler.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.send_header("Connection", "close")
    handler.end_headers()
    handler.connection.settimeout(2)
    # Only the trusted local executable and bundled script appear in argv.
    try:
        with subprocess.Popen(
            [sys.executable, *FLAGS, str(SCRIPT)], cwd=SCRIPT.parent,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        ) as proc:
            close_job = None
            try:
                close_job = _job(proc)
                deadline = time.monotonic() + TIMEOUT
                command = " ".join([Path(sys.executable).name, *FLAGS, SCRIPT.name])
                send({"type": "start", "command": command})
                lines = queue.Queue()
                threading.Thread(target=_read_lines, args=(proc.stdout, lines), daemon=True).start()
                proc.stdin.write(payload)
                proc.stdin.close()
                results = None
                while True:
                    if time.monotonic() >= deadline:
                        raise subprocess.TimeoutExpired(SCRIPT.name, TIMEOUT)
                    if _disconnected(handler.connection):
                        return
                    try:
                        raw = lines.get(timeout=0.1)
                    except queue.Empty:
                        continue
                    if raw is None:
                        break
                    event = json.loads(raw)
                    if event["type"] == "line":
                        send(event)
                    elif event["type"] == "results":
                        results = event
                    else:
                        raise ValueError
                code = proc.wait(timeout=max(0.01, deadline - time.monotonic()))
                if code not in (0, 1) or not results:
                    raise ValueError
                send(results)
                send({"type": "exit", "code": code})
            finally:
                if close_job:
                    close_job()
                if proc.poll() is None:
                    proc.kill()
                proc.wait()
    except subprocess.TimeoutExpired:
        send({"type": "error", "text": "本机校验超时，已停止。请缩小日期范围。"})
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        send({"type": "error", "text": "本机校验未完成，请检查本机服务后重试。"})


def handle_check(handler, body):
    try:
        if body.keys() != {"sources"}:
            raise ValueError
        schedule(body["sources"])
    except ValueError:
        return handler.respond(400, {"error": f"来源无效。一次可检查 1–{MAX_SOURCES} 条来源，最多 {MAX_DAYS} 天。"})
    slots = handler.server.check_slots
    if not slots.acquire(blocking=False):
        return handler.respond(429, {"error": "本机正在校验其他归档，请稍后重试。"})
    try:
        _stream(handler, body["sources"])
    finally:
        slots.release()
