"""PostgreSQL storage used by the local Web server and its scheduled jobs.

The original JSON documents are kept intact. Derived rank rows are replaced in
the same transaction as a changed snapshot. Only process-memory caches exist on
the client, and a remote version is checked before serving a cached document.
"""
import hashlib
import json
import re
import threading
from datetime import date

from remote_db import connect, enabled


class StorageError(RuntimeError):
    """Never expose connection information or failed SQL to the browser."""


class Conflict(RuntimeError):
    pass


DDL = (
    """CREATE TABLE IF NOT EXISTS app_snapshots (
        day text PRIMARY KEY, raw text NOT NULL, digest text NOT NULL,
        revision bigint NOT NULL DEFAULT 1)""",
    """CREATE TABLE IF NOT EXISTS app_appearances (
        day text REFERENCES app_snapshots(day) ON DELETE CASCADE,
        period text NOT NULL, rank integer NOT NULL, repo_key text NOT NULL,
        stars_total bigint, stars_period bigint, item jsonb NOT NULL,
        PRIMARY KEY(day,period,rank), UNIQUE(day,period,repo_key))""",
    """CREATE INDEX IF NOT EXISTS app_repo_history ON app_appearances(repo_key,day)""",
    """CREATE TABLE IF NOT EXISTS app_state (
        name text PRIMARY KEY, document text NOT NULL, revision bigint NOT NULL DEFAULT 1)""",
    """CREATE OR REPLACE VIEW app_project_tags AS
       SELECT a.key AS repo_key, a.value AS entry FROM app_state s,
       LATERAL jsonb_each(s.document::jsonb -> 'assignments') a WHERE s.name = 'tags'""",
    """CREATE TABLE IF NOT EXISTS app_chats (
        owner_id text NOT NULL DEFAULT current_user, id text NOT NULL, title text NOT NULL,
        updated_at bigint NOT NULL, revision bigint NOT NULL, branch_count integer NOT NULL,
        archived boolean NOT NULL, document text NOT NULL, PRIMARY KEY(owner_id,id))""",
    """CREATE INDEX IF NOT EXISTS app_chat_history ON app_chats(owner_id,updated_at DESC)""",
    """CREATE TABLE IF NOT EXISTS app_personal (
        owner_id text PRIMARY KEY DEFAULT current_user, document text NOT NULL,
        revision bigint NOT NULL DEFAULT 1)""",
)


def schema():
    if not enabled():
        raise StorageError("远程数据库尚未启用。")
    with connect() as db:
        for sql in DDL:
            db.execute(sql)


