"""Exercise the real local HTTP routes against a fresh, temporary SQLite database."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from http.client import HTTPConnection
import json
from pathlib import Path
import queue
import tempfile
import threading
import unittest
from unittest.mock import patch
from uuid import uuid4

from agent_api import produce
from server import create_server


BASE = "/api/agent/chats/"


def fixture():
    chat, root, branch, first, second, retry = [str(uuid4()) for _ in range(6)]
    turn = {"day": "2026-12-29", "period": "weekly", "question": "历史？", "answer": "回答"}
    return {
        "id": chat, "title": "对话", "revision": 0, "updatedAt": 0, "archived": False,
        "active": branch, "branches": [
            {"id": root, "title": "主线", "ids": [first, second], "from": None, "at": 0},
            {"id": branch, "title": "分支", "ids": [first, retry], "from": root, "at": 1},
        ],
        "turns": {
            first: dict(turn, id=first),
            second: dict(turn, id=second, settings={"model": "m", "effort": "low", "speed": "standard"},
                         usage={"used": 90, "limit": None, "input": 80, "output": 10, "cached": 4, "reasoning": 3},
                         sources=[{"id": 1, "day": "2026-12-29", "period": "daily"}],
                         summary="统计", steps=["读取", "生成"], step=2, expanded=True,
                         install={"repo": "NVIDIA/warp", "command": "pip install warp-lang"},
                         extra={"keep": ["additional metadata"]}),
            retry: dict(turn, id=retry, day="", answer="", error="生成中断，可重试。"),
        },
    }


class ChatTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root / "chat" / "conversations.sqlite3"
        (self.root / "data").mkdir()
        (self.root / "dist").mkdir()
        self.start()
        self.addCleanup(self.stop)

    def start(self):
        self.httpd = create_server(0, self.root / "data", self.root / "dist")
        self.thread = threading.Thread(target=self.httpd.serve_forever, args=(0.01,), daemon=True)
        self.thread.start()
        self.headers = {"Content-Type": "application/json", "X-Trending-Agent": "1",
                        "Origin": f"http://127.0.0.1:{self.httpd.server_port}"}

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join()

    def request(self, route, body=None, *, status=200, headers=None, method="POST"):
        client = HTTPConnection(*self.httpd.server_address, timeout=6)
        path = route if route.startswith("/") else BASE + route
        try:
            data = json.dumps(body or {}, ensure_ascii=False).encode() if method == "POST" else None
            if headers and "Content-Length" in headers:
                # Oversize probes are rejected before the server reads the body.
                data = None
            client.request(method, path, body=data, headers={**self.headers, **(headers or {})})
            response = client.getresponse()
            payload = response.read()
            self.assertEqual(response.getheader("Cache-Control"), "no-store")
            if status is None:
                return response.status
            self.assertEqual(response.status, status, (route, payload[:200]))
            if response.headers.get_content_type() == "application/x-ndjson":
                return [json.loads(line) for line in payload.splitlines()]
            return json.loads(payload)
        finally:
            client.close()

    def test_restart_preserves_shared_turns_metadata_and_pending_answer(self):
        self.assertFalse(self.db.exists())
        self.assertEqual(self.request("list"), {"chats": []})
        chat = fixture()
        key = {"id": chat["id"]}
        self.request("read", key, status=404)
        chat.update(self.request("save", chat))
        self.assertTrue(self.db.is_file())
        self.assertEqual(chat["revision"], 1)
        self.stop()
        self.start()
        self.assertEqual(self.request("read", key), chat)
        pending = chat["turns"][chat["branches"][1]["ids"][-1]]
        del pending["error"]
        pending.update(answer="新回答", day="2026-12-29")
        chat.update(self.request("save", chat))
        self.assertEqual(chat["revision"], 2)
        self.assertEqual(self.request("read", key), chat)

    def test_check_round_trip_and_inconsistent_exit_code(self):
        chat = fixture()
        turn = next(iter(chat["turns"].values()))
        test = {"name": "新增 Star", "status": "failed", "detail": "数值无效"}
        check = {"command": "python archive_check.py", "checkedAt": 1000, "lines": ["校验完成"],
                 "suites": [{"name": "日榜", "tests": [test]}], "code": 1}
        turn["check"] = check
        chat.update(self.request("save", chat))
        self.assertEqual(self.request("read", {"id": chat["id"]}), chat)
        check["code"] = 0
        self.request("save", chat, status=400)
        test["status"] = "skipped"
        self.request("save", chat)

    def test_real_stream_failure_frames_and_storage(self):
        chat = fixture()
        turn = chat["turns"][chat["branches"][1]["ids"][-1]]
        body = {"id": turn["id"], "question": "private-question"}
        with patch("codex_bridge._executable", side_effect=OSError(r"C:\private\secret-token")):
            event = self.request("/api/agent/ask", body)[-1]
        self.assertEqual(event["type"], "error")
        self.assertIn("登录状态", event["text"])
        self.assertEqual(event["trace"]["code"], "CODEX_ERROR")
        frames = event["trace"]["frames"]
        self.assertRegex(frames[0], r"^at _server \(codex_bridge\.py:[1-9]\d*\)$")
        self.assertRegex(frames[-1], r"^at produce \(agent_api\.py:[1-9]\d*\)$")
        self.assertNotRegex(json.dumps(event), r"private|secret|contextlib|mock|__file__")
        turn.update(error=event["text"], trace=event["trace"], elapsedMs=0)
        chat.update(self.request("save", chat))
        self.assertEqual(self.request("read", {"id": chat["id"]}), chat)

    def test_unknown_failure_text_and_http_errors_are_redacted(self):
        body = {"id": str(uuid4()), "question": "private-question"}
        private = RuntimeError("credential=secret-token private reasoning /tmp/path")
        with patch("agent_context.build_context", side_effect=private):
            event = self.request("/api/agent/ask", body)[-1]
        self.assertEqual(event["trace"]["code"], "ARCHIVE_ERROR")
        self.assertEqual(len(event["trace"]["frames"]), 2)
        self.assertRegex(event["trace"]["frames"][0], r"^at prompt_for \(agent_api\.py:\d+\)$")
        self.assertNotRegex(json.dumps(event), r"secret|private|reasoning|tmp|mock")
        self.assertNotIn("trace", self.request("/api/agent/ask", {}, status=400))
        with patch("codex_bridge.list_models", side_effect=private):
            failure = self.request("/api/agent/models", {}, status=503)
        self.assertNotIn("trace", failure)
        self.assertNotIn("secret", failure["error"])

    def test_cancel_during_generation_does_not_create_a_trace(self):
        messages, stop = queue.Queue(), threading.Event()

        def interrupted(*args, **kwargs):
            stop.set()
            raise RuntimeError("interrupted")

        with patch("codex_bridge.stream_answer", side_effect=interrupted):
            produce(messages, stop, {}, self.root / "data", "2026-12-29", "daily", "test", [])
        events = list(messages.queue)
        self.assertEqual(events[-1], {"type": "done"})
        self.assertFalse(any("trace" in e or e["type"] == "error" for e in events))

    def test_rejects_non_public_trace_on_save(self):
        chat = fixture()
        turn = chat["turns"][chat["branches"][1]["ids"][-1]]
        trace = {"code": "CODEX_ERROR", "frames": ["at _run (codex_bridge.py:123)"]}
        for invalid in [None, {}, dict(trace, code="private"), dict(trace, locals="unsafe"),
                        dict(trace, frames=[]), dict(trace, frames=[1]), dict(trace, frames=trace["frames"] * 9),
                        dict(trace, frames=["at _run (/tmp/codex_bridge.py:123)"]),
                        dict(trace, frames=["at secret (codex_bridge.py:123)"]),
                        dict(trace, frames=["at _run (agent_api.py:123)"]),
                        dict(trace, frames=["at _run (codex_bridge.py:123)\nextra"])]:
            turn["trace"] = invalid
            self.request("save", chat, status=400)
        turn["trace"] = trace
        del turn["error"]
        self.request("save", chat, status=400)
        self.assertFalse(self.db.exists())

    def test_list_includes_archived_and_empty_branches_newest_first(self):
        first, second = fixture(), fixture()
        first.update(turns={}, archived=True)
        for branch in first["branches"]:
            branch.update(ids=[], at=0)
        for chat in [first, second, first]:
            chat.update(self.request("save", chat))
        self.assertGreater(first["updatedAt"], second["updatedAt"])
        self.assertEqual(self.request("list")["chats"], [
            {**{k: c[k] for k in ("id", "title", "archived", "revision", "updatedAt")}, "branchCount": 2}
            for c in (first, second)
        ])

    def test_concurrent_first_create_and_subsequent_update_conflict(self):
        chat = fixture()
        for revision in (0, 1):
            barrier = threading.Barrier(2)
            def save(title):
                barrier.wait(timeout=4)
                return self.request("save", dict(chat, title=title), status=None)
            with ThreadPoolExecutor(max_workers=2) as pool:
                statuses = list(pool.map(save, ["a", "b"]))
            self.assertEqual(sorted(statuses), [200, 409])
            self.request("save", chat, status=409)
            chat = self.request("read", {"id": chat["id"]})
            self.assertEqual(chat["title"], ["a", "b"][statuses.index(200)])
            self.assertEqual(chat["revision"], revision + 1)

    def test_rejects_malformed_references_and_types(self):
        chat = fixture()
        root, branch = chat["branches"]
        for invalid in [{"active": str(uuid4())}, {"id": "../outside"}, {"revision": True},
                        {"title": "字" * 81}, {"turns": {}}, {"archived": 1}, {"branches": []},
                        {"branches": [root, branch, branch]}, {"branches": [dict(root, **{"from": branch["id"]}), branch]}]:
            self.request("save", dict(chat, **invalid), status=400)
        for invalid in [{"from": str(uuid4())}, {"at": 2}, {"at": -1}, {"at": 3}, {"ids": [[]]},
                        {"ids": [root["ids"][0]] * 2}, {"ids": [str(uuid4())]}]:
            self.request("save", dict(chat, branches=[root, dict(branch, **invalid)]), status=400)
        for invalid in [{"id": branch["id"]}, {"answer": []}, {"period": "annual"}, {"sources": [None]},
                        {"steps": [False]}, {"usage": {}}, {"install": "bad"},
                        {"elapsedMs": -1}, {"elapsedMs": 0.5}, {"elapsedMs": True}]:
            altered = deepcopy(chat)
            altered["turns"][root["ids"][0]].update(invalid)
            self.request("save", altered, status=400)
        self.request("read", {"id": "bad"}, status=400)
        self.assertFalse(self.db.exists())

    def test_access_guards_and_no_public_assets(self):
        chat = fixture()
        for route in ("list", "save", "read"):
            for headers in ({"Origin": "http://other.invalid"}, {"X-Trending-Agent": ""},
                            {"Host": "other.invalid"}, {"Sec-Fetch-Site": "cross-site"}):
                self.request(route, chat, headers=headers, status=403)
            self.request(route, headers={"Content-Type": "text/plain"}, status=415)
            self.request(route, method="GET", status=404)
        self.assertFalse(self.db.exists())
        self.request("save", chat)
        for path in ("/chat/conversations.sqlite3", "/%2e%2e/chat/conversations.sqlite3", "/api/chats"):
            self.request(path, method="GET", status=404)
        self.assertEqual(self.request("/api/dates", method="GET"), {"dates": []})
        self.httpd.agent_requests[chat["id"]] = stop = threading.Event()
        self.assertEqual(self.request("/api/agent/cancel", {"id": chat["id"]}), {"cancelled": True})
        self.assertTrue(stop.is_set())

    def test_only_save_accepts_larger_payload(self):
        chat = fixture()
        next(iter(chat["turns"].values()))["answer"] = "x" * 70000
        self.request("save", chat)
        self.assertEqual(len(next(iter(self.request("read", {"id": chat["id"]})["turns"].values()))["answer"]), 70000)
        for route in ("list", "read", "/api/agent/models", "/api/agent/ask", "/api/agent/cancel"):
            self.request(route, headers={"Content-Length": "65537"}, status=413)
        self.request("save", headers={"Content-Length": str(16 * 1024 * 1024 + 1)}, status=413)


if __name__ == "__main__":
    unittest.main()
