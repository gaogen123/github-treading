import json
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parent / "web"))
from web_research import _targets, intent_for
from web_fetch import _url, Reader, _address, Unavailable
from agent_api import prompt_for
from test_page_context import PageTests as _PageTests
import web_projects


class Research(unittest.TestCase):
    def setUp(self):
        h = _PageTests()
        h.setUp()
        self.addCleanup(h.doCleanups)
        self.page = h.page
        self.data = h.request.__self__.root / "data"
        self.events = []

    def ask(self, q, prior=None):
        return json.loads(prompt_for(self.data, self.page["date"], "daily", q, prior or [], self.page,
                                     emit=self.events.append))

    def test_offline(self):
        with patch("web_fetch._get") as fetch:
            for q in ["org/one 排名", "周榜和日榜对比", "日榜上榜频率", "不要联网，介绍下org/two",
                      "近 3 个月 Star 趋势","仅用本机数据，查一下它的最新版本"]:
                self.assertNotIn("联网资料",self.ask(q))
            fetch.assert_not_called()

    def test_routes(self):
        self.assertIn("release", intent_for("它最新版本呢"))
        self.assertIn("search",intent_for("org/one 有什么竞品"))
        self.assertIn("project",intent_for("介绍下Thysrael/Horizon"))
        self.assertIn("search",intent_for("介绍一下用户评价和替代方案"))
        self.assertIn("install",intent_for("怎么安装它"))
        self.assertIn("project",intent_for("它的架构是什么"))

    def test_page_order_and_stream(self):
        def get(url,*args):
            if "api.github" in url:
                return json.dumps({"full_name":"org/two","homepage":"https://site.example.org/"}),""
            if "raw." in url:
                return "Example project README",""
            raise Unavailable("HTTP 403")
        with patch("web_fetch._get", side_effect=get):
            result=self.ask("介绍下本页第一个项目")["联网资料"]
        self.assertEqual(result["查询项目"],["org/two"])
        self.assertEqual(len(result["已读取来源"]),2)
        visits=[e["visit"] for e in self.events if e["type"]=="web"]
        self.assertEqual([v["status"] for v in visits],["running","success","running","success","running","error"])
        self.assertEqual(visits[3]["sourceUrl"],"https://github.com/org/two#readme")
        self.assertTrue(all(visits[i]["id"]==visits[i+1]["id"] for i in range(0,6,2)))
        self.assertNotIn("site.example.org",str(result["已读取来源"]))

    def test_release_fallback(self):
        with patch("web_fetch._get",side_effect=[Unavailable("HTTP 403"),Unavailable("HTTP 403"),("Latest v2.1","")]):
            result=self.ask("它的最新版本呢", [{"role":"user","content":"介绍一下 org/one"}])["联网资料"]
        self.assertEqual(result["查询项目"],["org/one"])
        self.assertIn("https://github.com/org/one/releases",result["已读取来源"])
        self.assertIn("Latest v2.1",str(result))

    def test_no_private_query(self):
        with patch("web_fetch._get") as fetch:
            self.ask("搜一下 private/not-listed 评价")
            fetch.assert_not_called()
        with self.assertRaises(Unavailable):
            with patch("socket.getaddrinfo",return_value=[(2,None,None,None,("127.0.0.1",443))]):
                _address("fake.example.org")
        for u in ("http://example.org/","https://127.0.0.1/","https://[::1]/","https://user@abc.org/",
                  "https://foo.org:444/","https://example.org/?token=abc","https://x.local/"):
            with self.assertRaises(ValueError):
                _url(u,"website")
        events=[]
        with patch("web_fetch._get",return_value=("", "https://127.0.0.1/")) as get:
            self.assertFalse(Reader(events.append,threading.Event())("https://public.org/","test","result"))
            self.assertEqual(get.call_count,1)
            self.assertEqual(events[-1]["visit"]["status"],"error")

    def test_buckets_and_cooldown(self):
        import web_fetch
        from unittest.mock import Mock
        import time
        limit = Mock(status=403)
        limit.getheader.side_effect = {"X-RateLimit-Remaining": "0",
            "X-RateLimit-Reset": str(int(time.time())+120)}.get
        with patch.dict(web_fetch._resume, {"core":0,"search":0}):
            with self.assertRaisesRegex(Unavailable,"预计北京时间"):
                web_fetch._rate_limit("core",limit)
            f = Reader(self.events.append,threading.Event())
            with patch("web_fetch._get", return_value=("ok","")) as get:
                self.assertEqual(f("https://api.github.com/repos/org/one","Info","github"),"")
                self.assertEqual(f("https://api.github.com/search/issues?q=org","Search","search"),"ok")
                self.assertEqual(f("https://github.com/org/one/releases","Page","result"),"ok")
                self.assertEqual(get.call_count,2)

    def test_plugin_public_scope_and_endpoints(self):
        from web_github import Plugin
        from unittest.mock import Mock
        import web_fetch
        plugin = Plugin(threading.Event(), ["org/two"])
        plugin.thread = "ephemeral"
        def fetch(ident, method, params):
            self.assertEqual(method,"mcpServer/tool/call")
            self.assertEqual(params["tool"],"github.fetch")
            self.assertEqual(list(params["arguments"]),["url"])
            return {"structuredContent":{"content": json.dumps({"private":False,"full_name":"org/two"})}}
        plugin.rpc = Mock(side_effect=fetch)
        root = "https://api.github.com/repos/org/two"
        for u in ("https://other.org/",root + "/releases/latest",root + "/issues",root+"?foo=bar",
                  "https://api.github.com/repos/other/private"):
            self.assertEqual(plugin.read(u),"")
        plugin.rpc.assert_not_called()
        with patch.dict(web_fetch._resume,{"core":3000000000}),patch("web_fetch._get") as direct:
            reader = Reader(self.events.append,threading.Event(),["org/two"])
            reader.plugin = plugin
            self.assertTrue(reader(root + "/releases/latest","版本","release"))
            reader.close()
            self.assertEqual(plugin.rpc.call_count,2)
            self.assertIn("Codex GitHub",self.events[-1]["visit"]["label"])
            direct.assert_not_called()

    def test_install(self):
        with patch("web_fetch._get",return_value=("~~~bash\npip install two\n~~~","")):
            self.ask("本页第一个项目怎么安装？")
        self.assertEqual(next(v["install"] for v in self.events if v["type"]=="install")["command"],"pip install two")

if __name__ == "__main__":
    unittest.main()
