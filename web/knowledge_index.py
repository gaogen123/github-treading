"""Application-side ingestion and retrieval. Documents and vectors live on PostgreSQL."""
import hashlib
import json
import math
import re
import threading
from datetime import timezone

import remote_db
import knowledge_structure as structure
from knowledge_structure import _segments  # Compatibility for legacy splitter callers.


MODEL = "e5-small/614241f622f53c4eeff9890bdc4f31cfecc418b3"
DIMENSIONS = 384
_local = threading.local()


def last_warning():
    """Status of this thread's last search, without including private query text."""
    return getattr(_local, "warning", "")


def schema():
    # The administrator installs the vector extension before granting the app access.
    with remote_db.connect() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS kb_documents (
            repo text NOT NULL, kind text NOT NULL, url text NOT NULL,
            body text NOT NULL, digest text NOT NULL, updated_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY(repo,kind))""")
        db.execute("""CREATE TABLE IF NOT EXISTS kb_chunks (
            repo text NOT NULL, kind text NOT NULL, part integer NOT NULL,
            digest text NOT NULL, body text NOT NULL, embedding vector(384), model text,
            attempted_at timestamptz, PRIMARY KEY(repo,kind,digest),
            FOREIGN KEY(repo,kind) REFERENCES kb_documents(repo,kind) ON DELETE CASCADE)""")
        db.execute("""CREATE INDEX IF NOT EXISTS kb_chunks_words ON kb_chunks
            USING gin (to_tsvector('simple'::regconfig,body))""")
        db.execute("""CREATE INDEX IF NOT EXISTS kb_chunks_pending ON kb_chunks
            (attempted_at NULLS FIRST,part,repo,kind) WHERE embedding IS NULL""")
        # Keep pending leases on the partial index, including after a model upgrade.
        db.execute("""UPDATE kb_chunks SET embedding=NULL,model=NULL,attempted_at=NULL
                    WHERE embedding IS NOT NULL AND model IS DISTINCT FROM %s""", (MODEL,))
        # Even ADD COLUMN IF NOT EXISTS needs an exclusive lock. Avoid it on
        # normal restarts, especially while background indexing is active.
        migrated = db.execute("""SELECT count(*)=6 FROM pg_attribute WHERE NOT attisdropped AND (
            (attrelid='kb_documents'::regclass AND attname IN ('summary','structure_version','structure_digest'))
            OR (attrelid='kb_chunks'::regclass AND attname IN ('section','section_summary','block_type')))""").fetchone()[0]
        if not migrated:
            db.execute("""ALTER TABLE kb_documents
                ADD COLUMN IF NOT EXISTS summary text NOT NULL DEFAULT '',
                ADD COLUMN IF NOT EXISTS structure_version integer NOT NULL DEFAULT 0,
                ADD COLUMN IF NOT EXISTS structure_digest text""")
            db.execute("""ALTER TABLE kb_chunks
                ADD COLUMN IF NOT EXISTS section text NOT NULL DEFAULT '',
                ADD COLUMN IF NOT EXISTS section_summary text NOT NULL DEFAULT '',
                ADD COLUMN IF NOT EXISTS block_type text NOT NULL DEFAULT 'text'""")
        db.execute("""CREATE TABLE IF NOT EXISTS kb_project_summaries (
            repo text PRIMARY KEY, summary text NOT NULL,
            updated_at timestamptz NOT NULL DEFAULT now())""")
        if not db.execute("""SELECT count(*)=2 FROM pg_attribute WHERE NOT attisdropped
                AND attrelid='kb_documents'::regclass AND attname IN ('revision','pinned')""").fetchone()[0]:
            db.execute("""ALTER TABLE kb_documents
                ADD COLUMN IF NOT EXISTS revision bigint NOT NULL DEFAULT 1,
                ADD COLUMN IF NOT EXISTS pinned boolean NOT NULL DEFAULT false""")
        db.execute("""CREATE TABLE IF NOT EXISTS kb_document_versions (
            repo text NOT NULL, kind text NOT NULL, revision bigint NOT NULL,
            body text NOT NULL, url text NOT NULL, updated_at timestamptz NOT NULL,
            restored_from bigint, PRIMARY KEY(repo,kind,revision))""")
        # Preserve exactly the first known edition, including URLs and original collection times.
        db.execute("""INSERT INTO kb_document_versions(repo,kind,revision,body,url,updated_at)
            SELECT d.repo,d.kind,d.revision,d.body,d.url,d.updated_at FROM kb_documents d
            WHERE NOT EXISTS (SELECT 1 FROM kb_document_versions v WHERE
                (v.repo,v.kind,v.revision)=(d.repo,d.kind,d.revision))
            ON CONFLICT DO NOTHING""")


def _digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def upsert(repo, documents):
    return upsert_many([(repo, documents)])


def record_versions(db, keys, restored_from=None):
    db.execute("""INSERT INTO kb_document_versions(repo,kind,revision,body,url,updated_at,restored_from)
        SELECT d.repo,d.kind,d.revision,d.body,d.url,d.updated_at,%s
        FROM kb_documents d JOIN unnest(%s::text[],%s::text[]) AS k(repo,kind) USING(repo,kind)""",
        (restored_from, [k[0] for k in keys], [k[1] for k in keys]))


def upsert_many(items):
    """Replace changed documents atomically, retaining vectors of unchanged paragraphs."""
    docs = {}
    for repo, documents in items:
        repo = repo.lower()
        for doc in documents:
            body = (doc.get("text") or "").replace("\0", "").strip()
            if not body:
                continue  # A failed refresh must not delete the previous evidence.
            kind = doc["kind"]
            docs[repo, kind] = dict(repo=repo, kind=kind, body=body, url=doc["url"], digest=_digest(body))
    if not docs:
        return 0
    with remote_db.connect() as db:
        # Sorting lock acquisition also makes concurrent foreground/background
        # refreshes of overlapping project batches safe.
        changed = db.execute("""
            INSERT INTO kb_documents AS d(repo,kind,body,url,digest)
            SELECT repo,kind,body,url,digest FROM jsonb_to_recordset(%s::jsonb)
              AS x(repo text,kind text,body text,url text,digest text)
            ORDER BY repo,kind
            ON CONFLICT(repo,kind) DO UPDATE SET
                body=excluded.body, url=excluded.url, digest=excluded.digest, updated_at=clock_timestamp(),
                revision=d.revision+1
            WHERE NOT d.pinned AND (d.digest<>excluded.digest OR d.url<>excluded.url
               OR d.structure_version<>%s OR d.structure_digest IS DISTINCT FROM d.digest)
            RETURNING repo,kind""", (_json(list(docs.values())), structure.VERSION)).fetchall()
        if not changed:
            return 0
        record_versions(db, changed)
        _replace(db, [(repo, kind, docs[repo, kind]["body"]) for repo, kind in changed])
    return len(changed)


def reindex_batch(limit=24):
    """Commit one resumable batch. Do not change the source's original collection date."""
    with remote_db.connect() as db:
        rows = db.execute("""SELECT repo,kind,body FROM kb_documents
            WHERE structure_version<>%s OR structure_digest IS DISTINCT FROM digest
            ORDER BY repo,kind LIMIT %s FOR UPDATE SKIP LOCKED""",
            (structure.VERSION, max(1, min(200, int(limit))))).fetchall()
        if rows:
            _replace(db, rows)
        return len(rows)


