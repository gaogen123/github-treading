import unittest
from unittest.mock import patch

import knowledge_search as search
import knowledge
from knowledge import KnowledgeTools
import remote_db
import threading


def passage(repo, body, section="", part=0, score=2, exact=0):
    return dict(repo=repo, text=body, section=section, kind="readme", part=part, score=score,
                exact=exact, summary="summary", url=f"https://github.com/{repo}#readme")


class SearchTests(unittest.TestCase):
    def test_cross_language_and_expansion(self):
        phrase, terms = search.rewrite("请推荐几个浏览器自动化的开源工具")
        self.assertIn("browser", terms)
        self.assertIn("automation", terms)
        self.assertNotIn("请推荐", phrase)
        self.assertIn("视频", search.rewrite("Video rendering")[1])
        self.assertIn("语音识别", search.rewrite("ASR")[1])
        self.assertNotIn("语音识别", search.rewrite("casrtool")[1])
        self.assertLessEqual(len(search.rewrite("abc " * 100)[1]),16)
        _, terms = search.rewrite("用代码制作产品宣传片")
        self.assertIn("programmatic", terms)
        self.assertIn("product demo", terms)
        self.assertNotIn("用代码制作产品", terms)
        self.assertTrue(search.rewrite("推荐")[0])

    def test_initialize_retries_before_starting_workers(self):
        with patch.object(knowledge, "schema", side_effect=[TimeoutError(),TimeoutError(),None]), \
             patch.object(knowledge, "_stop") as stop, patch("web_github.BatchSession") as session, \
             patch.object(threading, "Thread") as thread:
            stop.is_set.return_value = False
            knowledge._initialize()
            self.assertEqual([c.args[0] for c in stop.wait.call_args_list], [2,4])
            session.assert_called_once_with(stop)
            self.assertEqual(thread.return_value.start.call_count,10)
            self.assertIn("wiki-maintenance",[c.kwargs.get("name") for c in thread.call_args_list])

    def test_no_match_never_widens(self):
        with patch.object(remote_db, "inference") as infer:
            self.assertEqual(search.retrieve("abc",{})["results"],[])
            infer.assert_not_called()

    def test_reranker_and_complementary_evidence(self):
        catalog = {name:dict(repo=name, source="榜单归档") for name in ("one/a","two/b")}
        rows = {"one/a":[passage("one/a","example",score=3)],
                "two/b":[passage("two/b","overview","Introduction"),
                         passage("two/b","overview","Other",1),
                         passage("two/b","command","Installation",2)]}
        with patch.object(search.index, "_vectors",return_value=[[1]]), \
             patch.object(search,"_candidates",return_value=rows), \
             patch.object(remote_db,"inference",return_value=dict(reranker=remote_db.RANK_MODEL,scores=[-7,6,4])):
            result = search.retrieve("工具",catalog)
        self.assertTrue(result["reranked"])
        self.assertEqual(result["results"][0]["repo"],"two/b")
        docs = result["results"][0]["passages"]
        self.assertEqual([p["text"] for p in docs],["overview","command"])
        client = KnowledgeTools(lambda _:None, threading.Event())
        self.addCleanup(client.close)
        ev = client._evidence(docs)
        self.assertEqual(len(set(e["id"] for e in ev)),2)
        self.assertIn("Installation",ev[-1]["label"])

    def test_failure_and_invalid_scores_do_not_lose_keyword_hits(self):
        catalog = {"one/a":dict(repo="one/a",source="榜外补充")}
        for rank in ([],[float("nan")],[True],[1,2]):
            rows = {"one/a":[passage("one/a","example")]}
            with patch.object(search.index,"_vectors",side_effect=TimeoutError()), \
                 patch.object(search,"_candidates",return_value=rows), \
                 patch.object(remote_db,"inference",return_value=dict(reranker=remote_db.RANK_MODEL,scores=rank)):
                result = search.retrieve("abc",catalog)
            self.assertFalse(result["reranked"])
            self.assertIn("向量",result["warning"])
            self.assertIn("重排",result["warning"])
            self.assertEqual(result["results"][0]["source"],"榜外补充")
