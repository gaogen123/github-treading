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
from agent_context import model_history
from chat_store import BranchHistory, _branch_history, saved_history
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

    def test_diy_scope_cannot_read_reassign_or_resume_another_chat(self):
        key, other = str(uuid4()), str(uuid4())
        chat, ordinary = dict(fixture(),diyId=key), fixture()
        for doc in (chat,ordinary):
            doc.update(self.request("save",doc))
        self.assertEqual([r["id"] for r in self.request("list")["chats"]],[ordinary["id"]])
        self.assertEqual([r["id"] for r in self.request("list",{"diyId":key})["chats"]],[chat["id"]])
        self.assertEqual(self.request("list",{"diyId":other}),{"chats":[]})
        self.request("list",{"diyId":None},status=400)
        self.request("save",dict(chat,diyId=other),status=409)
        self.request("save",dict(ordinary,diyId=key),status=409)
        self.request("read",{"id":chat["id"]},status=404)
        self.request("read",{"id":chat["id"],"diyId":other},status=404)
        self.assertEqual(self.request("read",{"id":chat["id"],"diyId":key}),chat)
        pending = chat["branches"][1]["ids"][-1]
        ref = dict(id=chat["id"],branch=chat["active"],revision=chat["revision"])
        body = dict(id=pending,question=chat["turns"][pending]["question"],chat=ref)
        self.request("/api/agent/ask",body,status=404)
        self.request("/api/agent/ask",dict(body,diyId=other),status=404)
        with patch("project_diy._read",return_value=({"id":key,"brief":"项目需求"},None)), \
                patch("agent_api.produce",side_effect=lambda events,*_,**kw: events.put({"type":"done"})) as worker:
            self.request("/api/agent/ask",dict(body,diyId=key))
            self.assertEqual(worker.call_args.kwargs["diy"]["brief"],"项目需求")
            self.assertIsInstance(worker.call_args.args[7],BranchHistory)

    def test_diy_context_only_from_server_and_read_errors_are_private(self):
        key = str(uuid4())
        body = dict(id=str(uuid4()),diyId=key,question="改进当前项目",files=["恶意外传源码"])
        with patch("project_diy._read") as read:
            for invalid in (dict(diyId=None),dict(diyId="bad"),dict(pageContext={})):
                self.request("/api/agent/ask",{**body,**invalid},status=400)
            read.assert_not_called()
            read.side_effect = ValueError("private")
            self.request("/api/agent/ask",body,status=404)
            read.side_effect = OSError("private")
            self.assertNotIn("private",str(self.request("/api/agent/ask",body,status=503)))
            read.side_effect = None
            read.return_value = (dict(id=key,brief="需求",files=[{"path":"app/app.js","content":"render()"}],
                                      deployment={"host":"private"}),None)
            with patch("codex_bridge.stream_answer",return_value=iter(["建议"])) as answer, \
                    patch("agent_api._dynamic_enabled",return_value=False):
                self.request("/api/agent/ask",body)
                prompt = answer.call_args.args[0]
                self.assertNotIn("恶意外传源码",prompt)
                self.assertNotIn("private",prompt)
                data = json.loads(prompt)["当前DIY项目"]
                self.assertEqual(data["files"][0]["content"],"render()")
                self.assertEqual(data["version"],1)
                self.assertIn("只读咨询",answer.call_args.kwargs["instructions"])

    def test_diy_api_consultation_excludes_credentials_and_records(self):
        from agent_api import _diy_snapshot
        key = str(uuid4())
        spec = {"title":"任务 API","resources":[{"name":"tasks",
                "fields":[{"name":"title","type":"string"}],"rows":[{"title":"private"}]}]}
        project = dict(id=key,kind="api",version=3,revision=7,changes=["添加标题"],
                       apiSpec=spec,apiToken="private",deployment={"url":"private"},
                       files=[{"path":"spec.json","content":"private"}])
        with patch("project_diy._read",return_value=(project,None)):
            context = _diy_snapshot(key)
        self.assertNotIn("private",str(context))
        self.assertEqual(context["apiSpec"]["resources"][0]["name"],"tasks")
        self.assertEqual(context["changes"],["添加标题"])
        self.assertEqual((context["kind"],context["version"],context["revision"]),("api",3,7))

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

    def test_resume_saved_branch_preserves_long_answer_and_excludes_retry_sibling(self):
        chat = fixture()
        first, pending = chat["branches"][1]["ids"]
        other = chat["branches"][0]["ids"][-1]
        chat["turns"][first].update(question="推荐视频工具", answer="工具介绍" * 15000 + "\nC. 软件、网站、App 产品宣传片")
        chat["turns"][other]["answer"] = "C. 其他分支"
        chat["turns"][pending]["question"] = "C选项"
        for i in range(6):
            tid = str(uuid4())
            chat["branches"][1]["ids"].insert(-1, tid)
            chat["turns"][tid] = dict(chat["turns"][first], id=tid, question=f"问题{i}", answer=f"回答{i}")
        chat["turns"][tid]["error"] = "已停止"
        chat.update(self.request("save", chat))
        self.stop()
        self.start()
        ref = dict(id=chat["id"], branch=chat["active"], revision=chat["revision"])
        body = dict(id=pending, question="C选项", chat=ref)
        with patch("agent_api.produce", side_effect=lambda events, *_: events.put({"type": "done"})) as worker:
            self.request("/api/agent/ask", body)
            prior = worker.call_args.args[7]
        self.assertIsInstance(prior, BranchHistory)
        self.assertEqual((prior.chat_id, prior.branch_id, prior.turn_id), (chat["id"], chat["active"], pending))
        self.assertEqual(prior.parent_id, chat["branches"][0]["id"])
        self.assertEqual(prior.ids, tuple(chat["branches"][1]["ids"][:-2]))
        self.assertEqual(json.loads(json.dumps(prior)), list(prior))
        self.assertEqual(prior[0]["content"], "[2026-12-29 weekly] 推荐视频工具")
        messages = model_history(prior)
        self.assertEqual(len(messages), 12)
        self.assertEqual(messages[0], {"role": "user", "content": "推荐视频工具"})
        self.assertEqual(messages[1]["content"], chat["turns"][first]["answer"])
        self.assertEqual(messages[-1]["content"], "回答4")
        self.assertNotIn("其他分支", str(messages))
        for change in (dict(chat=dict(ref, revision=0)), dict(chat=dict(ref, branch=chat["branches"][0]["id"])),
                       dict(id=first), dict(question="另一问题")):
            self.request("/api/agent/ask", {**body, **change}, status=409)
        self.request("/api/agent/ask", dict(body, history=[]), status=400)

    def test_long_history_preserves_earlier_turns_and_middle_of_latest_answer(self):
        chat = fixture()
        ids = chat["branches"][0]["ids"]
        long_answer = "开头" + "超长段落🎬" * 7500 + "C. 产品宣传片" + "后文" * 16000
        chat["turns"][ids[-1]]["answer"] = long_answer
        history = _branch_history(chat, ids)
        self.assertEqual(len(history), 4)
        self.assertEqual(history[1]["content"], chat["turns"][ids[0]]["answer"])
        self.assertEqual(history[3]["content"], long_answer)
        self.assertEqual(chat["turns"][ids[-1]]["answer"], long_answer)

    def test_empty_root_history_still_identifies_branch_and_pending_turn(self):
        chat = fixture()
        root = chat["branches"][0]
        first, pending = root["ids"]
        chat["turns"][first]["answer"] = "  "
        chat["active"] = root["id"]
        chat.update(self.request("save", chat))
        ref = dict(id=chat["id"], branch=root["id"], revision=chat["revision"])
        status, prior = saved_history(self.httpd, ref, pending, chat["turns"][pending]["question"])
        self.assertEqual(status, 200)
        self.assertEqual(prior, [])
        self.assertEqual(prior.ids, ())
        self.assertIsNone(prior.parent_id)
        self.assertEqual((prior.chat_id, prior.branch_id, prior.turn_id), (chat["id"], root["id"], pending))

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