def _replace(db, documents):
    """The caller holds document locks. All three summary levels commit together."""
    chunks, summaries = [], []
    for repo, kind, text in documents:
        summary, parts = structure.document(text)
        summaries.append(dict(repo=repo, kind=kind, summary=summary))
        seen = set()
        for part, item in enumerate(parts):
            digest = _digest(item["body"])
            # Repeated commands may belong to distinct sections. Retain the
            # original body digest on first occurrence to reuse existing vectors.
            if digest in seen:
                digest = _digest(item["body"] + "\0" + item["section"])
            if digest in seen:
                continue
            seen.add(digest)
            chunks.append(dict(repo=repo, kind=kind, part=part, digest=digest, **item))
    db.execute("""UPDATE kb_documents d SET summary=x.summary,structure_version=%s,
            structure_digest=d.digest
        FROM jsonb_to_recordset(%s::jsonb) x(repo text,kind text,summary text)
        WHERE (d.repo,d.kind)=(x.repo,x.kind)""", (structure.VERSION, _json(summaries)))
    db.execute("""
        WITH incoming AS MATERIALIZED (
            SELECT * FROM jsonb_to_recordset(%s::jsonb)
            AS x(repo text,kind text,part integer,body text,digest text,
                 section text,section_summary text,block_type text)
        ), obsolete AS (
            DELETE FROM kb_chunks c
            WHERE (c.repo,c.kind) IN (SELECT repo,kind FROM incoming)
              AND NOT EXISTS (SELECT 1 FROM incoming i WHERE i.repo=c.repo
                  AND i.kind=c.kind AND i.digest=c.digest)
        )
        INSERT INTO kb_chunks AS c(repo,kind,part,body,digest,section,section_summary,block_type)
        SELECT repo,kind,part,body,digest,section,section_summary,block_type FROM incoming
        ON CONFLICT(repo,kind,digest) DO UPDATE SET part=excluded.part,
            section=excluded.section, section_summary=excluded.section_summary,
            block_type=excluded.block_type
        WHERE (c.part,c.section,c.section_summary,c.block_type) IS DISTINCT FROM
              (excluded.part,excluded.section,excluded.section_summary,excluded.block_type)""",
        (_json(chunks),))
    repos = sorted({repo for repo, _, _ in documents})
    # Different workers may update separate documents of the same repo.
    # Serialize project rollups before reading the committed document summaries.
    db.execute("""SELECT pg_advisory_xact_lock(hashtext(repo),18764)
        FROM (SELECT unnest(%s::text[]) AS repo ORDER BY repo) ordered""", (repos,))
    grouped = {repo: {} for repo in repos}
    for repo, kind, summary in db.execute("""SELECT repo,kind,summary FROM kb_documents
            WHERE repo=ANY(%s::text[])""", (repos,)).fetchall():
        grouped[repo][kind] = summary
    projects = [dict(repo=repo, summary=structure.project(values)) for repo, values in grouped.items()]
    db.execute("""INSERT INTO kb_project_summaries AS p(repo,summary)
        SELECT repo,summary FROM jsonb_to_recordset(%s::jsonb) x(repo text,summary text)
        ON CONFLICT(repo) DO UPDATE SET summary=excluded.summary,updated_at=clock_timestamp()
        WHERE p.summary<>excluded.summary""", (_json(projects),))


