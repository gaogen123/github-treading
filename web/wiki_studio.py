"""Versioned Markdown pages, links, immutable source excerpts and issue review."""
import json
import re
from collections import defaultdict

import remote_db
import knowledge_index as idx

KINDS=("project","topic","entity","concept","comparison","synthesis")
LINK=re.compile(r"\[\[((?:project|topic|entity|concept|comparison|synthesis):[^\[\]\n]{1,180})\]\]")
CITE=re.compile(r"\[S(\d+)\]")
LOCK="SELECT pg_advisory_xact_lock(18765,2)"


def schema():
    tables=[
        """kb_wiki_jobs(kind text,key text,signature text NOT NULL,status text NOT NULL DEFAULT 'pending',
        attempts int NOT NULL DEFAULT 0,due timestamptz DEFAULT now(),lease text,mode text DEFAULT 'generate',
        error text,updated_at timestamptz NOT NULL DEFAULT now(),PRIMARY KEY(kind,key))""",
        """kb_wiki_usage(id bigserial PRIMARY KEY,model text,created_at timestamptz DEFAULT now(),
        tokens bigint,inputs bigint,outputs bigint,pages int,completed int)""",
        """kb_wiki_links(kind text,key text,target_kind text,target_key text,
        PRIMARY KEY(kind,key,target_kind,target_key))""",
        """kb_wiki_issues(id bigserial PRIMARY KEY,kind text,key text,message text NOT NULL,
        status text NOT NULL DEFAULT 'pending',origin text,at_revision bigint,updated_at timestamptz DEFAULT now(),
        UNIQUE(kind,key,message))""",
        """kb_wiki_facts(repo text,kind text,key text,title text,body text,refs jsonb,
        PRIMARY KEY(repo,kind,key))"""]
    with remote_db.connect() as db:
        for definition in tables:
            db.execute("CREATE TABLE IF NOT EXISTS "+definition)
        db.execute("CREATE INDEX IF NOT EXISTS kb_wiki_dest ON kb_wiki_links(target_kind,target_key)")
        db.execute("CREATE INDEX IF NOT EXISTS kb_wiki_contrib ON kb_wiki_facts(kind,key)")
        db.execute("CREATE INDEX IF NOT EXISTS kb_wiki_queue ON kb_wiki_jobs(status,due)")


def key_for(kind,key):
    if kind not in KINDS or not isinstance(key,str) or not re.fullmatch(r"[^\[\]\x00-\x1f]{1,180}",key.strip()):
        raise ValueError("请检查页面类型和名称。")
    return key.strip().lower() if kind in ("project","entity","concept") else key.strip()


def split(slug):
    if not isinstance(slug,str):
        raise ValueError("请提供页面标识。")
    kind,_,key=slug.partition(":")
    return kind,key_for(kind,key)


def current(db,kind,key):
    row=db.execute("""SELECT w.revision,w.pinned,v.content FROM kb_wiki w
        JOIN kb_wiki_versions v USING(kind,key,revision)
        WHERE w.kind=%s AND w.key=%s AND w.active""",(kind,key)).fetchone()
    if not row:
        raise ValueError("未找到此 Wiki 页面。")
    return row


def merge_refs(refs,extra):
    seen={(r["repo"],r["kind"],r["part"]):r.get("digest") for r in refs}
    for r in extra:
        sig=r["repo"],r["kind"],r["part"]
        if sig not in seen:
            refs.append(dict(r,id="S"+str(len(refs)+1)))
            seen[sig]=r.get("digest")
        elif r.get("digest")!=seen[sig]:
            raise ValueError("引用的切片版本不一致，请重新读取。")
    return refs


