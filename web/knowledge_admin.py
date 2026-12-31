"""Catalogue and one-hop graph over current PostgreSQL project data.

Edges come from remote classification jobs. Reading evidence never visits a
source URL or starts a new classification.
"""
from datetime import timezone
import re

import knowledge_index as index
from knowledge import _LABELS, _repo
import remote_db

_PAGE = 20
_STATES = ("all", "pending", "ready", "partial", "failed", "issues")


def _page(value):
    if isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,6}", value):
        value = int(value)
    if type(value) is not int or not 1 <= value <= 10_000_000:
        raise ValueError("请指定正确的页码。")
    return value


def _time(value):
    return value.astimezone(timezone.utc).isoformat(timespec="seconds") if value else None


def _reason(status, reason):
    if status not in ("partial", "failed"):
        return ""
    # Never forward arbitrary upstream error text or server exception details.
    if reason:
        if "限流" in reason or "额度" in reason:
            return "GitHub 请求额度不足，等待重试"
        if "404" in reason:
            return "未找到公开资料（404）"
        if reason.startswith("项目官网"):
            code = re.search(r"\bHTTP [45][0-9]{2}\b", reason)
            return "项目官网未能读取" + (" · " + code[0] if code else "")
        if "README" in reason:
            return "README 未能完整读取"
    return "部分资料未能读取" if status == "partial" else "未能获取公开资料"


_PROJECTS = """
WITH docs AS (
    SELECT repo, count(*) documents, max(updated_at) updated FROM kb_documents GROUP BY repo
), segments AS (
    SELECT repo, count(*) chunks, count(*) FILTER (WHERE embedding IS NOT NULL AND model=%s) vectors
      FROM kb_chunks GROUP BY repo
), projects AS (
    SELECT p.repo,p.name,coalesce(d.documents,0) documents,coalesce(c.chunks,0) chunks,
           coalesce(c.vectors,0) vectors, greatest(d.updated,p.checked,p.discovered_at) updated,
           s.summary,f.last_error,p.last_seen,
           CASE WHEN p.failure='unavailable' THEN 'failed'
                WHEN p.failure='partial' THEN 'partial'
                WHEN p.checked IS NULL OR coalesce(c.chunks,0)=0 OR c.chunks>c.vectors THEN 'pending'
                ELSE 'ready' END state
      FROM kb_projects p LEFT JOIN docs d USING(repo) LEFT JOIN segments c USING(repo)
      LEFT JOIN kb_project_summaries s USING(repo) LEFT JOIN kb_fetch_status f USING(repo)
     WHERE strpos(p.repo,%s)>0 OR strpos(lower(s.summary),%s)>0
), matches AS (
    SELECT * FROM projects WHERE %s='all' OR state=%s OR (%s='issues' AND state IN ('failed','partial'))
), page AS (
    SELECT * FROM matches ORDER BY last_seen DESC NULLS LAST,repo LIMIT %s OFFSET %s
)
SELECT total,p.name,p.summary,p.documents,p.chunks,p.vectors,p.state,p.last_error,p.updated,
       EXISTS(SELECT 1 FROM app_appearances WHERE repo_key=p.repo)
  FROM (SELECT count(*) total FROM matches) m LEFT JOIN page p ON true
 ORDER BY p.last_seen DESC NULLS LAST,p.repo
"""


def projects(q="", status="all", page=1):
    page = _page(page)
    if not isinstance(q, str) or len(q) > 180 or "\0" in q or status not in _STATES:
        raise ValueError("请检查项目筛选条件。")
    q = q.strip().lower()
    with remote_db.connect() as db:
        rows = db.execute(_PROJECTS, (index.MODEL, q, q, status, status, status,
                                      _PAGE, (page - 1) * _PAGE)).fetchall()
    items = [dict(repo=name, source="榜单归档" if ranked else "榜外补充", summary=summary or "",
                  documents=docs, chunks=chunks, vectors=vectors, status=state, error=_reason(state, error),
                  updatedAt=_time(updated))
             for _, name, summary, docs, chunks, vectors, state, error, updated, ranked in rows if name]
    return dict(total=rows[0][0], page=page, pageSize=_PAGE, items=items)


