"""Run real checker subprocesses with temporary public archive fixtures."""
from http.client import HTTPConnection
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

import agent_checks
from server import create_server


SOURCE = {"id": 1, "day": "2026-12-29", "period": "daily", "capturedAt": "2026-12-29T01:02:03Z"}
ROW = {"repo": "owner/project", "stars_total": 10, "stars_period": 0}


class CheckTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.save(SOURCE["day"], [ROW])
        self.httpd = create_server(0, self.root, self.root / "dist")
        threading.Thread(target=self.httpd.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.headers = {"Origin": f"http://127.0.0.1:{self.httpd.server_port}",
                        "Content-Type": "application/json", "X-Trending-Agent": "1"}

    def save(self, day, rows):
        doc = {"date": day, "captured_at": "2026-12-28T01:02:03Z",
               "captured_by_period": {"daily": SOURCE["capturedAt"]},
               "lists": {"daily": rows, "weekly": [ROW], "monthly": [ROW]}}
        (self.root / (day + ".json")).write_text(json.dumps(doc), encoding="utf-8")

    def request(self, sources, status=200, headers=None):
        client = HTTPConnection(*self.httpd.server_address, timeout=20)
        self.addCleanup(client.close)
        # Rejections at the header stage need no payload (a late write can reset Winsock).
        payload = None if status in (403, 415) else json.dumps({"sources": sources})
        client.request("POST", "/api/agent/check", payload,
                       {**self.headers, **(headers or {})})
        response = client.getresponse()
        data = response.read()
        self.assertEqual(status, response.status, data[:100])
        self.assertEqual(response.getheader("Cache-Control"), "no-store")
        self.assertNotIn(str(self.root).encode(), data)
        if status != 200:
            self.assertIn("error", json.loads(data))
            return
        self.assertEqual(response.headers.get_content_type(), "application/x-ndjson")
        return [json.loads(line) for line in data.splitlines()]

    def test_real_subprocess_deduplicates_and_reports_periods(self):
        self.save("2026-12-28", [ROW])
        before = {p.name: p.read_bytes() for p in self.root.iterdir()}
        events = self.request([SOURCE, dict(SOURCE, start="2026-12-28", id=2),
                               {"id": 3, "day": SOURCE["day"], "period": "weekly"}])
        self.assertEqual(events[0], {"type": "start", "command":
                         Path(sys.executable).name + " -I -B -u -X utf8 archive_check.py"})
        self.assertIn("2 天 · 去重后 3 份榜单", events[1]["text"])
        self.assertTrue(all(e["type"] == "line" for e in events[1:-2]))
        self.assertEqual(events[-1], {"type": "exit", "code": 0})
        self.assertEqual(events[-2]["type"], "results")
        day, week = events[-2]["suites"]
        self.assertEqual((day["name"], week["name"]), ("日榜", "周榜"))
        self.assertTrue(all(t["status"] == "passed" for t in day["tests"]))
        self.assertEqual(week["tests"][-1]["status"], "skipped")
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.root.iterdir()})

    def test_failures_are_located_without_raw_content(self):
        self.save(SOURCE["day"], [ROW, dict(ROW, repo="OWNER/Project", stars_period=None, stars_total=True),
                                  dict(ROW, repo="bad-name;private", stars_period=-1)])
        (self.root / "2026-12-28.json").write_bytes(b"private invalid-json")
        events = self.request([dict(SOURCE, start="2026-12-27", capturedAt="2026-12-29T02:00:00Z")])
        self.assertEqual(events[-1], {"type": "exit", "code": 1})
        tests = events[-2]["suites"][0]["tests"]
        self.assertEqual([t["status"] for t in tests], ["failed"] * 5 + ["passed", "failed"])
        self.assertIn("2026-12-27 缺少快照", tests[0]["detail"])
        self.assertIn("2026-12-28", tests[0]["detail"])
        self.assertIn("第 2 行 OWNER/Project 缺失", tests[4]["detail"])
        self.assertNotIn("private", json.dumps(events))

    def test_guards_do_not_launch_subprocess(self):
        with patch("agent_checks.subprocess.Popen") as launch:
            for bad in ([], [SOURCE] * 25, None, [None], [dict(SOURCE, day="2026-02-30")],
                        [dict(SOURCE, period=[])], [dict(SOURCE, start="2020-01-01")],
                        [dict(SOURCE, id=True)], [dict(SOURCE, capturedAt="unsafe")],
                        [dict(SOURCE, start="2026-12-30")], [dict(SOURCE, day="../escape")],
                        [dict(SOURCE, command="ignored")]):
                self.request(bad, 400)
            for bad in ({"Host": "invalid"}, {"Origin": "https://other.invalid"},
                        {"Sec-Fetch-Site": "cross-site"}, {"X-Trending-Agent": ""}):
                self.request([SOURCE], 403, bad)
            self.request([SOURCE], 415, {"Content-Type": "text/plain"})
            with self.httpd.check_slots, self.httpd.check_slots:
                self.request([SOURCE], 429)
            launch.assert_not_called()

    def test_launch_failure_and_timeout_are_redacted(self):
        with patch("agent_checks.subprocess.Popen", side_effect=OSError("private")):
            events = self.request([SOURCE])
        self.assertEqual([e["type"] for e in events], ["error"])
        self.assertNotIn("private", str(events))
        with patch.object(agent_checks, "TIMEOUT", 0):
            events = self.request([SOURCE])
        self.assertEqual(events[-1]["type"], "error")
        self.assertIn("超时", events[-1]["text"])
        self.assertTrue(self.httpd.check_slots.acquire(blocking=False))
        self.httpd.check_slots.release()

    def test_disconnect_reaps_process(self):
        processes = []
        launch = subprocess.Popen
        def track(*args, **kwargs):
            proc = launch(*args, **kwargs)
            processes.append(proc)
            return proc
        with patch("agent_checks._disconnected", return_value=True), \
                patch("agent_checks.subprocess.Popen", side_effect=track):
            events = self.request([SOURCE])
        self.assertEqual([e["type"] for e in events], ["start"])
        self.assertIsNotNone(processes[0].poll())


if __name__ == "__main__":
    unittest.main()
