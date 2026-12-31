"""Hybrid retrieval of published Wiki articles, isolated from the original document index."""
from collections import Counter
import logging
import math
import re

import knowledge_index as index
import knowledge_search
import remote_db
from retrieval_index import tokenize

log = logging.getLogger(__name__)
_VERSION = 1


def schema():
    with remote_db.connect() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS kb_wiki_search (
            kind text, key text, digest text, revision bigint NOT NULL, version integer NOT NULL,
            part integer NOT NULL, passage text NOT NULL, article boolean NOT NULL,
            aliases text[] NOT NULL, tf jsonb NOT NULL, dl integer NOT NULL,
            embedding vector(384), model text, attempted_at timestamptz,
            PRIMARY KEY(kind,key,digest),
            FOREIGN KEY(kind,key) REFERENCES kb_wiki(kind,key) ON DELETE CASCADE)""")
        db.execute("CREATE INDEX IF NOT EXISTS kb_wiki_search_words ON kb_wiki_search USING gin(tf)")
        db.execute("""CREATE INDEX IF NOT EXISTS kb_wiki_search_pending ON kb_wiki_search
            (attempted_at NULLS FIRST,part) WHERE embedding IS NULL""")
        db.execute("""UPDATE kb_wiki_search SET embedding=NULL,model=NULL,attempted_at=NULL
            WHERE embedding IS NOT NULL AND model IS DISTINCT FROM %s""", (index.MODEL,))


def _parts(kind,key,revision,title,summary,markdown,aliases):
    aliases = [a.strip().lower() for a in aliases if isinstance(a,str) and a.strip()] if isinstance(aliases,list) else []
    # Wiki citations are handles, not search terms. Keep the original text in the
    # excerpt so the user can still find its sources in this precise revision.
    article = bool((markdown or "").strip())
    body = (summary.strip()+"\n\n"+(markdown or "")).strip() or title
    seen = set()
    for part,passage in enumerate(index._segments(body)):
        digest = index._digest(title+"\n"+passage)
        if digest in seen:
            continue
        seen.add(digest)
        text = re.sub(r"\[S\d+\]"," ",passage)
        if not part:
            text = title+" "+" ".join(aliases)+" "+text
        tf = Counter(tokenize(text))
        yield dict(kind=kind,key=key,revision=revision,part=part,passage=passage,aliases=aliases if not part else [],
                   digest=digest,tf=tf,dl=max(1,sum(tf.values())),article=article)


def _index_pages(limit):
    with remote_db.connect() as db:
        pages = db.execute("""SELECT w.kind,w.key,w.revision,w.title,w.summary,
                v.content->>'markdown',v.content->'aliases'
            FROM kb_wiki w JOIN kb_wiki_versions v USING(kind,key,revision)
            WHERE w.active AND NOT EXISTS(SELECT 1 FROM kb_wiki_search s
                WHERE (s.kind,s.key,s.revision)=(w.kind,w.key,w.revision) AND s.version=%s)
            ORDER BY (coalesce(v.content->>'markdown','')<>'') DESC,w.popularity DESC,w.kind,w.key
            LIMIT %s FOR UPDATE OF w SKIP LOCKED""",(_VERSION,limit)).fetchall()
        if not pages:
            return 0
        parts = [part for page in pages for part in _parts(*page)]
        # The same passage can survive a revision, including a rollback. The
        # digest covers the exact model input, while positions and aliases can change.
        db.execute("""INSERT INTO kb_wiki_search(kind,key,digest,revision,version,part,passage,
                    article,aliases,tf,dl)
            SELECT kind,key,digest,revision,%s,part,passage,article,aliases,tf,dl
            FROM jsonb_to_recordset(%s::jsonb) x(kind text,key text,digest text,revision bigint,
                part int,passage text,article boolean,aliases text[],tf jsonb,dl int)
            ON CONFLICT(kind,key,digest) DO UPDATE SET revision=excluded.revision,version=excluded.version,
                part=excluded.part,article=excluded.article,aliases=excluded.aliases,tf=excluded.tf,dl=excluded.dl""",
            (_VERSION,index._json(parts)))
        db.execute("""DELETE FROM kb_wiki_search s USING
            jsonb_to_recordset(%s::jsonb) p(kind text,key text,revision bigint)
            WHERE s.kind=p.kind AND s.key=p.key AND (s.revision<>p.revision OR s.version<>%s)""",
            (index._json([dict(kind=k,key=p,revision=r) for k,p,r,*_ in pages]),_VERSION))
        return len(pages)


def batch(limit=16):
    """Index changed revisions first. A retryable lease protects remote inference."""
    n = _index_pages(max(1,min(128,int(limit))))
    if n:
        return n
    with remote_db.connect() as db:
        rows = db.execute("""WITH pending AS (
                SELECT s.kind,s.key,s.digest,w.title FROM kb_wiki_search s
                JOIN kb_wiki w USING(kind,key,revision)
                WHERE w.active AND s.version=%s AND s.embedding IS NULL
                    AND (s.attempted_at IS NULL OR s.attempted_at<now()-interval '60 seconds')
                ORDER BY s.attempted_at NULLS FIRST,s.article DESC,s.part,w.popularity DESC,s.kind,s.key
                LIMIT %s FOR UPDATE OF s SKIP LOCKED)
            UPDATE kb_wiki_search s SET attempted_at=clock_timestamp() FROM pending p
            WHERE (s.kind,s.key,s.digest)=(p.kind,p.key,p.digest)
            RETURNING s.kind,s.key,s.digest,p.title,s.passage""",(_VERSION,max(1,min(16,int(limit))))).fetchall()
    if not rows:
        return 0
    vectors = index._vectors([title+"\n"+passage for _,_,_,title,passage in rows],query=False)
    values = [dict(kind=k,key=p,digest=d,vec=index._json(v)) for (k,p,d,_,_),v in zip(rows,vectors)]
    with remote_db.connect() as db:
        return db.execute("""UPDATE kb_wiki_search s SET embedding=x.vec::vector,model=%s,attempted_at=NULL
            FROM jsonb_to_recordset(%s::jsonb) x(kind text,key text,digest text,vec text)
            WHERE (s.kind,s.key,s.digest)=(x.kind,x.key,x.digest)""",(index.MODEL,index._json(values))).rowcount


def stats():
    with remote_db.connect() as db:
        pages,vecs,chunks = db.execute("""SELECT count(*) FILTER(WHERE s.part=0),
            count(*) FILTER(WHERE s.embedding IS NOT NULL AND s.model=%s),count(*)
            FROM kb_wiki_search s JOIN kb_wiki w USING(kind,key,revision)
            WHERE w.active AND s.version=%s""",(index.MODEL,_VERSION)).fetchone()
    return dict(indexed=pages,vectors=vecs,chunks=chunks)


def indexed():
    return stats()["indexed"]


# Use one statement so a page revision change can never mix routes or snippets.
# Calculate IDF only among visible current passages. Pending pages use a literal
# scan until their index is ready; old text never survives a publish or rollback.
_SEARCH = """
WITH pages AS MATERIALIZED (
    SELECT w.kind,w.key,w.title,w.summary,w.revision,w.popularity FROM kb_wiki w
    JOIN kb_wiki_versions v USING(kind,key,revision)
    WHERE w.active AND (%(global)s OR (w.kind='project' AND w.key=ANY(%(scope)s::text[])
        AND CASE WHEN v.content ? 'refs' THEN
            CASE WHEN jsonb_typeof(v.content->'refs')='array' THEN NOT EXISTS (
                SELECT 1 FROM jsonb_array_elements(v.content->'refs') ref
                WHERE lower(ref->>'repo') IS DISTINCT FROM w.key
            ) ELSE false END
        ELSE true END))
), docs AS MATERIALIZED (
    SELECT s.kind,s.key,s.part,s.passage,s.dl,s.article,s.aliases,
        CASE WHEN s.model=%(model)s THEN s.embedding <=> %(vector)s::vector END AS distance
    FROM kb_wiki_search s JOIN pages USING(kind,key,revision) WHERE s.version=%(version)s
), stats AS (
    SELECT count(*) AS n,avg(dl)::float AS avgdl FROM docs
), hits AS (
    SELECT s.kind,s.key,s.part,s.dl,(s.tf->>t.term)::float AS tf,count(*) OVER(PARTITION BY t.term) AS df
    FROM unnest(%(terms)s::text[]) t(term) JOIN kb_wiki_search s ON s.tf ? t.term
    JOIN pages USING(kind,key,revision) WHERE s.version=%(version)s
), lexical AS (
    SELECT kind,key,part,sum(ln(1+(n-df+0.5)/(df+0.5))*tf*2.2/(tf+1.2*(0.25+0.75*dl/avgdl))) AS val
    FROM hits CROSS JOIN stats GROUP BY kind,key,part
), pending AS (
    SELECT p.kind,p.key,0 AS part,concat_ws(E'\n',p.summary,v.content->>'markdown') AS passage,
        coalesce(v.content->>'markdown','')<>'' AS article,
        ARRAY(SELECT lower(a) FROM jsonb_array_elements_text(
            CASE WHEN jsonb_typeof(v.content->'aliases')='array' THEN v.content->'aliases' ELSE '[]'::jsonb END) a) AS aliases
    FROM pages p JOIN kb_wiki_versions v USING(kind,key,revision)
    WHERE NOT EXISTS(SELECT 1 FROM docs d WHERE d.kind=p.kind AND d.key=p.key AND d.part=0)
), texts AS (
    SELECT kind,key,part,passage,article,aliases FROM docs UNION ALL SELECT * FROM pending
), scores AS (
    SELECT kind,key,part,'bm25' AS channel,val FROM lexical
    UNION ALL SELECT kind,key,part,'vector',1-distance FROM docs WHERE distance<0.29
    UNION ALL SELECT x.kind,x.key,x.part,'literal',
        CASE WHEN x.part=0 AND (lower(p.title)=%(q)s OR lower(p.key)=%(q)s OR %(q)s=ANY(x.aliases)) THEN 4
             WHEN x.part=0 AND strpos(lower(p.title),%(q)s)>0 THEN 3
             WHEN strpos(lower(x.passage),%(q)s)>0 THEN 2 ELSE 0 END
        FROM texts x JOIN pages p USING(kind,key)
    UNION ALL SELECT kind,key,part,'fallback',
        (SELECT count(*) FROM unnest(%(terms)s::text[]) t WHERE strpos(lower(passage),t)>0)
        FROM pending
), best AS (
    SELECT DISTINCT ON(channel,kind,key) * FROM scores WHERE val>0
    ORDER BY channel,kind,key,val DESC,part
), ranked AS (
    SELECT *,row_number() OVER(PARTITION BY channel ORDER BY val DESC,kind,key) AS pos FROM best
)
SELECT r.channel,r.pos,r.val,p.kind,p.key,p.title,p.summary,p.revision,x.article,
    substring(x.passage FROM greatest(1,strpos(lower(x.passage),%(q)s)-110) FOR 440)
