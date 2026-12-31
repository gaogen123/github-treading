"""Remote knowledge catalogue. Only public project material enters the search index."""
import hashlib
import json
import logging
import os
import threading
import time
from datetime import datetime, timezone

from agent_install import _SLUG
from remote_db import connect, inference
import knowledge_index as index
import remote_db
from knowledge_fetch import Fetcher

log=logging.getLogger(__name__)
_LABELS={"intro":"归档简介与标签","readme":"README","website":"官网","topics":"GitHub Topics",
         "meta":"GitHub","release":"发布记录","discovery":"联网发现"}
_stop=threading.Event()

def _repo(value):
    if not isinstance(value,str) or not _SLUG.fullmatch(value) or '..' in value or value.endswith('.'):
        raise ValueError("仓库名无效")
    return value.lower()

def schema():
    import relation_index
    index.schema()
    with connect() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS kb_projects(
            repo text PRIMARY KEY, name text NOT NULL, origin text NOT NULL,
            discovered_at timestamptz NOT NULL DEFAULT now(), homepage text, github_url text NOT NULL,
            due timestamptz NOT NULL DEFAULT now(), checked timestamptz, attempts integer NOT NULL DEFAULT 0,
            failure text, last_seen text, lease timestamptz)""")
        db.execute("CREATE TABLE IF NOT EXISTS kb_state (name text PRIMARY KEY,value text NOT NULL)")
        db.execute("""CREATE TABLE IF NOT EXISTS kb_fetch_status(
            repo text PRIMARY KEY REFERENCES kb_projects(repo) ON DELETE CASCADE,
            plugin_at timestamptz, last_error text, updated_at timestamptz NOT NULL DEFAULT now())""")
    relation_index.schema()
    import retrieval_index, knowledge_wiki, knowledge_eval, agent_insights
    retrieval_index.schema()
    knowledge_wiki.schema()
    import wiki_retrieval
    wiki_retrieval.schema()
    knowledge_eval.schema()
    agent_insights.schema()

def seed():
    """Only refresh the archive-derived layer when snapshots or tags change."""
    with connect() as db:
        state=db.execute("""SELECT coalesce((SELECT sum(revision) FROM app_snapshots),0),
            coalesce((SELECT sum(revision) FROM app_state WHERE name IN ('tags','sites')),0),
            (SELECT value FROM kb_state WHERE name='seed')""").fetchone()
        marker=f'{state[0]}/{state[1]}'
        if marker==state[2]:
            return
        rows=db.execute("""WITH latest AS (SELECT DISTINCT ON(repo_key) repo_key,day,item
                FROM app_appearances ORDER BY repo_key,day DESC,period)
            SELECT item->>'repo', day, item->>'description',item->>'language', entry,
                (SELECT document::jsonb FROM app_state WHERE name='sites')->>l.repo_key
            FROM latest l LEFT JOIN app_project_tags t USING(repo_key) ORDER BY day DESC""").fetchall()
        db.execute("""INSERT INTO kb_projects(repo,name,origin,github_url,last_seen,homepage)
            SELECT lower(x.repo),x.repo,'archive','https://github.com/'||x.repo,x.day,x.home
            FROM jsonb_to_recordset(%s::jsonb) AS x(repo text,day text,home text)
            ON CONFLICT(repo) DO UPDATE SET last_seen=excluded.last_seen,
              homepage=coalesce(nullif(excluded.homepage,''),kb_projects.homepage)""",
              (json.dumps([dict(repo=n,day=d,home=h) for n,d,_,_,_,h in rows]),))
    batch=[]
    for name,day,desc,lang,entry,home in rows:
        entry=entry or {}
        text='\n'.join(i for i in [name,lang,desc,entry.get('brief'),' '.join(entry.get('tags',[])),entry.get('reason')] if i)
        batch.append((_repo(name),[dict(kind="intro",url="https://github.com/"+name,text=text)]))
        if len(batch)>=50:
            index.upsert_many(batch)
            batch=[]
    if batch:
        index.upsert_many(batch)
    with connect() as db:
        db.execute("INSERT INTO kb_state VALUES ('seed',%s) ON CONFLICT(name) DO UPDATE SET value=excluded.value",(marker,))

def status():
    with connect() as db:
        row=db.execute("""SELECT count(*),(SELECT count(*) FROM kb_documents),
            (SELECT count(*) FROM kb_chunks),(SELECT count(*) FROM kb_chunks WHERE embedding IS NOT NULL),
            count(*) FILTER(WHERE checked IS NULL AND failure IS NULL),
            count(*) FILTER(WHERE failure='unavailable'),
            count(*) FILTER(WHERE failure='partial'),
            (SELECT count(*) FROM kb_documents WHERE kind='readme'),
            (SELECT count(*) FROM kb_documents WHERE kind='website'),
            (SELECT count(*) FROM kb_documents WHERE kind='meta'),
            (SELECT count(*) FROM kb_fetch_status WHERE plugin_at IS NOT NULL),
            (SELECT count(*) FROM kb_documents WHERE structure_version=%s AND structure_digest=digest),
            (SELECT count(*) FROM (SELECT repo FROM kb_chunks GROUP BY repo
                HAVING bool_and(embedding IS NOT NULL AND model IS NOT DISTINCT FROM %s)) done),
            (SELECT count(*) FROM kb_bm25)
            FROM kb_projects""",(index.structure.VERSION,index.MODEL)).fetchone()
    try:
        service=inference()
        ok=service.get('dimensions')==index.DIMENSIONS and service.get('model')==index.MODEL
        rank=service.get('reranker')==remote_db.RANK_MODEL
    except Exception:
        ok=rank=False
    return dict(enabled=True,embedding=ok,reranker=rank,rerankModel="mMARCO MiniLMv2" if rank else "",
                **dict(zip(['projects','documents','chunks','vectors','pending','failed','partial',
                            'readmes','websites','metadata','pluginProjects','structured','fullyEmbedded','bm25'],row)))

def _save(result,discovery=False):
    name=result['repo']
    key=_repo(name)
    docs=result.get('documents',[])
    if discovery:
        docs=[dict(kind="discovery",url="https://github.com/"+name,
                   text=name+" "+str(result.get('description') or '')[:1200])]
    with connect() as db:
        if result.get('verified') or discovery:
            db.execute("""INSERT INTO kb_projects(repo,name,origin,github_url,homepage)
                VALUES (%s,%s,'web',%s,%s) ON CONFLICT(repo) DO UPDATE SET
                homepage=coalesce(nullif(excluded.homepage,''),kb_projects.homepage)""",
                (key,name,'https://github.com/'+name,result.get('homepage')))
        elif not db.execute("SELECT 1 FROM kb_projects WHERE repo=%s",(key,)).fetchone():
            return False
    if not docs:
        return False
    index.upsert(key,docs)
    return True

def _catalogue(repos=None,external=False):
    with connect() as db:
        rows=db.execute("""SELECT p.repo,p.name,p.homepage, a.repo_key IS NOT NULL
            FROM kb_projects p LEFT JOIN (SELECT DISTINCT repo_key FROM app_appearances) a
            ON a.repo_key=p.repo WHERE (%s OR a.repo_key IS NOT NULL) AND
            (%s OR p.repo=ANY(%s::text[]))""",(external,repos is None,[_repo(r) for r in (repos or [])])).fetchall()
    return {key:dict(repo=name,homepage=home,source="榜单归档" if ranked else "榜外补充") for key,name,home,ranked in rows}

class KnowledgeTools:
    def __init__(self,emit,stop):
        self.emit=emit
        self.stop=stop
        self.fetcher=Fetcher(emit,stop)

    def close(self):
        self.fetcher.close()

    def _evidence(self,docs):
        evidence=[]
        for d in docs:
            url=d["url"]
            if not isinstance(url,str) or not url.startswith("https://"):
                continue
            ident=hashlib.sha256((d["repo"].lower()+" "+url+" "+d["kind"]+" "+str(d.get("part",""))).encode()).hexdigest()[:16]
            label=_LABELS.get(d["kind"],d["kind"])
            if d.get("section"):
                label+=" · "+d["section"][:80]
            evidence.append(dict(id=ident,repo=d["repo"],url=url,label=label,
                updatedAt=d.get("updatedAt") or datetime.now(timezone.utc).isoformat(),excerpt=d['text'][:1100]))
        if evidence and not self.stop.is_set():
            self.emit(dict(type="evidence",sources=evidence))
        return evidence

    def call(self,name,args):
        if self.stop.is_set():
            return {"error":"已停止"}
        query=args.get("query","")[:500]
        limit=max(1,min(int(args.get("limit",8)),12))
        if name=="discover_repos":
            results=self.fetcher.discover(query,limit)
            found=[]
            for item in results:
                if self.stop.is_set():
                    break
                if self._is_new_candidate(item["repo"]):
                    _save(item,True)
                    found.append(dict(repo=item['repo'],source="榜外补充",url="https://github.com/"+item['repo'],
                                      description=(item.get('description') or '')[:350]))
            return dict(projects=found,error=getattr(self.fetcher,"error",None))
        if name=="verify_project":
            key=_repo(args["repo"])
            project=_catalogue([key],True).get(key,{})
            result=self.fetcher.project(project.get("repo",args["repo"]),args.get('kind','project'),project.get('homepage') or '')
            if self.stop.is_set():
                return {"error":"已停止"}
            saved=_save(result)
            docs=[dict(d,repo=result['repo']) for d in result.get('documents',[])] if saved else []
            return dict(repo=result['repo'],saved=saved,evidence=self._evidence(docs),
                        error=result.get("error"),install_command=result.get("install_command"))
        from knowledge_search import retrieve
        if name=="read_evidence":
            key=_repo(args['repo'])
            catalog=_catalogue([key],True)
            if not catalog:
                return dict(evidence=[],notice="知识库未收录")
            matches=retrieve(query,catalog,1,self.stop) if query else {}
            docs=[p for r in matches.get('results',[]) for p in r['passages']]
            with connect() as db:
                rows=db.execute("""SELECT kind,url,substr(body,1,1200),updated_at FROM kb_documents
                    WHERE repo=%s ORDER BY updated_at DESC LIMIT 8""",(key,)).fetchall()
            docs.extend(dict(repo=key,kind=k,url=u,text=t,updatedAt=dt.isoformat())
                        for k,u,t,dt in rows if not any(d['kind']==k for d in docs))
            return dict(evidence=self._evidence(docs),projects=list(catalog.values()),
                        note=matches.get("warning",""))
        if name!="search_knowledge":
            raise ValueError("无效的检索工具")
        catalog=_catalogue(args.get("repos"),bool(args.get("include_external")))
        if not catalog:
            return dict(projects=[],evidence=[])
        matches=retrieve(query,catalog,limit,self.stop)
        projects=[dict(catalog[r["repo"].lower()],summary=r['summary'][:260],
                       routes=r["routes"],path=r["path"]) for r in matches["results"]]
        docs=[p for r in matches["results"] for p in r["passages"]]
        return dict(projects=projects,evidence=self._evidence(docs),terms=matches['terms'],
                    expansion=matches["expansion"],reranked=matches['reranked'],
                    note=matches['warning'] or "图谱路径只用于定位，请用 project_graph 核实关联，功能请核对原文。")

    @staticmethod
    def _is_new_candidate(repo):
        with connect() as db:
            return not db.execute("SELECT 1 FROM app_appearances WHERE repo_key=%s LIMIT 1",(_repo(repo),)).fetchone()

def fetch_next(plugin=None):
    with connect() as db:
        row=db.execute("""WITH candidate AS (SELECT repo FROM kb_projects
            WHERE due<=now() AND (lease IS NULL OR lease<now())
            ORDER BY due, last_seen DESC NULLS LAST, repo
            LIMIT 1 FOR UPDATE SKIP LOCKED)
            UPDATE kb_projects p SET lease=now()+interval '3 minutes' FROM candidate
            WHERE p.repo=candidate.repo RETURNING p.name,p.homepage,p.attempts,p.lease,
            ARRAY(SELECT kind FROM kb_documents d WHERE d.repo=p.repo
                AND p.failure IS NOT NULL AND d.kind IN ('meta','readme','website')
                AND d.updated_at > now()-interval '1 day')""").fetchone()
    if not row:
        return False
    name,homepage,attempts,lease,existing=row
    getter=Fetcher(lambda event:None,_stop,background=True,plugin=plugin,existing=existing)
    ok=bool(existing)
    retry=0
    error=None
    try:
        result=getter.project(name,homepage=homepage or '')
        ok=_save(result) or ok
        retry=int(result.get("retry_at") or 0)
        error=result.get("error")
        partial=bool(error) or retry>time.time() or not ok
    except Exception as exc:
        log.warning("Knowledge fetch %s: %s",name,type(exc).__name__)
        error=type(exc).__name__
        partial=True
    finally:
        getter.close()
    wait=7*86400 if not partial else max(3600 if ok else 300,min(86400,300*2**min(attempts,8)),int(retry-time.time()))
    with connect() as db:
        owned=db.execute("""UPDATE kb_projects SET lease=NULL,checked=CASE WHEN %s THEN now() ELSE checked END,
            due=now()+%s*interval '1 second',failure=%s,attempts=%s WHERE repo=%s AND lease=%s""",
            (ok,wait,('partial' if ok else 'unavailable') if partial else None,
             attempts+1 if partial else 0,name.lower(),lease))
        if owned.rowcount:
            db.execute("""INSERT INTO kb_fetch_status(repo,plugin_at,last_error)
                VALUES (%s,CASE WHEN %s THEN now() END,%s) ON CONFLICT(repo) DO UPDATE SET
                plugin_at=coalesce(excluded.plugin_at,kb_fetch_status.plugin_at),
                last_error=excluded.last_error,updated_at=now()""",
                (name.lower(),bool(getter.reader.plugin_sources),error))
    return True

def _worker(session,primary=True):
    from web_github import BatchRequest
    next_seed=0
    while not _stop.is_set():
        try:
            try:
                ready=inference().get("backfill",True)
            except Exception:
                # Documents and keyword search remain useful during an inference outage.
                ready=True
            if not ready:
                session.close_idle()
                _stop.wait(60)
                continue
            if primary and time.monotonic()>=next_seed:
                seed()
                next_seed=time.monotonic()+240
            busy=fetch_next(BatchRequest(session))
            if not busy:
                session.close_idle()
            _stop.wait(.4 if busy else 45)
        except Exception as exc:
            log.warning("Knowledge queue paused: %s",type(exc).__name__)
            _stop.wait(60)

def _vectors():
    while not _stop.is_set():
        try:
            if index.reindex_batch(24):
                continue
            _stop.wait(.10 if index.embed_batch(limit=8) else 12)
        except Exception as exc:
            log.warning("Vector indexing paused: %s",type(exc).__name__)
            _stop.wait(40)

def _enrich():
    import knowledge_wiki, knowledge_eval, retrieval_index
    knowledge_eval.resume()
    next_wiki=0
    while not _stop.is_set():
        try:
            if retrieval_index.batch():
                continue
            if time.monotonic()>=next_wiki:
                knowledge_wiki.refresh()
                next_wiki=time.monotonic()+300
        except Exception as exc:
            log.warning("Knowledge enrichment delayed: %s",type(exc).__name__)
        _stop.wait(25)

def start_worker():
    if os.environ.get("TRENDING_BACKGROUND")=="0":
        schema()
        return
    threading.Thread(target=_initialize,name="knowledge-init",daemon=True).start()

def _initialize():
    # A database restart or a competing migration must not take down the HTTP listener.
    delay=2
    while not _stop.is_set():
        try:
            schema()
            break
        except Exception as exc:
            log.warning("Knowledge initialization delayed: %s",type(exc).__name__)
            _stop.wait(delay)
            delay=min(60,delay*2)
    else:
        return
    from web_github import BatchSession
    session=BatchSession(_stop)
    threading.Thread(target=_vectors,name="vectors",daemon=True).start()
    threading.Thread(target=_enrich,name="wiki-index",daemon=True).start()
    import wiki_jobs
    threading.Thread(target=wiki_jobs.maintain,args=(_stop,),name="wiki-maintenance",daemon=True).start()
    from relation_classifier import maintain
    threading.Thread(target=maintain,args=(_stop,),name="relations",daemon=True).start()
    for i in range(6):
        threading.Thread(target=_worker,args=(session,i==0),name=f"knowledge-{i}",daemon=True).start()