def _vectors(texts, *, query):
    data = remote_db.inference(texts, query=query)
    vectors = data.get("vectors")
    if (data.get("model") != MODEL or data.get("dimensions") != DIMENSIONS
            or not isinstance(vectors, list) or len(vectors) != len(texts)):
        raise ValueError("远程向量模型版本、维度或批量数量不匹配。")
    for vector in vectors:
        if (not isinstance(vector, list) or len(vector) != DIMENSIONS or not any(vector)
                or any(type(x) not in (float, int) or not math.isfinite(x) for x in vector)):
            raise ValueError("无效向量。")
    return vectors


def embed_batch(limit=4):
    """Lease work briefly. Never hold a connection while the CPU model runs."""
    limit = max(1, min(int(limit), 16))
    with remote_db.connect() as db:
        batch = db.execute("""
            WITH work AS (
                SELECT repo,kind,digest FROM kb_chunks
                WHERE embedding IS NULL
                  AND (attempted_at IS NULL OR attempted_at < now()-interval '60 seconds')
                ORDER BY attempted_at NULLS FIRST,part,repo,kind
                LIMIT %s FOR UPDATE SKIP LOCKED
            )
            UPDATE kb_chunks c SET attempted_at=clock_timestamp()
            FROM work w WHERE (c.repo,c.kind,c.digest)=(w.repo,w.kind,w.digest)
            RETURNING c.repo,c.kind,c.digest,c.body""", (limit,)).fetchall()
    if not batch:
        return 0
    vectors = _vectors([row[3] for row in batch], query=False)
    rows = [dict(repo=repo, kind=kind, digest=digest, vec=_json(vector))
            for (repo, kind, digest, _), vector in zip(batch, vectors)]
    with remote_db.connect() as db:
        # A document can have been replaced in the meantime. Never attach a
        # vector to different content, even when its part number is the same.
        result = db.execute("""
            UPDATE kb_chunks c SET embedding=i.vec::vector, model=%s, attempted_at=NULL
            FROM jsonb_to_recordset(%s::jsonb) AS i(repo text,kind text,digest text,vec text)
            WHERE (c.repo,c.kind,c.digest)=(i.repo,i.kind,i.digest)""", (MODEL, _json(rows)))
        return result.rowcount


# Expand domain terms only for lexical retrieval. Keep the user's original
# wording for the semantic query, and return verbatim document text as evidence.
_GLOSSARY = {
    "追溯": ("lineage", "provenance"), "血缘": ("lineage",),
    "字段": ("column", "field"), "数据仓库": ("data warehouse",),
    "数据库": ("database",), "数据库迁移": ("migration",),
    "数据治理": ("data governance",), "元数据": ("metadata",),
    "向量": ("vector",), "语义检索": ("semantic search",),
    "知识库": ("knowledge base",), "智能体": ("agent",),
    "图像": ("image",), "语音": ("speech", "audio"),
    "机器人": ("robot",), "自动化": ("automation",),
    "监控": ("monitoring",), "安全": ("security",),
    "金融": ("finance", "financial"), "量化交易": ("algorithmic trading",),
}


