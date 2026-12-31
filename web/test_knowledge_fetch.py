"""Public-document collection with a fake transport; no account or network needed."""
import json
import threading
import time
import unittest
from unittest.mock import Mock, patch

import web_fetch
from knowledge_fetch import Fetcher


class KnowledgeFetchTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        self.stop = threading.Event()
        self.public = dict(full_name="one/blue", private=False, description="test",
                           topics=["data", "dev", "bad secret"], homepage="https://blue.example.org")
        self.core = "https://api.github.com/repos/one/blue"
        self.raw = "https://raw.githubusercontent.com/one/blue/HEAD/README.md"
        self.sources = {self.core: json.dumps(self.public), self.raw: "# demo",
                        self.public["homepage"]: "official documentation"}
        def get(url, kind, stop, deadline):
            if url not in self.sources:
                raise web_fetch.Unavailable("HTTP 404")
            return self.sources[url], ""
        for item in (patch.dict(web_fetch._resume, {"core":0, "search":0}),
                     patch("web_fetch._get", side_effect=get)):
            item.start()
            self.addCleanup(item.stop)
        self.fetcher = Fetcher(self.events.append, self.stop)
        self.addCleanup(self.fetcher.close)

    def test_public_documents_are_traceable_and_long(self):
        self.sources[self.raw] = ("<!--secret-->\n<script>invisible</script>\n"
                                  "# Install\n"+chr(96)*3+"sh\npip install blue\n"+chr(96)*3+
                                  "\n" + "GitHub code\n" * 9000)
        data = self.fetcher.project("one/blue")
        docs = {d["kind"]: d for d in data["documents"]}
        self.assertTrue(data["verified"])
        self.assertEqual({"meta","topics","readme","website"},set(docs))
        self.assertEqual(data["install_command"],"pip install blue")
        self.assertGreater(len(docs["readme"]["text"]),50000)
        self.assertNotIn("invisible",docs["readme"]["text"])
        self.assertNotIn("secret",docs["readme"]["text"])
        self.assertEqual(docs["readme"]["url"],"https://github.com/one/blue#readme")
        self.assertEqual(docs["topics"]["text"],"data, dev")
        self.assertEqual(len(self.events),6)
        self.assertEqual({x["visit"]["id"] for x in self.events},{"1","2","3"})
        self.fetcher.project("one/blue")
        self.assertEqual(len(self.events),6)

    def test_private_or_wrong_identity_rejected(self):
        for overrides in ({"private":True},{"full_name":"other/blue"},{"visibility":"private"}):
            self.fetcher.reader.cache.clear()
            self.sources[self.core] = json.dumps(dict(self.public, **overrides))
            data = self.fetcher.project("one/blue")
            self.assertFalse(data["verified"])
            self.assertEqual(data["documents"],[])
        self.assertEqual({e["visit"]["url"] for e in self.events},{self.core})

    def test_discover_filters_nonpublic_and_untrusted_urls(self):
        self.sources["https://api.github.com/search/repositories?q=sql+is%3Apublic&per_page=4"] = json.dumps({
            "items":[self.public, dict(self.public,full_name="ONE/blue"),
                     dict(self.public,full_name="org/private",private=True),
                     dict(self.public,full_name="other/site",homepage="https://localhost")]})
        result = self.fetcher.discover("sql",4)
        self.assertEqual([p["repo"] for p in result],["one/blue","other/site"])
        self.assertEqual(result[1]["homepage"],"")
        self.assertEqual(result[0]["url"],"https://github.com/one/blue")
        self.assertEqual(self.events[-1]["visit"]["kind"],"search")
        for invalid in ("hello:test","https://test.example.com","ghp_secret",None):
            self.assertEqual(self.fetcher.discover(invalid,4),[])
        self.assertEqual(len(self.events),2)

    def test_background_plugin_failure_preserves_public_raw(self):
        web_fetch._resume["core"] = int(time.time()) + 500
        background = Fetcher(self.events.append,self.stop,background=True)
        with patch("web_github.Plugin") as plugin:
            data = background.project("one/blue",homepage=self.public["homepage"])
            plugin.assert_called_once()
        self.assertTrue(data["verified"])
        self.assertEqual(data["retry_at"],web_fetch._resume["core"])
        self.assertEqual([d["kind"] for d in data["documents"]],["readme","website"])

    def test_background_reuses_session_and_only_repairs_missing_documents(self):
        web_fetch._resume["core"] = int(time.time()) + 500
        plugin=Mock(failed=False)
        plugin.read.return_value=json.dumps(self.public)
        fetcher=Fetcher(self.events.append,self.stop,background=True,plugin=plugin,
                        existing=["website","readme"])
        data=fetcher.project("one/blue",homepage=self.public["homepage"])
        fetcher.close()
        plugin.select.assert_called_once_with("one/blue")
        plugin.read.assert_called_once_with(self.core)
        plugin.close.assert_not_called()
        self.assertEqual(fetcher.reader.plugin_sources,{self.core})
        self.assertEqual([d["kind"] for d in data["documents"]],["meta","topics"])
        self.assertNotIn("retry_at",data)
        self.assertNotIn("error",data)
        web_fetch._get.assert_not_called()

    def test_batch_keeps_public_check_per_request(self):
        from web_github import BatchSession, BatchRequest
        with patch("web_github.Plugin._connect") as start:
            session=BatchSession(self.stop)
            first=BatchRequest(session)
            second=BatchRequest(session)
            first.select("one/blue")
            second.select("one/blue")
            def connect():
                session.client.thread="test"
                session.client.rpc=Mock(return_value={"structuredContent":{"content":json.dumps(self.public)}})
            start.side_effect=connect
            self.assertTrue(first.read(self.core))
            self.assertFalse(second.read(self.core+"/readme"))
            second.select("other/repo")
            self.assertFalse(second.read(self.core))
            session.client.rpc.side_effect=[
                {"structuredContent":{"content":json.dumps([{"name":"docs","type":"dir"}])}},
                {"structuredContent":{"content":json.dumps([{"name":"README.asciidoc","type":"file","size":600000},
                                                            {"name":"../README.md","type":"file"}])}},
                {"structuredContent":{"content":"Public project manual"}}]
            self.assertTrue(first.read(self.core+"/readme"))
            params=session.client.rpc.call_args.args[-1]
            self.assertEqual(params["tool"],"github.fetch_file")
            self.assertEqual(params["arguments"],dict(repository_full_name="one/blue",
                                                     path="docs/README.asciidoc",start_line=1,end_line=400))
            self.assertEqual(start.call_count,1)
            session.client.close()

    def test_background_retries_readme_when_plugin_did_not_answer(self):
        web_fetch._resume["core"]=int(time.time())+200
        del self.sources[self.raw]
        plugin=Mock(failed=False,checked={"one/blue"})
        plugin.read.side_effect=[json.dumps(self.public),""]
        data=Fetcher(self.events.append,self.stop,background=True,plugin=plugin).project("one/blue")
        self.assertIn("error",data)
        self.assertNotIn("readme",[d["kind"] for d in data["documents"]])
        self.assertEqual(plugin.read.call_args.args[0],self.core+"/readme")

    def test_homepage_summary_does_not_read_scripts(self):
        parser=web_fetch._Visible()
        parser.feed('<head><meta property="og:description" content="Public overview of this project.">'
                    '<script>hidden()</script></head><body><script>run()</script></body>')
        parser.close()
        self.assertEqual(parser.description,"Public overview of this project.")
        self.assertFalse(parser.parts)

    def test_plugin_accepts_only_verified_public_moves(self):
        from web_github import Plugin
        def answer(data):
            return {"structuredContent":{"content":json.dumps(data)}}
        for ident,visibility,ok in [(23,"public",True),(24,"public",False),(23,"private",False)]:
            plugin=Plugin(self.stop,["one/blue"])
            plugin.thread="test"
            plugin.rpc=Mock(side_effect=[
                answer({"message":"Moved Permanently","url":"https://api.github.com/repositories/23"}),
                {"structuredContent":{"repository_full_name":"two/green","visibility":"public","id":"23"}},
                answer({"id":ident,"full_name":"two/green","private":False,"visibility":visibility})])
            self.assertEqual(bool(plugin.read(self.core)),ok)
            self.assertEqual("one/blue" in plugin.checked,ok)
            self.assertEqual(plugin.aliases,{"one/blue":"two/green"} if ok else {})

    def test_interactive_plugin_only_for_verified_github_routes(self):
        web_fetch._resume["core"] = int(time.time()) + 500
        with patch("web_github.Plugin") as factory:
            factory.return_value.failed = False
            factory.return_value.read.return_value = json.dumps(self.public)
            data = self.fetcher.project("one/blue")
            factory.return_value.read.assert_called_once_with(self.core)
            self.assertTrue(data["verified"])
            self.assertNotIn("error",data)
        self.assertTrue(self.events[0]["visit"]["label"].startswith("Codex GitHub"))

    def test_rate_limit_retry_after_is_applied_per_bucket(self):
        response = Mock(status=429)
        response.getheader.side_effect = {"Retry-After":"20"}.get
        web_fetch._rate_limit("search", response)
        self.assertGreaterEqual(web_fetch._resume["search"],int(time.time())+20)
        self.assertEqual(web_fetch._resume["core"],0)
        self.assertEqual(self.fetcher.discover("data", 3),[])
        self.assertGreater(self.fetcher.retry_at,time.time())
        self.assertEqual(self.events,[])

    def test_release_and_public_source(self):
        self.sources[self.core+"/releases/latest"] = json.dumps(
            {"tag_name":"v1.2","published_at":"2026-01-01","body":"Stable release"})
        data = self.fetcher.project("one/blue","release")
        self.assertTrue(data["verified"])
        self.assertIn("v1.2",data["documents"][0]["text"])
        self.assertEqual(data["documents"][0]["url"],"https://github.com/one/blue/releases/latest")
        self.sources[self.core+"/releases?per_page=4"] = json.dumps(
            [{"tag_name":"v1.1","published_at":"2025-12-15","body":"Prior release"}])
        merged = self.fetcher.project("one/blue","release")
        self.assertEqual(len(merged["documents"]),1)
        self.assertIn("v1.1",merged["documents"][0]["text"])
        self.assertIn("v1.2",merged["documents"][0]["text"])

    def test_stop_and_invalid_input_have_no_external_requests(self):
        for repo in ["../bad", "one/../a", "one/http:xyz", "one/ghp_secret"]:
            self.assertFalse(self.fetcher.project(repo)["verified"])
        self.stop.set()
        self.assertFalse(self.fetcher.project("one/blue")["verified"])
        self.assertEqual(self.events,[])


if __name__ == "__main__":
    unittest.main()
