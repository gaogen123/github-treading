"""Versioned public project dossiers and topic pages. No private chats enter this index."""
from collections import Counter, defaultdict
import json
import re
from urllib.parse import urlsplit

import knowledge_index as index
import remote_db
import wiki_studio as studio
from knowledge import _LABELS, _repo
from knowledge_admin import RELATION_LABELS

_VERSION = "wiki-v1"
_SIZE = 16
_SECTIONS = {
    "核心功能": r"features?|capabilities|what it does|功能|特性|亮点",
    "快速开始": r"quick.?start|getting started|入门|开始使用|快速开始",
    "安装与部署": r"install|deploy|setup|安装|部署|搭建",
    "使用示例": r"usage|examples?|how to use|示例|用法|使用指南",
    "架构与原理": r"architecture|how it works|架构|原理",
    "限制与注意事项": r"limitations?|caveat|warning|限制|注意事项",
    "开源协议": r"licen[cs]e|版权|协议",
}


def schema():
    with remote_db.connect() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS kb_wiki (
            kind text NOT NULL, key text NOT NULL, revision bigint NOT NULL,
            title text NOT NULL, summary text NOT NULL, digest text NOT NULL,
            popularity bigint NOT NULL, pinned boolean NOT NULL DEFAULT false,
            active boolean NOT NULL DEFAULT true, PRIMARY KEY(kind,key))""")
        db.execute("""CREATE TABLE IF NOT EXISTS kb_wiki_versions (
            kind text NOT NULL, key text NOT NULL, revision bigint NOT NULL,
            content jsonb NOT NULL, updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            restored_from bigint, PRIMARY KEY(kind,key,revision))""")


    studio.schema()


def _clean(text,n=200):
    return " ".join((text or "").split())[:n]


def _public(raw):
    try:
        u=urlsplit(raw)
        return raw if u.scheme=="https" and u.hostname and not u.username and not u.password else ""
    except (ValueError,TypeError,AttributeError):
        return ""


def _sections(chunks):
    # Match the most specific heading, avoiding a document title shared by every section.
    by_label = {}
    for path, excerpt in chunks:
        leaf=path.split(" › ")[-1]
        for label,pattern in _SECTIONS.items():
            if label not in by_label and re.search(pattern,leaf,re.I) and _clean(excerpt):
                by_label[label]=dict(label=label,path=path,text=_clean(excerpt,320))
                break
    return [by_label[k] for k in _SECTIONS if k in by_label]


def _language(info,field):
    hit=re.search("^"+field+r" (.+)$",info,re.M)
    return _clean(hit.group(1),90) if hit else ""


def _project(name,entry,docs,history,sections,relations):
    meta=docs.get("meta",{}).get("head","")
    license_name=_language(meta,"许可证")
    language=_language(meta,"语言") or history.get("language") or ""
    tags=sorted(set(t for t in entry.get("tags",[]) if isinstance(t,str) and t.strip()))
    intro=docs.get("intro",{})
    # A pinned archive description must not be silently replaced with a newer tag brief.
    description=_clean(intro.get("text") if intro.get("pinned") else entry.get("brief"))
    if not description:
        desc=re.split(r"\n(?:语言 |许可证 |最近推送 )",meta,1)[0]
        description=_clean(desc.removeprefix(name)) or _clean(
            next((docs[k]["text"] for k in ("discovery","readme","intro","website") if k in docs),""))
        description=("仓库简介摘录 · "+description) if description else "暂未取得项目简介。"
    sources=[dict(kind=k,label=_LABELS.get(k,k),url=d['url'],revision=d["revision"],
                  text=_clean(d["text"],300),pinned=d["pinned"]) for k,d in sorted(docs.items())]
    return dict(kind="project",title=name,summary=description,language=language,
        license="" if license_name in ("NOASSERTION","OTHER") else license_name,
        pushed=_language(meta,"最近推送"),history=history,tags=tags,sections=sections,
        topics=_clean(docs.get("topics",{}).get("text"),300),
        highlights=_clean(entry.get("reason")) if not intro.get("pinned") else "",
        sources=sources,relations=relations)


def _topic(tag,projects):
    ordered=sorted(projects,key=lambda p:(-p["history"].get("days",0),
                   -(p["history"].get("stars") or 0),p["title"].lower()))
    languages=Counter(p["language"] for p in ordered if p["language"])
    related=Counter(t for p in ordered for t in p["tags"] if t!=tag)
    members={p["title"].lower() for p in ordered}
    comparisons=[]
    seen=set()
    for p in ordered:
        for edge in p["relations"]:
            if edge["peer"].lower() not in members:
                continue
            ident=edge["from"],edge["to"],edge["type"]
            if ident not in seen:
                comparisons.append(edge)
                seen.add(ident)
    comparisons.sort(key=lambda e:-e["confidence"])
    latest=max((p["history"].get("last","") for p in ordered),default="")
    summary=f"收录 {len(ordered)} 个项目"
    if languages:
        summary+="，常见语言包括 "+"、".join(k for k,_ in languages.most_common(3))
    if latest:
        summary+="。最近上榜于 "+latest
    return dict(kind="topic",title=tag,summary=summary+"。",tags=[t for t,_ in related.most_common(8)],
        languages=languages.most_common(6),relations=comparisons[:20],
        projects=[dict(title=p["title"],summary=p["summary"],language=p["language"],
            license=p["license"],history=p["history"],url="https://github.com/"+p["title"]) for p in ordered])


def _inputs(db):
    docs=defaultdict(dict)
    for repo,kind,url,summary,head,rev,pin in db.execute("""SELECT repo,kind,url,summary,
            CASE WHEN kind='meta' THEN left(body,1800) ELSE '' END,revision,pinned
            FROM kb_documents ORDER BY repo,kind""").fetchall():
        docs[repo][kind]=dict(url=_public(url),text=summary,head=head,revision=rev,pinned=pin)
    histories={}
    for key,first,last,days,rank,stars,language in db.execute("""SELECT repo_key,min(day),max(day),
            count(DISTINCT day),min(rank) FILTER(WHERE period='daily'),
            (array_agg(stars_total ORDER BY day DESC,period))[1],
            (array_agg(item->>'language' ORDER BY day DESC,period))[1]
        FROM app_appearances GROUP BY repo_key""").fetchall():
        histories[key]=dict(first=first,last=last,days=days,bestDaily=rank,stars=stars,language=language)
    chunks=defaultdict(list)
    for key,path,summary in db.execute("""SELECT repo,section,section_summary FROM kb_chunks
            WHERE kind='readme' AND section<>'' AND section_summary<>''
            GROUP BY repo,section,section_summary ORDER BY repo,min(part),section""").fetchall():
        chunks[key].append((path,summary))
    relations=defaultdict(list)
    for a,b,kind,confidence,reason,proof in db.execute("""WITH edges AS (
        SELECT DISTINCT ON (r.src,r.dst,r.kind) s.name AS a,t.name AS b,r.kind,r.confidence,r.reason,r.evidence
        FROM kb_relations r JOIN kb_relation_jobs j ON j.repo=r.owner
        JOIN kb_projects s ON s.repo=r.src JOIN kb_projects t ON t.repo=r.dst
        WHERE j.status='done' ORDER BY r.src,r.dst,r.kind,r.confidence DESC,r.owner)
        SELECT * FROM edges ORDER BY confidence DESC,a,b,kind""").fetchall():
        from knowledge_admin import _edge
        e=_edge({a.lower():a,b.lower():b},a.lower(),b.lower(),kind,confidence,reason,proof)
        if e:
            for source,peer in ((a,b),(b,a)):
                relations[source.lower()].append({"from":a,"to":b,"peer":peer,"type":kind,
                    "label":RELATION_LABELS[kind],"confidence":confidence,"reason":e["reason"],
                    "links":list(dict.fromkeys(_public(x["url"]) for x in e["evidence"] if _public(x["url"])))})
    return [_project(name,entry or {},docs[key],histories.get(key,{}),_sections(chunks[key]),relations[key])
            for key,name,entry in db.execute("""SELECT p.repo,p.name,t.entry FROM kb_projects p
                LEFT JOIN app_project_tags t ON t.repo_key=p.repo ORDER BY p.repo""").fetchall()]


def _key(page):
    return page["title"].lower() if page["kind"]=="project" else page["title"]


def _save(db, pages):
    # Only changed pages cross the wire. A pinned revision is immutable until explicitly resumed.
    existing={(k,key):(digest,pin,active) for k,key,digest,pin,active in db.execute(
        "SELECT kind,key,digest,pinned,active FROM kb_wiki").fetchall()}
    changed=[]
    for page in pages:
        key,kind=_key(page),page["kind"]
        digest=index._digest(json.dumps(page,sort_keys=True,ensure_ascii=False))
        previous,pinned,active=existing.get((kind,key),(None,False,False))
        if pinned or (active and digest==previous):
            continue
        if previous:
            prior=db.execute("""SELECT v.content-'projects'-'relations'-'sources' FROM kb_wiki w
                JOIN kb_wiki_versions v USING(kind,key,revision) WHERE kind=%s AND key=%s""",
                (kind,key)).fetchone()[0]
            if prior.get("markdown"):
                page["baseSummary"]=page["summary"]
                page.update({field:prior[field] for field in ("summary","refs","markdown","aliases","author") if field in prior})
        changed.append(dict(kind=kind,key=key,digest=digest,content=page,
            popularity=len(page["projects"]) if kind=="topic" else page["history"].get("days",0)))
    for start in range(0,len(changed),100):
        db.execute("""WITH incoming AS MATERIALIZED(
            SELECT * FROM jsonb_to_recordset(%s::jsonb) i(kind text,key text,digest text,
                    content jsonb,popularity bigint)
        ), saved AS (
            INSERT INTO kb_wiki AS w(kind,key,revision,title,summary,digest,popularity)
            SELECT kind,key,1,content->>'title',content->>'summary',digest,popularity FROM incoming
            ON CONFLICT(kind,key) DO UPDATE SET revision=w.revision+1,title=excluded.title,
                summary=excluded.summary,digest=excluded.digest,popularity=excluded.popularity,active=true
            WHERE NOT w.pinned AND (w.digest<>excluded.digest OR NOT w.active)
            RETURNING kind,key,revision
        ) INSERT INTO kb_wiki_versions(kind,key,revision,content)
        SELECT s.kind,s.key,s.revision,i.content FROM saved s JOIN incoming i USING(kind,key)""",
        (index._json(changed[start:start+100]),))
    for item in changed:
        studio.relink(db,item["kind"],item["key"],item["content"])
    for kind in ("project","topic"):
        keys=[_key(p) for p in pages if p["kind"]==kind]
        db.execute("UPDATE kb_wiki SET active=false WHERE kind=%s AND active AND NOT pinned AND NOT(key=ANY(%s::text[]))",
                   (kind,keys))
    return len(changed)


def _revision_marker(db):
    return index._json([_VERSION,*db.execute("""SELECT
        (SELECT count(*) FROM kb_projects),(SELECT coalesce(sum(revision),0)::bigint FROM kb_documents),
        (SELECT count(*) FROM kb_documents WHERE pinned),
        (SELECT coalesce(sum(revision),0)::bigint FROM app_snapshots),
        (SELECT revision FROM app_state WHERE name='tags'),
        (SELECT count(*) FROM kb_relation_jobs WHERE status='done'),
        (SELECT max(updated_at)::text FROM kb_relation_jobs),
        (SELECT max(updated_at)::text FROM kb_project_summaries)""").fetchone()])


def _refresh(db,force=False):
    db.execute("SELECT pg_advisory_xact_lock(18765,2)")
    marker=_revision_marker(db)
    previous=db.execute("SELECT value FROM kb_state WHERE name='wiki'").fetchone()
    changed=0
    if force or not previous or previous[0]!=marker:
        projects=_inputs(db)
        pinned={k:p for k,p in db.execute("""SELECT w.key,v.content FROM kb_wiki w JOIN kb_wiki_versions v
            USING(kind,key,revision) WHERE w.kind='project' AND w.pinned""").fetchall()}
        topics=defaultdict(list)
        for page in projects:
            current=pinned.get(_key(page),page)
            for tag in current["tags"]:
                topics[tag].append(current)
        changed=_save(db,projects+[_topic(tag,members) for tag,members in sorted(topics.items())])
        db.execute("""INSERT INTO kb_state VALUES('wiki',%s)
            ON CONFLICT(name) DO UPDATE SET value=excluded.value""",(marker,))
    a,b,c=db.execute("""SELECT count(*) FILTER(WHERE kind='project'),count(*) FILTER(WHERE kind='topic'),
        (SELECT count(*) FROM kb_documents) FROM kb_wiki WHERE active""").fetchone()
    return dict(projects=a,topics=b,documents=c,updated=changed)


def refresh():
    with remote_db.connect() as db:
        return _refresh(db)


def _number(v):
    if isinstance(v,str) and re.fullmatch(r"[1-9]\d{0,8}",v):
        return int(v)
    if type(v)==int and 0<v<1000000000:
        return v
    raise ValueError("无效版本或页码。")


def _text(v):
    if not isinstance(v,str) or len(v)>180 or "\0" in v:
        raise ValueError("无效的检索词。")
    return v.strip()


def _list(db,kind,q,page):
    q=_text(q).lower()
    page=_number(page)
    counts=dict(db.execute("SELECT kind,count(*) FROM kb_wiki WHERE active GROUP BY kind").fetchall())
    rows=db.execute("""SELECT key,title,summary,revision,pinned,popularity,count(*) OVER(),v.content ? 'markdown'
        FROM kb_wiki JOIN kb_wiki_versions v USING(kind,key,revision) WHERE active AND kind=%s AND strpos(lower(title||' '||summary),%s)>0
        ORDER BY (lower(title)=%s) DESC,popularity DESC,key LIMIT %s OFFSET %s""",
        (kind,q,q,_SIZE,(page-1)*_SIZE)).fetchall()
    return dict(counts=counts,page=page,total=rows[0][6] if rows else 0,pageSize=_SIZE,
                items=[dict(key=k,title=t,summary=s,revision=r,pinned=p,popularity=n,written=b)
                       for k,t,s,r,p,n,_,b in rows])


def _history(db,kind,key):
    if kind in _LABELS:
        rows=db.execute("""SELECT v.revision,v.updated_at,v.restored_from,d.revision,d.pinned
            FROM kb_document_versions v JOIN kb_documents d USING(repo,kind)
            WHERE v.kind=%s AND v.repo=%s ORDER BY v.revision DESC""",(kind,key)).fetchall()
    else:
        rows=db.execute("""SELECT v.revision,v.updated_at,v.restored_from,w.revision,w.pinned
            FROM kb_wiki_versions v JOIN kb_wiki w USING(kind,key)
            WHERE v.kind=%s AND v.key=%s ORDER BY v.revision DESC""",(kind,key)).fetchall()
    if not rows:
        raise ValueError("尚无对应资料版本。")
    return dict(current=rows[0][3],pinned=rows[0][4],items=[dict(revision=r,updatedAt=d.isoformat(),
        restoredFrom=src) for r,d,src,_,_ in rows])


def _read(db,kind,key,revision):
    if kind in _LABELS:
        row=db.execute("""SELECT body,url FROM kb_document_versions
            WHERE kind=%s AND repo=%s AND revision=%s""",(kind,key,revision)).fetchone()
        if row:
            return dict(kind=kind,title=key,body=row[0],url=_public(row[1]))
    else:
        row=db.execute("""SELECT content FROM kb_wiki_versions
            WHERE kind=%s AND key=%s AND revision=%s""",(kind,key,revision)).fetchone()
        if row:
            return row[0]
    raise ValueError("版本不存在。")


def _change(db,kind,key,expected,revision):
    db.execute("SELECT pg_advisory_xact_lock(18765,2)")
    doc=kind in _LABELS
    query=("SELECT revision,pinned FROM kb_documents WHERE kind=%s AND repo=%s FOR UPDATE" if doc else
           "SELECT revision,pinned FROM kb_wiki WHERE kind=%s AND key=%s FOR UPDATE")
    row=db.execute(query,(kind,key)).fetchone()
    if not row or row[0]!=expected:
        raise ValueError("资料已经更新，请重新打开版本记录。")
    if revision is None:
        if not row[1]:
            raise ValueError("当前版本未固定。")
        if doc:
            db.execute("UPDATE kb_documents SET pinned=false WHERE kind=%s AND repo=%s",(kind,key))
            db.execute("UPDATE kb_projects SET due=now() WHERE repo=%s",(key,))
            if kind=='intro':
                db.execute("DELETE FROM kb_state WHERE name='seed'")
        else:
            db.execute("UPDATE kb_wiki SET pinned=false WHERE kind=%s AND key=%s",(kind,key))
            if kind in ("project","topic"):
                db.execute("""INSERT INTO kb_wiki_jobs AS j(kind,key,signature,mode)
                    VALUES(%s,%s,'resume','manual') ON CONFLICT(kind,key) DO UPDATE
                    SET status='pending',mode='manual',due=now(),lease=NULL,attempts=0,error=NULL""",(kind,key))
    else:
        if revision>=expected:
            raise ValueError("请选择历史版本。")
        version=_read(db,kind,key,revision)
        if doc:
            text=version["body"]
            # The client only supplies a revision number. Trust neither pasted text nor a new URL.
            db.execute("""UPDATE kb_documents SET body=v.body,url=v.url,digest=%s,pinned=true,
                revision=kb_documents.revision+1,updated_at=clock_timestamp()
                FROM kb_document_versions v WHERE v.kind=%s AND v.repo=%s AND v.revision=%s
                AND (kb_documents.repo,kb_documents.kind)=(v.repo,v.kind)""",
                (index._digest(text),kind,key,revision))
            index.record_versions(db,[(key,kind)],revision)
            index._replace(db,[(key,kind,text)])
        else:
            popularity=len(version["projects"]) if kind=="topic" else version.get("history",{}).get("days",0)
            digest=index._digest(json.dumps(version,sort_keys=True,ensure_ascii=False))
            db.execute("""UPDATE kb_wiki SET revision=revision+1,pinned=true,active=true,
                title=%s,summary=%s,digest=%s,popularity=%s WHERE kind=%s AND key=%s""",
                (version["title"],version["summary"],digest,popularity,kind,key))
            db.execute("""INSERT INTO kb_wiki_versions(kind,key,revision,content,restored_from)
                VALUES(%s,%s,%s,%s::jsonb,%s)""",(kind,key,expected+1,index._json(version),revision))
            studio.relink(db,kind,key,version)
            studio.lint(db,kind,key,expected+1,version)
    _refresh(db,force=True)
    return _history(db,kind,key)


def handle(action,params,post):
    if action in ("status","search","issues","edit","generate","fix","lint","retry","pause","resolve"):
        import wiki_jobs
        return wiki_jobs.handle(action,params,post)
    fields={"list":{"kind","q","page"},"page":{"kind","key","revision"},"history":{"kind","key"},
            "restore":{"kind","key","revision","expected"},"resume":{"kind","key","expected"}}
    if (action not in fields or post!=(action in ("restore","resume")) or
        not isinstance(params,dict) or params.keys()-fields[action]):
        raise ValueError("无效的知识版本请求。")
    kind=params.get("kind","project")
    if not isinstance(kind,str) or (kind not in studio.KINDS and (kind not in _LABELS or action=="list")):
        raise ValueError("无效的页面类型。")
    if action=="list":
        with remote_db.connect() as db:
            return _list(db,kind,params.get("q",""),params.get("page",1))
    key=studio.key_for(kind,params.get("key")) if kind in studio.KINDS and kind!="project" else _repo(params.get("key"))
    with remote_db.connect() as db:
        if post:
            return _change(db,kind,key,_number(params.get("expected")),
                           _number(params.get("revision")) if action=="restore" else None)
        history=_history(db,kind,key)
        if action=="history":
            return history
        revision=_number(params.get("revision",history["current"]))
        content=_read(db,kind,key,revision)
        more={}
        if kind in studio.KINDS and revision==history["current"]:
            more=studio.details(db,kind,key)
            if not content.get("refs"):
                content["refs"]=studio.page_refs(db,key,content)
        return dict(history=history,revision=revision,content=content,**more)


def lookup(query, *, allowed=None, limit=6):
    """Read only published pages. A scoped request excludes topics and unrelated edges."""
    text=_text(query).lower()
    if not text:
        raise ValueError("请输入项目名、主题或关键词。")
    terms=list(dict.fromkeys([text,*re.findall(r"[a-z0-9][a-z0-9_+./-]+|[一-鿿]+",text)]))[:8]
    scope=None if allowed is None else {_repo(k) for k in allowed}
    if scope==set():
        return {"pages":[],"evidence":[]}
    with remote_db.connect() as db:
        rows=db.execute("""SELECT v.content,w.revision,w.pinned FROM kb_wiki w
            JOIN kb_wiki_versions v USING(kind,key,revision)
            WHERE w.active AND w.kind IN ('project','topic') AND (%s OR (w.kind='project' AND w.key=ANY(%s::text[])
                AND NOT EXISTS(SELECT 1 FROM jsonb_array_elements(v.content->'refs') r WHERE r->>'repo'<>w.key)))
                AND EXISTS(SELECT 1 FROM unnest(%s::text[]) t WHERE strpos(lower(w.title||' '||w.summary),t)>0)
            ORDER BY (lower(w.title)=%s) DESC,(strpos(lower(w.title),%s)>0) DESC,
                w.popularity DESC,w.key LIMIT %s""",(scope is None,list(scope or ()),terms,text,text,
                                                     min(10,_number(limit)))).fetchall()
    pages,evidence=[],[]
    for data,rev,pin in rows:
        project=data["kind"]=="project"
        page=dict(kind=data["kind"],title=data["title"],summary=data["summary"],revision=rev,pinned=pin)
        if project:
            page.update(language=data["language"],license=data["license"],tags=data["tags"],
                history=data["history"],sections=data["sections"][:4])
            sources=[(data["title"],d) for d in data["sources"] if d["url"] and d["text"]][:4]
        else:
            page["projects"]=data["projects"][:8]
            sources=[(p["title"],dict(kind="topic",url=p["url"],text=p["summary"])) for p in page["projects"]]
        page["relations"]=[e for e in data["relations"] if scope is None or e["peer"].lower() in scope][:4]
        for repo,source in sources:
            sid=index._digest("wiki "+repo+" "+source["kind"]+str(rev))[:16]
            evidence.append(dict(id=sid,repo=repo,kind=source["kind"],url=source["url"],
                label="Wiki · "+source.get("label",data["title"]),excerpt=source["text"][:320]))
        pages.append(page)
    return dict(pages=pages,evidence=evidence,note="Wiki 的内容是资料快照。榜单统计与最近动态请核对相应原始记录。")