def _terms(text):
    # Literal substring fallback is essential for two-character Chinese words
    # and language names like C++ that the full-text parser can discard.
    words = re.findall(r"[a-z0-9][a-z0-9_+#.-]*|[\u3400-\u9fff]+", text.lower())
    tokens = [term for label, links in _GLOSSARY.items() if label in text for term in links]
    for word in words:
        tokens.append(word)
        if word[0] >= "\u3400" and len(word) > 3:
            tokens.extend(word[i:i+2] for i in range(len(word)-1))
    return list(dict.fromkeys(tokens))[:18]


_SEARCH = """
    WITH params AS (
        SELECT %s::text AS phrase, %s::jsonb AS terms, %s::vector AS v
    ), scope AS (
        SELECT * FROM jsonb_array_elements_text(%s::jsonb) WITH ORDINALITY AS s(slug,ord)
    ), matches AS MATERIALIZED (
        SELECT repo,kind,digest FROM kb_chunks
        WHERE to_tsvector('simple',body) @@ plainto_tsquery('simple',(SELECT phrase FROM params))
    ), corpus AS MATERIALIZED (
        SELECT c.repo,c.kind,c.part,c.digest,s.ord,lower(c.body) AS normalized,
               m.repo IS NOT NULL AS matched,
               CASE WHEN c.model=%s AND p.v IS NOT NULL
                    THEN 1-(c.embedding <=> p.v) END AS similarity
        FROM kb_chunks c JOIN scope s ON c.repo=s.slug CROSS JOIN params p
        LEFT JOIN matches m ON (m.repo,m.kind,m.digest)=(c.repo,c.kind,c.digest)
    ), scores AS MATERIALIZED (
        SELECT c.repo,c.kind,c.part,c.digest,c.ord,c.similarity,
            CASE WHEN p.phrase='' THEN 0
                 ELSE (CASE WHEN c.repo=p.phrase THEN 20
                            WHEN strpos(c.repo,p.phrase)>0 THEN 7
                            WHEN strpos(normalized,p.phrase)>0 THEN 5 ELSE 0 END)
                    + (CASE WHEN matched THEN 2 ELSE 0 END)
                    + (SELECT count(*) FROM jsonb_array_elements_text(p.terms) t(token)
                       WHERE strpos(normalized,t.token)>0 OR strpos(c.repo,t.token)>0)
            END AS lexical
        FROM corpus c CROSS JOIN params p
    ), ranked AS (
        SELECT *, lexical + greatest(0, (similarity-0.70)*14) AS score
        FROM scores WHERE lexical>0 OR similarity>=0.76 OR %s
    ), best AS (
        SELECT DISTINCT ON (repo) repo,kind,digest,ord,score
        FROM ranked ORDER BY repo,score DESC,part,kind,digest
    )
    SELECT b.repo,b.kind,d.url,c.body,d.updated_at FROM best b
    JOIN kb_chunks c ON (b.repo,b.kind,b.digest)=(c.repo,c.kind,c.digest)
    JOIN kb_documents d ON d.repo=b.repo AND d.kind=b.kind
    ORDER BY b.score DESC,b.ord LIMIT %s
"""


def search(query, repos, limit=8):
    """The caller supplies the exact allowed set. An empty scope never widens."""
    _local.warning = ""
    allowed = list(dict.fromkeys(r.lower() for r in repos))
    if not allowed or limit <= 0:
        return []
    query = (query or "").replace("\0", "").strip()[:440]
    vector = None
    if query:
        try:
            vector = _json(_vectors([query], query=True)[0])
        except Exception:
            _local.warning = "向量服务暂不可用，本次仅按关键词和项目名检索。"
    with remote_db.connect() as db:
        rows = db.execute(_SEARCH, (query.lower(), _json(_terms(query)), vector,
                                   _json(allowed), MODEL, not query, min(limit, 100))).fetchall()
    return [dict(repo=repo, kind=kind, url=url, text=body,
                 updatedAt=stamp.astimezone(timezone.utc).isoformat(timespec="seconds"))
            for repo, kind, url, body, stamp in rows]
