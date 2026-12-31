"""Public quality fixtures only. Optional SQL checks are isolated in temporary tables."""
from contextlib import contextmanager
import math
import os
import unittest
from unittest.mock import patch

import knowledge_eval as qe
import remote_db


def response():
    return dict(baseline=["other/a","org/proj"],elapsedMs=150,baselineMs=120,reranked=True,
                results=[dict(repo="Org/Proj",passages=[dict(text="Documentation",url="https://github.com/org/proj",kind="meta")])])


class QualityTests(unittest.TestCase):
    def test_rank_metrics(self):
        s = qe.scores(["a/test","B/test"],["miss","A/Test","A/test","b/test"])
        self.assertEqual(s["hit"],1)
        self.assertEqual(s["recall"],1)
        self.assertEqual(s["mrr"],.5)
        self.assertAlmostEqual(s["ndcg"],(1/math.log2(3)+1/math.log2(5))/(1+1/math.log2(3)))
        self.assertEqual(qe.scores(["a","b"],["a","a","a","a","a","b"])["recall"],.5)
        self.assertEqual(qe.scores(["a"],[])["ndcg"],0)
        self.assertEqual(qe.scores(["a"],["a"])["ndcg"],1)
        with self.assertRaises(ValueError):
            qe.scores([],[])

    def test_public_cases_have_unique_questions(self):
        self.assertGreaterEqual(len(qe.CASES),24)
        self.assertEqual(len(qe.CASES),len({q for q,_ in qe.CASES}))
        self.assertTrue(any(len(exp)>1 for _,exp in qe.CASES))

    def test_summary_tracks_failures_separately(self):
        with patch.object(qe.knowledge_search,"compare",return_value=response()):
            trial=qe._trial("test",["Org/Proj"])
        with patch.object(qe.knowledge_search,"compare",side_effect=RuntimeError("private")):
            failure=qe._trial("error",["Org/Proj"])
        self.assertNotIn("private",str(failure))
        s = qe.summary([dict(trial,elapsedMs=i) for i in range(1,21)]+[failure],{"graph.2":True,"graph.3":False})
        self.assertEqual(s["enhanced"]["p95"],19)
        self.assertEqual(s["baseline"]["mrr"],.5)
        self.assertEqual(s["success"],20)
        self.assertEqual(s["failed"],1)
        self.assertEqual(s["reviews"]["graph"],{"yes":1,"count":2})
        self.assertEqual(s["reviews"]["faithfulness"]["count"],0)
        self.assertIsNone(qe.summary([failure],{})["enhanced"])

    def test_claims_only_reference_supplied_sources(self):
        sources=[{}]
        self.assertEqual(qe._claims('[["测试",1]]',sources),[dict(text="测试",source=0)])
        self.assertFalse(qe._claims('[]',sources))
        for value in ('[["a",2]]','[["b",0]]','[["c",true]]','["no source"]','{}','[["",1]]'):
            with self.assertRaises(ValueError):
                qe._claims(value,sources)

    def test_bad_requests_do_not_call_db(self):
        with patch.object(remote_db,"connect") as db:
            for action,params,write in [("start",{},False),("status",{},True),("answer",{"id":1,"index":-1},True),
                                         ("status",{"id":"0"},False),("start",{"query":"private"},True),
                                         ("review",dict(id=1,index=0,claim=0,kind="graph",value=0),True)]:
                with self.assertRaises(ValueError):
                    qe.handle(action,params,write)
            db.assert_not_called()


@unittest.skipUnless(os.getenv("TRENDING_DB")=="trending_test" and os.getenv("TRENDING_ADMIN_TEST")=="1",
                     "Opt-in isolated SQL test database")
class QualityIntegrationTests(unittest.TestCase):
    def test_progress_snapshot_history_and_votes(self):
        with remote_db.connect() as db:
            self.assertEqual(db.execute("SELECT current_database()").fetchone()[0],"trending_test")
            db.execute("SET LOCAL search_path TO pg_temp")
            db.execute("CREATE TEMP TABLE kb_relation_jobs(repo text,status text) ON COMMIT DROP")
            db.execute("CREATE TEMP TABLE kb_relations(owner text,src text,dst text,kind text,confidence int,reason text,evidence jsonb) ON COMMIT DROP")
            db.execute("INSERT INTO kb_relation_jobs VALUES ('a/a','done')")
            db.execute("""INSERT INTO kb_relations VALUES ('a/a','a/a','b/b','similar',92,'信息检索','[{"repo":"a/a"}]')""")
            class Temp:
                def execute(self,sql,*args):
                    if sql.startswith("CREATE TABLE IF NOT EXISTS"):
                        sql=sql.replace("CREATE TABLE IF NOT EXISTS","CREATE TEMP TABLE",1)+" ON COMMIT DROP"
                    return db.execute(sql,*args)
            @contextmanager
            def local():
                yield Temp()
            with patch.object(remote_db,"connect",local),patch.object(qe,"resume"), \
                 patch.object(qe.knowledge_search,"compare",return_value=response()) as compare, \
                 patch.object(qe,"CASES",[("question",["org/proj"]),("second",["other/b"])]):
                qe.schema()
                self.assertIsNone(qe.handle("status",{},False)["run"])
                first = qe.handle("start",{},True)["id"]
                with self.assertRaises(ValueError):
                    qe.handle("start",{},True)
                self.assertEqual(qe.handle("status",{},False)["active"],first)
                self.assertTrue(qe._worker_lock.acquire(blocking=False))
                qe._run()
                self.assertEqual(compare.call_count,2)
                report = qe.handle("status",{},False)
                self.assertIsNone(report["active"])
                self.assertEqual(report["run"]["metrics"]["enhanced"]["hit"],.5)
                self.assertEqual(len(report["run"]["samples"]),1)
                params=dict(id=first,index=0)
                with patch("codex_bridge.stream_answer",return_value=['[["示例",1]]']) as generated:
                    for _ in range(2):
                        self.assertEqual(qe.handle("answer",params,True)["claims"][0]["source"],0)
                    generated.assert_called_once()
                with self.assertRaises(ValueError):
                    qe.handle("review",dict(params,index=1,kind="citation",claim=0,value=True),True)
                for kind in ("graph","citation","faithfulness"):
                    qe.handle("review",dict(params,kind=kind,claim=0,value=True),True)
                qe.handle("review",dict(params,kind="citation",claim=0,value=None),True)
                qe.handle("start",{},True)
                status = qe.handle("status",{"id":str(first)},False)
                self.assertEqual(len(status["history"]),2)
                self.assertEqual(status["run"]["metrics"]["reviews"]["citation"]["count"],0)
                self.assertEqual(status["run"]["metrics"]["reviews"]["faithfulness"]["yes"],1)
                self.assertEqual(status["run"]["metrics"]["reviews"]["graph"]["yes"],1)