def excerpts(db,repos,limit=16):
    from knowledge_wiki import _public
    repos=list(dict.fromkeys(x.lower() for x in repos))[:10]
    rows=db.execute("""SELECT c.repo,c.kind,c.part,c.section,c.body,c.digest,d.url,d.revision
        FROM kb_chunks c JOIN kb_documents d USING(repo,kind)
        WHERE c.repo=ANY(%s) AND length(c.body)>10
        ORDER BY c.repo,c.kind,c.part,c.digest""",(repos,)).fetchall()
    # Sample different headings, then additional passages, with one slot for each repository first.
    candidates=defaultdict(list)
    titles=set()
    for repo,kind,part,section,body,digest,url,rev in rows:
        if not _public(url):
            continue
        title=(repo,kind,section)
        rank={"meta":1,"readme":2,"website":4,"topics":6,"intro":8,"release":5}.get(kind,7)
        if kind=="readme" and re.search("feature|architecture|usage|deploy|install|limit|license|功能|安装|架构|许可",section,re.I):
            rank=3
        if title in titles:
            rank+=10
        if len(body)<45 or body.lstrip().startswith(("![","<img","[![")):
            rank+=7
        titles.add(title)
        candidates[repo].append((rank,part,dict(repo=repo,kind=kind,part=part,section=section,
            text=body,digest=digest,url=url,revision=rev)))
    flattened=[]
    for pos,key in enumerate(repos):
        for i,(_,_,ref) in enumerate(sorted(candidates[key],key=lambda x:x[:2])):
            flattened.append((i,pos,ref))
    return merge_refs([], [r for _,_,r in sorted(flattened,key=lambda x:x[:2])[:limit]])


def page_refs(db,key,page):
    if page.get("refs"):
        return page["refs"]
    repos=[key] if page['kind']=='project' else [p['title'] for p in page.get('projects',[])]
    return excerpts(db,repos)


def destinations(page):
    ids=set()
    for slug in LINK.findall(page.get("markdown","")):
        ids.add(split(slug))
    if page['kind']=='project':
        ids.update(("topic",t) for t in page.get("tags",[]))
        ids.update(("project",r["peer"].lower()) for r in page.get("relations",[]))
    if page['kind']=='topic':
        ids.update(("project",p["title"].lower()) for p in page.get("projects",[]))
    return ids


def relink(db,kind,key,page):
    db.execute("DELETE FROM kb_wiki_links WHERE kind=%s AND key=%s",(kind,key))
    links=destinations(page)-{(kind,key)}
    if links:
        db.execute("""INSERT INTO kb_wiki_links SELECT %s,%s,x.k,x.v
            FROM jsonb_to_recordset(%s::jsonb) x(k text,v text) ON CONFLICT DO NOTHING""",
            (kind,key,idx._json([dict(k=k,v=v) for k,v in links])))


def details(db,kind,key):
    rows=db.execute("""SELECT w.kind,w.key,w.title,false FROM kb_wiki_links l JOIN kb_wiki w
        ON (w.kind,w.key)=(l.target_kind,l.target_key) WHERE l.kind=%s AND l.key=%s AND w.active
        UNION ALL SELECT w.kind,w.key,w.title,true FROM kb_wiki_links l JOIN kb_wiki w
        USING(kind,key) WHERE l.target_kind=%s AND l.target_key=%s AND w.active ORDER BY 4,1,3""",
        (kind,key,kind,key)).fetchall()
    def links(reverse):
        return [dict(kind=k,key=v,title=t) for k,v,t,d in rows if d==reverse]
    issues=[dict(id=i,message=m,status=s) for i,m,s in db.execute("""SELECT id,message,status
        FROM kb_wiki_issues WHERE kind=%s AND key=%s AND status='pending' ORDER BY id DESC LIMIT 50""",(kind,key))]
    return dict(links=links(False),backlinks=links(True),issues=issues)


