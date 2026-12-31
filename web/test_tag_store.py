import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from tag_store import TagStore, daily_reviews


def assessment(*tags):
    return dict(tags=list(tags), brief="项目中文简介", reason="提供行情分析",
                confidence=91 if tags else 10, effort="high", model="test")


class TagTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "tags" / "projects.json"
        self.store = TagStore(self.path)
        self.items = {"a/b": {"repo": "A/B"}, "c/d": {"repo": "C/D"}}
        def sources(rows, group, stop):
            return {r["repo"]: {"sources": [{"label": str(group), "url": "https://example.org",
                                             "text": "来源材料"}], "unavailable": []} for r in rows}
        p = patch("tag_evidence.enrich", side_effect=sources)
        self.fetch = p.start()
        self.addCleanup(p.stop)

    def apply(self, action, **kwargs):
        return self.store.handle(dict(action=action, **kwargs), self.items)

    def wait(self):
        for _ in range(200):
            state = self.store.snapshot()
            if not state["job"]["running"]:
                return state
            time.sleep(.01)
        self.fail("job timed out")

    def seed_reviews(self, assignments):
        self.path.parent.mkdir()
        state = {"tags": ["金融", "教育"], "assignments": assignments}
        self.path.write_text(json.dumps(state), encoding="utf-8")

    def test_review_day_is_beijing_date(self):
        items = {"a/b": {}, "c/d": {}, "e/f": {}}
        labels = {"a/b": {"updatedAt": "2026-12-30T16:00:00+00:00"},
                  "c/d": {"updatedAt": "2026-12-30T15:59:59+00:00"},
                  "e/f": {"manual": True}}
        due = daily_reviews(items, labels, "2026-12-31")
        self.assertEqual([key for key, _, _ in due], ["c/d"])

    @patch("tag_classifier.classify")
    def test_daily_limit_survives_restart_and_allows_new_projects(self, model):
        self.items = {f"demo/{i}": {"repo": f"demo/{i}"} for i in range(14)}
        labels = {key: dict(manual=False, tags=["教育"], confidence=99-i,
                            updatedAt="2020-01-02T00:00:00+00:00")
                  for i, key in enumerate(self.items)}
        labels["demo/0"]["updatedAt"] = "2020-01-01T00:00:00+00:00"
        labels["demo/13"]["manual"] = True
        self.seed_reviews(labels)
        model.side_effect = lambda rows, *_: {r["repo"]: assessment("金融") for r in rows}
        with self.assertRaises(ValueError):
            self.apply("daily", repo="demo/13")
        with self.assertRaises(ValueError):
            self.apply("start")
        self.apply("daily")
        state = self.wait()
        self.assertEqual(state["job"]["reviews"], 12)
        self.assertEqual(state["job"]["done"], 12)
        self.assertEqual(state["assignments"]["demo/0"]["tags"], ["金融"])
        self.assertEqual(state["assignments"]["demo/1"], labels["demo/1"])
        self.assertEqual(state["assignments"]["demo/13"], labels["demo/13"])
        self.apply("create", name="人工智能")
        self.store = TagStore(self.path)
        with self.assertRaises(ValueError):
            self.apply("daily")
        self.items["demo/new"] = {"repo": "demo/new"}
        self.apply("daily")
        result = self.wait()
        self.assertEqual(result["job"]["reviews"], 0)
        self.assertEqual(result["assignments"]["demo/new"]["tags"], ["金融"])
        self.assertEqual(model.call_count, 2)

    @patch("tag_classifier.classify", side_effect=[
        RuntimeError("temporary"), {"A/B": assessment(), "C/D": dict(assessment("金融"), confidence=55)}
    ])
    def test_daily_retry_and_protect_existing_evidence(self, model):
        labels = {key: dict(assessment("教育"), manual=False, updatedAt="2020-01-01T00:00:00+00:00")
                  for key in self.items}
        self.seed_reviews(labels)
        self.apply("daily")
        failed = self.wait()
        self.assertEqual(failed["job"]["failed"], 2)
        self.assertNotIn("lastReviewDay", failed)
        self.assertEqual(failed["assignments"], labels)
        self.apply("daily")
        state = self.wait()
        self.assertEqual(model.call_count, 2)
        self.assertNotIn("待核实", state["tags"])
        for key, before in labels.items():
            self.assertEqual(state["assignments"][key], dict(before, reviewedOn=state["lastReviewDay"]))

    @patch("tag_classifier.classify", return_value={"A/B": assessment("金融")})
    def test_daily_retrieval_outage_preserves_supported_labels(self, model):
        before = dict(assessment("教育"), manual=False, sources=[{"label": "归档"}, {"label": "README"}])
        self.seed_reviews({"a/b": before, "c/d": {"manual": True, "tags": ["金融"]}})
        self.fetch.side_effect = lambda rows, *_: {r["repo"]: {"sources": [], "unavailable": ["README"]}
                                                   for r in rows}
        self.apply("daily")
        result = self.wait()
        self.assertEqual(result["assignments"]["a/b"], dict(before, reviewedOn=result["lastReviewDay"]))

    def test_lifecycle(self):
        self.apply("create", name="  证券 ")
        self.apply("assign", repo="a/b", tags=["证券", "金融"])
        self.apply("rename", name="证券", newName="股票")
        self.assertEqual(TagStore(self.path).snapshot()["assignments"]["a/b"]["tags"], ["股票", "金融"])
        self.apply("delete", name="股票")
        self.assertEqual(json.loads(self.path.read_text("utf-8"))["assignments"]["a/b"],
                         dict(manual=True, tags=["金融"]))

    def test_invalid(self):
        for name in ("金融", "全部", "未标注", " ", "aa\nbb", "a"*17):
            with self.assertRaises(ValueError):
                self.apply("create", name=name)
        for repo, tags in [("z/v", []), ("a/b", ["invalid"]), ("a/b", ["金融"] * 2)]:
            with self.assertRaises(ValueError):
                self.apply("assign", repo=repo, tags=tags)

    @patch("tag_classifier.classify", return_value={"C/D": assessment()})
    def test_refresh_and_abstentions(self, model):
        self.apply("assign", repo="a/b", tags=[])
        self.apply("refresh")
        self.assertEqual(self.wait()["assignments"]["c/d"]["tags"], ["待核实"])
        self.assertEqual([x["repo"] for x in model.call_args.args[0]], ["C/D"])
        with self.assertRaises(ValueError):
            self.apply("start")
        model.return_value = {"A/B": assessment("金融")}
        self.apply("start", repo="A/B")
        record = self.wait()["assignments"]["a/b"]
        self.assertFalse(record["manual"])
        self.assertEqual(record["tags"], ["金融"])

    @patch("tag_classifier.classify", return_value={"A/B": assessment("数据压缩"), "C/D": assessment("数据压缩")})
    def test_all_sources_and_new_labels(self, model):
        self.apply("start")
        result = self.wait()
        self.assertEqual(model.call_count, 1)
        self.assertEqual([c.args[1] for c in self.fetch.call_args_list], [2, 3])
        self.assertEqual([s["label"] for s in model.call_args.args[0][0]["evidence"]], ["2","3"])
        self.assertEqual(result["tags"].count("数据压缩"), 1)
        self.assertEqual(result["generated"], ["数据压缩"])
        saved = TagStore(self.path).snapshot()
        self.assertEqual(saved["tags"], result["tags"])
        row = saved["assignments"]["a/b"]
        self.assertEqual(row["tags"], ["数据压缩"])
        self.assertEqual(len(row["sources"]), 3)
        self.assertNotIn("text", row["sources"][1])
        self.apply("assign", repo="A/B", tags=["金融"])
        edited = self.store.snapshot()["assignments"]["a/b"]
        self.assertEqual(edited["brief"], row["brief"])
        self.assertNotIn("confidence", edited)
        self.assertEqual(self.apply("rename", name="数据压缩", newName="文件压缩")["generated"], ["文件压缩"])
        self.assertEqual(self.apply("delete", name="文件压缩")["generated"], [])

    def test_in_flight_edits(self):
        gate = threading.Event()
        def recognize(*args):
            gate.wait(2)
            return {"A/B": assessment("金融"), "C/D": assessment("开发工具")}
        with patch("tag_classifier.classify", side_effect=recognize):
            self.apply("start")
            with self.assertRaises(ValueError):
                self.apply("delete", name="金融")
            self.apply("assign", repo="A/B", tags=["教育"])
            gate.set()
            self.assertEqual(self.wait()["assignments"]["a/b"], dict(manual=True, tags=["教育"],brief="项目中文简介"))

    def test_cancel(self):
        def blocked(items, tags, cancel):
            cancel.wait(2)
            return {"A/B": ["金融"]}
        with patch("tag_classifier.classify", side_effect=blocked):
            self.apply("start")
            self.apply("stop")
            self.assertFalse(self.wait()["assignments"])

    @patch("tag_classifier.classify", side_effect=[{"A/B": assessment("金融")}, {"C/D": assessment("开发工具")}])
    def test_partial_reply(self, model):
        self.apply("start")
        self.assertEqual(len(self.wait()["assignments"]), 2)
        self.assertEqual([x["repo"] for x in model.call_args.args[0]], ["C/D"])
