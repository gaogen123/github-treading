"""Offline checks for live project reference handling. No external traffic."""
import base64
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from threading import Event

sys.path.insert(0, str(Path(__file__).resolve().parent / "web"))
import web_projects as web


REPO = "demo/Signal"
API = "https://api.github.com/repos/" + REPO
RAW = "https://raw.githubusercontent.com/" + REPO + "/HEAD/README.md"
HOME = "https://demo.github.io/doc/"
INFO = {"full_name": REPO, "homepage": HOME, "license": {"spdx_id": "MIT"},
        "language": "Python", "description": "项目介绍", "default_branch": "开发"}


def release(tag, pre=False):
    return {"name": tag, "tag_name": tag, "published_at": "2026-01-02T00:00:00Z",
            "body": "New feature " + tag, "draft": False, "prerelease": pre,
            "html_url": f"https://github.com/{REPO}/releases/tag/{tag}"}


class ProjectTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.stop = Event()
        self.fixtures = {API: INFO, RAW: "# 多语言简介\n<strong>Read it</strong>", HOME: "官方文档"}

    def fetch(self, url, label, kind):
        self.calls.append((url, kind))
        self.assertIn(REPO, label)
        obj = self.fixtures.get(url, "")
        return obj if isinstance(obj, str) else json.dumps(obj)

    def collect(self, intent="project"):
        return json.loads(web.collect_project(REPO, intent, self.fetch, self.stop))

    def test_exact_requests_and_sources(self):
        data = self.collect()
        self.assertEqual(self.calls, [(API, "github"), (RAW, "readme"), (HOME, "website")])
        self.assertEqual(data["仓库信息"]["许可证"], "MIT")
        self.assertEqual(data["README"], {"来源": RAW, "节选": "# 多语言简介 Read it"})
        self.assertEqual(data["项目官网"], {"来源": HOME, "节选": "官方文档"})

    def test_readme_variants(self):
        self.fixtures[RAW] = ""
        content = "Read me\n中文介绍"
        for raw in [content, {"encoding": "base64", "content": base64.encodebytes(content.encode()).decode()}]:
            self.fixtures[API + "/readme"] = raw
            data = self.collect()
            self.assertEqual(data["README"], {"来源": API + "/readme", "节选": "Read me 中文介绍"})
        for bad in ["", {"message": "Not Found"}, {"encoding": "base64", "content": "#"}]:
            self.fixtures[API + "/readme"] = bad
            self.assertIn("未取得", self.collect()["README"])

    def test_cached_official_site_only_on_api_failure(self):
        with patch.object(web, "_cached_site", return_value=HOME) as about:
            self.fixtures[API] = {**INFO, "homepage": ""}
            self.assertIn("未找到", self.collect()["项目官网"])
            about.assert_not_called()
            self.fixtures[API] = "invalid json"
            self.assertEqual(self.collect()["项目官网"]["来源"], HOME)
            about.assert_called_once_with(REPO)

    def test_unsafe_links_and_hidden_content(self):
        self.fixtures[RAW] = ("<!-- hidden -->\n<script>bad</script> ![badge](https://other.test) "
                              "[docs](https://bad.test) **中文**")
        for url in ["https://127.0.0.1/", "http://localhost/x", "https://bad@site.test",
                    "https://example.test:81", "javascript:alert(1)", "https://[::1]",
                    "https://github.com/demo/Signal", "file:///etc/", "https://foo.local/x"]:
            self.fixtures[API] = {**INFO, "homepage": url}
            self.assertEqual(self.collect()["README"]["节选"], "docs **中文**")
        self.assertNotIn("website", [kind for _, kind in self.calls])
        self.fixtures[API] = {**INFO, "homepage": "http://demo.github.io/doc/?token=never#fragment"}
        self.assertEqual(self.collect()["项目官网"]["来源"], HOME)

    def test_release_data_not_interpreted_as_latest_when_unconfirmed(self):
        latest = API + "/releases/latest"
        recent = API + "/releases?per_page=4"
        self.fixtures[latest] = release("v2")
        self.fixtures[recent] = [release("v3-rc", True), release("v2"), release("v1")]
        data = self.collect("release")
        self.assertEqual(self.calls, [(latest, "release"), (recent, "release")])
        self.assertEqual(data["GitHub 最新正式版"]["版本"], "v2")
        self.assertEqual(data["GitHub 最新正式版"]["发布页"], release("v2")["html_url"])
        self.assertEqual(data["GitHub 最新正式版"]["说明节选"], "New feature v2")
        self.assertTrue(data["近期 Releases"]["记录"][0]["预发布"])
        self.assertEqual(data["近期 Releases"]["记录"][0]["发布时间"], "2026-01-02T00:00:00Z")
        for invalid in [None, {"message": "rate limited"}, release("v3-rc", True)]:
            self.fixtures[latest] = invalid
            self.assertIn("未能确认", self.collect("release")["GitHub 最新正式版"])
        self.fixtures[recent] = []
        self.assertIn("列表为空", self.collect("release")["近期 Releases"]["记录"])
        self.fixtures[recent] = ""
        self.assertIn("未取得", self.collect("release")["近期 Releases"])

    def test_compare_bound_and_cancellation(self):
        self.fixtures[RAW] = "[" * 500000
        self.fixtures[HOME] = "A" * 100000
        self.assertLess(len(web.collect_project(REPO, "compare", self.fetch, self.stop)), 3900)
        self.calls.clear()
        for repo in ("../x", "bad/..", "wrong/name?query", "x/y/z", "other", "full/url#frag"):
            self.assertEqual(web.collect_project(repo, "project", self.fetch, self.stop), "")
        self.assertEqual(web.collect_project(REPO, "rank", self.fetch, self.stop), "")
        self.stop.set()
        self.assertEqual(web.collect_project(REPO, "project", self.fetch, self.stop), "")
        self.assertFalse(self.calls)

    def test_cancel_after_first_step(self):
        def cancel(*args):
            self.stop.set()
            return self.fetch(*args)
        web.collect_project(REPO, "project", cancel, self.stop)
        self.assertEqual(self.calls, [(API, "github")])


if __name__ == "__main__":
    unittest.main()
