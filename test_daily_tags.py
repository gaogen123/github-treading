import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import collect_windows as daily

sys.path.insert(0, str(Path(__file__).parent / "web"))
from server import create_server


class DailyTagTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        data = root / "data"
        data.mkdir()
        day = "2026-12-31"
        rows = [
            {"repo": "HKUDS/Vibe-Trading", "description": "AI trading agent for individual investors"},
            {"repo": "demo/manual"}, {"repo": "demo/no-match"},
        ]
        archive = {"date": day, "lists": {period: rows for period in daily.PERIODS}}
        (data / f"{day}.json").write_text(json.dumps(archive), encoding="utf-8")
        (root / "tags").mkdir()
        self.no_match = {"manual": False, "tags": [],
                         "updatedAt": daily.datetime.now(daily.BJ).isoformat()}
        labels = {"tags": ["金融", "智能体", "教育"], "assignments": {
            "demo/manual": {"manual": True, "tags": ["教育"]},
            "demo/no-match": self.no_match}}
        (root / "tags/projects.json").write_text(json.dumps(labels), encoding="utf-8")
        self.server = create_server(0, data, root / "dist")
        threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        port = patch.object(daily, "WEB_PORT", self.server.server_port)
        port.start()
        self.addCleanup(port.stop)
        if self._testMethodName != "test_live":
            p = patch("tag_evidence.enrich", side_effect=lambda rows, group, stop: {
                r["repo"]: {"sources": [], "unavailable": ["未取得资料"]} for r in rows})
            p.start()
            self.addCleanup(p.stop)

    def wait_job(self):
        for _ in range(900):
            state = self.server.tags.snapshot()
            if not state["job"]["running"]:
                return state
            time.sleep(.25)
        self.fail("timeout")

    def verify(self):
        daily.update_tags()
        state = self.wait_job()
        self.assertEqual(state["job"]["total"], 1)
        self.assertFalse(state["job"]["error"], state["job"])
        labels = state["assignments"]
        self.assertIn("金融", labels["hkuds/vibe-trading"]["tags"])
        self.assertEqual(labels["demo/manual"], {"manual": True, "tags": ["教育"]})
        self.assertEqual(labels["demo/no-match"], self.no_match)
        with self.assertLogs(level="INFO") as log:
            daily.update_tags()
        self.assertIn("no unprocessed projects", log.output[-1])

    @unittest.skipUnless(os.environ.get("TRENDING_TEST_LIVE_TAGS"), "live Codex opt-in")
    def test_live(self):
        self.verify()

    @patch("tag_classifier.classify", return_value={"HKUDS/Vibe-Trading": {"tags": ["金融"], "brief":"交易助手"}})
    def test_no_duplicates(self, model):
        self.verify()
        self.assertEqual(model.call_count, 1)

    @patch("tag_classifier.classify", side_effect=[
        {"HKUDS/Vibe-Trading": {"tags": ["金融"], "brief": "交易助手"}},
        {"demo/no-match": {"tags": ["智能体"], "brief": "智能工具", "confidence": 94}},
    ])
    def test_daily_submits_both_new_and_due(self, model):
        path = self.server.tags.path
        data = json.loads(path.read_text(encoding="utf-8"))
        data["assignments"]["demo/no-match"]["updatedAt"] = "2020-01-01T00:00:00+00:00"
        path.write_text(json.dumps(data), encoding="utf-8")
        with self.assertLogs(level="INFO") as log:
            daily.update_tags()
        self.assertIn("submitted 1 new projects, 1 for review", log.output[-1])
        state = self.wait_job()
        self.assertEqual(state["job"]["done"], 2)
        self.assertEqual(state["assignments"]["demo/no-match"]["tags"], ["智能体"])
        self.assertEqual(state["assignments"]["demo/manual"], {"manual": True, "tags": ["教育"]})
        self.assertEqual([call.args[0][0]["repo"] for call in model.call_args_list],
                         ["HKUDS/Vibe-Trading", "demo/no-match"])

    @patch("tag_classifier.classify", side_effect=[RuntimeError("unavailable"), {"HKUDS/Vibe-Trading": {"tags":["金融"],"brief":"交易助手"}}])
    def test_recovery(self, model):
        daily.update_tags()
        self.assertEqual(self.wait_job()["job"]["failed"], 1)
        self.verify()
        self.assertEqual(model.call_count, 2)

    @patch("collect_windows.time.sleep")
    @patch("collect_windows.subprocess.run")
    @patch("collect_windows.request_tags", side_effect=[ConnectionRefusedError(), None])
    def test_startup(self, request, run, sleep):
        daily.update_tags()
        self.assertEqual(request.call_count, 2)
        self.assertEqual(run.call_args.args[0][-1], "GitHubTrending-Web")
        self.assertTrue(Path(run.call_args.args[0][0]).is_file())

    @patch("collect_windows.request_tags", side_effect=TimeoutError())
    def test_service_failure(self, request):
        with self.assertLogs(level="ERROR"):
            daily.update_tags()


if __name__ == "__main__":
    unittest.main()
