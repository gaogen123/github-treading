"""Versioned Wiki writes. DB tests create only ON COMMIT DROP tables in trending_test."""
from contextlib import ExitStack, contextmanager
import os
import unittest
from unittest.mock import patch

import knowledge_index as index
import knowledge_wiki as wiki
import remote_db
import wiki_studio as studio
import wiki_compiler as compiler
import wiki_jobs as jobs


class StudioTests(unittest.TestCase):
    def test_source_renumber_and_reject_fabricated_evidence(self):
        refs=[dict(repo="a/b",kind="readme",part=i,text="sample",digest=str(i)) for i in range(3)]
        md,used=compiler.article([["概述","支持命令行",[3,1]],["示例","运行命令",[3]]],refs)
        self.assertEqual([r["part"] for r in used],[2,0])
        self.assertEqual(md.count("[S1]"),2)
        for nums in [[4],[True],[0],["1"],[]]:
            with self.assertRaises(ValueError):
                compiler.article([["错误","不应发布",nums]],refs)
        with self.assertRaises(ValueError):
            studio.merge_refs(used,[dict(refs[0],digest="new")])

    def test_body_and_link_validation(self):
        studio.validate("示例 [S1] [[project:Org/Repo]]", [{"id":"S1"}])
        self.assertEqual(studio.split("project:Org/Repo"), ("project","org/repo"))
        for md in ("", "  ", "\x00", "x"*20001, "[S2]", "[[concept:   ]]"):
            with self.subTest(body=md[:25]), self.assertRaises(ValueError):
                studio.validate(md, [{"id":"S1"}])
        for slug in ("unknown:key","project:",None,"concept:bad\nname"):
            with self.subTest(slug=slug), self.assertRaises(ValueError):
                studio.split(slug)

    def test_scope_rejected_before_database(self):
        with patch.object(remote_db,"connect") as connect:
            for k,key in (("concept","demo"), ("project","a/b")):
                with self.assertRaises(ValueError):
                    studio.read(k,key,allowed={"c/d"})
            connect.assert_not_called()

    def test_links_merge_structured_and_explicit_targets(self):
        page=dict(kind="project",tags=["工具"],relations=[dict(peer="A/B")],
                  markdown="[[project:a/b]] [[concept:Data]] [[topic:工具]]")
        self.assertEqual(studio.destinations(page),
                         {("topic","工具"),("project","a/b"),("concept","data")})


@unittest.skipUnless(os.getenv("TRENDING_DB")=="trending_test" and os.getenv("TRENDING_WIKI_TEST")=="1",
                     "explicit isolated test database required")
