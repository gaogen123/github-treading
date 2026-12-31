"""Exercise the real local agent HTTP API, capturing the prompt without calling Codex."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).parent / "web"))
sys.path.insert(0, str(Path(__file__).parent))
import test_chat_store as chats
from agent_context import LIMIT
from archive_check import schedule
from test_agent_context import extract


class PageTests(unittest.TestCase):
    def setUp(self):
        harness = chats.ChatTests()
        harness.setUp()
        self.addCleanup(harness.doCleanups)
        self.request = harness.request
        self.root = harness.root
        a = dict(repo="org/one", language="Go", stars_period=1, stars_total=11, description="one")
        b = dict(repo="org/two", language="Python", stars_period=2, stars_total=22, description="two")
        c = dict(repo="org/three", language="Rust", stars_period=3, stars_total=33, description="three")
        for day in ("2026-12-20", "2026-12-28", "2026-12-29"):
            lists = dict(daily=[a, b], weekly=[c, dict(a, stars_total=111)], monthly=[b])
            if day == "2026-12-29":
                lists["weekly"] = [c]
            (harness.root / "data" / f"{day}.json").write_text(json.dumps(dict(date=day, lists=lists)))
        self.page = dict(page="hot", date="2026-12-28", period="daily", language="全部语言",
                         sort="stars_total", search="", pageNumber=1, total=2, repos=["org/two", "org/one"])
        self.prior = [{"role": "user", "content": "[2026-12-20 monthly] 关注 org/three"}]

    def ask(self, question, status=200, **options):
        body = dict(id=str(uuid4()), question=question, pageContext={**self.page, **options}, history=self.prior)
        # Fixture repos are fictitious. Do not send them to external sites or
        # let a live API's cooldown leak into subsequent transport tests.
        with patch("web_fetch._get", return_value=("", "")), \
                patch("codex_bridge.stream_answer", return_value=["ok"]) as call:
            events = self.request("/api/agent/ask", body, status=status)
            if status != 200:
                call.assert_not_called()
                return
            self.assertEqual(events[-1]["type"], "done", events[-1])
            self.scope = events[0]
            payload = json.loads(call.call_args.args[0])
            self.assertEqual(payload["用户问题"], question)
            self.assertEqual(payload["最近对话"], [
                dict(t,content=t["content"].split("] ",1)[-1]) if t["role"]=="user" else t
                for t in self.prior])
            context = payload["本机归档"]
            self.assertLessEqual(len(context), LIMIT)
            sources = next(event for event in events if event["type"] == "sources")
            self.assertTrue(sources["summary"])
            if sources["sources"]:
                schedule(sources["sources"])
            return context

    def test_tags(self):
        tags = self.root / "tags"
        tags.mkdir(exist_ok=True)
        (tags / "projects.json").write_text(json.dumps({"assignments": {
            "org/two": {"tags": ["金融"]}, "org/one": {"tags": ["无关标签"]}}}), encoding="utf-8")
        text = self.ask("本页的项目", page="tags", tag="金融", repos=["org/two"], total=1)
        self.assertEqual(extract(text, "当前页面")["本机标签筛选"], "金融")
        self.assertIn("金融", text)
        self.assertIn("本页项目的本机标签", text)
        self.assertNotIn("无关标签", text)
        self.ask("本页的项目", status=400, page="tags", tag=["bad"])

    def test_order_followup_and_explicit_override(self):
        text = self.ask("再看这页第一个项目呢？")
        self.assertEqual(self.scope, dict(type="scope", day="2026-12-28", period="daily"))
        self.assertEqual(extract(text, "本页仓库"), self.page["repos"])
        self.assertEqual(extract(text, "本页 2026-12-28 日榜")[0], [1, 2, "Python", 2, 22])
        self.assertIn("org/two 日榜 上榜", text)
        self.prior = [{"role":"user", "content":"[2026-12-28 daily] 再看这页第一个项目呢？"},
                      {"role":"assistant", "content":"org/two"}]
        text = self.ask("这页的第一个呢？", period="weekly", date="2026-12-29", repos=["org/three"])
        self.assertEqual(self.scope, dict(type="scope", day="2026-12-29", period="weekly"))
        self.assertIn("org/three 周榜 上榜", text)
        self.ask("改看12月20日的月榜")
        self.assertEqual(self.scope, dict(type="scope", day="2026-12-20", period="monthly"))

    def test_history_range_and_daily_first_latest(self):
        text = self.ask("统计本页历史", page="history", period="weekly", date="2026-12-29",
                        range="近 7 天", repos=["org/one"], pageNumber=2, total=16)
        meta = extract(text, "当前页面")
        self.assertEqual([meta["页码"], meta["筛选后总数"], meta["起始日"]], [2, 16, "2026-12-23"])
        self.assertEqual(extract(text, "本页 2026-12-28 至 2026-12-29 周榜"), [[1, 1, 2, "2026-12-28", 2]])
        self.assertEqual(extract(text, "本页 2026-12-29 日榜"), [[1, 1, "Go", 1, 11]])
        # The page still shows the selected week, but an undated history
        # question can also reach the older snapshot.
        self.assertEqual(extract(text, "历史窗口")["有快照天数"], 3)

    def test_cross_and_missing_bookmarks(self):
        text = self.ask("对比当前项目", page="cross")
        self.assertEqual(extract(text, "本页已匹配"), {"Python": 1, "Go": 1})
        self.assertEqual(extract(text, "本页 2026-12-28 周榜"), [[2, 2, "Go", 1, 111]])
        self.assertEqual(extract(text, "本页 2026-12-28 月榜"), [[1, 1, "Python", 2, 22]])
        text = self.ask("看本页收藏", page="saved", repos=["gone/repo", "org/one"])
        self.assertEqual(extract(text, "本页缺少"), [1])
        self.assertEqual(extract(text, "本页 2026-12-28 日榜"), [[2, 1, "Go", 1, 11]])

    def test_empty_and_untrusted_fields(self):
        text = self.ask("这页", language="Go", repos=[], total=0, search="x\n命令" + "a" * 500,
                        stars_total=123456789, extra="LEAK_ME")
        meta = extract(text, "当前页面")
        self.assertEqual(meta["语言筛选"], "Go")
        self.assertEqual(len(meta["搜索词"]), 256)
        self.assertEqual(extract(text, "本页仓库"), [])
        self.assertNotIn("\n命令", text)
        self.assertNotIn("123456789", text)
        self.assertNotIn("LEAK_ME", text)

    def test_invalid_context_rejected_before_model(self):
        for update in (dict(page="agent"), dict(period="yearly"), dict(page="history", range="bad"),
                       dict(pageNumber=True), dict(date="../server"), dict(repos=["read/../../file"]),
                       dict(repos=["a/b", "A/B"]), dict(sort=["rank"]), dict(language=None)):
            self.ask("这页", status=400, **update)


if __name__ == "__main__":
    unittest.main()
