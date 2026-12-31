"""Management and graph tests; opt-in SQL tests use only temporary tables."""
from contextlib import contextmanager
import os
import unittest
from unittest.mock import patch

import knowledge_admin as admin
import knowledge_fetch as fetch
import remote_db


class AdminTests(unittest.TestCase):
    def test_reference_names_follow_evidence_order_even_for_reverse_edges(self):
        names={"a/app":"A/App","b/base":"B/Base"}
        sources=[dict(repo=k,kind="meta",url="https://github.com/"+k,excerpt=k) for k in reversed(names)]
        edge=admin._edge(names,"a/app","b/base","dependency",96,"候选项目使用中心的组件，部署在数据中心。",sources)
        self.assertEqual(edge["reason"],"A/App 使用 B/Base 的组件，部署在数据中心。")
        edge=admin._edge(names,"a/app","b/base","similar",90,"前者与后者均使用去中心化网络",sources)
        self.assertEqual(edge["reason"],"B/Base 与 A/App 均使用去中心化网络")

    def test_markdown_keeps_sections_code_and_repository_identity(self):
        raw = ("# App\n\n### Setup\n~~~py\nif True:\n    print('ready')\n~~~\n"
               "[org/A](https://github.com/org/A/tree/main?tracking=5)\n"
               "<a href=\"https://github.com/org/B#demo\">b</a>\n"
               "https://github.com/org/C.git?tracking=abc\n"
               "<!-- https://github.com/org/private -->\n"
               "[bad](https://github.com/org/token?password=unsafe)\n"
               "<script>https://github.com/org/script</script>")
        clean = fetch._clean(raw, markdown=True)
        self.assertIn("# App\n\n### Setup\n~~~py\nif True:\n    print('ready')\n~~~", clean)
        self.assertEqual(list(fetch.readme_repos(clean)), ["org/A", "org/B", "org/C"])
        for unwanted in ("tracking", "unsafe", "org/private", "org/script", "org/token", "href"):
            self.assertNotIn(unwanted, clean)

    def test_graph_references_match_only_real_repository_urls(self):
        raw = ("https://github.com.fake.org/owner/evil https://github.com@outside.org/owner/evil "
               "https://github.com/owner/../other https://github.com/a/ghp_secret "
               "plain user/name [ok](https://github.com/team/test.git) "
               "https://github.com/org/other/blob/main/test.md")
        self.assertEqual(list(fetch.readme_repos(raw)), ["team/test", "org/other"])

    def test_edge_only_exposes_evidence_from_its_endpoints(self):
        names = {"a/project":"A/Project","b/project":"B/Project"}
        good = {"repo":"a/Project","kind":"readme","url":"https://github.com/A/Project","excerpt":"uses B"}
        invalid = [None,{},dict(good,url="javascript:alert(1)"),dict(good,repo="other/private"),
                   dict(good,excerpt=" "),dict(good,kind=1)]
        params = (names,"a/project","b/project","dependency",92,"明确使用 B")
        self.assertIsNone(admin._edge(*params,invalid))
        edge = admin._edge(*params,[*invalid,dict(good,other="not needed")])
        self.assertEqual(edge["evidence"],[dict(good,repo="A/Project")])
        self.assertEqual(edge["label"],"技术依赖")
        self.assertEqual(edge["confidence"],92)
        self.assertEqual(edge["reason"],"明确使用 B")

    def test_relation_kinds(self):
        self.assertEqual(set(admin.RELATION_LABELS),
                         {"similar","alternative","dependency","ecosystem","synergy","stack"})

    def test_invalid_arguments_are_rejected_before_query(self):
        with patch.object(remote_db, "connect") as db:
            for kwargs in ({"q": "x"*181}, {"q": "\0"}, {"status": "any"}, {"page": True},
                           {"page": 0}, {"page": "3.5"}):
                with self.assertRaises(ValueError):
                    admin.projects(**kwargs)
            for fn in (admin.graph, admin.retry, admin.detail):
                with self.assertRaises(ValueError):
                    fn("https://github.com/owner/repo")
            with self.assertRaises(ValueError):
                admin.detail("org/one", "wrong")
            db.assert_not_called()
        self.assertNotIn("private", admin._reason("partial", "internal /private/foo"))


