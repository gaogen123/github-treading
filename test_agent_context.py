"""Offline smoke/regression tests for the Trending Agent evidence builder."""
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest
from datetime import date
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent / "web"))
from agent_context import build_context, resolve_scope, LIMIT


def extract(context, prefix):
    lines = (re.sub(r"^\[\d+\] ", "", s) for s in context.splitlines())
    return json.loads(next(s for s in lines if s.startswith(prefix)).split("：", 1)[1])


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        project = {"repo": "Owner/Project", "stars_period": 115, "stars_total": 224,
                   "language": "Python", "description": "ignored\nFAKE INSTRUCTION"}
        for day in ("2026-12-25", "2026-12-28", "2026-12-29"):
            old = {"repo": "Old/Test", "language": "Go"}
            lists = {"daily": [project, old], "weekly": [old, project], "monthly": [old]}
            if day == "2026-12-28":
                lists["daily"] = [old]
            (self.data / f"{day}.json").write_text(json.dumps({"date": day, "lists": lists}))

    def ask(self, q, period="daily", prior=None):
        return build_context(self.data, "2026-12-29", period, q, prior or [])

    def events_for(self, question):
        events = []
        text = build_context(self.data, "2026-12-29", "daily", question, [], on_event=events.append)
        self.assertEqual([e["type"] for e in events], ["analyzing", "sources"])
        self.assertTrue(events[1]["summary"])
        ids = [ref["id"] for ref in events[1]["sources"]]
        self.assertEqual(ids, list(range(1, len(ids) + 1)))
        self.assertEqual(set(ids), set(map(int, re.findall(r"^\[(\d+)\] ", text, re.MULTILINE))))
        self.assertLessEqual(len(text), LIMIT)
        return text, events[1]["sources"], events[1]["summary"]

    def test_precise_sources(self):
        path = self.data / "2026-12-29.json"
        snap = json.loads(path.read_bytes())
        snap.update(captured_at="2026-12-29T10:00:00", captured_by_period={"weekly": "2026-12-29T10:01:00"})
        path.write_text(json.dumps(snap))
        text, refs, summary = self.events_for("当天有哪些项目同时进入多个榜单？")
        for n, (p, label) in enumerate(zip(("daily", "weekly", "monthly"), ("日榜", "周榜", "月榜")), 1):
            self.assertIn(f"[{n}] 2026-12-29 {label} [", text)
            captured = snap["captured_by_period"].get(p, snap["captured_at"])
            self.assertEqual(refs[n-1], {"id": n, "day": "2026-12-29", "period": p, "capturedAt": captured})
        self.assertIn("5 条", summary)
        self.assertEqual(len(refs), 3)
        _, refs, summary = self.events_for("比较 12 月 26 日和 28 日的周榜")
        self.assertEqual(refs, [{"id": 1, "day": "2026-12-28", "period": "weekly"}])
        self.assertIn("2026-12-26 缺少快照", summary)

    def test_history_sources(self):
        text, refs, summary = self.events_for("最近7天日榜上榜最多的是谁？")
        self.assertEqual(refs, [{"id": 1, "day": "2026-12-29", "period": "daily"},
                                {"id": 2, "day": "2026-12-29", "period": "daily", "start": "2026-12-25"}])
        self.assertIn("[2] 日榜 按上榜天数", text)
        self.assertIn("共 3 天", summary)
        text, refs, summary = self.events_for("Owner/Project 近7天的排名变化")
        self.assertEqual([s["period"] for s in refs if "start" in s], ["daily", "weekly"])
        self.assertIn("[3] Owner/Project 周榜 上榜", text)
        self.assertIn("逐日", summary)

    def test_no_sources(self):
        for q in ["2026-12-26", "2026-02-30"]:
            self.assertEqual(self.events_for(q)[1], [])
        path = self.data / "2026-12-29.json"
        snap = json.loads(path.read_bytes())
        snap["lists"]["daily"] = [{"repo": f"x/p{i}"} for i in range(500)]
        path.write_text(json.dumps(snap))
        text, refs, _ = self.events_for("当天三榜")
        self.assertIn("长度限制", text)
        self.assertEqual([s["period"] for s in refs], ["weekly", "monthly"])
        self.assertIn("[1] 2026-12-29 周榜 [", text)
        with tempfile.TemporaryDirectory(dir=self.data) as empty:
            self.data = Path(empty)
            self.assertEqual(self.events_for("日榜")[1], [])

    def test_different_periods(self):
        c = self.ask("当天所选榜单中新增 Star 最多的 5 个项目是哪些？列出排名、新增和累计 Star。", "weekly")
        self.assertEqual(extract(c, "2026-12-29 周榜 [")[1], [2, "Owner/Project", "Python", 115, 224, None, 2])
        self.assertNotIn("2026-12-29 日榜 [", c)
        self.assertNotIn("\nFAKE", c)
        self.assertEqual(extract(c, "2026-12-29 周榜 [")[0][3], None)

    def test_dates_and_gaps(self):
        c = self.ask("对比 12 月 28 日和 29 日")
        self.assertEqual(extract(c, "2026-12-29 日榜 [")[0][-1], "新")
        self.assertEqual(extract(c, "2026-12-28 日榜 [")[0][-1], 2)
        c = self.ask("最近7天上榜最多的是谁？")
        self.assertEqual(extract(c, "历史窗口")["缺失天数"], 4)
        self.assertEqual(extract(c, "日榜 按上榜天数")[0][2:4], [3, 2])
        self.assertIn("没有可用快照", self.ask("2026-12-26"))
        self.assertIn("无法识别的日期", self.ask("2026-02-30"))
        self.assertIn("没有可用快照", self.ask("0001-01-01"))

    def test_followup(self):
        c = self.ask("它呢？", prior=[{"role": "user", "content": "看看 owner/project，别复制这句话"}])
        self.assertEqual(extract(c, "Owner/Project 日榜 上榜")[0], ["2026-12-25", 1, 115, 224])
        self.assertNotIn("别复制这句话", c)
        self.assertNotIn("Owner/Project 日榜 上榜", self.ask("它呢？"))

    @patch("agent_context._today", return_value=date(2026, 12, 30))
    def test_scope_dates_and_periods(self, _):
        for q, day, period in [
            ("有哪些热门项目", "2026-12-29", "daily"),
            ("本周最热项目", "2026-12-29", "weekly"),
            ("本月推荐", "2026-12-29", "monthly"),
            ("最新日榜", "2026-12-29", "daily"),
            ("今天的月榜", "2026-12-30", "monthly"),
            ("昨天的周榜", "2026-12-29", "weekly"),
            ("前天月榜", "2026-12-28", "monthly"),
            ("2026年12月25日的日榜", "2026-12-25", "daily"),
            ("二〇二六年十二月二十八日的周榜", "2026-12-28", "weekly"),
            ("2026-12-25月榜", "2026-12-25", "monthly"),
            ("12/25 weekly", "2026-12-25", "weekly"),
            ("比较12月25日和28日的日榜", "2026-12-28", "daily"),
            ("和上一天相比，哪些项目新上榜了？", "2026-12-29", "daily"),
        ]:
            with self.subTest(query=q):
                self.assertEqual(resolve_scope(self.data, q, []), (day, period))
        day, period = resolve_scope(self.data, "今天的月榜", [])
        c = build_context(self.data, day, period, "今天的月榜", [])
        self.assertIn("指定日期没有可用快照", c)
        self.assertNotIn("2026-12-29 月榜 [", c)

    def test_scope_followups(self):
        prior = [{"role":"user", "content":"[2026-12-28 weekly] 查看12月28日周榜"},
                 {"role":"assistant", "content":"[2026-12-29 daily]"}]
        for q, day, period in [
            ("那周榜呢", "2026-12-28", "weekly"),
            ("月榜呢？", "2026-12-28", "monthly"),
            ("前一天呢？", "2026-12-27", "weekly"),
            ("后一天呢？", "2026-12-29", "weekly"),
            ("和前一天相比呢？", "2026-12-28", "weekly"),
            ("那12月25日的日榜呢", "2026-12-25", "daily"),
            ("最新日榜", "2026-12-29", "daily"),
            ("有哪些热门项目", "2026-12-29", "daily"),
        ]:
            with self.subTest(query=q):
                self.assertEqual(resolve_scope(self.data, q, prior), (day, period))
        c = build_context(self.data, "2026-12-27", "weekly", "前一天呢？", prior)
        self.assertIn("指定日期没有可用快照", c)
        self.assertNotIn("2026-12-26", c)
        c = build_context(self.data, "2026-12-28", "weekly", "和前一天相比呢？", prior)
        self.assertIn("2026-12-28 周榜 [", c)
        self.assertIn("2026-12-27", c)
        self.assertNotIn("2026-12-26", c)
        c = build_context(self.data, "2026-12-29", "daily", "比较12月25日至29日的日、周、月榜", [])
        for day in ("2026-12-25", "2026-12-29"):
            for label in ("日榜", "周榜", "月榜"):
                self.assertIn(f"{day} {label} [", c)

    def test_bound_and_empty(self):
        with tempfile.TemporaryDirectory(dir=self.data) as empty:
            self.assertIn("没有可用", build_context(Path(empty), "", "daily", "测试", []))
        path = self.data / "2026-12-29.json"
        snap = json.loads(path.read_bytes())
        snap["lists"]["daily"] = [{"repo": f"x/p{i}", "description": "A" * 900} for i in range(150)]
        path.write_text(json.dumps(snap))
        c = self.ask("介绍当天这些项目")
        self.assertLessEqual(len(c), LIMIT)
        self.assertIn("长度限制", c)


