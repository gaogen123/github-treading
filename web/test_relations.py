import json
import os
import unittest
from contextlib import contextmanager
from unittest.mock import patch

import relation_classifier as classifier
import relation_index as index
import remote_db


def doc(repo,text):
    return dict(repo=repo,kind="meta",excerpt=text,url="https://github.com/"+repo)


def pair():
    return dict(peer="b/engine",evidence=[doc("a/app","a/app runs on Engine"),
                                        doc("b/engine","b/engine video framework")])


class RelationshipTests(unittest.TestCase):
    def test_support_direction_and_cutoff(self):
        def check(code,score=92):
            return classifier.validate("a/app",[pair()],[[1,code,score,"项目基于视频引擎构建"]])
        self.assertEqual(check(3)[0]["src"],"a/app")
        self.assertEqual(check(4)[0]["dst"],"b/engine")
        self.assertEqual(check(-3),[])
        self.assertEqual(check(2,69),[])
        self.assertEqual(check(1,70)[0]["confidence"],70)
        self.assertEqual(check(5)[0]["kind"],"synergy")
        self.assertEqual(check(6)[0]["kind"],"stack")
        reverse = pair()
        reverse["evidence"][1]["excerpt"]="b/engine is an add-on for App."
        result=classifier.validate("a/app",[reverse],[[1,-4,92,"插件为应用提供配套"]])
        self.assertEqual(result[0]["src"],"b/engine")
        self.assertEqual(result[0]["dst"],"a/app")

    def test_missing_duplicate_or_invented_ids_are_retryable(self):
        batch=[("a/app",[pair()],None,1)]
        for value in ([],[[1,[]],[1,[]]], [[1,[[2,1,98,"这段话没有来源"]]]],
                      [[1,[[1,8,99,"无效的关系编号"]]]], [[1,[[1,5,101,"无效的置信度"]]]],
                      [[1,[[1,5,99,"参考 https://example.org"]]]],[[1,[[1,True,85,"无效的关系编号"]]]]):
            self.assertEqual(classifier.parse(json.dumps(value),batch),{})
        self.assertEqual(classifier.parse('[[1,[]]]',batch),{"a/app":[]})
        self.assertNotIn('https://github.com',classifier.payload(batch))

    def test_rerank_preserves_explicit_reference(self):
        key="a/app"
        names=[f"b/repo{i}" for i in range(10)]
        projects={n:{"meta":doc(n,n+" is a package")} for n in [key,*names]}
        links={n:{} for n in projects}
        links[key][names[-1]]=doc(key,"uses repo9")
        scores=dict(scores=[0,1,10,1,0,0,0,0,0,-1],reranker=remote_db.RANK_MODEL)
        with patch.object(remote_db,"inference",return_value=scores):
            got=index.prepare(key,[(k,.8) for k in names[:-1]],projects,links)
        self.assertEqual(len(got),5)
        self.assertIn(names[2],[p["peer"] for p in got])
        self.assertEqual(got[-1]["evidence"][2]["excerpt"],"uses repo9")
        self.assertEqual(got[-1]["peer"],names[-1])
        with patch.object(remote_db,"inference",return_value=dict(scores=[])):
            with self.assertRaises(ValueError):
                index.prepare(key,[(names[0],.8)],projects,links)


@unittest.skipUnless(os.getenv("TRENDING_DB")=="trending_test" and os.getenv("TRENDING_ADMIN_TEST")=="1",
                     "temporary tables in the isolated test database only")
class RelationshipQueueTests(unittest.TestCase):
    def test_atomic_lease_recovery_and_changed_material(self):
        with remote_db.connect() as db:
            self.assertEqual(db.execute("SELECT current_database()").fetchone()[0],"trending_test")
            db.execute("SET LOCAL search_path TO pg_temp")
            db.execute("CREATE TEMP TABLE kb_projects(repo text PRIMARY KEY) ON COMMIT DROP")
            db.execute("INSERT INTO kb_projects VALUES ('a/app'),('b/engine')")
            db.execute("CREATE TEMP TABLE kb_documents(repo text,kind text,digest text) ON COMMIT DROP")
            db.execute("INSERT INTO kb_documents VALUES ('a/app','intro','d1')")
            class Temporary:
                def execute(self,sql,*args):
                    if sql.startswith("CREATE TABLE IF NOT EXISTS"):
                        sql=sql.replace("CREATE TABLE IF NOT EXISTS","CREATE TEMP TABLE",1)+" ON COMMIT DROP"
                    return db.execute(sql,*args)
            @contextmanager
            def temp():
                yield Temporary()
            with patch.object(remote_db,"connect",temp):
                index.schema()
                self.assertEqual(index.seed(),1)
                self.assertEqual(index.seed(),0)
                db.execute("UPDATE kb_relation_jobs SET shortlist=%s::jsonb",(json.dumps([pair()]),))
                rows=classifier.claim(3)
                self.assertEqual(len(rows),1)
                self.assertFalse(classifier.claim(3))
                result=classifier.parse('[[1,[[1,3,90,"依赖视频引擎组件"]]]]',rows)
                db.execute("UPDATE kb_relation_jobs SET lease=now()-interval '1 second'")
                self.assertEqual(classifier.commit(rows,result,"sample"),0)
                new=classifier.claim(3)
                self.assertEqual(classifier.commit(new,result,"sample"),1)
                self.assertEqual(db.execute("SELECT count(*) FROM kb_relations").fetchone()[0],1)
                db.execute("UPDATE kb_documents SET digest='d2'")
                self.assertEqual(index.seed(),1)
                self.assertEqual(db.execute("SELECT status,shortlist,attempts FROM kb_relation_jobs").fetchone(),
                                 ("pending",None,0))
                db.execute("UPDATE kb_relation_jobs SET shortlist=%s::jsonb",(json.dumps([pair()]),))
                self.assertEqual(classifier.commit(classifier.claim(3),{"a/app":[]},"sample"),1)
                self.assertEqual(db.execute("SELECT count(*) FROM kb_relations").fetchone()[0],0)
