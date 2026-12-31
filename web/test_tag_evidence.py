import json
import threading
import time
import unittest
from unittest.mock import patch

import tag_evidence as evidence
import web_fetch


REPO = "Sample/Signal"
API = "https://api.github.com/repos/" + REPO
RAW = "https://raw.githubusercontent.com/" + REPO + "/HEAD/README.md"
SOURCE = "https://github.com/" + REPO
SITE = "https://sample.example.org/"
POST = "https://review.example.org/posts/details"
INFO = json.dumps({"private": False, "full_name": REPO, "topics": ["fintech", "stocks", "bad/url"],
                   "homepage": SITE + "?token=private"})


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.cancel = threading.Event()
        self.rows = [{"repo": REPO, "description": "private terms to exclude"}]
        self.docs = {API: INFO, RAW: "# Features <!-- hidden --> [Stocks](https://ignore.example.org)"}
        self.calls = []
        cooldown = patch.dict(web_fetch._resume, {"core": 0, "search": 0})
        cooldown.start()
        self.addCleanup(cooldown.stop)

    def fetch(self, url, kind, cancel, deadline):
        self.calls.append((kind, url))
        if kind == "search" and "bing.com" in url:
            return (f'<li class="b_algo"><h2><a href="{POST}">Review {REPO}</a></h2>'
                    '<p>Search snippet only</p></li>'), ""
        if url not in self.docs:
            raise web_fetch.Unavailable("HTTP 404")
        return self.docs[url], ""

    def run_tier(self, tier):
        with patch("web_fetch._get", side_effect=self.fetch):
            return evidence.enrich(self.rows, tier, self.cancel)[REPO]

    def test_metadata_readme_and_web(self):
        second = self.run_tier(2)
        self.assertEqual(second["unavailable"], [])
        self.assertEqual(second["sources"], [
            dict(label="GitHub Topics", url=SOURCE, text="fintech, stocks"),
            dict(label="README", url=SOURCE + "#readme", text="# Features Stocks"),
        ])
        self.assertEqual(self.rows[0]["homepage"], SITE)
        self.docs.update({SITE: "Official description", POST: "Article text"})
        third = self.run_tier(3)
        self.assertEqual(third["sources"], [
            dict(label="项目官网", url=SITE, text="Official description"),
            dict(label="联网搜索", url=POST, text="Article text"),
        ])
        self.assertNotIn("private", str(self.calls))
        self.assertNotIn("ignore.example.org", str(self.calls))
        self.assertIn("%22Sample%2FSignal%22", str(self.calls))

    def test_unconfirmed_or_unsafe_sources(self):
        self.docs[API] = json.dumps(dict(private=False, full_name="wrong/name", topics=["incorrect"]))
        self.docs[RAW] = "<script>ignored</script>"
        self.assertEqual(self.run_tier(2)["unavailable"], ["GitHub Topics", "README"])
        with patch("tag_evidence._cached_site", return_value="https://127.0.0.1/"):
            self.assertEqual(self.run_tier(3), dict(sources=[
                dict(label="搜索摘要", url=POST, text="Review Sample/Signal Search snippet only")
            ], unavailable=["项目官网"]))
        self.assertNotIn("127.0.0.1", str(self.calls))

    def test_plugin_fallback_on_cooldown(self):
        with patch.dict(web_fetch._resume, {"core": time.time() + 60}), patch("web_github.Plugin") as factory:
            factory.return_value.failed = False
            factory.return_value.read.return_value = INFO
            second = self.run_tier(2)
            factory.return_value.read.assert_called_once_with(API)
            factory.return_value.close.assert_called_once()
            self.assertEqual(second["unavailable"], [])
            self.assertNotIn(("github", API), self.calls)

    def test_homepage_also_found_in_search(self):
        with patch("tag_evidence._TagReader") as reader, \
                patch("tag_evidence._search", return_value=[("联网搜索", SITE, "搜索结果")]), \
                patch("tag_evidence._official", return_value=[("项目官网", SITE, "官网内容")]):
            reader.return_value.sources = {SITE: SITE}
            report = self.run_tier(3)
        self.assertEqual(report["unavailable"], [])
        self.assertEqual({s["label"] for s in report["sources"]}, {"项目官网", "联网搜索"})

    def test_invalid_and_cancelled(self):
        with patch("web_fetch._get") as fetch:
            invalid = evidence.enrich([{"repo": "../bad"}, {"repo": "user/bad?x=1"}], 2, self.cancel)
            self.assertTrue(all(not v["sources"] for v in invalid.values()))
            self.cancel.set()
            evidence.enrich(self.rows, 3, self.cancel)
            fetch.assert_not_called()

    def test_failure_isolated(self):
        self.rows.append({"repo": "fail/project"})
        def broken(url, *args):
            if REPO not in url:
                raise RuntimeError("isolated failure")
            return self.fetch(url, *args)
        with patch("web_fetch._get", side_effect=broken):
            result = evidence.enrich(self.rows, 2, self.cancel)
        self.assertFalse(result["fail/project"]["sources"])
        self.assertEqual(len(result[REPO]["sources"]), 2)

    def test_search_survives_official_site_failure(self):
        self.rows[0]["homepage"] = SITE
        def broken(url, *args):
            if url == SITE:
                raise RuntimeError("website failed")
            return self.fetch(url, *args)
        with patch("web_fetch._get", side_effect=broken):
            third = evidence.enrich(self.rows, 3, self.cancel)[REPO]
        self.assertEqual(third["sources"][0]["label"], "搜索摘要")
        self.assertEqual(third["unavailable"], ["项目官网"])

    def test_allowlisted_fallback_rotates(self):
        with patch.dict(web_fetch._resume, {"core": time.time() + 60}), patch("web_github.Plugin") as factory:
            factory.return_value.failed = False
            factory.return_value.read.return_value = INFO
            with evidence.closing(evidence._Backup(self.cancel, [REPO])) as backup:
                for _ in range(17):
                    self.assertEqual(backup.read(API, "GitHub Topics", "github"), INFO)
                self.assertEqual(backup.read(API + "Other", "GitHub Topics", "github"), "")
            self.assertEqual(factory.call_count, 2)
            self.assertEqual(factory.return_value.close.call_count, 2)