def read(kind,key,allowed=None):
    key=key_for(kind,key)
    if allowed is not None and (kind!="project" or key not in {x.lower() for x in allowed}):
        raise ValueError("此页面不在当前范围。")
    with remote_db.connect() as db:
        rev,pin,page=current(db,kind,key)
        info=details(db,kind,key)
        refs=page_refs(db,key,page)
        md=page.get("markdown","")
        if allowed is not None:
            scope={x.lower() for x in allowed}
            info={x:[p for p in info[x] if p["kind"]=="project" and p["key"] in scope] for x in ("links","backlinks")}
            info["issues"]=[]
            if any(r["repo"] not in scope for r in refs):
                md,refs="",excerpts(db,[key])
                page["summary"]=""
            md=LINK.sub(lambda m:m[0] if split(m[1]) in {("project",k) for k in scope} else "",md)
        return dict(kind=kind,key=key,title=page["title"],summary=page["summary"],revision=rev,pinned=pin,
                    markdown=md,refs=refs,**info)


def validate(md,refs):
    if not isinstance(md,str) or not 1<=len(md.strip())<=20000 or "\0" in md:
        raise ValueError("正文应为 1 至 20000 个字符。")
    if any("S"+s not in {r["id"] for r in refs} for s in CITE.findall(md)):
        raise ValueError("引用编号无效，请检查原文片段。")
    for target in LINK.findall(md):
        split(target)


def report(db,kind,key,rev,message,origin):
    row=db.execute("""INSERT INTO kb_wiki_issues(kind,key,at_revision,message,origin)
        VALUES(%s,%s,%s,%s,%s) ON CONFLICT(kind,key,message) DO UPDATE
        SET at_revision=excluded.at_revision,updated_at=now(),
        status=CASE WHEN kb_wiki_issues.status='ignored' THEN 'ignored' ELSE 'pending' END RETURNING id""",
        (kind,key,rev,message,origin)).fetchone()
    return row[0]


def lint(db,kind,key,rev,page):
    md=page.get("markdown","")
    refs=page.get("refs",[])
    problems=set()
    if not md:
        problems.add("尚无综合正文")
    else:
        valid={r["id"] for r in refs}
        used={"S"+x for x in CITE.findall(md)}
        if used-valid:
            problems.add("引用编号不存在")
        if not used:
            problems.add("正文缺少原文引用")
        if any(not CITE.search(p) for p in md.split("\n\n") if len(p)>38 and not p.startswith(("#","[[","\x60\x60\x60"))):
            problems.add("部分段落缺少引用")
        if LINK.findall(md):
            active=set(db.execute("SELECT kind,key FROM kb_wiki WHERE active").fetchall())
            for link in LINK.findall(md):
                if split(link) not in active:
                    problems.add("链接目标不存在 · "+link)
        if refs and db.execute("""SELECT 1 FROM jsonb_to_recordset(%s::jsonb) r(repo text,kind text,digest text,id text)
            LEFT JOIN kb_chunks c USING(repo,kind,digest) WHERE c.repo IS NULL AND r.id=ANY(%s) LIMIT 1""",
            (idx._json(refs),list(used))).fetchone():
            problems.add("引用的原文已变更，请重新核对")
    db.execute("""UPDATE kb_wiki_issues SET status='resolved',updated_at=now() WHERE kind=%s AND key=%s
        AND origin='lint' AND status='pending' AND NOT(message=ANY(%s::text[]))""",(kind,key,list(problems)))
    for msg in sorted(problems)[:30]:
        report(db,kind,key,rev,msg,"lint")
    return sorted(problems)


