"""Durable, source-version-driven Wiki jobs. Only the local application executes them."""
import logging
import threading
import time
import uuid

import remote_db
import wiki_studio as studio
import wiki_compiler as compiler
import wiki_retrieval

log=logging.getLogger(__name__)


def paused(db):
    return bool(db.execute("SELECT 1 FROM kb_state WHERE name='wiki.pause' AND value='1'").fetchone())


def check_health():
    """Recheck changed evidence and dangling links, including pinned pages.

    Never auto-resolve user reports or semantic conflicts. Only machine-authored,
    unlocked articles with reproducible structural defects qualify for a repair.
    """
    with remote_db.connect() as db:
        check=db.execute("""SELECT DISTINCT kind,key FROM (
            SELECT w.kind,w.key FROM kb_wiki w JOIN kb_wiki_versions v USING(kind,key,revision)
                CROSS JOIN LATERAL jsonb_array_elements(v.content->'refs') r
                LEFT JOIN kb_chunks c ON (c.repo,c.kind,c.digest)=(r->>'repo',r->>'kind',r->>'digest')
                WHERE w.active AND c.repo IS NULL
            UNION ALL
            SELECT l.kind,l.key FROM kb_wiki_links l JOIN kb_wiki w USING(kind,key)
                LEFT JOIN kb_wiki dest ON (dest.kind,dest.key)=(l.target_kind,l.target_key) AND dest.active
                WHERE w.active AND dest.kind IS NULL
            UNION ALL
            SELECT kind,key FROM kb_wiki_issues JOIN kb_wiki USING(kind,key)
                WHERE active AND status='pending' AND origin='lint') candidates
            ORDER BY kind,key""").fetchall()
    for kind,key in check:
        with remote_db.connect() as db:
            db.execute(studio.LOCK)
            rev,pin,page=studio.current(db,kind,key)
            if not page.get("markdown"):
                continue
            problems=studio.lint(db,kind,key,rev,page)
            if not problems or pin or page.get("author")!="Codex" or page.get("repair"):
                continue
            db.execute("""INSERT INTO kb_wiki_jobs AS j(kind,key,signature,mode)
                SELECT %s,%s,'repair','fix' WHERE EXISTS(SELECT 1 FROM kb_wiki_issues
                    WHERE kind=%s AND key=%s AND status='pending' AND origin='lint')
                ON CONFLICT(kind,key) DO UPDATE SET status='pending',mode='fix',due=now(),attempts=0,
                updated_at=now(),error=NULL WHERE j.status='done'""",(kind,key,kind,key))


def sync():
    with remote_db.connect() as db:
        db.execute(studio.LOCK)
        # Do not spend model calls on daily ranking or star changes.
        db.execute("""WITH docs AS (SELECT repo,md5(string_agg(kind||':'||digest||':'||url,'|' ORDER BY kind)) sig
              FROM kb_documents GROUP BY repo), inputs AS (
            SELECT w.kind,w.key,coalesce(d.sig,'empty') sig,v.content ? 'markdown' ready
            FROM kb_wiki w JOIN kb_wiki_versions v USING(kind,key,revision) LEFT JOIN docs d ON d.repo=w.key
            WHERE w.active AND NOT w.pinned AND w.kind='project'
            UNION ALL
            SELECT w.kind,w.key,md5(string_agg(lower(p->>'title')||coalesce(d.sig,''),'|' ORDER BY lower(p->>'title'))),
                v.content ? 'markdown'
            FROM kb_wiki w JOIN kb_wiki_versions v USING(kind,key,revision)
            CROSS JOIN LATERAL jsonb_array_elements(v.content->'projects') p
            LEFT JOIN docs d ON d.repo=lower(p->>'title')
            WHERE w.active AND NOT w.pinned AND w.kind='topic' GROUP BY w.kind,w.key,v.content)
            INSERT INTO kb_wiki_jobs AS j(kind,key,signature,status)
            SELECT kind,key,sig,CASE WHEN ready THEN 'done' ELSE 'pending' END FROM inputs
            ON CONFLICT(kind,key) DO UPDATE SET signature=excluded.signature,status='pending',attempts=0,
            due=now(),lease=NULL,error=NULL,mode='generate',updated_at=now()
            WHERE j.signature<>excluded.signature AND j.status<>'running'""")
        db.execute("""UPDATE kb_wiki_jobs SET status='pending',lease=NULL,due=now(),updated_at=now()
            WHERE status='running' AND due<now()""")
        if not db.execute("SELECT 1 FROM kb_state WHERE name='wiki.links.v1'").fetchone():
            for sql in (
                "SELECT 'project',key,'topic',t FROM base CROSS JOIN LATERAL jsonb_array_elements_text(content->'tags') t WHERE kind='project'",
                "SELECT 'project',key,'project',lower(e->>'peer') FROM base CROSS JOIN LATERAL jsonb_array_elements(content->'relations') e WHERE kind='project'",
                "SELECT 'topic',key,'project',lower(p->>'title') FROM base CROSS JOIN LATERAL jsonb_array_elements(content->'projects') p WHERE kind='topic'"):
                db.execute("""WITH base AS (SELECT w.kind,w.key,v.content FROM kb_wiki w
                    JOIN kb_wiki_versions v USING(kind,key,revision) WHERE w.active)
                    INSERT INTO kb_wiki_links """+sql+" ON CONFLICT DO NOTHING")
            db.execute("INSERT INTO kb_state(name,value) VALUES('wiki.links.v1','1')")


