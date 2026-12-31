import os
import unittest
from contextlib import contextmanager
from unittest.mock import patch

import remote_db
import knowledge_index as index
import knowledge_wiki as wiki


class WikiTests(unittest.TestCase):
    def test_clean_sections_and_safe_links(self):
        s=wiki._sections([("Project › Installation","apt install app"),
                          ("Project › Usage","Example"),("Project › Usage","Duplicate")])
        self.assertEqual([r["label"] for r in s],["安装与部署","使用示例"])
        self.assertEqual(wiki._public("javascript:alert(1)"),"")
        self.assertEqual(wiki._public("https://u:p@example.org"),"")
        self.assertEqual(wiki._public("https://github.com/org/app"),"https://github.com/org/app")

    def test_comparison_uses_distinct_days(self):
        a=wiki._project("A/B",{"tags":["测试","工具"],"brief":"示例工具"},{},
                        {"days":5,"stars":12,"language":"Go"},[],[])
        b=wiki._project("C/D",{"tags":["测试"]},{},{"days":2,"stars":25,"language":"Rust"},[],[])
        topic=wiki._topic("测试",[b,a])
        self.assertEqual(topic["projects"][0]["title"],"A/B")
        self.assertEqual(topic["tags"],["工具"])
        self.assertEqual(a["summary"],"示例工具")

    def test_no_write_on_get_and_validate(self):
        with patch.object(remote_db,"connect") as connect:
            for action,params,post in (("restore",{},False),("list",{},True),
                    ("page",dict(kind="bad"),False),("resume",dict(key="bad"),True)):
                with self.assertRaises(ValueError):
                    wiki.handle(action,params,post)
            self.assertFalse(wiki.lookup("Demo",allowed=set())["pages"])
            connect.assert_not_called()


@unittest.skipUnless(os.getenv("TRENDING_DB")=="trending_test" and os.getenv("TRENDING_WIKI_TEST")=="1",
                     "explicit isolated test database required")
class WikiIntegration(unittest.TestCase):
    def test_versions_and_protection(self):
        with remote_db.connect() as db:
            self.assertEqual(db.execute("SELECT current_database()").fetchone()[0],"trending_test")
            db.execute("SET LOCAL search_path TO pg_temp, public")
            for table in ("kb_projects(repo text PRIMARY KEY,name text,due timestamptz)",
                "kb_state(name text PRIMARY KEY,value text)",
                "app_snapshots(revision bigint)","app_state(name text PRIMARY KEY,revision bigint)",
                "app_project_tags(repo_key text,entry jsonb)",
                "app_appearances(repo_key text,day text,period text,rank int,stars_total bigint,item jsonb)",
                "kb_relation_jobs(repo text,status text,updated_at timestamptz)",
                "kb_relations(src text,dst text,owner text,kind text,reason text,confidence integer,evidence jsonb)"):
                db.execute("CREATE TEMP TABLE "+table+" ON COMMIT DROP")
            class Temporary:
                def execute(self,sql,*args):
                    if sql.startswith("CREATE TABLE"):
                        sql=sql.replace("CREATE TABLE IF NOT EXISTS","CREATE TEMP TABLE",1)+" ON COMMIT DROP"
                    return db.execute(sql,*args)
            @contextmanager
            def temp():
                yield Temporary()
            with patch.object(remote_db,"connect",temp):
                index.schema()
                wiki.schema()
                for table in ("kb_documents","kb_document_versions","kb_wiki","kb_wiki_versions"):
                    self.assertEqual(db.execute("SELECT relpersistence FROM pg_class WHERE oid=%s::regclass",
                                                (table,)).fetchone()[0],"t")
                db.execute("INSERT INTO kb_projects(repo,name) VALUES('a/b','A/B'),('c/d','C/D')")
                db.execute("""INSERT INTO app_project_tags VALUES
                    ('a/b','{"brief":"测试工具","tags":["测试"]}'),('c/d','{"tags":["测试"]}')""")
                db.execute("""INSERT INTO app_appearances VALUES
                    ('a/b','2026-01-01','daily',5,22,'{}'),('a/b','2026-01-01','monthly',2,22,'{}')""")
                def update(text):
                    return index.upsert("a/b",[dict(kind="readme",text="# Install\n"+text,
                                                    url="https://github.com/A/B#readme")])
                self.assertEqual(update("one"),1)
                self.assertEqual(wiki.refresh(),dict(projects=2,topics=1,documents=1,updated=3))
                self.assertEqual(wiki.refresh()["updated"],0)
                self.assertEqual(wiki.handle("list",dict(kind="topic"),False)["total"],1)
                self.assertEqual(wiki.lookup("A/B")["pages"][0]["history"]["days"],1)
                self.assertFalse(wiki.lookup("A/B",allowed={"c/d"})["pages"])
                self.assertEqual(wiki.lookup("测试")["pages"][0]["kind"],"topic")
                self.assertEqual(update("two"),1)
                self.assertEqual(wiki.refresh()["updated"],1)
                def change(kind,action,**kw):
                    return wiki.handle(action,dict(kind=kind,key="a/b",**kw),True)
                for kind in ("project","readme"):
                    old=change(kind,"restore",expected=2,revision=1)
                    self.assertEqual(old["current"],3)
                    self.assertTrue(old["pinned"])
                    self.assertEqual(old["items"][0]["restoredFrom"],1)
                    with self.assertRaises(ValueError):
                        change(kind,"restore",expected=2,revision=1)
                self.assertEqual(update("three"),0)
                self.assertIn("one",db.execute("SELECT body FROM kb_chunks").fetchone()[0])
                self.assertEqual(wiki.lookup("A/B")["pages"][0]["sections"][0]["text"],"one")
                change("readme","resume",expected=3)
                self.assertEqual(update("three"),1)
                change("project","resume",expected=3)
                self.assertEqual(wiki.lookup("A/B")["pages"][0]["sections"][0]["text"],"three")
                old=wiki.handle("page",dict(kind="readme",key="a/b",revision="2"),False)
                self.assertIn("two",old["content"]["body"])
