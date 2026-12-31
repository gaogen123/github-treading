"""Independent recall lists. RRF uses ranks, not incomparable raw model scores."""
from collections import defaultdict
import re

import graph_recall
import knowledge_index as index
import retrieval_index


WEIGHTS={"vector":1.25,"bm25":1.15,"summary":.95,"tags":.55,"graph":.72,"name":1.7}


def fuse(routes,k=30):
    scores=defaultdict(float)
    ranks=defaultdict(dict)
    for channel,ordered in routes.items():
        for pos,key in enumerate(dict.fromkeys(ordered),1):
            scores[key]+=WEIGHTS[channel]/(k+pos)
            ranks[key][channel]=pos
    return sorted(scores,key=lambda repo:(-scores[repo],repo)),scores,ranks


def recall(db,query,catalog,terms,phrase,vector):
    scope=list(catalog)
    bm=retrieval_index.bm25(db,scope,terms)
    vec=[]
    if vector:
        vec=db.execute("""WITH best AS (SELECT repo,kind,digest,embedding <=> %s::vector AS distance
            FROM kb_chunks WHERE model=%s AND repo=ANY(%s) AND embedding IS NOT NULL)
            SELECT repo,kind,digest,1-distance FROM (
                SELECT *,row_number() OVER(PARTITION BY repo ORDER BY distance,kind,digest) AS pos
                FROM best WHERE distance<0.29) c WHERE pos<=3 ORDER BY distance,repo,digest LIMIT 180""",
                (index._json(vector),index.MODEL,scope)).fetchall()
    projects=db.execute("""SELECT p.repo,s.summary,t.entry->'tags'
        FROM kb_projects p LEFT JOIN kb_project_summaries s USING(repo)
        LEFT JOIN app_project_tags t ON t.repo_key=p.repo WHERE p.repo=ANY(%s)""",(scope,)).fetchall()
    summaries,tag_scores,names={},{},{}
    raw=query.lower()
    for key,summary,tags in projects:
        text=(summary or "").lower()
        # Longer multi-word matches are more specific than incidental tokens.
        sh=sum(1+min(len(t),16)/16 for t in terms if t in text)
        if sh:
            summaries[key]=sh
        hits=sum(1 for tag in tags or [] if tag.lower() in terms or tag.lower() in raw)
        if hits:
            tag_scores[key]=hits
        slug=key.split("/")[-1]
        if key in raw or slug==phrase or (len(slug)>=3 and re.search(r"(?<![a-z0-9])"+re.escape(slug)+r"(?![a-z0-9])",raw)):
            names[key]=3 if key in raw else 2 if slug==phrase else 1
    def top(scores,cap=50):
        return sorted(scores,key=lambda x:(-scores[x],x))[:cap]
    routes={"vector":[x[0] for x in vec],"bm25":[x[0] for x in bm],"summary":top(summaries),
            "tags":sorted(tag_scores,key=lambda x:(-tag_scores[x],-summaries.get(x,0),x))[:40],
            "name":top(names)}
    seeds,_,_=fuse(routes)
    paths={}
    if seeds and len(scope)>1:
        paths=graph_recall.walk(graph_recall.adjacency(db,scope),seeds[:4],2)
        routes["graph"]=list(paths)[:22]
    order,scores,ranks=fuse(routes)
    if len(scope)==1:
        order=scope
    if not order:
        return {}
    # Reserve a few comparison slots for graph-only and high-ranked single-route hits.
    keys=list(dict.fromkeys(order[:15]+routes["vector"][:3]+routes["bm25"][:3]+
                            routes.get("graph",[])[:3]+order))[:24]
    scores_by_chunk=defaultdict(float)
    for weight,items in ((1.0,bm),(1.2,vec)):
        for rank,(key,kind,digest,_) in enumerate(items):
            scores_by_chunk[key,kind,digest]+=weight/(1+rank/28)
    # Revisit raw passages only for shortlisted projects. This also provides
    # verifiable evidence for candidates introduced by tags or graph expansion.
    rows=db.execute("""SELECT c.repo,c.kind,c.part,c.body,c.section,c.section_summary,d.url,d.updated_at,
        c.digest,s.summary,d.summary FROM kb_chunks c JOIN kb_documents d USING(repo,kind)
        LEFT JOIN kb_project_summaries s USING(repo) WHERE c.repo=ANY(%s)""",(keys,)).fetchall()
    groups=defaultdict(list)
    for key,kind,part,body,section,excerpt,url,stamp,digest,summary,doc in rows:
        fields=[v.lower() for v in (body,section,excerpt,doc)]
        passage=scores_by_chunk.get((key,kind,digest),0)
        passage+=sum(w*sum(1 for t in terms if t in f)
                     for f,w in zip(fields,(.37,.32,.12,.09)))
        if kind in ('intro','meta','discovery'):
            passage+=.28
        groups[key].append(dict(repo=catalog[key]["repo"],kind=kind,part=part,text=body,section=section,
            sectionSummary=excerpt,url=url,updatedAt=stamp.isoformat(),score=passage,summary=summary or "",
            exact=5 if names.get(key,0)>=2 else 0))
    result={}
    for key in keys:
        ps=sorted(groups[key],key=lambda p:(-p['score'],p['part'],p['kind']))[:9]
        if not ps:
            continue
        peak=ps[0]['score'] or 1
        for p in ps:
            p['score']=(scores[key] or .01)*(.72+.28*p['score']/peak)
            p['routes']=ranks[key]
            if "graph" in ranks[key]:
                p['path']=paths[key]['nodes']
        result[key]=ps
    return result