def claim(limit):
    with remote_db.connect() as db:
        if paused(db):
            return []
        lease=uuid.uuid4().hex
        chosen=db.execute("""SELECT j.kind,j.key,j.mode FROM kb_wiki_jobs j JOIN kb_wiki w USING(kind,key)
            WHERE j.status='pending' AND j.due<=now() AND w.active AND NOT w.pinned
            ORDER BY (j.mode<>'generate') DESC,j.attempts ASC,
                (CASE WHEN j.kind='topic' THEN w.popularity*0.55 ELSE w.popularity END) DESC,j.key
            FOR UPDATE OF j SKIP LOCKED LIMIT %s""",(limit,)).fetchall()
        items=[]
        for kind,key,mode in chosen:
            if items and (kind=="topic" or mode!='generate'):
                break
            db.execute("""UPDATE kb_wiki_jobs SET lease=%s,status='running',due=now()+interval '6 minutes',
                updated_at=now(),error=NULL,attempts=attempts+1 WHERE kind=%s AND key=%s""",(lease,kind,key))
            items.append((kind,key,mode,lease))
            if mode!='generate' or kind=="topic":
                break
        return items


def finish(item,row,result,error):
    kind,key,mode,lease=item
    with remote_db.connect() as db:
        db.execute(studio.LOCK)
        owns=db.execute("""SELECT attempts FROM kb_wiki_jobs WHERE kind=%s AND key=%s AND lease=%s
            FOR UPDATE""",(kind,key,lease)).fetchone()
        if not owns:
            return False
        attempts=owns[0]
        if not error:
            try:
                with db.transaction():
                    compiler.apply(db,row,result)
            except Exception as exc:
                error=str(exc)[:120] if isinstance(exc,ValueError) else "写入失败 · "+type(exc).__name__
                log.warning("Wiki publish %s %s",key,type(exc).__name__)
        status=("failed" if attempts>=3 else "pending") if error else "done"
        db.execute("""UPDATE kb_wiki_jobs SET lease=NULL,updated_at=now(),status=%s,error=%s,
            due=now()+%s*interval '1 second',mode=CASE WHEN %s='done' THEN 'generate' ELSE mode END
            WHERE kind=%s AND key=%s""",(status,error,60*attempts**2,status,kind,key))
        return status=="done"


def process(stop,model,limit=3):
    items=claim(limit)
    if not items:
        return 0
    usage={}
    done=0
    try:
        with remote_db.connect() as db:
            rows=[compiler.prepare(db,*p[:3]) for p in items]
        out=compiler.generate(rows,stop,usage,model)
    except Exception as exc:
        log.warning("Wiki generation %s",type(exc).__name__)
        rows=[None]*len(items)
        out={}
    for i,item in enumerate(items):
        done+=int(finish(item,rows[i],out.get(i),None if out.get(i) else "未收到有效的 Codex 结果"))
    with remote_db.connect() as db:
        db.execute("""INSERT INTO kb_wiki_usage(model,tokens,inputs,outputs,pages,completed)
            VALUES(%s,%s,%s,%s,%s,%s)""",(model,usage.get("used"),usage.get("input"),usage.get("output"),len(items),done))
    return done if done else -1


def writer(stop):
    model=None
    failures=0
    while not stop.is_set():
        try:
            if model is None:
                import tag_classifier
                model=tag_classifier._model_options()["model"]
            n=process(stop,model,limit=3)
            failures=failures+1 if n<0 else 0
            if n<0:
                model=None
            stop.wait(min(600,30*2**min(5,failures)) if failures else (2 if n else 12))
        except Exception as exc:
            log.warning("Wiki worker delayed (%s)",type(exc).__name__)
            stop.wait(60)


