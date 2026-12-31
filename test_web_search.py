import json
from pathlib import Path
import sys
import threading
import unittest
from urllib.parse import unquote_plus

sys.path.insert(0, str(Path(__file__).parent / "web"))
from web_search import collect_search


def result(url, title="Thysrael/Horizon 实测", snippet="2026年12月1日 · 分享个人部署体验"):
    return f'<li class="b_algo"><h2><a href="{url}">{title}</a></h2><p>{snippet}</p></li>'


class Search(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.stop = threading.Event()
        self.replies = {}

    def fetch(self, url, label, kind):
        self.calls.append((unquote_plus(url), label, kind))
        for prefix, reply in self.replies.items():
            if url.startswith(prefix):
                return reply
        return ""

    def ask(self, q="竞品对比", repos=("Thysrael/Horizon",)):
        return collect_search(q, repos, self.fetch, self.stop)

    def test_minimal_search_and_limits(self):
        self.replies["https://cn.bing.com/"] = "".join(result(f"https://{site}.com/p") for site in ("a", "a", "b", "c"))
        self.replies["https://a.com/"] = "正文"
        results = json.loads(self.ask("竞品对比，私人邮件 test@example.org"))["搜索结果"]
        self.assertNotIn("test@example.org", str(self.calls))
        self.assertEqual([x["来源"] for x in results], ["https://a.com/p", "https://b.com/p"])
        self.assertEqual(results[0]["索引显示日期"], "2026年12月1日")
        self.assertEqual(results[0]["网页节选"], "正文")
        self.assertIn("限制", results[1])
        self.assertEqual(len(self.calls), 3)

    def test_no_arbitrary_links(self):
        self.replies["https://cn.bing.com/"] = "".join(result(url) for url in [
            "https://127.0.0.1/test", "https://a.local/test", "javascript:void(1)", "https://a.org/t?token=secret",
            "https://a.org/secret/abcd", "https://u:p@test.net/t", "http://a.org/t", "https://cn.bing.com/link"
        ]) + result("https://example.org/t", "Another Horizon", "Unrelated")
        self.assertIn("未得到", self.ask())
        self.assertTrue(all(k == "search" for _, _, k in self.calls))

    def test_no_project_no_traffic(self):
        self.ask("私人项目", ["x../abcd", "not-a-repo", "foo/ghp_secret"])
        self.stop.set()
        self.ask()
        self.assertFalse(self.calls)

    def test_issue_without_body(self):
        self.replies["https://api.github.com/"] = json.dumps({"items": [{"number": 8, "title": "反馈", "body": "私人内容"}]})
        output = self.ask("社区反馈")
        self.assertIn("https://github.com/Thysrael/Horizon/issues/8", output)
        self.assertNotIn("私人内容", output)

    def test_hn_fallback_and_malformed_input(self):
        self.replies["https://api.github.com/"] = "bad gateway"
        self.replies["https://hn.algolia.com/"] = json.dumps({"hits": [
            {"objectID": "12", "title": "News", "url": "https://github.com/Thysrael/Horizon"},
            {"objectID": "13", "title": "Unrelated"}]})
        output = self.ask()
        self.assertIn("https://news.ycombinator.com/item?id=12", output)
        self.assertNotIn("Unrelated", output)


if __name__ == "__main__":
    unittest.main()
