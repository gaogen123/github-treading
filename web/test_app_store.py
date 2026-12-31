"""Application-store tests. Full SQL coverage uses an explicit, disposable local database."""
from contextlib import closing
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch
from uuid import uuid4

import app_store
from chat_store import _SCHEMA
from migrate_store import migrate
from server import create_server


def snapshot(day="2026-12-29", stars=12):
    row = dict(repo="Sample/Project", stars_total=42, stars_period=stars, language="Python")
    return dict(date=day, captured_at=day + "T00:00:00Z",
                lists={p: [row] for p in ("daily", "weekly", "monthly")})


class StoreTests(unittest.TestCase):
    def test_personal_merge(self):
        old = {"favorites": [{"repo": "Owner/Repo"}], "lastChat": None, "model": None}
        patch_data = {"revision": 0, "import": True, "favorites": [
            {"repo": "owner/repo"}, {"repo": "example/retired", "description": "已归档"}], "lastChat": ""}
        merged = app_store.merge_personal(old, patch_data)
        self.assertEqual([f["repo"] for f in merged["favorites"]], ["Owner/Repo", "example/retired"])
        self.assertEqual(app_store.merge_personal(merged, patch_data), merged)
        with self.assertRaises(ValueError):
            app_store.merge_personal(old, {"revision": 1, "favorites": [{"repo": "bad/../repo"}]})

    def test_snapshot_constraints(self):
        doc = snapshot()
        app_store.snapshot_record(doc["date"], json.dumps(doc))
        with self.assertRaises(ValueError):
            app_store.snapshot_record("2026-12-30", json.dumps(doc))
        doc["lists"]["daily"].append({"repo": "sample/project"})
        with self.assertRaises(ValueError):
            app_store.snapshot_record(doc["date"], json.dumps(doc))

    def test_failed_reads_do_not_serve_cached_data(self):
        with patch.object(app_store, "connect", side_effect=OSError("sensitive")):
            with self.assertRaises(app_store.StorageError) as exc:
                app_store.snapshot_rows()
            self.assertNotIn("sensitive", str(exc.exception))