def detail(repo, kind="", page=1):
    key, page = _repo(repo), _page(page)
    if not isinstance(kind, str) or kind and kind not in _LABELS:
        raise ValueError("资料类型无效。")
    with remote_db.connect() as db:
        project = db.execute("""SELECT p.name,s.summary FROM kb_projects p
            LEFT JOIN kb_project_summaries s USING(repo) WHERE p.repo=%s""", (key,)).fetchone()
        if not project:
            raise ValueError("知识库未收录此项目。")
        rows = db.execute("""SELECT d.kind,d.url,d.summary,d.updated_at,count(c.part),
            count(*) FILTER (WHERE c.embedding IS NOT NULL AND c.model=%s)
            FROM kb_documents d LEFT JOIN kb_chunks c USING(repo,kind)
            WHERE d.repo=%s GROUP BY d.repo,d.kind
            ORDER BY (d.kind='readme') DESC,d.kind""", (index.MODEL, key)).fetchall()
        documents = [dict(kind=k, label=_LABELS.get(k, k), url=url, summary=summary or "",
                          chunks=count, vectors=vectors, updatedAt=_time(stamp))
                     for k, url, summary, stamp, count, vectors in rows]
        if not kind and documents:
            kind = documents[0]["kind"]
        counts = {d["kind"]: d["chunks"] for d in documents}
        if kind and kind not in counts:
            raise ValueError("项目没有这类资料。")
        chunks = db.execute("""SELECT part,section,section_summary,block_type,body,
                      (embedding IS NOT NULL AND model IS NOT DISTINCT FROM %s)
            FROM kb_chunks WHERE repo=%s AND kind=%s ORDER BY part,digest LIMIT %s OFFSET %s""",
            (index.MODEL, key, kind, _PAGE, (page - 1) * _PAGE)).fetchall()
    items = [dict(part=part, section=section or "", sectionSummary=summary or "",
                  blockType=style or "text", text=text, embedded=embedded)
             for part, section, summary, style, text, embedded in chunks]
    return dict(repo=project[0], summary=project[1] or "", documents=documents, kind=kind, page=page,
                pageSize=_PAGE, total=counts.get(kind, 0), items=items)


def retry(repo):
    key = _repo(repo)
    with remote_db.connect() as db:
        # Keep the per-repo lease and backoff history owned by knowledge.fetch_next.
        row = db.execute("""UPDATE kb_projects SET due=least(due,now())
            WHERE repo=%s AND failure IN ('partial','unavailable') AND (lease IS NULL OR lease<now())
            RETURNING repo""", (key,)).fetchone()
    if not row:
        raise ValueError("项目不存在、正在采集或无需重试。")
    return {"queued": True}


RELATION_LABELS = {
    "similar": "语义相似", "alternative": "竞品替代", "dependency": "技术依赖",
    "ecosystem": "生态配套", "synergy": "协同使用", "stack": "技术栈相同",
}

# Scope the graph, progress counters and default center together. A pair can
# be classified from either endpoint. Collapse the mirror only for undirected
# kinds and retain the strongest complete judgment, including its own evidence.
_GRAPH = """
WITH projects AS MATERIALIZED (
    SELECT p.repo,p.name,p.last_seen,
           CASE WHEN j.status IN ('done','failed') THEN j.status ELSE 'pending' END AS status
      FROM kb_projects p LEFT JOIN kb_relation_jobs j USING(repo)
     WHERE %s OR p.repo=ANY(%s::text[])
), valid AS (
    SELECT r.owner,r.src,r.dst,r.kind,r.confidence,r.reason,r.evidence,
           CASE WHEN r.kind IN ('dependency','ecosystem') THEN r.src ELSE least(r.src,r.dst) END AS a,
           CASE WHEN r.kind IN ('dependency','ecosystem') THEN r.dst ELSE greatest(r.src,r.dst) END AS b
      FROM kb_relations r
      JOIN projects src ON src.repo=r.src
      JOIN projects dst ON dst.repo=r.dst
     WHERE r.src<>r.dst AND r.kind=ANY(%s::text[]) AND r.confidence BETWEEN 0 AND 100
       AND ((r.owner=r.src AND src.status='done') OR (r.owner=r.dst AND dst.status='done'))
       AND btrim(r.reason)<>'' AND jsonb_typeof(r.evidence)='array' AND r.evidence<>'[]'::jsonb
), relations AS MATERIALIZED (
    SELECT DISTINCT ON (kind,a,b) * FROM valid
     ORDER BY kind,a,b,confidence DESC,owner,src,dst
), choice AS (
    SELECT %s::text AS requested
), center AS (
    SELECT p.repo,p.status
      FROM projects p CROSS JOIN choice
      LEFT JOIN (
          SELECT endpoint,count(DISTINCT kind) AS kinds,max(confidence) AS best,count(*) AS degree
            FROM relations CROSS JOIN LATERAL (VALUES (src),(dst)) AS pair(endpoint)
           WHERE (SELECT requested FROM choice)='' GROUP BY endpoint
      ) quality ON quality.endpoint=p.repo
     WHERE requested='' OR p.repo=requested
     ORDER BY (quality.best>=75) DESC NULLS LAST,quality.kinds DESC NULLS LAST,
              quality.best DESC NULLS LAST,quality.degree DESC NULLS LAST,
              (p.status='done') DESC,p.last_seen DESC NULLS LAST,p.repo LIMIT 1
), progress AS (
    SELECT count(*) AS total,count(*) FILTER (WHERE status='done') AS done,
           count(*) FILTER (WHERE status='failed') AS failed,
           (SELECT count(*) FROM relations) AS n_edges FROM projects
)
SELECT c.repo,c.status,p.total,p.done,p.failed,p.n_edges,r.src,r.dst,r.kind,r.confidence,r.reason,r.evidence
  FROM center c CROSS JOIN progress p LEFT JOIN relations r ON c.repo IN (r.src,r.dst)
 ORDER BY r.confidence DESC,r.kind,r.src,r.dst
"""


