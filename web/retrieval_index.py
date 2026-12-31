"""Local tokenizer and rank fusion. Store BM25 postings and query cache in PostgreSQL."""
from collections import Counter
import re

import knowledge_index
import remote_db

VERSION=1
TOKEN=re.compile(r"[a-z0-9][a-z0-9_+#.-]*|[\u3400-\u9fff]+")
STOP=set("in with from of the that a and an by or for to this is it as our your on we are can use be with".split())


def tokenize(text):
    for word in TOKEN.findall(text.lower()):
        if word.isascii():
            word=word.rstrip(".-")[:64]
            if word in STOP:
                continue
            yield word
            if re.search(r'[-._]',word):
                yield from (x for x in re.split(r'[-._]',word) if len(x)>1 and x not in STOP)
        elif len(word)<3:
            yield word
        else:
            for i in range(len(word)-1):
                yield word[i:i+2]


def schema():
    with remote_db.connect() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS kb_bm25(
            repo text,kind text,digest text,version integer NOT NULL,dl integer NOT NULL,
            tf jsonb NOT NULL,PRIMARY KEY(repo,kind,digest),
            FOREIGN KEY(repo,kind,digest) REFERENCES kb_chunks(repo,kind,digest) ON DELETE CASCADE)""")
        db.execute("CREATE INDEX IF NOT EXISTS kb_bm25_terms ON kb_bm25 USING gin(tf)")
        db.execute("""CREATE TABLE IF NOT EXISTS kb_query_expansion(
            cache_key text PRIMARY KEY,terms jsonb NOT NULL,model text NOT NULL,
            updated_at timestamptz NOT NULL DEFAULT now())""")


def batch(limit=800):
    with remote_db.connect() as db:
        rows=db.execute("""SELECT c.repo,c.kind,c.digest,c.section,c.body FROM kb_chunks c
            WHERE NOT EXISTS(SELECT 1 FROM kb_bm25 t WHERE (c.repo,c.kind,c.digest)=(t.repo,t.kind,t.digest)
                AND t.version=%s) ORDER BY c.repo,c.kind,c.digest LIMIT %s""",(VERSION,limit)).fetchall()
    if not rows:
        return 0
    data=[]
    for repo,kind,digest,section,text in rows:
        tf=Counter(tokenize(section+" "+text))
        data.append(dict(repo=repo,kind=kind,digest=digest,tf=tf,dl=max(1,sum(tf.values()))))
    with remote_db.connect() as db:
        db.execute("""INSERT INTO kb_bm25 AS b(repo,kind,digest,version,dl,tf)
            SELECT x.repo,x.kind,x.digest,%s,x.dl,x.tf
            FROM jsonb_to_recordset(%s::jsonb) x(repo text,kind text,digest text,tf jsonb,dl int)
            JOIN kb_chunks c USING(repo,kind,digest)
            ON CONFLICT(repo,kind,digest) DO UPDATE SET version=excluded.version,
            dl=excluded.dl,tf=excluded.tf WHERE b.version<>excluded.version""",
            (VERSION,knowledge_index._json(data)))
    return len(rows)


def refresh():
    done=0
    while True:
        n=batch()
        done+=n
        if not n:
            return done


# IDF, term frequency saturation and length normalization computed within query scope.
BM25="""WITH stats AS (
    SELECT count(*) AS n,avg(dl)::float AS avgdl FROM kb_bm25 WHERE repo=ANY(%s) AND version=%s
), postings AS (
    SELECT b.repo,b.kind,b.digest,b.dl,t.term,(b.tf->>t.term)::float AS frequency,
           count(*) OVER (PARTITION BY t.term) AS df
    FROM unnest(%s::text[]) t(term) JOIN kb_bm25 b ON b.tf ? t.term
    WHERE b.repo=ANY(%s) AND b.version=%s
), scores AS (
    SELECT repo,kind,digest,sum(ln(1+(n-df+0.5)/(df+0.5))*frequency*2.2/
            (frequency+1.2*(0.25+0.75*dl/avgdl))) AS score
    FROM postings CROSS JOIN stats GROUP BY repo,kind,digest
), ranked AS (
    SELECT *, row_number() OVER(PARTITION BY repo ORDER BY score DESC,kind,digest) pos FROM scores
) SELECT repo,kind,digest,score FROM ranked WHERE pos<=3 ORDER BY score DESC,repo,kind,digest LIMIT 160"""


def bm25(db,scope,terms):
    words=list(dict.fromkeys(w for t in terms for w in tokenize(t) if len(w)>1))[:28]
    if not scope or not words:
        return []
    return db.execute(BM25,(scope,VERSION,words,scope,VERSION)).fetchall()
