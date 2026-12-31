"""Index contract tests. Integration tests only use pg_temp in trending_test."""
from contextlib import contextmanager
import math
import os
import unittest
from unittest.mock import patch

import knowledge_index as idx
import remote_db


def document(repo, text):
    return {"kind": "README", "url": "https://github.com/" + repo, "text": text}


class IndexUnitTests(unittest.TestCase):
    def test_markdown_hierarchy_and_fenced_headings(self):
        source = ("Toolkit\n=======\nUtilities for animation.\n"
                  "Setup\n-----\nChoose a package manager.\n"
                  "### Linux ###\n````sh\n# Not a section\n```\nrun install\n````\n"
                  "## License\nApache 2.0")
        summary, chunks = idx.structure.document(source)
        self.assertEqual([chunk["section"] for chunk in chunks], [
            "Toolkit", "Toolkit › Setup", "Toolkit › Setup › Linux", "Toolkit › License"])
        self.assertEqual(chunks[2]["block_type"], "mixed")
        self.assertIn("run install", chunks[2]["body"])
        self.assertEqual(chunks[1]["section_summary"], "Choose a package manager.")
        self.assertIn("Utilities for animation.", summary)
        self.assertNotIn("# Not a section", " ".join(row["section"] for row in chunks))
        self.assertTrue(all(row["body"] in source for row in chunks))

    def test_split_large_fence_on_lines(self):
        commands = [f"run test-{i:03}" for i in range(100)]
        source = "# Install\nFollow these steps.\n~~~sh\n" + "\n".join(commands) + "\n~~~\n## FAQ\n答疑"
        _, chunks = idx.structure.document(source)
        code = [row for row in chunks if row["block_type"] == "code"]
        self.assertGreater(len(code), 1)
        self.assertTrue(all(row["section"] == "Install" for row in code))
        self.assertTrue(all(len(row["body"]) <= 440 and row["body"] in source for row in chunks))
        self.assertEqual("\n".join(row["body"] for row in code).splitlines()[1:-1], commands)
        self.assertEqual(chunks[-1]["section"], "Install › FAQ")

    def test_plain_documents_preserve_legacy_chunks(self):
        text = "A project about tracking deployment performance.\n" * 35
        _, chunks = idx.structure.document(text)
        self.assertEqual([row["body"] for row in chunks], list(idx._segments(text)))
        self.assertTrue(all(row["block_type"] == "text" for row in chunks))
        self.assertEqual(idx.structure.project({"intro": "介绍", "readme": "More", "meta": "介绍"}),
                         "介绍\nMore")

    def test_segments(self):
        text = "很长的段落" * 400 + "\n\nUse a short phrase."
        chunks = list(idx._segments(text))
        self.assertTrue(all(len(s) <= 440 for s in chunks))
        self.assertTrue(chunks[-1].endswith("short phrase."))
        self.assertIn("血缘", idx._terms("字段级血缘"))
        self.assertIn("c++", idx._terms("血缘 C++"))

    def test_invalid_vectors(self):
        for values in ([], [0] * 384, [math.nan] * 384, [1.0] * 383):
            response = dict(model=idx.MODEL, dimensions=384, vectors=[values])
            with patch.object(remote_db, "inference", return_value=response):
                with self.assertRaises(ValueError):
                    idx._vectors(["sample"], query=True)

    def test_empty_scope(self):
        with patch.object(remote_db, "connect") as db, patch.object(remote_db, "inference") as model:
            self.assertEqual(idx.search("test", []), [])
            db.assert_not_called()
            model.assert_not_called()


@unittest.skipUnless(os.getenv("TRENDING_DB") == "trending_test" and
                     os.getenv("TRENDING_INDEX_TEST") == "1", "explicit remote test DB only")