def encode(document):
    return json.dumps(document, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def snapshot_record(day, raw):
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8-sig")
    doc = json.loads(raw)
    if date.fromisoformat(day).isoformat() != day or doc["date"] != day:
        raise ValueError("Snapshot date mismatch")
    for period in ("daily", "weekly", "monthly"):
        rows = doc["lists"][period]
        if not isinstance(rows, list) or not rows:
            raise ValueError("Incomplete snapshot")
        repos = [r["repo"].lower() for r in rows]
        if any(not REPO.fullmatch(r) for r in repos) or len(set(repos)) != len(repos):
            raise ValueError(f"Invalid or duplicate entry on {day} {period}")
    return dict(day=day, raw=raw, digest=hashlib.sha256(raw.encode()).hexdigest())


def write_snapshots(db, records, *, replace=False):
    """One round trip per operation per batch. Migration never replaces newer data."""
    if not records:
        return 0
    conflict = """DO UPDATE SET raw=EXCLUDED.raw, digest=EXCLUDED.digest,
                 revision=app_snapshots.revision+1
                 WHERE app_snapshots.digest<>EXCLUDED.digest""" if replace else "DO NOTHING"
    changed = db.execute("""
        INSERT INTO app_snapshots(day,raw,digest)
        SELECT day,raw,digest FROM jsonb_to_recordset(%s::jsonb) AS x(day text,raw text,digest text)
        ON CONFLICT(day) """ + conflict + " RETURNING day", (encode(records),)).fetchall()
    if not changed:
        return 0
    days = (encode([r[0] for r in changed]),)
    if replace:
        db.execute("DELETE FROM app_appearances WHERE day IN (SELECT jsonb_array_elements_text(%s::jsonb))", days)
    db.execute("""
        INSERT INTO app_appearances(day,period,rank,repo_key,stars_total,stars_period,item)
        SELECT s.day, p.key, r.ord::integer, lower(r.item->>'repo'),
               (r.item->>'stars_total')::bigint, (r.item->>'stars_period')::bigint, r.item
        FROM app_snapshots s,
             LATERAL jsonb_each(s.raw::jsonb->'lists') p,
             LATERAL jsonb_array_elements(p.value) WITH ORDINALITY r(item,ord)
        WHERE s.day IN (SELECT jsonb_array_elements_text(%s::jsonb))
          AND p.key IN ('daily','weekly','monthly')""", days)
    return len(changed)


def save_snapshot(day, raw):
    record = snapshot_record(day, raw)
    with connect() as db:
        return write_snapshots(db, [record], replace=True)


_snapshot_lock = threading.Lock()
_snapshots = {}


def snapshot_rows():
    """Return day -> (digest, raw, parsed) in ascending day order."""
    global _snapshots
    with _snapshot_lock:
        versions = {key: row[0] for key, row in _snapshots.items()}
        try:
            with connect() as db:
                rows = db.execute("""
                    SELECT day,digest,CASE WHEN cached.data->>day=digest THEN NULL ELSE raw END
                    FROM app_snapshots CROSS JOIN (SELECT %s::jsonb AS data) cached
                    ORDER BY day""", (encode(versions),)).fetchall()
            _snapshots = {day: (_snapshots[day] if raw is None else (digest, raw, json.loads(raw)))
                          for day, digest, raw in rows}
            return _snapshots
        except Exception as exc:
            raise StorageError("远程榜单暂不可用。") from exc


def all_snapshots():
    return {d: item[2] for d, item in snapshot_rows().items()}


def state(name, default):
    try:
        with connect() as db:
            row = db.execute("SELECT document,revision FROM app_state WHERE name=%s", (name,)).fetchone()
        return (json.loads(row[0]), row[1]) if row else (default, 0)
    except Exception as exc:
        raise StorageError("无法读取远程项目资料。") from exc


def save_state(name, document, revision):
    try:
        with connect() as db:
            if revision:
                row = db.execute("""UPDATE app_state SET document=%s,revision=revision+1
                    WHERE name=%s AND revision=%s RETURNING revision""",
                                 (encode(document), name, revision)).fetchone()
            else:
                row = db.execute("""INSERT INTO app_state(name,document) VALUES (%s,%s)
                    ON CONFLICT(name) DO NOTHING RETURNING revision""", (name, encode(document))).fetchone()
    except Exception as exc:
        raise StorageError("远程项目资料未保存。") from exc
    if not row:
        raise Conflict("项目资料发生变化，请刷新后重试。")
    return row[0]


def chat(action, body):
    """Keep branch documents intact; serialize per-owner saves including new chats."""
    try:
        # Scope is part of the original snapshot. Missing means a legacy/global
        # chat. Enforce it on writes too, even with a correct optimistic revision.
        scope = body.get("diyId")
        with connect() as db:
            if action == "list":
                rows = db.execute("""SELECT id,title,updated_at,revision,branch_count,archived
                    FROM app_chats WHERE owner_id=current_user
                    AND (document::json->>'diyId') IS NOT DISTINCT FROM %s
                    ORDER BY updated_at DESC""",(scope,)).fetchall()
                return 200, {"chats": [
                    dict(id=i, title=t, updatedAt=u, revision=v, branchCount=n, archived=a)
                    for i, t, u, v, n, a in rows]}
            if action == "read":
                row = db.execute("""SELECT document FROM app_chats WHERE owner_id=current_user AND id=%s
                                 AND (document::json->>'diyId') IS NOT DISTINCT FROM %s""",
                                 (body["id"],scope)).fetchone()
                return (200, row[0].encode()) if row else (404, {"error": "未找到该对话。"})
            db.execute("SELECT pg_advisory_xact_lock(hashtext(current_user), 18763)")
            rev, stamp = db.execute("""
                SELECT COALESCE(MAX(revision) FILTER (WHERE id=%s),0),
                       GREATEST(COALESCE(MAX(updated_at),0)+1,
                                floor(extract(epoch FROM clock_timestamp())*1000)::bigint)
                FROM app_chats WHERE owner_id=current_user""", (body["id"],)).fetchone()
            if body["revision"] != rev:
                return 409, {"error": "此对话已在其他页面更新，请重新加载后再试。"}
            result = {"revision": rev + 1, "updatedAt": stamp}
            changed = db.execute("""INSERT INTO app_chats
                (id,title,updated_at,revision,branch_count,archived,document)
                VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(owner_id,id) DO UPDATE SET
                title=EXCLUDED.title,updated_at=EXCLUDED.updated_at,revision=EXCLUDED.revision,
                branch_count=EXCLUDED.branch_count,archived=EXCLUDED.archived,document=EXCLUDED.document
                WHERE (app_chats.document::json->>'diyId') IS NOT DISTINCT FROM %s""",
                       (body["id"], body["title"], stamp, rev + 1, len(body["branches"]),
                        body["archived"], encode({**body, **result}),scope))
            if not changed.rowcount:
                return 409, {"error": "不能更改对话所属的项目。"}
            return 200, result
    except Exception as exc:
        raise StorageError("远程对话存储暂不可用，修改未确认。") from exc


REPO = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9-]{0,39}/[a-zA-Z0-9_.-]{1,100}")
UUID = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")