@unittest.skipUnless(os.environ.get("TRENDING_TEST_PG_PORT"), "opt-in PostgreSQL on loopback")
class PostgresTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        self.name = "store_test_" + uuid4().hex
        kwargs = dict(host="127.0.0.1", port=int(os.environ["TRENDING_TEST_PG_PORT"]),
                      dbname="postgres", user="storetest", password=os.environ["TRENDING_TEST_PG_PASSWORD"])
        def connection():
            return psycopg.connect(**kwargs, options="-c search_path=" + self.name)
        with connection() as db:
            db.execute("CREATE SCHEMA " + self.name)
        def clean():
            with connection() as db:
                db.execute("DROP SCHEMA " + self.name + " CASCADE")
        self.addCleanup(clean)
        for attr, value in (("connect", connection), ("enabled", lambda: True), ("_snapshots", {})):
            p = patch.object(app_store, attr, value)
            p.start()
            self.addCleanup(p.stop)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = root = Path(temp.name)
        for folder in ("data", "chat", "tags", "web/dist"):
            (root / folder).mkdir(parents=True)
        doc = snapshot()
        (root / "data/2026-12-29.json").write_text(json.dumps(doc), encoding="utf-8")
        tag = {"tags": ["金融"], "assignments": {"sample/project": {"tags": ["金融"], "manual": True}}}
        (root / "tags/projects.json").write_text(json.dumps(tag), encoding="utf-8")
        (root / "web/dist/sites.json").write_text('{"sample/project":"https://example.com"}')
        ident, b1, b2, turn = [str(uuid4()) for _ in range(4)]
        msg = dict(day=doc["date"], period="daily", id=turn, answer="答", question="问")
        self.document = dict(id=ident, archived=False, revision=4, updatedAt=22, title="历史", active=b2,
                             turns={turn: msg}, branches=[
                                 {"id": b1, "title": "原始", "at": 0, "from": None, "ids": [turn]},
                                 {"id": b2, "title": "分支", "at": 1, "from": b1, "ids": [turn]}])
        with closing(sqlite3.connect(root / "chat/conversations.sqlite3")) as db, db:
            db.execute(_SCHEMA)
            db.execute("INSERT INTO chats VALUES (?,?,?,?,?,?,?)",
                       (ident, "历史", 22, 4, 2, 0, json.dumps(self.document).encode()))

    def test_idempotent_migration_and_concurrent_changes(self):
        first = migrate(self.root)
        self.assertEqual(first["branches"], 2)
        self.assertEqual(first["manual"], 1)
        self.assertEqual(first, migrate(self.root))
        self.assertEqual(first, migrate(self.root, True))
        self.assertEqual(app_store.all_snapshots(), {snapshot()["date"]: snapshot()})
        self.assertEqual(app_store.all_snapshots(), {snapshot()["date"]: snapshot()})
        self.assertEqual(app_store.save_snapshot(snapshot()["date"], json.dumps(snapshot(stars=33))), 1)
        self.assertEqual(app_store.all_snapshots()[snapshot()["date"]], snapshot(stars=33))
        with self.assertRaises(ValueError):
            migrate(self.root)
        self.assertEqual(app_store.chat("list", {})[1]["chats"][0]["branchCount"], 2)
        self.assertEqual(json.loads(app_store.chat("read", self.document)[1]), self.document)
        self.assertEqual(app_store.chat("save", self.document)[1]["revision"], 5)
        self.assertEqual(app_store.chat("save", self.document)[0], 409)
        self.assertEqual(app_store.save_state("sites", {}, 1), 2)
        with self.assertRaises(app_store.Conflict):
            app_store.save_state("sites", {}, 1)
        self.assertEqual(app_store.state("sites", None), ({}, 2))

    def request(self, path, post=None):
        with closing(HTTPConnection(*self.httpd.server_address, timeout=8)) as client:
            headers = {"Origin": f"http://127.0.0.1:{self.httpd.server_port}", "X-Trending-Agent": "1",
                       "Content-Type": "application/json"}
            client.request("POST" if post else "GET", path, json.dumps(post) if post else None, headers)
            response = client.getresponse()
            return response.status, response.read()

    def test_http_endpoints_without_source_files(self):
        migrate(self.root)
        self.httpd = create_server(0, self.root / "empty/data", self.root / "empty/dist")
        self.addCleanup(self.httpd.server_close)
        threading.Thread(target=self.httpd.serve_forever, args=(0.03,), daemon=True).start()
        self.addCleanup(self.httpd.shutdown)
        for path in ("health", "trends", "dates", "tags", "snapshot", "history?repo=sample/project"):
            status, data = self.request("/api/" + path)
            self.assertEqual(status, 200, data)
        self.assertEqual(json.loads(self.request("/sites.json")[1])["sample/project"], "https://example.com")
        self.assertEqual(json.loads(self.request("/api/personal")[1])["revision"], 0)
        patch_data = {"revision": 0, "favorites": snapshot()["lists"]["daily"]}
        self.assertEqual(self.request("/api/personal", patch_data)[0], 200)
        self.assertEqual(self.request("/api/personal", patch_data)[0], 409)
        self.assertEqual(json.loads(self.request("/api/personal")[1])["favorites"], patch_data["favorites"])
        self.assertEqual(self.request("/api/tags", {"action": "create", "name": "更新测试"})[0], 200)
        self.assertIn("更新测试", app_store.state("tags", None)[0]["tags"])
        check = {"sources": [{"id": 1, "day": snapshot()["date"], "period": "daily"}]}
        code, payload = self.request("/api/agent/check", check)
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(payload.splitlines()[-1]), {"type": "exit", "code": 0})
        self.assertFalse((self.root / "empty").exists())