class IndexIntegrationTests(unittest.TestCase):
    def setUp(self):
        session = remote_db.connect()
        db = session.__enter__()
        self.addCleanup(session.__exit__, None, None, None)
        self.assertEqual(db.execute("SELECT current_database()").fetchone()[0], "trending_test")
        db.execute("SET LOCAL search_path TO pg_temp, public")

        class TemporaryTables:
            def execute(self, sql, *args):
                if sql.startswith("CREATE TABLE"):
                    sql = sql.replace("CREATE TABLE IF NOT EXISTS", "CREATE TEMP TABLE", 1) + " ON COMMIT DROP"
                return db.execute(sql, *args)

        @contextmanager
        def scoped():
            yield TemporaryTables()
        guard = patch.object(remote_db, "connect", scoped)
        guard.start()
        self.addCleanup(guard.stop)
        idx.schema()
        self.db = db
        for name in ("kb_documents", "kb_chunks", "kb_project_summaries"):
            self.assertTrue(db.execute("SELECT relpersistence='t' FROM pg_class WHERE oid=%s::regclass",
                                       (name,)).fetchone()[0])

    def test_resumable_reindex_and_atomic_refresh(self):
        repo = "example/repo"
        plain = "The original project description."
        readme = "# Overview\nProcess GitHub repositories.\n## Install\nRun the installer."
        for kind, body in (("intro", plain), ("readme", readme)):
            self.db.execute("""INSERT INTO kb_documents(repo,kind,url,body,digest,updated_at)
                VALUES (%s,%s,%s,%s,%s,'2020-01-01T00:00:00Z')""",
                (repo, kind, "https://github.com/" + repo, body, idx._digest(body)))
            self.db.execute("""INSERT INTO kb_chunks(repo,kind,part,digest,body,model,embedding)
                VALUES (%s,%s,0,%s,%s,%s,%s::vector)""",
                (repo, kind, idx._digest(body), body, idx.MODEL, idx._json([1] * 384)))
        self.assertEqual([idx.reindex_batch(1) for _ in range(3)], [1, 1, 0])
        self.assertEqual(self.db.execute("""SELECT count(*) FROM kb_documents
            WHERE structure_version=%s AND structure_digest=digest AND updated_at='2020-01-01T00:00:00Z'""",
            (idx.structure.VERSION,)).fetchone()[0], 2)
        self.assertEqual(self.db.execute("""SELECT kind,section,embedding IS NOT NULL
            FROM kb_chunks ORDER BY kind,part""").fetchall(),
            [("intro", "", True), ("readme", "Overview", False), ("readme", "Overview › Install", False)])
        def summary():
            return self.db.execute("SELECT summary FROM kb_project_summaries WHERE repo=%s", (repo,)).fetchone()[0]
        self.assertIn(plain, summary())
        self.assertIn("Run the installer.", summary())
        updated = dict(document(repo, "# Overview\nProject moved to a new address."), kind="readme")
        self.assertEqual(idx.upsert(repo, [updated]), 1)
        self.assertEqual(idx.reindex_batch(), 0)
        self.assertIn("new address", summary())
        self.assertNotIn("Run the installer.", summary())
        self.assertEqual(self.db.execute("SELECT count(*) FROM kb_chunks WHERE kind='readme'").fetchone()[0], 1)

    def test_enhanced_retrieval_scopes_and_reranks_real_sections(self):
        import knowledge_search as search
        repo = "sample/video"
        self.db.execute("CREATE TEMP TABLE kb_projects(repo text PRIMARY KEY) ON COMMIT DROP")
        self.db.execute("INSERT INTO kb_projects VALUES ('sample/video'),('outside/hidden')")
        body = "# Overview\nCreate video.\n## Rendering\nRender with the CLI.\n## Installation\nInstall via npm."
        for name in (repo, "outside/hidden"):
            idx.upsert(name,[dict(document(name,body),kind="readme")])
        catalog = {repo:{"repo":repo,"source":"榜单归档"}}
        with patch.object(remote_db, "inference", side_effect=TimeoutError()):
            offline = search.retrieve("安装", catalog)
        self.assertEqual([p["repo"] for p in offline["results"]], [repo])
        self.assertIn("Installation", offline["results"][0]["passages"][0]["section"])
        self.assertFalse(offline["reranked"])
        self.assertEqual(idx.embed_batch(limit=8),6)
        result = search.retrieve("视频渲染",catalog)
        self.assertTrue(result["reranked"], result["warning"])
        self.assertEqual([p["repo"] for p in result["results"]], [repo])
        self.assertEqual(len(result["results"][0]["passages"]),3)
        self.assertTrue(all(p["sectionSummary"] for p in result["results"][0]["passages"]))

    def test_storage_retry_search(self):
        first = "sample/lineage"
        second = "sample/painting"
        data = [(first, [document(first, "Column lineage tracking for SQL tables in StarRocks.")]),
                (second, [document(second, "图像编辑工具。")])]
        self.assertEqual(idx.upsert_many(data), 2)
        self.assertEqual(idx.upsert_many(data), 0)
        self.assertEqual(idx.embed_batch(), 2)
        self.assertEqual(idx.embed_batch(), 0)
        self.assertEqual(idx.search("追溯字段来源", [second, first])[0]["repo"], first)
        self.assertEqual(idx.last_warning(), "")
        self.assertEqual(idx.search("", [first])[0]["repo"], first)
        with patch.object(remote_db, "inference", side_effect=TimeoutError()):
            self.assertEqual(idx.search("StarRocks", [first])[0]["repo"], first)
            self.assertTrue(idx.last_warning())
            self.assertEqual(idx.search("StarRocks", [second]), [])
            self.assertEqual(idx.search("图像", [first, second])[0]["repo"], second)
        self.assertEqual(idx.upsert(first, [document(first, " ")]), 0)
        self.assertEqual(idx.upsert(first, [document(first, "SQL 字段血缘追踪")]), 1)
        self.assertEqual(idx.embed_batch(), 1)
        self.assertEqual(idx.search("血缘", [first])[0]["text"], "SQL 字段血缘追踪")
