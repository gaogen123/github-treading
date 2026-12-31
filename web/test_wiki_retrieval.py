"""Wiki retrieval tests. The integration suite uses temporary tables and fake model calls."""
from contextlib import contextmanager
import os
import unittest
from unittest.mock import patch

import remote_db
import wiki_retrieval as wiki


class WikiRetrieval(unittest.TestCase):
    def test_empty_scope_never_widens(self):
        with patch.object(remote_db,"connect") as conn, patch.object(remote_db,"inference") as infer:
            self.assertEqual(wiki.search("hello",allowed=set()),[])
            self.assertEqual(wiki.search(" "),[])
            with self.assertRaises(ValueError):
                wiki.search("\x00")
            conn.assert_not_called()
            infer.assert_not_called()

    def test_parts_generate_finite_bm25_and_preserve_citation_text(self):
        parts = list(wiki._parts("topic","alpha",2,"Alpha","One","[S1] 动画工具"+"视频"*600,["Demo"]))
        self.assertGreater(len(parts),1)
        self.assertTrue(all(p["dl"]>0 and len(p["passage"])<=440 for p in parts))
        first = parts[0]
        self.assertNotIn("s1",first["tf"])
        self.assertIn("[S1]",first["passage"])
        self.assertIn("动画",first["tf"])
        self.assertIn("demo",first["tf"])

    def test_rerank_and_exact_priority(self):
        rows = [("bm25",1,2,"project","x/y","Test","",1,True,"sample"),
                ("literal",1,4,"concept","test","Test","",2,True,"example"),
                ("vector",1,.85,"project","x/y","Test","",1,True,"sample")]
        with patch.object(wiki.knowledge_search,"_rerank",return_value=[-5,5]):
            result = wiki._fuse(rows,"test",5)
            self.assertEqual(result[0]["key"],"test")
            self.assertEqual(result[1]["routes"],{"bm25":1,"vector":1,"rerank":1})
        with patch.object(wiki.knowledge_search,"_rerank",side_effect=RuntimeError):
            self.assertEqual(wiki._fuse(rows,"test",1)[0]["revision"],2)


@unittest.skipUnless(os.getenv("TRENDING_DB")=="trending_test" and os.getenv("TRENDING_WIKI_TEST")=="1",
                     "explicit isolated database required")
class WikiSearchIntegration(unittest.TestCase):
    def test_update_and_visibility(self):
        with remote_db.connect() as db:
            self.assertEqual(db.execute("SELECT current_database()").fetchone()[0],"trending_test")
            db.execute("SET LOCAL search_path TO pg_temp, public")
            for table in ("kb_wiki(kind text,key text,revision bigint,title text,summary text,"
                          "active boolean,popularity bigint,PRIMARY KEY(kind,key))",
                          "kb_wiki_versions(kind text,key text,revision bigint,content jsonb)"):
                db.execute("CREATE TEMP TABLE "+table+" ON COMMIT DROP")

            class Temporary:
                def execute(self,sql,*args):
                    if sql.startswith("CREATE TABLE"):
                        sql=sql.replace("CREATE TABLE IF NOT EXISTS","CREATE TEMP TABLE",1)+" ON COMMIT DROP"
                    return db.execute(sql,*args)

            @contextmanager
            def temp():
                yield Temporary()

            def model(texts,query=False,rank=False):
                if rank:
                    return {"reranker":remote_db.RANK_MODEL,"scores":[0]*len(texts)}
                return {"vectors":[[1]+[0]*383 for _ in texts],
                        "model":wiki.index.MODEL,"dimensions":384}

            with patch.object(remote_db,"connect",temp),patch.object(remote_db,"inference",side_effect=model):
                wiki.schema()
                self.assertEqual(db.execute("SELECT relpersistence FROM pg_class WHERE oid='kb_wiki_search'::regclass").fetchone()[0],"t")
                db.execute("""INSERT INTO kb_wiki VALUES
                    ('project','a/b',1,'A/B','Demo',true,9),('topic','Alpha',1,'Alpha','',true,6),
                    ('project','hide/me',1,'Hidden','never',false,0),('concept','gamma',1,'Gamma','反向链接',true,6)""")
                db.execute("""INSERT INTO kb_wiki_versions VALUES
                    ('project','a/b',1,'{"markdown":"# 提示\\n量子计算 [S1]","aliases":["projectname"]}'),
                    ('project','a/b',2,'{"markdown":"文本向量"}'),
                    ('topic','Alpha',1,'{"markdown":"量子计算"}'),
                    ('project','hide/me',1,'{"markdown":"量子计算"}'),
                    ('concept','gamma',1,'{}')""")
                self.assertEqual([p["key"] for p in wiki.search("量子计算",allowed={"A/B"})],["a/b"])
                self.assertEqual(wiki.batch(),3)
                self.assertEqual(wiki.stats(),dict(indexed=3,vectors=0,chunks=3))
                self.assertEqual(wiki.batch(),3)
                self.assertEqual(wiki.batch(),0)
                self.assertEqual(wiki.stats()["vectors"],3)
                self.assertEqual(wiki.search("projectname")[0]["key"],"a/b")
                result = wiki.search("量子计算",allowed=["a/b"])
                self.assertEqual(len(result),1)
                self.assertEqual(set(result[0]["routes"]),{"bm25","vector","literal","rerank"})
                self.assertNotIn("hide/me",[p["key"] for p in wiki.search("量子计算")])
                db.execute("UPDATE kb_wiki SET revision=2 WHERE key='a/b'")
                self.assertFalse(wiki.search("量子计算",allowed=["a/b"]))
                db.execute("""UPDATE kb_wiki_versions SET content=jsonb_build_object(
                    'markdown',repeat('word ',120)||'文本向量') WHERE key='a/b' AND revision=2""")
                self.assertIn("文本向量",wiki.search("文本向量",allowed=["a/b"])[0]["snippet"])
                self.assertEqual(wiki.search("文本向量",allowed=["a/b"])[0]["revision"],2)
                self.assertEqual(wiki.batch(),1)
                self.assertEqual(wiki.stats(),dict(indexed=3,vectors=2,chunks=4))
                with patch.object(remote_db,"inference",side_effect=TimeoutError):
                    page = wiki.search("文本向量",allowed=["a/b"])[0]
                    self.assertEqual(set(page["routes"]),{"bm25","literal"})
                    self.assertEqual(page["revision"],2)
                db.execute("UPDATE kb_wiki SET revision=revision+1 WHERE key='gamma'")
                db.execute("INSERT INTO kb_wiki_versions VALUES ('concept','gamma',2,'{}')")
                self.assertEqual(wiki.batch(),1)
                self.assertEqual(wiki.stats()["vectors"],2)
                db.execute("""UPDATE kb_wiki_versions SET content =
                    '{"markdown":"文本向量 [[project:b/c]]","refs":[{"repo":"a/b"},{"repo":"b/c"}]}'
                    WHERE key='a/b' AND revision=2""")
                self.assertEqual(wiki.search("文本向量",allowed=["a/b"]),[])
                self.assertEqual(wiki.search("a/b")[0]["key"],"a/b")
