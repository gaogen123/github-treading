"""Build durable shortlists with remote E5 embeddings and mMARCO reranking."""
from collections import defaultdict
import concurrent.futures
import logging
import math
import re
import time

import knowledge_index as index
import remote_db
from knowledge_fetch import _REPO_URL, readme_repos

VERSION = "e5-mmarco-rel-1"
log = logging.getLogger(__name__)
KINDS = ("similar","alternative","dependency","ecosystem","synergy","stack")


def schema():
    with remote_db.connect() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS kb_relation_jobs(
            repo text PRIMARY KEY REFERENCES kb_projects(repo) ON DELETE CASCADE,
            digest text NOT NULL, status text NOT NULL DEFAULT 'pending'
                CHECK(status IN ('pending','running','done','failed')),
            shortlist jsonb, lease timestamptz, attempts int NOT NULL DEFAULT 0,
            model text, error text, updated_at timestamptz NOT NULL DEFAULT now())""")
        db.execute("""CREATE TABLE IF NOT EXISTS kb_relations(
            owner text NOT NULL REFERENCES kb_relation_jobs(repo) ON DELETE CASCADE,
            src text NOT NULL REFERENCES kb_projects(repo) ON DELETE CASCADE,
            dst text NOT NULL REFERENCES kb_projects(repo) ON DELETE CASCADE,
            kind text NOT NULL CHECK(kind IN ('similar','alternative','dependency','ecosystem','synergy','stack')),
            confidence integer NOT NULL CHECK(confidence BETWEEN 0 AND 100),
            reason text NOT NULL, evidence jsonb NOT NULL,
            updated_at timestamptz NOT NULL DEFAULT now(),
            CHECK(src<>dst AND owner IN (src,dst)), PRIMARY KEY(owner,src,dst,kind))""")
        db.execute("CREATE INDEX IF NOT EXISTS kb_rel_dst ON kb_relations(dst)")
        db.execute("CREATE INDEX IF NOT EXISTS kb_rel_src ON kb_relations(src)")


def seed():
    # Refresh on changes to stable project inputs, not on a volatile website timestamp.
    with remote_db.connect() as db:
        db.execute("""UPDATE kb_relation_jobs SET status='pending',attempts=0,error=NULL
            WHERE status='failed' AND updated_at<now()-interval '1 day'""")
        return db.execute("""INSERT INTO kb_relation_jobs AS j(repo,digest)
            SELECT p.repo, md5(%s||string_agg(d.kind||d.digest,',' ORDER BY d.kind))
            FROM kb_projects p JOIN kb_documents d USING(repo)
            WHERE d.kind IN ('intro','readme','topics','discovery')
              OR (d.kind='meta' AND NOT EXISTS(SELECT 1 FROM kb_documents x WHERE x.repo=p.repo
                   AND x.kind IN ('intro','readme','discovery')))
            GROUP BY p.repo
            ON CONFLICT(repo) DO UPDATE SET digest=excluded.digest, status='pending',
                shortlist=NULL, lease=NULL, attempts=0, updated_at=now(), error=NULL
            WHERE j.digest<>excluded.digest AND (j.lease IS NULL OR j.lease<now())""",
            (VERSION,)).rowcount


def catalog():
    """Keep raw text transient. Persist only the verified excerpts needed for attribution."""
    with remote_db.connect() as db:
        rows = db.execute("""SELECT p.repo,p.name,d.kind,d.url,d.body FROM kb_projects p
            JOIN kb_documents d USING(repo) WHERE d.kind IN ('intro','meta','readme','discovery','topics')
            ORDER BY p.repo""").fetchall()
    projects, links = {}, defaultdict(dict)
    for key,name,kind,url,body in rows:
        if url.startswith("https://"):
            projects.setdefault(key,{})[kind] = dict(repo=name,kind=kind,url=url,excerpt=body)
    for key, docs in projects.items():
        if 'readme' not in docs:
            continue
        doc=docs['readme']
        text=doc['excerpt']
        for m in _REPO_URL.finditer(text):
            peer=next(readme_repos(m[0]),"").lower()
            if peer in projects and peer!=key and peer not in links[key]:
                links[key][peer]=dict(doc,excerpt=text[max(0,m.start()-95):m.end()+70].strip())
    return projects, links


def nearest():
    # Materialize project vectors once; never transfer raw float arrays to the client.
    with remote_db.connect() as db:
        rows = db.execute("""WITH vectors AS MATERIALIZED (
            SELECT repo,avg(embedding) AS v FROM kb_chunks WHERE part=0
              AND kind IN ('intro','meta','discovery','readme') AND embedding IS NOT NULL
              AND model=%s GROUP BY repo
        )
        SELECT a.repo,b.repo,b.distance FROM vectors a JOIN kb_relation_jobs j ON j.repo=a.repo
        CROSS JOIN LATERAL (SELECT c.repo,c.v <=> a.v AS distance FROM vectors c
          WHERE c.repo<>a.repo ORDER BY distance,c.repo LIMIT 9) b
        WHERE j.shortlist IS NULL AND j.status='pending' ORDER BY a.repo,b.distance,b.repo""",
            (index.MODEL,)).fetchall()
    result=defaultdict(list)
    for key,peer,dist in rows:
        result[key].append((peer,round(1-dist,5)))
    return result


def brief(docs):
    def clean(s):
        return " ".join(s.split())
    base=docs.get("meta") or docs.get("discovery") or docs.get("intro") or docs.get("readme")
    text=base["excerpt"].split("许可证")[0].strip()
    if len(text)<42 and "intro" in docs:
        base=docs["intro"]
        text=base["excerpt"]
    if len(text)<35 and "readme" in docs:
        base=docs["readme"]
        text=base["excerpt"]
    return dict(base,excerpt=clean(text)[:205])


def mention(docs,peer):
    if "readme" not in docs:
        return None
    slug=peer.split("/")[-1]
    if len(slug)<5 or slug in {"agent","agents","skills","examples","tools","model","server","client","python","react","video","browser","studio"}:
        return None
    text=docs["readme"]["excerpt"]
    match=re.search(r"(?<![\w-])"+re.escape(slug)+r"(?![\w-])",text,re.I|re.ASCII)
    if match:
        return dict(docs["readme"],excerpt=text[max(0,match.start()-95):match.end()+100].strip())


def prepare(key, near, projects, links):
    distances=dict(near)
    explicit=list(dict.fromkeys([*links[key],*(k for k in links if key in links[k])]))
    peers=[p for p in dict.fromkeys([*distances,*explicit[:5]]) if p in projects]
    source=brief(projects[key])
    desc=[brief(projects[p]) for p in peers]
    scores=remote_db.inference([d["excerpt"][:130] for d in desc],query=source["excerpt"][:115],rank=True)
    values=scores.get("scores",[])
    if (scores.get("reranker")!=remote_db.RANK_MODEL or len(values)!=len(peers)
            or not all(type(x) in (float,int) and math.isfinite(x) for x in values)):
        raise ValueError("重排服务返回无效值")
    ranked=sorted(range(len(peers)), key=lambda i:-values[i])
    # Reciprocal rank fusion, retaining a direct documentation link if available.
    order=sorted(ranked,key=lambda i:-(1/(5+i)+1/(4+ranked.index(i))))
    picks=order[:4]
    direct=next((i for i in ranked if peers[i] in explicit),None)
    if direct is not None and direct not in picks:
        picks.append(direct)
    candidates=[]
    for i in picks:
        p=peers[i]
        evidence=[source,desc[i]]
        for a,b in ((key,p),(p,key)):
            ref=links[a].get(b) or mention(projects[a],b)
            if ref:
                evidence.append(ref)
        candidates.append(dict(peer=p,similarity=distances.get(p),rank=round(values[i],5),evidence=evidence))
    return candidates


def build(stop,workers=2):
    with remote_db.connect() as db:
        todo=dict(db.execute("""SELECT repo,digest FROM kb_relation_jobs WHERE status='pending'
            AND shortlist IS NULL ORDER BY updated_at,repo""").fetchall())
    if not todo:
        return 0
    neighbors=nearest()
    projects,links=catalog()
    links={k:links.get(k,{}) for k in projects}
    def run(k):
        if stop.is_set() or k not in neighbors or k not in projects:
            return 0
        for retry in range(3):
            try:
                data=prepare(k,neighbors[k],projects,links)
                with remote_db.connect() as db:
                    return db.execute("""UPDATE kb_relation_jobs SET shortlist=%s::jsonb,updated_at=now()
                        WHERE repo=%s AND digest=%s AND status='pending' AND shortlist IS NULL""",
                        (index._json(data),k,todo[k])).rowcount
            except Exception as exc:
                if stop.wait(1+retry*2):
                    return 0
                if retry==2:
                    log.warning("Rerank retry later: %s %s",k,type(exc).__name__)
        return 0
    count=0
    start=time.monotonic()
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        for n in pool.map(run,todo):
            count+=n
            if count and count%100==0:
                log.info("Prepared %s shortlists in %.1fs",count,time.monotonic()-start)
    return count
