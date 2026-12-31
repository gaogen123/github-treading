"""Import a stopped or snapshotted installation into the configured app DB.

Run with the migration account: python web/migrate_store.py --root <backup>
Repeat with --verify-only for a read-only comparison. All writes are insert-only.
Browser-only data is imported by the original origin at first use, independently.
"""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3

import app_store as store
from chat_store import _valid_chat


def read_source(root):
    snapshots = []
    for path in sorted((root / "data").glob("????-??-??.json")):
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"Unexpected file {path.name}")
        snapshots.append(store.snapshot_record(path.stem, path.read_bytes()))
    if not snapshots:
        raise ValueError("No archive snapshots found")
    documents = {}
    for name, rel in [("tags", "tags/projects.json"), ("sites", "web/dist/sites.json")]:
        path = root / rel
        if path.is_file():
            doc = json.loads(path.read_bytes())
            if not isinstance(doc, dict) or (name == "tags" and
                    (not isinstance(doc.get("tags"), list) or not isinstance(doc.get("assignments"), dict))):
                raise ValueError(f"Invalid {name}")
            documents[name] = doc

    path = root / "chat" / "conversations.sqlite3"
    chats = []
    if path.is_file():
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            for key, title, stamp, rev, count, archived, payload in db.execute(
                    "SELECT id,title,updated_at,revision,branch_count,archived,document FROM chats"):
                doc = json.loads(payload)
                if not _valid_chat(doc) or (key, title, stamp, rev, count, archived) != (
                        doc["id"], doc["title"], doc["updatedAt"], doc["revision"],
                        len(doc["branches"]), doc["archived"]):
                    raise ValueError("Source chat document or branch metadata is invalid")
                chats.append((key, title, stamp, rev, count, bool(archived), store.encode(doc)))
    return snapshots, documents, chats


def verify(db, snapshots, documents, chats):
    expected = {s["day"]: s["raw"] for s in snapshots}
    raw = dict(db.execute("SELECT day,raw FROM app_snapshots ORDER BY day").fetchall())
    if any(raw.get(k) != v for k, v in expected.items()):
        raise ValueError("Archive verification failed, refusing to overwrite newer data")
    # Compare every row in the derived index, not just a per-day count.
    expected_rows = {}
    for day, payload in expected.items():
        lists = json.loads(payload)["lists"]
        for period in ("daily", "weekly", "monthly"):
            for rank, row in enumerate(lists[period], 1):
                expected_rows[day, period, rank] = (row["repo"].lower(), row.get("stars_total"), row.get("stars_period"))
    rows = db.execute("""SELECT day,period,rank,repo_key,stars_total,stars_period
                         FROM app_appearances ORDER BY day,period,rank""").fetchall()
    if expected_rows != {(d, p, r): (k, total, gain) for d, p, r, k, total, gain in rows if d in expected}:
        raise ValueError("Rank or Star verification failed")
    states = dict(db.execute("SELECT name,document FROM app_state WHERE name IN ('tags','sites')").fetchall())
    for name, doc in documents.items():
        if name not in states or json.loads(states[name]) != doc:
            raise ValueError(f"Verification failed for {name}, refusing to overwrite newer data")
    actual = db.execute("""SELECT id,title,updated_at,revision,branch_count,archived,document
                           FROM app_chats WHERE owner_id=current_user""").fetchall()
    indexed = {row[0]: tuple(row) for row in actual}
    if any(indexed.get(row[0]) != row for row in chats):
        raise ValueError("Chat or branch verification failed, refusing to overwrite newer data")
    tag_doc = documents.get("tags", {})
    return {
        "days": len(snapshots), "rows": len(expected_rows),
        "projects": len({v[0] for v in expected_rows.values()}),
        "tags": len(tag_doc.get("tags", [])), "tagged": len(tag_doc.get("assignments", {})),
        "manual": sum(bool(t.get("manual")) for t in tag_doc.get("assignments", {}).values()),
        "sites": len(documents.get("sites", {})), "chats": len(chats),
        "branches": sum(c[4] for c in chats),
        "browserImport": "separate", "verified": True,
    }


def migrate(root, verify_only=False):
    if not store.enabled():
        raise RuntimeError("Remote mode is not configured")
    snapshots, documents, chats = read_source(root)
    if not verify_only:
        store.schema()
    with store.connect() as db:
        if not verify_only:
            for i in range(0, len(snapshots), 10):
                store.write_snapshots(db, snapshots[i:i + 10])
            for name, doc in documents.items():
                db.execute("""INSERT INTO app_state(name,document) VALUES (%s,%s)
                    ON CONFLICT(name) DO NOTHING""", (name, store.encode(doc)))
            for chat in chats:
                db.execute("""INSERT INTO app_chats
                    (id,title,updated_at,revision,branch_count,archived,document)
                    VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(owner_id,id) DO NOTHING""", chat)
        return verify(db, snapshots, documents, chats)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--verify-only", action="store_true")
    options = parser.parse_args()
    print(json.dumps(migrate(options.root, options.verify_only), ensure_ascii=False))