FROM ranked r JOIN pages p USING(kind,key) JOIN texts x USING(kind,key,part)
WHERE r.pos<=60 ORDER BY r.channel,r.pos
"""


def _fuse(rows,phrase,limit):
    weights = {"bm25":1.15,"vector":1.1,"literal":1.35,"fallback":.9}
    matched = {}
    for channel,pos,value,kind,key,title,summary,revision,article,passage in rows:
        item = matched.setdefault((kind,key),dict(kind=kind,key=key,title=title,summary=summary,
            revision=revision,routes={},score=0.,snippet=passage,exact=False))
        item["routes"][channel] = pos
        item["score"] += weights[channel]*(1.08 if article else 1)/(30+pos)
        if channel=="literal":
            item["exact"] = value==4
            item["snippet"] = passage
    items = sorted(matched.values(),key=lambda x:(not x["exact"],-x["score"],x["key"],x["kind"]))[:max(12,limit)]
    if not items:
        return []
    peak = max(x["score"] for x in items)
    for item in items:
        item["score"] /= peak
    try:
        inputs = [dict(repo=x["title"],summary="",section="",text=x["snippet"]) for x in items]
        logits = knowledge_search._rerank(phrase,inputs)
        for rank,i in enumerate(sorted(range(len(items)),key=lambda i:-logits[i]),1):
            item = items[i]
            item["routes"]["rerank"] = rank
            item["score"] = .45*item["score"]+.55/(1+math.exp(-max(-40,min(40,logits[i]))/2))
    except Exception as exc:
        log.warning("Wiki reranking unavailable (%s)",type(exc).__name__)
    for item in items:
        item["score"] = 1.0 if item.pop("exact") else round(item["score"]*.99,5)
    return sorted(items,key=lambda i:-i["score"])[:limit]


def search(query,allowed=None,limit=8):
    """Return article excerpts, never source records or personal context."""
    if not isinstance(query,str) or "\0" in query or len(query)>180:
        raise ValueError("请输入不超过 180 个字符的检索词。")
    scope = [k.lower() for k in allowed] if allowed is not None else []
    if not query.strip() or (allowed is not None and not scope):
        return []
    phrase,terms = knowledge_search.rewrite(query)
    words = list(dict.fromkeys(w for term in terms for w in tokenize(term) if len(w)>1))[:28]
    vector = None
    try:
        vector = index._json(index._vectors([phrase],query=True)[0])
    except Exception as exc:
        log.warning("Wiki query vector unavailable (%s)",type(exc).__name__)
    with remote_db.connect() as db:
        rows = db.execute(_SEARCH,{"q":phrase,"global":allowed is None,"scope":scope,"terms":words,
            "model":index.MODEL,"version":_VERSION,"vector":vector}).fetchall()
    items = _fuse(rows,phrase,max(1,min(int(limit),20)))
    if allowed is not None:
        from wiki_studio import LINK
        targets = {"project:"+key for key in scope}
        for item in items:
            for field in ("summary","snippet"):
                item[field] = LINK.sub(lambda m:m[0] if m[1].lower() in targets else "",item[field])
    return items
