"""Regression tests for query expansion, scoped recall and graph evidence."""
import os
import unittest
from unittest.mock import MagicMock,patch

import graph_recall
import query_expansion
import rank_routes
import remote_db
import retrieval_index


class RouteTests(unittest.TestCase):
    def test_mixed_tokens(self):
        self.assertEqual(list(retrieval_index.tokenize("The 视频渲染 C++ react-dom.")),
                         ["视频","频渲","渲染","c++","react-dom","react","dom"])
        self.assertEqual(retrieval_index.bm25(None,[],["docker"]),[])

    def test_fusion_unique_project_ranks(self):
        ordered,scores,ranks=rank_routes.fuse({"bm25":["a","a","b"],"vector":["b","c"]})
        self.assertEqual(ordered[0],"b")
        self.assertEqual(ranks["b"],{"vector":1,"bm25":2})
        self.assertAlmostEqual(scores["a"],1.15/31)

    def test_cyclic_walk_keeps_original_edge_direction(self):
        ab=dict(type="stack",confidence=99,src="b",dst="a")
        bc=dict(type="ecosystem",confidence=95,src="b",dst="c")
        adj={"a":[("b",ab)],"b":[("a",ab),("c",bc)],"c":[("b",bc)]}
        result=graph_recall.walk(adj,["a"],3)
        self.assertEqual(list(result),["b","c"])
        self.assertEqual(result["c"]["edges"],[ab,bc])
        self.assertLess(result["c"]["score"],result["b"]["score"])
        self.assertEqual(list(graph_recall.walk(adj,["a","b"],2)),["c"])

    def test_invalid_or_private_rewrite(self):
        self.assertEqual(query_expansion.clean(["React","react","!","https://secret",123,"视频"]),["react","视频"])
        self.assertFalse(query_expansion.clean({"terms":"docker"}))
        with patch.dict(os.environ,TRENDING_DB="dummy",TRENDING_QUERY_REWRITE="1"), \
             patch.object(remote_db,"enabled",return_value=True),patch.object(remote_db,"connect") as conn:
            for q in ["abc/repo","token=hidden","https://example.org","person@example.org"]:
                self.assertEqual(query_expansion.expand(q),([],"rules"))
            conn.assert_not_called()

    def test_rewrite_cache_and_fallback(self):
        with patch.dict(os.environ,TRENDING_DB="dummy",TRENDING_QUERY_REWRITE="1"), \
             patch.object(remote_db,"enabled",return_value=True),patch.object(remote_db,"connect") as conn, \
             patch.object(query_expansion.codex_bridge,"list_models",return_value={"models":[],"defaultModel":"demo"}), \
             patch.object(query_expansion.codex_bridge,"stream_answer",return_value=["{}"]) as stream:
            db=conn.return_value.__enter__.return_value
            db.execute.return_value.fetchone.side_effect=[(["Video","视频"],),None]
            self.assertEqual(query_expansion.expand("video editor"),(["video","视频"],"cache"))
            stream.assert_not_called()
            self.assertEqual(query_expansion.expand("render video"),([],"fallback"))

    def test_graph_candidate_is_added_to_lexical_results(self):
        db=MagicMock()
        db.execute.return_value.fetchall.side_effect=[
            [("owner/alpha","render",[]),("owner/beta","",[])],
            [("owner/beta","intro",0,"text","","","https://example.org",MagicMock(),"d","","")]]
        with patch.object(retrieval_index,"bm25",return_value=[("owner/alpha","intro","digest",2)]), \
             patch.object(graph_recall,"adjacency",return_value={"owner/alpha":[("owner/beta",dict(type="stack",confidence=85))]}) as graph:
            catalog={k:{"repo":k} for k in ("owner/alpha","owner/beta")}
            result=rank_routes.recall(db,"render",catalog,["render"],"render",None)
            graph.assert_called_once_with(db,list(catalog))
            self.assertEqual(result["owner/beta"][0]["path"],list(catalog))

    @unittest.skipUnless(os.environ.get("TRENDING_DB")=="trending_test" and
                         os.environ.get("TRENDING_INDEX_TEST")=="1","PostgreSQL integration")
    def test_bm25_scope_length_and_term_frequency(self):
        with remote_db.connect() as db:
            db.execute("CREATE TEMP TABLE kb_bm25(repo text,kind text,digest text,version int,dl int,tf jsonb)")
            db.execute("""INSERT INTO pg_temp.kb_bm25 VALUES
              ('a','readme','a',1,100,'{"react":1}'),('b','readme','b',1,10,'{"react":1}'),
              ('c','readme','c',1,10,'{"react":4}'),('d','readme','d',1,15,'{"react":10}')""")
            result=retrieval_index.bm25(db,["a","b","c"],["React","react"])
            self.assertEqual([x[0] for x in result],["c","b","a"])
            self.assertEqual(retrieval_index.bm25(db,["a"],["other"]),[])