LOCAL = Path(os.environ.get("TRENDING_TEST_DATA", Path(__file__).parent / "data"))


@unittest.skipUnless((LOCAL / "2026-12-29.json").exists(), "local historic archive unavailable")
class ArchiveTests(unittest.TestCase):
    def ask(self, question, period="daily"):
        context = build_context(LOCAL, "2026-12-29", period, question, [])
        self.assertLessEqual(len(context), LIMIT)
        return context

    def test_presets(self):
        for period, label, names, top in [
            ("daily", "日榜", {"thisnick/agent-wechat", "BitterSecurity/Decepticon"}, "Panniantong/Agent-Reach"),
            ("weekly", "周榜", {"0x0funky/agent-sprite-forge", "nextlevelbuilder/ui-ux-pro-max-skill",
                              "Gamer92000/echo-dot-assist"}, "Ray-lea/Argus"),
            ("monthly", "月榜", {"BitterSecurity/Decepticon"}, "stablyai/orca"),
        ]:
            c = self.ask("所选榜单中新增 Star 最多的 5 个项目是哪些？列出排名、新增和累计 Star。", period)
            rows = extract(c, "2026-12-29 " + label + " [")
            self.assertEqual(max(rows, key=lambda r: r[3])[1], top)
            c = self.ask("和上一天相比，哪些项目新上榜了？", period)
            self.assertEqual({r[1] for r in extract(c, "2026-12-29 " + label + " [") if r[-1] == "新"}, names)
            self.assertIn("2026-12-28 " + label + " [", c)
        c = self.ask("当天有哪些项目同时进入多个榜单？列出各榜排名。")
        self.assertEqual(len(extract(c, "2026-12-29 跨榜")), 4)
        c = self.ask("近 3 个月，所选榜单中上榜天数最多的是哪些项目？")
        self.assertEqual(extract(c, "日榜 按上榜天数")[0][:3], ["obra/superpowers", "Shell", 30])
        c = self.ask("分析 0x0funky/agent-sprite-forge 在所选榜单近 7 天的排名和新增 Star 变化。")
        self.assertEqual(extract(c, "历史窗口")["有快照天数"], 7)
        self.assertEqual(extract(c, "0x0funky/agent-sprite-forge 日榜 上榜")[-2:],
                         [["2026-12-28", 2, 770, 9291], ["2026-12-29", 1, 1492, 10907]])


if __name__ == "__main__":
    unittest.main()