class StudioIntegration(unittest.TestCase):
    def setUp(self):
        stack=ExitStack()
        self.addCleanup(stack.close)
        db=self.db=stack.enter_context(remote_db.connect())
        self.assertEqual(db.execute("SELECT current_database()").fetchone()[0],"trending_test")
        db.execute("SET LOCAL search_path TO pg_temp, public")
        db.execute("CREATE TEMP TABLE kb_projects(repo text PRIMARY KEY,name text) ON COMMIT DROP")
        db.execute("INSERT INTO kb_projects VALUES('a/b','A/B'),('c/d','C/D')")

        class Temporary:
            def transaction(self):
                return db.transaction()

            def execute(self,sql,*args):
                if sql.startswith("CREATE TABLE"):
                    sql=sql.replace("CREATE TABLE IF NOT EXISTS","CREATE TEMP TABLE",1)+" ON COMMIT DROP"
                return db.execute(sql,*args)

        @contextmanager
        def temp():
            with db.transaction():
                yield Temporary()

        stack.enter_context(patch.object(remote_db,"connect",temp))
        index.schema()
        wiki.schema()
        for table in ("kb_wiki","kb_wiki_versions","kb_wiki_links","kb_wiki_issues","kb_chunks","kb_documents"):
            self.assertEqual(db.execute("SELECT relpersistence FROM pg_class WHERE oid=%s::regclass",
                                        (table,)).fetchone()[0],"t")
        for key in ("a/b","c/d"):
            index.upsert(key,[dict(kind="readme",url="https://github.com/"+key,
                                   text="# Install\nInstall "+key+" from the source repository.")])
            page=wiki._project(key.upper(),{}, {}, {}, [], [])
            page.update(markdown="安装指南 [S1]", refs=studio.excerpts(db,[key]))
            studio.publish(db,"project",key,page,0)

    def test_job_recovery_fix_and_update(self):
        db=self.db
        db.execute("CREATE TEMP TABLE kb_state(name text PRIMARY KEY,value text) ON COMMIT DROP")
        jobs.sync()
        self.assertEqual(jobs.claim(2),[])
        index.upsert("a/b",[dict(kind="readme",url="https://github.com/a/b",text="New installation guide.")])
        jobs.sync()
        jobs.handle("pause",{"paused":True},True)
        self.assertEqual(jobs.claim(2),[])
        jobs.handle("pause",{"paused":False},True)
        first=jobs.claim(1)[0]
        self.assertEqual(first[:2],("project","a/b"))
        db.execute("UPDATE kb_wiki_jobs SET due=now()-interval '1 hour' WHERE status='running'")
        jobs.sync()
        second=jobs.claim(1)[0]
        self.assertNotEqual(first[-1],second[-1])
        row=compiler.prepare(db,"project","a/b")
        result=dict(summary="安装",sections=[["说明","新版安装方法",[1]]],
                    terms=[["concept","安装","从仓库安装",[1]]],conflicts=["两个版本描述不同"])
        self.assertFalse(jobs.finish(first,row,result,None))
        self.assertTrue(jobs.finish(second,row,result,None))
        page=studio.read("project","a/b")
        self.assertEqual(page["revision"],2)
        self.assertIn("新版安装方法",page["markdown"])
        self.assertTrue(page["issues"])
        self.assertEqual(studio.read("concept","安装")["backlinks"][0]["key"],"a/b")
        jobs.sync()
        self.assertFalse(jobs.claim(1))
        with self.assertRaises(ValueError):
            studio.write("project","a/b","","过期 [S1]",2,[],author="user",digests=["old"])
        studio.write("project","a/b","","人工修订 [S1]",2,[],author="user")
        index.upsert("a/b",[dict(kind="readme",url="https://github.com/a/b",text="Further changed documentation.")])
        jobs.check_health()
        self.assertTrue(any("原文" in r["message"] for r in studio.read("project","a/b")["issues"]))
        self.assertEqual(jobs.claim(1)[0][:3],("concept","安装","fix"))
        self.assertFalse(jobs.claim(1))

    def test_publish_edit_links_and_conflicts(self):
        original=studio.read("project","A/B")
        self.assertFalse(original["pinned"])
        self.assertEqual(original["refs"][0]["revision"],1)
        self.assertIn("Install a/b",original["refs"][0]["text"])
        updated=studio.write("project","a/b","A/B","安装说明 [S1] [[project:c/d]]",1,[],author="user")
        self.assertEqual(updated["revision"],2)
        new=studio.read("project","a/b")
        self.assertTrue(new["pinned"])
        self.assertEqual(new["links"][0]["key"],"c/d")
        self.assertEqual(studio.read("project","c/d")["backlinks"][0]["key"],"a/b")
        with self.assertRaises(ValueError):
            studio.write("project","a/b","A/B","旧版本覆盖 [S1]",1,[])
        with self.assertRaises(ValueError):
            studio.publish(self.db,"project","a/b",studio.current(self.db,"project","a/b")[2],2)
        with self.assertRaises(ValueError):
            studio.replace("project","a/b",2,"missing","word")
        studio.replace("project","a/b",2,"[[project:c/d]]","[[project:a/b]]")
        self.assertFalse(studio.read("project","c/d")["backlinks"])
        self.assertFalse(studio.read("project","a/b")["links"])
        self.assertEqual(wiki._read(self.db,"project","a/b",1)["markdown"],original["markdown"])

    def test_agent_sources_and_scope(self):
        sources=["project:a/b","project:c/d"]
        rev={s:1 for s in sources}
        for text in ("无引用","不存在 [S3]"):
            with self.assertRaises(ValueError):
                studio.write("comparison","两个项目","两个项目",text,0,sources,source_revisions=rev)
        with self.assertRaises(ValueError):
            studio.write("comparison","两个项目","两个项目","说明 [S1]",0,sources,source_revisions={sources[0]:1})
        studio.write("comparison","两个项目","两个项目","安装 [S1] 和 [S2]",0,sources,source_revisions=rev)
        comparison=studio.read("comparison","两个项目")
        self.assertEqual([(ref["id"],ref["repo"]) for ref in comparison["refs"]],[("S1","a/b"),("S2","c/d")])
        studio.write("project","a/b","A/B","补充说明 [S1] [[project:c/d]]",1,[])
        scoped=studio.read("project","a/b",allowed={"a/b"})
        self.assertFalse(scoped["links"])
        self.assertNotIn("c/d",scoped["markdown"])
        with self.assertRaises(ValueError):
            studio.write("synthesis","对比","对比","安装 [S1]",0,sources,source_revisions=rev)
        studio.write("project","a/b","A/B","引用其他项目内容 [S2]",2,[sources[1]])
        scoped=studio.read("project","a/b",allowed={"a/b"})
        self.assertFalse(scoped["markdown"])
        self.assertEqual({r["repo"] for r in scoped["refs"]},{"a/b"})

    def test_lint_and_manual_review_are_independent(self):
        studio.write("project","a/b","A/B","缺少引用 [[concept:missing]]",1,[],author="user")
        messages={x["message"] for x in studio.read("project","a/b")["issues"]}
        self.assertTrue(any("missing" in m for m in messages))
        self.assertTrue(any("引用" in m for m in messages))
        ident=studio.flag("project","a/b","人工复查")["id"]
        self.assertEqual(studio.flag("project","a/b","人工复查")["id"],ident)
        self.assertFalse(studio.read("project","a/b",allowed={"a/b"})["issues"])
        studio.write("project","a/b","A/B","已修订 [S1]",2,[])
        self.assertEqual([x["id"] for x in studio.read("project","a/b")["issues"]],[ident])
        studio.resolve(ident,"resolved")
        with self.assertRaises(ValueError):
            studio.resolve(ident,"ignored")
        self.assertFalse(studio.read("project","a/b")["issues"])
        index.upsert("a/b",[dict(kind="readme",url="https://github.com/a/b",text="New installation guide.")])
        rev,_,page=studio.current(self.db,"project","a/b")
        self.assertTrue(any("原文" in m for m in studio.lint(self.db,"project","a/b",rev,page)))
        self.assertIn("Install a/b",studio.read("project","a/b")["refs"][0]["text"])