def _edge(names, src, dst, kind, confidence, reason, sources):
    evidence = []
    for item in sources:
        if not isinstance(item, dict):
            continue
        repo = item.get("repo")
        if not isinstance(repo, str) or repo.lower() not in (src, dst):
            continue
        if not all(isinstance(item.get(k), str) and item[k].strip() for k in ("kind", "url", "excerpt")):
            continue
        if not item["url"].startswith("https://"):
            continue
        evidence.append(dict(repo=names[repo.lower()],kind=item["kind"],url=item["url"],excerpt=item["excerpt"]))
    if not evidence:
        return None
    # Excerpts are stored in classification order, which can differ from the
    # selected center and from the direction of a dependency.
    if len(evidence)>=2 and evidence[0]["repo"] != evidence[1]["repo"]:
        labels = {"中心": evidence[0]["repo"], "候选": evidence[1]["repo"],
                  "前者": evidence[0]["repo"], "后者": evidence[1]["repo"]}
        reason = re.sub(r"(?<!数据)(?<!去)(中心|候选|前者|后者)(?:项目|仓库|方)?(?!化|人|词|集|版本)",
                        lambda m: " " + labels[m[1]] + " ", reason)
        reason = re.sub(r" +([，。；、])", r"\1", " ".join(reason.split()))
    return {"from": names[src], "to": names[dst], "type": kind, "label": RELATION_LABELS[kind],
            "weight": confidence, "confidence": confidence, "reason": reason, "evidence": evidence,
            "url": evidence[0]["url"]}


def graph(repo="", allowed=None):
    """Read one-hop confirmed relations. Empty or pending results never infer links from tags."""
    key = _repo(repo) if repo != "" else ""
    scope = [] if allowed is None else sorted({_repo(r) for r in allowed})
    with remote_db.connect() as db:
        rows = db.execute(_GRAPH, (allowed is None,scope,list(RELATION_LABELS),key)).fetchall()
        if not rows:
            raise ValueError("当前范围内未收录此项目。")
        key,status,total,done,failed,n_edges = rows[0][:6]
        keys = {key} | {k for row in rows for k in row[6:8] if k}
        projects = db.execute("""SELECT p.repo,p.name,coalesce(s.summary,''),
                EXISTS(SELECT 1 FROM app_appearances a WHERE a.repo_key=p.repo)
            FROM kb_projects p LEFT JOIN kb_project_summaries s USING(repo)
            WHERE p.repo=ANY(%s::text[])""", (sorted(keys),)).fetchall()
    nodes = {k:dict(repo=name,summary=summary,source="榜单归档" if ranked else "榜外补充")
             for k,name,summary,ranked in projects}
    names = {k:n["repo"] for k,n in nodes.items()}
    edges, ordered = [], {key: nodes[key]}
    for row in rows:
        src,dst = row[6:8]
        if src not in names or dst not in names:
            continue
        edge = _edge(names,*row[6:])
        if edge:
            edges.append(edge)
            other = dst if src == key else src
            ordered[other] = nodes[other]
    return dict(repo=names[key],nodes=list(ordered.values()),edges=edges,status=status,
                progress=dict(total=total,done=done,failed=failed,relations=n_edges))