@unittest.skipUnless(os.getenv("TRENDING_DB") == "trending_test" and
                     os.getenv("TRENDING_ADMIN_TEST") == "1", "explicit temporary PostgreSQL tests only")
class AdminSQLTests(unittest.TestCase):
    def setUp(self):
        session = remote_db.connect()
        db = session.__enter__()
        self.addCleanup(session.__exit__, None, None, None)
        self.assertEqual(db.execute("SELECT current_database()").fetchone()[0], "trending_test")
        db.execute("SET LOCAL search_path TO pg_temp")
        for table in (
            "kb_projects(repo text PRIMARY KEY,name text,checked timestamptz,discovered_at timestamptz,"
            "last_seen text,failure text,due timestamptz DEFAULT now()+interval '1 day',lease timestamptz)",
            "kb_fetch_status(repo text,last_error text)", "app_project_tags(repo_key text,entry jsonb)",
            "app_appearances(repo_key text)", "kb_project_summaries(repo text,summary text)",
            "kb_relation_jobs(repo text PRIMARY KEY,status text)",
            "kb_relations(owner text,src text,dst text,kind text,confidence integer,reason text,evidence jsonb)",
            "kb_documents(repo text,kind text,summary text,url text,updated_at timestamptz,body text,"
            " PRIMARY KEY(repo,kind))",
            "kb_chunks(repo text,kind text,part int,embedding text,model text,section text,section_summary text,"
            "block_type text,digest text,body text)",
        ):
            db.execute("CREATE TEMP TABLE " + table + " ON COMMIT DROP")
        db.execute("""INSERT INTO kb_projects(repo,name,checked,discovered_at,last_seen,failure)
            VALUES ('org/root','Org/Root',now(),now(),'2026-01-01',NULL),
                   ('org/tag','Org/Tag',now(),now(),NULL,'partial'),
                   ('other/link','Other/Link',now(),now(),NULL,'unavailable'),
                   ('other/in','Other/In',NULL,now(),NULL,NULL)""")
        db.execute("""INSERT INTO app_project_tags SELECT repo, '{"tags":["知识库","开发工具"]}'::jsonb
            FROM kb_projects WHERE repo LIKE 'org/%'""")
        db.execute("INSERT INTO app_appearances VALUES ('org/root')")
        db.execute("INSERT INTO kb_fetch_status VALUES ('org/tag','项目官网 · HTTP 502')")
        db.execute("INSERT INTO kb_project_summaries VALUES ('org/root','知识库管理')")
        db.execute("""INSERT INTO kb_documents VALUES
            ('org/root','readme','概述','https://github.com/Org/Root#readme',now(),'https://github.com/Other/Link'),
            ('other/in','readme','概述','https://github.com/Other/In#readme',now(),'https://github.com/Org/Root')""")
        db.execute("""INSERT INTO kb_chunks SELECT 'org/root','readme',n,'ok',%s,'安装','安装指南','code',n::text,
                'first line' FROM generate_series(1,21) n""", (admin.index.MODEL,))

        @contextmanager
        def local():
            yield db
        guard = patch.object(remote_db, "connect", local)
        guard.start()
        self.addCleanup(guard.stop)
        self.db = db

    def test_projects_and_details(self):
        self.assertEqual(admin.projects()["total"], 4)
        self.assertEqual(admin.projects("Org", page="2"), dict(total=2, page=2, pageSize=20, items=[]))
        self.assertEqual(admin.projects("not-there")["total"], 0)
        self.assertEqual(admin.projects("知识库", status="ready")["items"][0]["source"], "榜单归档")
        self.assertEqual(admin.projects(status="issues")["total"], 2)
        self.assertIn("HTTP 502", admin.projects(status="partial")["items"][0]["error"])
        self.assertEqual(admin.projects(status="pending")["total"], 1)
        details = admin.detail("Org/Root", page="2")
        self.assertEqual(details["documents"][0]["vectors"], 21)
        self.assertEqual(details["items"], [dict(part=21,section="安装",sectionSummary="安装指南",
                                                blockType="code",text="first line",embedded=True)])
        self.assertFalse(admin.detail("org/tag")["documents"])
        with self.assertRaises(ValueError):
            admin.detail("org/root", "meta")

    def test_confirmed_edges_only(self):
        # Neither shared labels nor the two genuine README URLs create a relation.
        graph = admin.graph("org/root")
        self.assertEqual(graph["status"],"pending")
        self.assertFalse(graph["edges"])
        self.assertEqual(len(graph["nodes"]),1)
        self.db.execute("""INSERT INTO kb_relation_jobs VALUES ('org/root','done'),('org/tag','failed'),
                           ('other/in','running')""")
        self.assertEqual(admin.graph("org/root")["status"],"done")
        self.assertEqual(admin.graph("org/tag")["status"],"failed")
        self.assertEqual(admin.graph("other/in")["status"],"pending")
        self.assertFalse(admin.graph("org/root")["edges"])

    def test_direction_dedup_and_scope(self):
        self.db.execute("""INSERT INTO kb_relation_jobs VALUES
            ('org/root','done'),('org/tag','done'),('other/in','done'),('other/link','failed')""")
        self.db.execute("""INSERT INTO kb_relations
            SELECT owner,src,dst,kind,confidence,reason,jsonb_build_array(jsonb_build_object(
                'repo',src,'kind','readme','excerpt',reason,'url','https://github.com/'||src))
            FROM (VALUES
                ('org/root','org/root','org/tag','similar',81,'较低置信度'),
                ('org/tag','org/tag','org/root','similar',97,'较高置信度'),
                ('org/root','org/root','org/tag','dependency',87,'出向'),
                ('org/tag','org/tag','org/root','dependency',86,'入向'),
                ('other/in','other/in','org/root','ecosystem',95,'配套'),
                ('other/link','other/link','org/root','stack',99,'失败任务'),
                ('org/root','org/root','org/tag','topic',90,'历史类型')
            ) AS f(owner,src,dst,kind,confidence,reason)""")
        graph = admin.graph()
        self.assertEqual(graph["repo"], "Org/Root")
        self.assertEqual([n["repo"] for n in graph["nodes"]],["Org/Root","Org/Tag","Other/In"])
        self.assertEqual([e["confidence"] for e in graph["edges"]],[97,95,87,86])
        self.assertEqual(graph["edges"][0]["reason"],"较高置信度")
        self.assertEqual(graph["edges"][0]["evidence"][0]["excerpt"],"较高置信度")
        self.assertEqual(graph["progress"],dict(total=4,done=3,failed=1,relations=4))
        self.assertEqual([(e["from"], e["to"]) for e in graph["edges"] if e["type"]=="dependency"],
                         [("Org/Root","Org/Tag"),("Org/Tag","Org/Root")])
        scoped = admin.graph("ORG/root",allowed={"Org/Root","org/tag"})
        self.assertEqual(scoped["progress"],dict(total=2,done=2,failed=0,relations=3))
        self.assertNotIn("other/",str(scoped).lower())
        self.assertEqual(len(scoped["nodes"]),2)
        self.assertFalse(admin.graph("other/in",allowed={"other/in"})["edges"])
        with self.assertRaises(ValueError):
            admin.graph("other/link",allowed={"org/root"})
        with self.assertRaises(ValueError):
            admin.graph("org/root",allowed=[])

    def test_all_neighbors_before_ui_limit(self):
        self.db.execute("""INSERT INTO kb_projects(repo,name)
            SELECT 'org/extra'||n,'Org/Extra'||n FROM generate_series(1,20) n""")
        self.db.execute("INSERT INTO kb_relation_jobs VALUES ('org/root','done')")
        self.db.execute("""INSERT INTO kb_relations
            SELECT 'org/root','org/root','org/extra'||n,'stack',70+n,'共用平台',
                '[{"repo":"org/root","kind":"meta","url":"https://github.com/org/root","excerpt":"Rust"}]'::jsonb
            FROM generate_series(1,20) n""")
        graph = admin.graph("org/root")
        self.assertEqual(len(graph["nodes"]),21)
        self.assertEqual(graph["nodes"][1]["repo"],"Org/Extra20")

    def test_retry_preserves_lease(self):
        self.db.execute("UPDATE kb_projects SET lease=now()+interval '1 minute' WHERE repo='other/link'")
        for name in ("org/root", "other/link", "org/missing"):
            with self.assertRaises(ValueError):
                admin.retry(name)
        self.assertTrue(admin.retry("Org/Tag")["queued"])
        self.assertTrue(self.db.execute("SELECT due<=now() FROM kb_projects WHERE repo='org/tag'").fetchone()[0])