def publish(db,kind,key,page,expected,pin=False):
    validate(page["markdown"],page["refs"])
    row=db.execute("SELECT revision,pinned FROM kb_wiki WHERE kind=%s AND key=%s FOR UPDATE",(kind,key)).fetchone()
    if (row[0] if row else 0)!=expected or row and row[1] and not pin:
        raise ValueError("页面已更新或已固定，请重新查看。")
    rev=expected+1
    digest=idx._digest(idx._json(page))
    if expected and kind in ("project","topic"):
        # Root-page digest is the fingerprint of its structured input, not the editorial layer.
        digest=db.execute("SELECT digest FROM kb_wiki WHERE kind=%s AND key=%s",(kind,key)).fetchone()[0]
    db.execute("""INSERT INTO kb_wiki(kind,key,revision,title,summary,digest,popularity,pinned)
        VALUES(%s,%s,%s,%s,%s,%s,0,%s)
        ON CONFLICT(kind,key) DO UPDATE SET revision=excluded.revision,title=excluded.title,
        summary=excluded.summary,digest=excluded.digest,pinned=excluded.pinned,active=true""",
        (kind,key,rev,page["title"],page["summary"],digest,pin))
    db.execute("""INSERT INTO kb_wiki_versions(kind,key,revision,content) VALUES(%s,%s,%s,%s::jsonb)""",
        (kind,key,rev,idx._json(page)))
    relink(db,kind,key,page)
    lint(db,kind,key,rev,page)
    return dict(ok=True,kind=kind,key=key,revision=rev)

def write(kind,key,title,markdown,expected,source_pages,*,source_revisions=None,author="Agent",digests=None):
    key=key_for(kind,key)
    if type(expected)!=int or expected<0 or not isinstance(source_pages,list) or len(source_pages)>8:
        raise ValueError("请检查版本和引用页面。")
    with remote_db.connect() as db:
        db.execute(LOCK)
        if expected:
            rev,_,page=current(db,kind,key)
            if rev!=expected:
                raise ValueError("请刷新后重试，当前版本已变化。")
            refs=list(page_refs(db,key,page))
        else:
            if kind not in ("synthesis","comparison") or not isinstance(title,str) or not 1<=len(title.strip())<=160:
                raise ValueError("仅可创建有标题的综合分析或对比页。")
            page=dict(kind=kind,title=title.strip(),summary="",tags=[],relations=[])
            refs=[]
        if digests is not None and digests!=[r["digest"] for r in refs]:
            raise ValueError("引用来源发生变化，请刷新页面并核对原文。")
        for slug in source_pages:
            k,v=split(slug)
            rev,_,origin=current(db,k,v)
            if source_revisions is not None and rev!=source_revisions.get(slug):
                raise ValueError("引用页面已更新，请重新读取。")
            merge_refs(refs,page_refs(db,v,origin))
        validate(markdown,refs)
        if len(refs)>200 or (author=="Agent" and not CITE.search(markdown)):
            raise ValueError("Agent 编写的页面须包含原文引用，来源片段最多 200 条。")
        if kind not in ("project","topic") or not page.get('summary'):
            page["summary"]=" ".join(CITE.sub("",markdown).replace("#","").split())[:200]
        page.update(markdown=markdown.strip(),refs=refs,author=author)
        return publish(db,kind,key,page,expected,True)


def replace(kind,key,expected,old,new):
    if not isinstance(old,str) or not old or not isinstance(new,str):
        raise ValueError("请提供待替换段落。")
    item=read(kind,key)
    if item["revision"]!=expected or item["markdown"].count(old)!=1:
        raise ValueError("版本或原文不匹配，请指定唯一文本。")
    return write(kind,key,item["title"],item["markdown"].replace(old,new),expected,[])


def flag(kind,key,message):
    key=key_for(kind,key)
    if not isinstance(message,str) or not 1<=len(message.strip())<=500:
        raise ValueError("问题说明应为 1 到 500 字。")
    with remote_db.connect() as db:
        rev,_,_=current(db,kind,key)
        return dict(ok=True,id=report(db,kind,key,rev,message.strip(),"review"))


def resolve(id,status):
    if status not in ("resolved","ignored") or type(id)!=int:
        raise ValueError("无效的处理状态。")
    with remote_db.connect() as db:
        if not db.execute("""UPDATE kb_wiki_issues SET status=%s,updated_at=now()
            WHERE id=%s AND status='pending'""",(status,id)).rowcount:
            raise ValueError("问题已处理或不存在。")
    return dict(ok=True)