def maintain(stop):
    ready=False
    check=0
    audit=0
    while not stop.is_set():
        try:
            if time.monotonic()>=check:
                sync()
                check=time.monotonic()+70
            if not ready:
                for i in range(2):
                    threading.Thread(target=writer,args=(stop,),name="wiki-writer-"+str(i),daemon=True).start()
                ready=True
            if time.monotonic()>=audit:
                audit=time.monotonic()+900
                check_health()
            stop.wait(.35 if wiki_retrieval.batch() else 12)
        except Exception as exc:
            log.warning("Wiki maintenance delayed (%s)",type(exc).__name__)
            stop.wait(45)


def status():
    with remote_db.connect() as db:
        counts=dict(db.execute("""SELECT j.status,count(*) FROM kb_wiki_jobs j JOIN kb_wiki w USING(kind,key)
            WHERE w.active AND NOT w.pinned GROUP BY j.status""").fetchall())
        tokens,unknown=db.execute("SELECT coalesce(sum(tokens),0),count(*) FILTER(WHERE tokens IS NULL) FROM kb_wiki_usage").fetchone()
        issues=db.execute("""SELECT count(*) FROM kb_wiki_issues JOIN kb_wiki USING(kind,key)
            WHERE active AND status='pending'""").fetchone()[0]
        latest=db.execute("""SELECT kind,key,w.title,j.status,j.error FROM kb_wiki_jobs j JOIN kb_wiki w USING(kind,key)
            WHERE active AND NOT pinned AND (j.status<>'pending' OR j.error IS NOT NULL)
            ORDER BY (j.status='running') DESC,j.updated_at DESC LIMIT 6""").fetchall()
        halted=paused(db)
    return dict(total=sum(counts.values()),tokens=int(tokens),unknownUsage=unknown,issues=issues,paused=halted,
        recent=[dict(kind=k,key=v,title=t,status=st,error=e) for k,v,t,st,e in latest],
        **{k:counts.get(k,0) for k in ("pending","running","done","failed")},**wiki_retrieval.stats())


def handle(action,p,post):
    if not post and action=="status":
        return status()
    if not post and action=="issues":
        with remote_db.connect() as db:
            return dict(items=[dict(kind=k,key=v,title=t,id=i,message=m,status="pending") for k,v,t,i,m in db.execute(
                """SELECT kind,key,title,id,message FROM kb_wiki_issues JOIN kb_wiki USING(kind,key)
                    WHERE active AND status='pending' ORDER BY id DESC LIMIT 100""")])
    if not post and action=="search":
        return dict(items=wiki_retrieval.search(p["q"],limit=16))
    if not post or action not in ("generate","lint","fix","edit","pause","retry","resolve"):
        raise ValueError("不支持该操作。")
    if action=="resolve":
        return studio.resolve(p["id"],p["status"])
    if action=="edit":
        return studio.write(p["kind"],p["key"],"",p["markdown"],p["expected"],[],
                            author="手工编辑",digests=p.get("digests"))
    with remote_db.connect() as db:
        db.execute(studio.LOCK)
        if action=="pause" and type(p.get("paused"))==bool:
            db.execute("""INSERT INTO kb_state(name,value) VALUES('wiki.pause',%s)
                ON CONFLICT(name) DO UPDATE SET value=excluded.value""",("1" if p["paused"] else "0",))
        elif action=="retry" and p.get("all") is True:
            db.execute("""UPDATE kb_wiki_jobs SET status='pending',attempts=0,due=now(),error=NULL,
                mode='retry',updated_at=now() WHERE status='failed'""")
        elif action in ("generate","fix","lint"):
            kind=p["kind"]
            key=studio.key_for(kind,p["key"])
            rev,pin,page=studio.current(db,kind,key)
            if action=="lint":
                return dict(ok=True,problems=studio.lint(db,kind,key,rev,page))
            if pin:
                raise ValueError("请先解除固定。")
            if not db.execute("""INSERT INTO kb_wiki_jobs AS j(kind,key,signature,mode) VALUES(%s,%s,'manual',%s)
                ON CONFLICT(kind,key) DO UPDATE SET status='pending',due=now(),mode=excluded.mode,
                attempts=0,updated_at=now(),error=NULL WHERE j.status<>'running'""",
                (kind,key,"fix" if action=="fix" else "manual")).rowcount:
                raise ValueError("该页面正在生成中。")
        else:
            raise ValueError("请检查操作参数。")
    return dict(ok=True)
