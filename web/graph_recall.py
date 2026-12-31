"""Scope-first graph recall, with evidence and direction preserved on each hop."""
from collections import defaultdict

import remote_db


def adjacency(db,scope,kind=None):
    result=defaultdict(list)
    rows=db.execute("""SELECT DISTINCT ON(r.src,r.dst,r.kind) r.src,r.dst,r.kind,
        r.confidence,r.reason,r.evidence FROM kb_relations r JOIN kb_relation_jobs j ON j.repo=r.owner
        WHERE j.status='done' AND r.confidence>=70 AND r.src=ANY(%s) AND r.dst=ANY(%s)
            AND (%s::text IS NULL OR r.kind=%s)
        ORDER BY r.src,r.dst,r.kind,r.confidence DESC,r.owner""",(scope,scope,kind,kind))
    from knowledge_admin import _edge
    names={k:k for k in scope}
    for src,dst,typ,conf,why,sources in rows:
        edge=_edge(names,src,dst,typ,conf,why,sources)
        if edge:
            result[src].append((dst,edge))
            result[dst].append((src,edge))
    return result


def walk(adj,seeds,hops):
    # Keep the strongest bounded paths. Traversal never turns a reverse link
    # into a forward dependency or claims transitivity.
    results={}
    frontier=[(1/(1+0.14*i),[key],[]) for i,key in enumerate(seeds)]
    for depth in range(1,hops+1):
        layer={}
        for weight,nodes,edges in frontier:
            for peer,edge in adj.get(nodes[-1],[]):
                if peer in nodes or peer in seeds:
                    continue
                value=weight*edge['confidence']/100
                if edge['type']=='stack':
                    value*=.69
                if depth>1:
                    value*=.66
                if value>layer.get(peer,(0,))[0]:
                    layer[peer]=(value,nodes+[peer],edges+[edge])
        frontier=sorted(layer.values(),key=lambda p:-p[0])[:80]
        for value,nodes,edges in frontier:
            if value>results.get(nodes[-1],{}).get("score",0):
                results[nodes[-1]]=dict(score=round(value,5),nodes=nodes,edges=edges)
    return dict(sorted(results.items(),key=lambda v:-v[1]["score"]))


def paths(repo,hops=2,allowed=None,kind=None,limit=12):
    from knowledge import _repo
    from knowledge_admin import RELATION_LABELS
    key=_repo(repo)
    if isinstance(hops,str) and hops in ("1","2","3"):
        hops=int(hops)
    if type(hops)!=int or not 1<=hops<=3 or kind and kind not in RELATION_LABELS:
        raise ValueError("请选择一至三跳和有效关系类型。")
    with remote_db.connect() as db:
        names=dict(db.execute("SELECT repo,name FROM kb_projects WHERE %s OR repo=ANY(%s::text[])",
                              (allowed is None,list(allowed or []))).fetchall())
        if key not in names:
            raise ValueError("当前范围内未收录此项目。")
        adj=adjacency(db,list(names),kind or None)
    routes=walk(adj,[key],hops)
    selected=[]
    # Exact depth for browsing, one best path per endpoint.
    for path in routes.values():
        if len(path["edges"])==hops:
            selected.append(dict(nodes=[names[k] for k in path['nodes']],edges=path['edges']))
    return dict(repo=names[key],paths=selected[:limit],total=len(selected),hops=hops,
                note="每一步均有单独的关系依据。间接关联不代表首尾项目存在直接依赖。")
