import json
import tempfile
import unittest
from pathlib import Path

from agent_context import build_context, LIMIT
from web_research import intent_for


class AgentTags(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.data = Path(root.name) / "data"
        self.data.mkdir()
        tags = self.data.parent / "tags"
        tags.mkdir()
        (tags / "projects.json").write_text(json.dumps({
            "tags": ["金融", "智能体", "搜索"],
            "assignments": {"a/one": {"tags": ["金融", "智能体"], "confidence": 96, "reason": "分析行情"},
                            "a/two": {"tags": ["金融"], "manual": True}}}))
        for day, other in [("2026-06-30", "two"), ("2026-12-31", "three")]:
            row = {"repo": "A/One", "stars_total": 1}
            snap = {"date": day, "lists": {"daily": [row], "weekly": [row, {"repo": "A/" + other}],
                                           "monthly": [row]}}
            (self.data / (day + ".json")).write_text(json.dumps(snap))

    def ask(self, question, page=None, prior=None):
        text = build_context(self.data, "2026-12-31", "daily", question, prior or [], page=page)
        self.assertLessEqual(len(text), LIMIT)
        return json.loads(next(line.split("：", 1)[1] for line in text.splitlines()
                               if line.startswith("本机当前标签统计"))), text

    def test_distribution(self):
        meta, text = self.ask("近半年标签分布及代表项目")
        self.assertEqual(meta["去重项目"], 3)
        self.assertEqual(meta["待识别"], 1)
        self.assertEqual(meta["项目数按标签降序"], {"金融": 2, "智能体": 1})
        self.assertIn('"金融":["A/One","A/two"]', text)

    def test_filter(self):
        meta, text = self.ask("近半年「金融」标签下的项目，列出上榜天数、最后上榜日期和置信度")
        self.assertEqual(meta["匹配项目数"], 2)
        self.assertIn('["A/One",["金融","智能体"],2,"2026-12-31",1,96,"Codex"]', text)
        self.assertIn("分析行情", text)
        self.assertIn("手动", text)
        self.assertEqual(self.ask("同时有金融和智能体标签的项目")[0]["匹配项目数"], 1)
        self.assertEqual(self.ask("最新日榜金融项目")[0]["匹配项目数"], 1)
        self.assertEqual(self.ask("其中哪些未标注？")[0]["匹配项目数"], 1)
        self.assertEqual(self.ask("其中哪些上榜？", prior=[{"role":"user","content":"金融标签"}])[0]["筛选"], ["金融"])
        self.assertEqual(intent_for("近半年「搜索」标签下有哪些项目？"), ())

    def test_panel(self):
        page = dict(page="hot", date="2026-12-31", period="daily", language="全部语言",
                    sort="rank", search="", pageNumber=1, total=1, repos=["A/One"])
        meta, text = self.ask("当前页项目的标签分布", page)
        self.assertEqual(meta["去重项目"], 1)
        self.assertEqual(meta["范围"], "本页")
        self.assertIn("本页项目的本机标签", text)
