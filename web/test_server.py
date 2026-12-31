import datetime as dt
import json
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path

from agent_context import build_context, validate_page
from archive_check import MAX_DAYS, schedule
from server import create_server
from tag_classifier import archived_descriptions


class LocalServerTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.data = root / "data"
        self.data.mkdir()
        dist = root / "dist"
        dist.mkdir()
        (dist / "index.html").write_bytes(b"<main>UI</main>")
        (dist / "app.js").write_bytes(b"alert(1)")
        (root / "private.txt").write_bytes(b"private")
        self.httpd = create_server(0, self.data, dist)
        thread = threading.Thread(target=self.httpd.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def get(self, path, status=200, host=None, method="GET"):
        client = HTTPConnection(*self.httpd.server_address, timeout=3)
        try:
            client.request(method, path, headers={"Host": host} if host else {})
            response = client.getresponse()
            body = response.read()
            self.assertEqual(response.status, status, (path, body))
            if path.startswith("/api/"):
                self.assertEqual(response.getheader("Cache-Control"), "no-store")
                return json.loads(body)
            return body
        finally:
            client.close()

    def add_snapshot(self, day, first):
        row = {"repo": first, "stars_total": 5}
        other = {"repo": "other/repo", "stars_total": 12}
        doc = {"date": day, "lists": {"daily": [other, row], "weekly": [row], "monthly": [other]}}
        (self.data / f"{day}.json").write_text(json.dumps(doc), encoding="utf-8")
        return doc

    def test_tag_endpoint(self):
        self.add_snapshot("2026-12-29", "Owner/Project")
        url = "/api/tags"
        host = "http://127.0.0.1:" + str(self.httpd.server_port)
        self.assertIn("金融", self.get(url)["tags"])
        for origin, expected in [("http://external.test", 403), (host, 200)]:
            client = HTTPConnection(*self.httpd.server_address, timeout=4)
            try:
                client.request("POST", url, json.dumps(dict(action="assign", repo="Owner/Project", tags=["金融"])),
                               {"Content-Type": "application/json", "X-Trending-Agent": "1", "Origin": origin})
                res = client.getresponse()
                self.assertEqual(res.status, expected)
                res.read()
            finally:
                client.close()
        self.assertEqual(self.get(url)["assignments"]["owner/project"], dict(tags=["金融"], manual=True))
        self.assertNotIn("tags", self.get("/api/snapshot")["lists"]["weekly"][0])

    def test_live_data(self):
        self.assertEqual(self.get("/api/health"), {"app": "github-trending-local"})
        self.assertEqual(self.get("/api/dates"), {"dates": []})
        self.get("/api/snapshot", 404)
        earlier = self.add_snapshot("2026-12-29", "Owner/Project")
        self.assertEqual(self.get("/api/snapshot"), earlier)
        later = self.add_snapshot("2026-12-30", "other/new")
        (self.data / "latest.json").write_bytes(b"{}")
        self.assertEqual(self.get("/api/dates"), {"dates": ["2026-12-30", "2026-12-29"]})
        self.assertEqual(self.get("/api/snapshot"), later)
        self.assertEqual(self.get("/api/snapshot?date=2026-12-29"), earlier)
        self.assertEqual(self.get("/api/history?repo=owner%2Fproject"), {
            "repo": "owner/project",
            "history": [
                {"date": "2026-12-29", "stars_total": 5, "daily": 2, "weekly": 1, "monthly": None},
                {"date": "2026-12-30", "stars_total": None, "daily": None, "weekly": None, "monthly": None},
            ]})

    def test_trends(self):
        self.assertEqual(self.get("/api/trends"), {"dates": [], "repos": []})
        d1, d2, d3 = "2026-12-27", "2026-12-28", "2026-12-29"
        self.add_snapshot(d2, "other/new")
        self.add_snapshot(d1, "Owner/Project")
        doc = self.add_snapshot(d3, "owner/project")
        trends = self.get("/api/trends")
        self.assertEqual(trends["dates"], [d1, d2, d3])
        self.assertEqual(len(trends["repos"]), 3)
        expected = {"first": d1, "last": d3, "item": doc["lists"]["daily"][1],
                    "daily": [2, None, 2], "weekly": [1, None, 1], "monthly": [None]*3}
        self.assertIn(expected, trends["repos"])
        cache = self.httpd.trend_cache
        self.assertEqual(self.get("/api/trends"), trends)
        self.assertIs(cache, self.httpd.trend_cache)
        self.add_snapshot(d3, "other/replacement")
        self.assertNotEqual(self.get("/api/trends"), trends)
        (self.data / f"{d1}.json").unlink()
        self.assertEqual(self.get("/api/trends")["dates"], [d2, d3])

    def test_six_calendar_months(self):
        start = dt.date(2026, 6, 29)
        dates = [(start + dt.timedelta(days=i)).isoformat() for i in range(186)]
        for day in dates:
            self.add_snapshot(day, "owner/project")
        old = self.add_snapshot(dates[1], "owner/legacy")
        old["lists"]["daily"][1]["description"] = "An archived description found at the beginning of the six-month window."
        (self.data / f"{dates[1]}.json").write_text(json.dumps(old), encoding="utf-8")
        trends = self.get("/api/trends")
        self.assertEqual(trends["dates"], dates[1:])
        self.assertEqual(trends["repos"][0]["first"], dates[1])
        self.assertEqual(len(trends["repos"][1]["daily"]), 185)
        self.assertEqual(len(self.get("/api/history?repo=owner%2Flegacy")["history"]), 186)
        evidence = archived_descriptions([{"repo": "owner/legacy"}], self.data)
        self.assertIn("2026-06-30", evidence["owner/legacy"]["url"])

        page = validate_page(dict(page="history", period="daily", date=dates[-1], range="近 6 个月",
                                  sort="rank", search="", language="", pageNumber=1, total=1,
                                  repos=["other/repo"]))
        events = []
        context = build_context(self.data, dates[-1], "daily", "本页的历史趋势", [],
                                page=page, on_event=events.append)
        self.assertIn("本页 2026-06-30 至 2026-12-31 日榜", context)
        self.assertIn('[[1,185,1,"2026-12-31",1]]', context)
        self.assertIn("2026-06-29", [s.get("start") for s in events[-1]["sources"]])
        self.assertIn('"有快照天数":186',context)
        with self.assertRaises(ValueError):
            schedule([dict(id=1, day=dates[-1], start=dates[0], period="daily")])
        self.assertEqual(MAX_DAYS, 185)
        for question, first in (("近半年日榜", "2026-06-30"), ("近 6 个月", "2026-06-30"),
                                ("日榜历史趋势", "2026-06-29")):
            context = build_context(self.data, dates[-1], "daily", question, [])
            self.assertIn(f'历史窗口：{{"起":"{first}"', context)
        context = build_context(self.data, dates[-1], "daily", "本页项目", [], page=dict(page, page="tags"))
        self.assertIn('三榜按日期去重 [序号,上榜天数,最后上榜日]：[[1,186,"2026-12-31"]]', context)

    def test_errors(self):
        self.get("/api/snapshot?date=2026-02-30", 400)
        self.get("/api/snapshot?date=2025-01-03", 404)
        self.get("/api/history", 400)
        self.get("/api/unknown", 404)
        (self.data / "2026-01-01.json").write_bytes(b"{")
        self.get("/api/snapshot", 503)

    def test_assets_and_isolation(self):
        self.assertEqual(self.get("/"), b"<main>UI</main>")
        self.assertEqual(self.get("/history?repo=x"), self.get("/"))
        self.assertEqual(self.get("/app.js"), b"alert(1)")
        self.assertEqual(self.get("/", method="HEAD"), b"")
        self.get("/assets/missing.js", 404)
        self.get("/%2e%2e/private.txt", 404)
        self.get("/..%5Cprivate.txt", 404)
        self.get("/", 403, host="other.invalid")
        self.get("/", 501, method="POST")


if __name__ == "__main__":
    unittest.main()