def _validate(body):
    if set(body) - {"favorites", "lastChat", "model", "revision", "import"}:
        raise ValueError
    if type(body.get("revision")) is not int or type(body.get("import", False)) is not bool:
        raise ValueError
    latest, model = body.get("lastChat"), body.get("model")
    if latest not in (None, "") and not (isinstance(latest, str) and UUID.fullmatch(latest)):
        raise ValueError
    if model is not None and (not isinstance(model, dict) or set(model) != {"model", "effort", "speed"}
                              or any(not isinstance(s, str) or len(s) > 200 for s in model.values())):
        raise ValueError
    favorites = body.get("favorites", [])
    if not isinstance(favorites, list) or len(favorites) > 10000:
        raise ValueError
    for f in favorites:
        if not isinstance(f, dict) or not isinstance(f.get("repo"), str) or not REPO.fullmatch(f["repo"]):
            raise ValueError
        if any(f.get(k) is not None and not isinstance(f[k], str) for k in ("description", "language")):
            raise ValueError
        if any(f.get(k) is not None and type(f[k]) is not int for k in ("stars_total", "stars_period", "forks_total")):
            raise ValueError
        if not isinstance(f.get("built_by", []), list) or any(not isinstance(s, str) for s in f.get("built_by", [])):
            raise ValueError


def merge_personal(existing, patch):
    _validate(patch)
    updated = existing.copy()
    for key in ("model", "lastChat"):
        if key in patch and (not patch.get("import") or existing.get(key) is None):
            updated[key] = patch[key]
    if "favorites" in patch:
        by_repo = {}
        for favorite in (existing["favorites"] if patch.get("import") else []) + patch["favorites"]:
            by_repo.setdefault(favorite["repo"].lower(), favorite)
        updated["favorites"] = list(by_repo.values())
    return updated


def personal(body=None):
    if not enabled():
        return 200, {"enabled": False}
    try:
        with connect() as db:
            if body is not None:
                db.execute("SELECT pg_advisory_xact_lock(hashtext(current_user), 18764)")
            row = db.execute("SELECT document,revision FROM app_personal WHERE owner_id=current_user").fetchone()
            value, rev = (json.loads(row[0]), row[1]) if row else (dict(favorites=[], lastChat=None, model=None), 0)
            if body is not None:
                try:
                    updated = merge_personal(value, body)
                except (ValueError, RecursionError, TypeError):
                    return 400, {"error": "收藏或偏好数据无效。"}
                if body["revision"] != rev:
                    return 409, {"error": "收藏或偏好已更新，请重新加载。"}
                if updated != value or not row:
                    value, rev = updated, rev + 1
                    db.execute("""INSERT INTO app_personal(document,revision) VALUES(%s,%s)
                        ON CONFLICT(owner_id) DO UPDATE SET document=EXCLUDED.document,
                        revision=EXCLUDED.revision""", (encode(value), rev))
            return 200, {**value, "enabled": True, "revision": rev}
    except Exception as exc:
        raise StorageError("远程收藏和偏好暂不可用。") from exc
