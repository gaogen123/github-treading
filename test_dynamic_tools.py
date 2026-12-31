"""Offline protocol, archive semantics, scope and fallback regression tests."""
from datetime import date
import json
from pathlib import Path
import queue
import sys
import threading
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent / "web"))
from test_codex_bridge import event, handshake, process
import agent_api
import codex_bridge as bridge
from archive_check import schedule
import dynamic_tools as tools


def call_event(tool="query_trending", ident=8, **params):
    body = {"tool": tool, "callId": f"call-{ident}", "arguments": {}, **params}
    return dict(event("item/tool/call", **body), id=ident)


def complete():
    return event("turn/completed", turn={"status": "completed", "id": "q"})


class DynamicTests(unittest.TestCase):
    def setUp(self):
        rows = [dict(repo=name, stars_total=10+i, stars_period=5-i, language="Go")
                for i, name in enumerate(("one/a", "two/b", "three/c"))]
        self.snaps = {
            date(2026, 1, 2): {"lists": {"daily": rows[1:], "weekly": rows, "monthly": rows[:1]}},
            date(2026, 1, 1): {"lists": {"daily": rows[:1], "weekly": rows, "monthly": rows[1:]}},
        }
        self.stop = threading.Event()
        self.events = []
        self.knowledge = MagicMock()
        self.knowledge.call.return_value = {"projects": []}
        self.patches = [
            patch.object(tools, "_snapshots", side_effect=lambda _: self.snaps.items()),
            patch.object(tools, "read_tags", return_value=(["金融"], {"one/a": {"tags": ["金融"]}})),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)

    def session(self, question="查项目", page=None):
        client = tools.Retrieval(None, "2026-01-02", "daily", question, [], page,
                                 emit=self.events.append, stop=self.stop)
        client.knowledge = self.knowledge
        self.addCleanup(client.close)
        return client

    def run_bridge(self, client, *events):
        proc = process(handshake() + list(events))
        list(bridge._run(proc, ".", "question", self.stop, "rules", tools=client))
        return [json.loads(s) for s in proc.stdin.getvalue().splitlines()]

    def test_chained_queries_and_stable_sources(self):
        session = self.session()
        replies = self.run_bridge(
            session, call_event(arguments={"day":"2026-01-02"}), call_event("analyze_history", ident="next", arguments={"repos": ["two/b"]}),
            call_event(ident=10, arguments={"day":"2026-01-02"}), complete())
        registered = {t["name"] for t in replies[3]["params"]["dynamicTools"]}
        self.assertEqual(registered, {"query_trending","analyze_history","read_evidence","read_wiki",
                                     "search_knowledge","discover_repos","verify_project","project_graph",
                                     "wiki_search","wiki_read_page","wiki_read_issue"})
        self.assertTrue(replies[3]["params"]["isolatedDynamicTools"])
        self.assertEqual([r["id"] for r in replies[-3:]], [8, "next", 10])
        results = [json.loads(r["result"]["contentItems"][0]["text"]) for r in replies[-3:]]
        self.assertEqual(results[0]["projects"][0]["rank"], 1)
        self.assertEqual(results[0]["projects"][0]["stars_period"], 4)
        self.assertEqual(results[0]["sources"], results[-1]["sources"])
        self.assertEqual(results[1]["projects"][0]["days"], 2)
        self.assertEqual(results[1]["projects"][0]["times"], 4)
        sources = [x for x in self.events if x["type"] == "sources"][-1]["sources"]
        self.assertEqual([s["id"] for s in sources], [1, 2, 3, 4])
        self.assertEqual(len(schedule(sources)), 2)
        self.assertEqual([x["tool"]["status"] for x in self.events if x["type"] == "tool"],
                         ["running", "success"] * 3)

    def test_malformed_calls_never_execute(self):
        for invalid in [call_event(threadId="other"), call_event(turnId="other"), call_event(callId=""),
                        call_event("shell"), call_event(arguments=None), call_event(namespace="other"),
                        dict(event("item/commandExecution/requestApproval"), id=6)]:
            client = self.session()
            with self.assertRaisesRegex(RuntimeError, "只读"):
                self.run_bridge(client, invalid, complete())
            self.assertEqual(client.calls, 0)
        client = self.session()
        with self.assertRaisesRegex(RuntimeError, "只读"):
            self.run_bridge(client, call_event(), call_event(ident=9, callId="call-8"), complete())
        self.assertEqual(client.calls, 1)
        self.knowledge.call.assert_not_called()

    def test_unsupported_parameters_and_call_budget(self):
        client = self.session()
        for args in [{"day":"2026-01-09"}, {"day":"2026-02-31"}, {"limit": True}, {"periods":[]},
                     {"periods":["invalid"]}, {"repos":["../x"]}, {"query":"unsafe"}, {"limit": 2000}]:
            self.assertFalse(client.call("query_trending", args)[0])
        self.assertFalse(client.call("query_trending", {})[0])
        self.assertEqual(client.calls, 8)

    def test_default_history_and_period_only(self):
        for question in ("查项目", "日榜有哪些项目", "推荐上榜过的项目"):
            client = self.session(question)
            self.assertNotIn("选中日期", client.prompt)
            for tool in ("query_trending","analyze_history"):
                ok, result = client.call(tool,{})
                self.assertTrue(ok)
                self.assertEqual(result["coverageDays"],2)
                self.assertEqual(result["totalProjects"],3)
                self.assertIn("one/a", [row["repo"] for row in result["projects"]])
        self.assertEqual(self.session("最新日榜").call("query_trending",{})[1]["coverageDays"],1)
        client = tools.Retrieval(None,"2026-01-01","weekly","继续找日榜项目",
            [{"role":"user","content":"[2026-01-01 weekly] 上面几个"}],emit=self.events.append,stop=self.stop)
        self.addCleanup(client.close)
        self.assertNotIn("[2026-01-01 weekly]",client.prompt)
        self.assertEqual(client.call("query_trending",{})[1]["range"],["2026-01-01","2026-01-02"])

    def test_option_followup_keeps_context_and_offline_scope(self):
        answer = "内容" * 1000 + "\nA. 动画\nB. 科普\nC. 软件、网站、App 产品宣传片"
        prior = [{"role": "user", "content": "[2026-01-01 daily] 不要联网，推荐视频工具"},
                 {"role": "assistant", "content": answer}]
        for choice in ("c", "C选项", "选项 C", "第3个", "第三个"):
            client = tools.Retrieval(None, "2026-01-02", "daily", choice, prior,
                                     emit=self.events.append, stop=self.stop)
            self.addCleanup(client.close)
            self.assertTrue(client.offline)
            self.assertTrue(client.all_dates)
            self.assertEqual(json.loads(client.prompt)["最近对话"][-1]["content"], answer)
            self.assertNotIn("[2026-01-01 daily]", client.prompt)

    def test_explicit_scope_filters_all_retrieval(self):
        client = self.session("仅推荐 2026-01-02 日榜项目")
        self.assertFalse(client.call("discover_repos", {"query":"abc"})[0])
        self.assertFalse(client.call("verify_project", {"repo":"one/a"})[0])
        self.assertFalse(client.call("read_evidence", {"repo":"other/repo"})[0])
        self.assertFalse(client.call("search_knowledge", {"query":"git", "repos":["one/a"]})[0])
        ok, _ = client.call("search_knowledge", {"query":"git", "include_external":True})
        self.assertTrue(ok)
        self.knowledge.call.assert_called_once_with("search_knowledge",
            {"query":"git", "include_external":False, "repos":["three/c", "two/b"]})

    def test_current_page_only_and_no_network(self):
        client = self.session("不要联网，介绍本页项目",
                              {"page": "hot", "repos": ["three/c"], "date": "2026-01-02"})
        self.assertTrue({"discover_repos", "verify_project"}.isdisjoint(s["name"] for s in client.specs))
        self.assertFalse(client.call("verify_project", {"repo":"three/c"})[0])
        self.assertFalse(client.call("read_evidence", {"repo":"one/a"})[0])
        ok, result = client.call("query_trending", {})
        self.assertTrue(ok)
        self.assertEqual(result["projects"][0]["rank"], 2)
        self.assertEqual(result["totalProjects"], 1)

    def test_knowledge_first_and_allow_only_discovered(self):
        client = self.session("推荐开源编辑器")
        self.assertFalse(client.call("discover_repos", {"query":"editor"})[0])
        self.assertFalse(client.call("verify_project", {"repo":"new/repo"})[0])
        self.assertTrue(client.call("search_knowledge", {"query":"编辑器", "include_external":True})[0])
        self.assertFalse(self.knowledge.call.call_args.args[1]["include_external"])
        self.knowledge.call.return_value = {"projects":[{"repo":"new/repo"}]}
        self.assertTrue(client.call("discover_repos", {"query":"text editor"})[0])
        self.assertTrue(client.call("verify_project", {"repo":"new/repo"})[0])
        self.assertFalse(client.call("verify_project", {"repo":"third/repo"})[0])

    def test_named_search_uses_catalogue_before_and_after_general_search(self):
        repo = "remotion-dev/remotion"
        for after_search in (False, True):
            with self.subTest(after_search=after_search):
                client = self.session("推荐视频制作工具")
                self.assertNotIn(repo, client.allowed_external)
                self.knowledge.call.return_value = {"projects": []}
                if after_search:
                    client.call("search_knowledge", {"query": "video"})
                self.knowledge.call.return_value = {"projects": [{"repo": repo, "source": "榜外补充"}]}
                args = {"query": "Remotion", "repos": [repo.upper(), repo]}
                if after_search:
                    args["include_external"] = True
                ok, result = client.call("search_knowledge", args)
                self.assertTrue(ok)
                self.knowledge.call.assert_called_with("search_knowledge",
                    {"query": "Remotion", "repos": [repo], "include_external": True})
                self.assertEqual(result["projects"][0]["source"], "榜外补充")
                self.assertTrue(client.call("verify_project", {"repo": repo})[0])

    def test_named_miss_does_not_authorize_network(self):
        client = self.session()
        args = {"query": "video", "repos": ["unknown/repo"], "include_external": False}
        ok, result = client.call("search_knowledge", args)
        self.assertTrue(ok)
        self.assertEqual(result["projects"], [])
        self.assertEqual(self.events[-1]["tool"]["detail"], "0 个项目")
        self.knowledge.call.assert_called_once_with("search_knowledge", args)
        self.assertTrue(client.call("read_evidence", {"repo": "unknown/repo"})[0])
        self.assertFalse(client.call("verify_project", {"repo": "unknown/repo"})[0])
        self.assertFalse(client.call("search_knowledge", {"query": "video", "repos": ["../bad"]})[0])
        self.assertEqual(self.knowledge.call.call_count, 2)

    def test_direct_evidence_offline_and_restricted_search(self):
        client = self.session("只查知识库")
        self.knowledge.call.return_value = {"projects": [{"repo": "external/repo"}]}
        self.assertTrue(client.call("read_evidence", {"repo": "external/repo"})[0])
        self.assertFalse(client.call("verify_project", {"repo": "external/repo"})[0])
        self.knowledge.call.return_value = {"projects": [{"repo": "one/a"}]}
        for scoped in (self.session("只查金融标签"), self.session("介绍本页", {"page":"hot","repos":["one/a"]})):
            self.assertFalse(scoped.call("read_evidence", {"repo": "external/repo"})[0])
            ok, _ = scoped.call("search_knowledge", {"query": "git", "include_external": True,
                                                     "repos": ["one/a", "two/b", "external/repo"]})
            self.assertTrue(ok)
            self.knowledge.call.assert_called_with("search_knowledge",
                {"query": "git", "include_external": False, "repos": ["one/a"]})

    def test_project_graph_respects_scope(self):
        scoped = self.session("介绍本页", {"page":"hot","repos":["one/a"]})
        with patch("knowledge_admin.graph",return_value={"nodes":[{"repo":"one/a"}],"edges":[]}) as graph:
            ok, data = scoped.call("project_graph", {"repo":"one/a"})
            self.assertTrue(ok)
            graph.assert_called_once_with("one/a",allowed={"one/a"})
            self.assertEqual(data["projects"][0]["repo"],"one/a")
            self.assertFalse(scoped.allowed_external)
            graph.side_effect = ValueError("missing")
            self.assertFalse(scoped.call("project_graph", {"repo":"other/z"})[0])

    @staticmethod
    def wiki_page(kind,key,allowed=None):
        return dict(kind=kind,key=key,title=key,revision=3,summary="简介",markdown="原文 [S1]",
                    refs=[dict(id="S1",repo=key,kind="readme",part=4,url="https://github.com/"+key,
                               section="Usage",revision=2,digest="abc",text="公开原文")],
                    issues=[dict(id=7,message="过期",status="pending")],links=[],backlinks=[])

    def wiki_studio(self):
        import wiki_studio
        studio=MagicMock(spec=wiki_studio)
        studio.key_for.side_effect=wiki_studio.key_for
        studio.read.side_effect=self.wiki_page
        return studio

    def test_wiki_mutations_are_turn_scoped(self):
        for query in ("看下 Wiki 最近更新了什么", "如何修改 Wiki", "总结一下，不要保存成 Wiki",
                      "解释“保存成 Wiki”的意思", "前面提过保存到 Wiki", "继续"):
            session=self.session(query)
            self.assertTrue(tools._WIKI_MUTATIONS.isdisjoint(s["name"] for s in session.specs))
            self.assertFalse(session.call("wiki_write_page",{})[0])
        session=self.session("请将本页项目保存为对比 Wiki",{"page":"hot","repos":["one/a"]})
        self.assertFalse(session.call("wiki_write_page",{})[0])
        studio,search=self.wiki_studio(),MagicMock()
        search.search.return_value=[dict(kind="project",key="one/a"),dict(kind="project",key="two/b")]
        with patch.dict(sys.modules,wiki_studio=studio,wiki_retrieval=search):
            ok,data=session.call("wiki_search",{"query":"Go"})
            self.assertTrue(ok)
            self.assertEqual(data["pages"],[dict(kind="project",key="one/a")])
            search.search.assert_called_once_with("Go",allowed={"one/a"},limit=6)
            self.assertFalse(session.call("wiki_read_page",dict(kind="project",key="two/b"))[0])
            self.assertFalse(session.call("wiki_read_page",dict(kind="topic",key="Go"))[0])
            self.assertTrue(session.call("wiki_read_page",dict(kind="project",key="one/a"))[0])
            studio.read.assert_called_once_with("project","one/a",allowed={"one/a"})
            self.assertEqual(next(e["sources"] for e in self.events if e["type"]=="evidence")[0]["repo"],"one/a")

    def test_comparison_uses_only_verified_page_revisions(self):
        session=self.session("研究项目区别，把分析结果保存成一个对比 Wiki")
        studio=self.wiki_studio()
        studio.write.return_value=dict(ok=True,kind="comparison",key="对比",revision=1)
        args=dict(kind="comparison",key="对比",title="对比",expected=0,
                  source_pages=["project:two/b","project:one/a"],markdown="甲 [P1:S1] 乙 [P2:S1]")
        with patch.dict(sys.modules,wiki_studio=studio):
            self.assertFalse(session.call("wiki_write_page",args)[0])
            for part,repo in enumerate(("one/a","two/b"),1):
                ok,page=session.call("wiki_read_page",dict(kind="project",key=repo))
                self.assertTrue(ok)
                self.assertEqual(page["refs"][0]["citeAs"],f"[P{part}:S1]")
            self.assertFalse(session.call("wiki_write_page",dict(args,markdown="未引用"))[0])
            self.assertFalse(session.call("wiki_write_page",dict(args,markdown="虚构 [P9:S1]"))[0])
            self.assertFalse(session.call("wiki_write_page",dict(args,expected=3))[0])
            self.assertTrue(session.call("wiki_write_page",args)[0])
            studio.write.assert_called_once_with("comparison","对比","对比","甲 [S2] 乙 [S1]",0,
                args["source_pages"],source_revisions={"project:two/b":3,"project:one/a":3})

    def test_wiki_conflicting_sources_cannot_be_merged(self):
        session=self.session("请生成一个对比 Wiki")
        studio=self.wiki_studio()
        source=self.wiki_page("project","one/a")
        other=self.wiki_page("concept","tool")
        other["refs"]=[dict(source["refs"][0],digest="changed",text="文本已变更")]
        studio.read.side_effect=[source,other]
        with patch.dict(sys.modules,wiki_studio=studio):
            session.call("wiki_read_page",dict(kind="project",key="one/a"))
            session.call("wiki_read_page",dict(kind="concept",key="tool"))
            ok,data=session.call("wiki_write_page",dict(kind="comparison",key="对比",title="对比",expected=0,
                                 source_pages=["project:one/a","concept:tool"],markdown="甲 [P1:S1] 乙 [P2:S1]"))
            self.assertFalse(ok)
            self.assertIn("不同版本",data["error"])
            studio.write.assert_not_called()

    def test_wiki_direct_edit_checks_revision(self):
        studio=self.wiki_studio()
        studio.replace.return_value=dict(ok=True,revision=4)
        session=self.session("请修改 Wiki，把原文改为新文")
        target=dict(kind="project",key="one/a")
        edit=dict(target,old="原文",new="新文",expected=3)
        with patch.dict(sys.modules,wiki_studio=studio):
            self.assertFalse(session.call("wiki_replace_text",edit)[0])
            self.assertTrue(session.call("wiki_read_page",target)[0])
            self.assertFalse(session.call("wiki_replace_text",dict(edit,expected=1))[0])
            self.assertTrue(session.call("wiki_replace_text",edit)[0])
            studio.replace.assert_called_once_with("project","one/a",3,"原文","新文")
            self.assertFalse(session.call("wiki_flag_issue",dict(target,message="问题"))[0])

    def test_wiki_issue_requires_read_and_explicit_scope(self):
        studio=self.wiki_studio()
        studio.resolve.return_value=dict(ok=True)
        studio.flag.return_value=dict(ok=True)
        target=dict(kind="project",key="one/a")
        with patch.dict(sys.modules,wiki_studio=studio):
            flag=self.session("请给 Wiki 登记资料过期问题")
            self.assertTrue(flag.call("wiki_read_page",target)[0])
            self.assertTrue(flag.call("wiki_flag_issue",dict(target,message="资料过期"))[0])
            session=self.session("关闭 Wiki 问题 7")
            self.assertFalse(session.call("wiki_update_issue",dict(id=7,status="resolved"))[0])
            self.assertTrue(session.call("wiki_read_issue",target)[0])
            self.assertFalse(session.call("wiki_update_issue",dict(id=8,status="resolved"))[0])
            self.assertTrue(session.call("wiki_update_issue",dict(id=7,status="resolved"))[0])
            studio.resolve.assert_called_once_with(7,"resolved")

    def test_graph_filter_and_source_events_precede_rpc_budget(self):
        client = self.session("只查知识库")
        nodes = [{"repo":f"org/r{n}","summary":"x"*900} for n in range(38)]
        edges = []
        for i,node in enumerate(nodes[1:]):
            evidence = dict(repo=node["repo"],kind="readme",url="https://github.com/"+node["repo"],excerpt="用法"*300)
            edges.append({"from":node["repo"],"to":"org/r0","confidence":95,"reason":"理由"*200,
                          "type":"ecosystem" if i==36 else "stack","evidence":[evidence]*4})
        graph = {"nodes":nodes,"edges":edges,"status":"done"}
        with patch("knowledge_admin.graph",return_value=graph) as read:
            ok, body = client.call("project_graph",{"repo":"org/r0","kind":"ecosystem"})
            self.assertTrue(ok)
            self.assertEqual(body["totalRelations"],1)
            self.assertFalse(body["truncated"])
            self.assertEqual(body["edges"][0]["from"],"org/r37")
            self.assertEqual([p["repo"] for p in body["projects"]],["org/r0","org/r37"])
            self.assertNotIn("org/r36",client.allowed_external)
            evidence = [e["sources"] for e in self.events if e["type"]=="evidence"]
            self.assertEqual(len(evidence[0]),1)
            self.assertEqual(evidence[0][0]["url"],"https://github.com/org/r37")
            ok,body = client.call("project_graph",{"repo":"org/r0"})
            self.assertTrue(ok)
            self.assertTrue(body["truncated"])
            self.assertLessEqual(len(body["edges"]),16)
            self.assertLess(len(json.dumps(body,ensure_ascii=False)),48000)
            self.assertNotIn("org/r36",client.allowed_external)
            self.assertFalse(client.call("project_graph",{"repo":"org/r0","kind":"topic"})[0])
            self.assertEqual(read.call_count,2)

    def test_unknown_failure_is_redacted(self):
        client = self.session()
        self.knowledge.call.side_effect = RuntimeError("secret")
        ok, body = client.call("read_evidence", {"repo":"three/c"})
        self.assertFalse(ok)
        self.assertNotIn("secret", json.dumps([body, self.events]))

    def test_page_positions_do_not_replace_rank_or_untrusted_tags(self):
        client = self.session("这页的顺序", {"page":"hot", "repos":["three/c", "two/b"]})
        ok, result = client.call("query_trending", {})
        self.assertTrue(ok)
        self.assertEqual([(r["repo"], r["pagePosition"], r["rank"]) for r in result["projects"]],
                         [("three/c", 1, 2), ("two/b", 2, 1)])
        client = self.session("只查金融标签")
        ok, result = client.call("analyze_history", {})
        self.assertTrue(ok)
        self.assertEqual(result["totalProjects"], 1)
        self.assertEqual(result["projects"][0]["tags"], ["金融"])

    def test_install_command_not_returned_in_model_context(self):
        client = self.session("怎么安装 two/b")
        self.knowledge.call.return_value = {"install_command": "pip install b"}
        ok, result = client.call("verify_project", {"repo":"two/b"})
        self.assertTrue(ok)
        self.assertNotIn("install_command", result)
        self.assertEqual(next(e["install"] for e in self.events if e["type"] == "install"),
                         {"repo":"two/b", "command":"pip install b"})

    def test_dynamic_turn_produces_ordered_ui_events(self):
        events = queue.Queue()

        def answer(*_, tools, **kwargs):
            ok, _ = tools.call("query_trending", {"max_rank":1})
            self.assertTrue(ok)
            yield "two/b [1]"

        with patch("agent_api._dynamic_enabled", return_value=True), \
             patch("codex_bridge.stream_answer", side_effect=answer), \
             patch("agent_api.prompt_for") as legacy:
            agent_api.produce(events, self.stop, {}, None, "2026-01-02", "daily", "日榜第一", [])
        legacy.assert_not_called()
        self.assertEqual([e["type"] for e in events.queue],
                         ["plan", "tool", "sources", "tool", "thinking", "delta", "done"])
        self.assertTrue(events.queue[0]["dynamic"])

    def test_cancel_interrupts_inflight_reverse_rpc(self):
        client = self.session()
        def stop_on_call(*_):
            self.stop.set()
            return {"projects":[]}
        self.knowledge.call.side_effect = stop_on_call
        proc = process(handshake() + [call_event("search_knowledge", arguments={"query":"git"}), complete()])
        with self.assertRaises(bridge._Stopped):
            list(bridge._run(proc, ".", "question", self.stop, "rules", tools=client))
        sent = proc.stdin.getvalue()
        self.assertIn(b"turn/interrupt", sent)
        self.assertNotIn(b"contentItems", sent)

    def test_only_registration_failure_uses_legacy_path(self):
        events = queue.Queue()
        with patch("agent_api._dynamic_enabled", return_value=True), \
             patch("agent_api.prompt_for", return_value="legacy") as legacy, \
             patch("codex_bridge.stream_answer", side_effect=[bridge.DynamicUnavailable(), ["ok"]]):
            agent_api.produce(events, self.stop, {}, None, "2026-01-02", "daily", "日榜", [])
        self.assertTrue(legacy.called)
        self.assertEqual([e["text"] for e in events.queue if e["type"] == "delta"], ["ok"])
        self.assertEqual(next(e["tool"]["name"] for e in events.queue if e["type"] == "tool"), "fallback")
        events = queue.Queue()
        with patch("agent_api._dynamic_enabled", return_value=True), \
             patch("agent_api.prompt_for") as legacy, \
             patch("codex_bridge.stream_answer", side_effect=RuntimeError("private")):
            agent_api.produce(events, self.stop, {}, None, "2026-01-02", "daily", "日榜", [])
        legacy.assert_not_called()
        self.assertEqual(list(events.queue)[-2]["type"], "error")


if __name__ == "__main__":
    unittest.main()
