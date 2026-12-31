"""Local retrieval policy. Only mTLS model inference and SQL run on the data host."""
from collections import defaultdict
import math
import re
import time

import knowledge_index as index
import remote_db
import query_expansion
import rank_routes


# Bidirectional terminology, independent of the repository catalogue.
_TERMS = (
    ("视频", "video"), ("动画", "animation", "motion graphics"), ("渲染", "rendering"),
    ("剪辑", "video editing"), ("编程生成", "用代码制作", "用代码生成", "programmatic"),
    ("产品宣传片", "宣传片", "product demo", "promo video"),
    ("数据库迁移", "database migration"), ("问答", "question answering"),
    ("截图", "screenshot"), ("生成代码", "code generation"), ("前端", "frontend"),
    ("语音识别", "speech recognition", "transcription", "asr"), ("转文字", "speech to text"),
    ("文字转语音", "语音合成", "text to speech", "tts"), ("工作流", "workflow"),
    ("图像", "图片", "image"), ("向量库", "向量数据库", "vector database"),
    ("开源", "open source"), ("知识库", "knowledge base"), ("知识图谱", "knowledge graph"),
    ("检索增强", "rag", "retrieval augmented generation"), ("重排", "reranker", "rerank"),
    ("大语言模型", "大模型", "llm"), ("本地运行", "本地推理", "local inference"),
    ("智能体", "agent"), ("网页", "web page"), ("浏览器", "browser"), ("自动化", "automation"),
    ("文档解析", "document parsing"), ("数据血缘", "lineage"), ("数据治理", "data governance"),
    ("量化", "quantitative"), ("交易", "trading"), ("金融", "finance"),
    ("机器人", "robotics", "robot"), ("物理仿真", "physics simulation", "physics engine"),
    ("自动驾驶", "辅助驾驶", "driver assistance", "self-driving"), ("三维", "3d"),
    ("时序", "时间序列", "time series"), ("告警", "alerting"), ("监控", "monitoring"),
    ("日志", "log aggregation", "logging"), ("容器", "container"), ("漏洞", "vulnerability"),
    ("安装", "installation", "install"), ("部署", "deployment", "deploy"),
    ("许可证", "开源协议", "license"), ("快速入门", "快速开始", "getting started", "quick start"),
    ("使用示例", "用法", "usage", "examples"), ("性能", "performance", "benchmark"),
)
_WORDS = re.compile(r"[a-z0-9][a-z0-9_+#.-]*|[\u3400-\u9fff]+")
_NOISE = re.compile(r"^(?:请问|麻烦|帮我|请|推荐|找出|查找|介绍|一下|几个|有哪些|我想要|我想|适合|可以|能否|有没有|用于)+")
_STOP = {"the","a","is","of","and","for","to","with","in","how","i","can","介绍","如何","推荐","项目","工具","开源","哪些","支持","怎么","一个","使用","进行","什么","可以","软件"}


def rewrite(query):
    raw = query.lower().strip()
    phrase = _NOISE.sub("", raw).strip(" ？?。！!") or raw
    phrase = re.sub(r"(?:有哪些|的开源项目|的项目|的工具|有哪些项目|的开源工具)$", "", phrase) or raw
    words = _WORDS.findall(phrase)
    matches, extra = [], []
    rest = phrase
    for group in _TERMS:
        hit = next((t for t in group if (t in phrase if not t.isascii() else
                    re.search(r"(?<![a-z0-9])"+re.escape(t)+r"(?![a-z0-9])", phrase))), None)
        if hit:
            matches.append(hit)
            rest = rest.replace(hit, " ")
            extra.extend(t for t in group if t != hit)
    literals = [w for w in words if w.isascii() and w not in _STOP and len(w)>1]
    other = [w for w in _WORDS.findall(rest) if not w.isascii() and w not in _STOP and len(w)>1]
    if not matches:
        other += index._terms(phrase)
    terms = list(dict.fromkeys(t for t in literals + matches + extra + other
                               if t not in _STOP and len(t) > 1))[:16]
    return phrase, terms or [phrase]


# Project, document and section summaries guide routing. All evidence is drawn from
# actual matching source chunks. Limit candidates per repo before reranking.
_SQL = """
WITH projects AS MATERIALIZED (
    SELECT p.repo, coalesce(s.summary,'') AS summary,
           (SELECT count(*) FROM unnest(%s::text[]) term
              WHERE strpos(lower(coalesce(s.summary,'')),term)>0) AS summary_hits
    FROM kb_projects p LEFT JOIN kb_project_summaries s USING(repo)
    WHERE p.repo=ANY(%s::text[])
), documents AS MATERIALIZED (
    SELECT d.repo,d.kind,p.summary_hits,
           (SELECT count(*) FROM unnest(%s::text[]) term
              WHERE strpos(lower(d.summary COLLATE "C"),term)>0) AS doc_hits
    FROM kb_documents d JOIN projects p USING(repo)
), normalized AS MATERIALIZED (
    SELECT c.repo,c.kind,c.digest,c.part,
        CASE WHEN c.repo=%s THEN 5 WHEN strpos(c.repo,%s)>0 THEN 1.5 ELSE 0 END AS exact,
        CASE WHEN c.model=%s THEN 1-(c.embedding <=> %s::vector) END AS similarity,
        lower(c.body COLLATE "C") || ' ' || c.repo AS contents,
        lower(c.section COLLATE "C") AS title,
        lower(c.section_summary COLLATE "C") AS excerpt,p.summary_hits,p.doc_hits
    FROM kb_chunks c JOIN documents p USING(repo,kind)
), hits AS (
    SELECT repo,kind,digest,part,exact,similarity,summary_hits,doc_hits,
        ({keywords}) AS keywords, ({heading}) AS heading, ({excerpt}) AS section_hits
    FROM normalized
), scored AS MATERIALIZED (
    SELECT repo,kind,digest,part,exact,keywords,similarity,heading,summary_hits,
           exact + least(6,keywords)*0.52 + least(3,heading)*0.5 + least(5,summary_hits)*0.36
           + least(4,doc_hits)*0.14 + least(4,section_hits)*0.18
           + greatest(0,similarity-0.7)*13
           + CASE WHEN kind IN ('meta','intro','discovery') THEN 0.28 ELSE 0 END AS score
    FROM hits
), ranked AS (
    SELECT *, row_number() OVER(PARTITION BY repo ORDER BY score DESC,part,kind,digest) AS pos
    FROM scored
    WHERE exact>0 OR keywords>0 OR heading>0 OR similarity>=0.76
          OR (summary_hits>0 AND part=0) OR %s
), best AS (
    SELECT repo,max(score) AS peak FROM ranked WHERE pos=1
    GROUP BY repo ORDER BY peak DESC,repo LIMIT 24
)
SELECT r.repo,c.kind,c.part,c.body,c.section,c.section_summary,d.url,d.updated_at,
       r.score,p.summary,r.exact,r.pos
FROM ranked r JOIN best b USING(repo)
JOIN kb_chunks c USING(repo,kind,digest) JOIN kb_documents d USING(repo,kind)
JOIN projects p USING(repo)
WHERE r.pos<=6
ORDER BY b.peak DESC,r.repo,r.pos
"""


def _candidates(query, catalog, terms, phrase, vector):
    with remote_db.connect() as db:
        if db.execute("""SELECT to_regclass('kb_bm25') IS NOT NULL
            AND to_regclass('kb_relations') IS NOT NULL""").fetchone()[0]:
            return rank_routes.recall(db,query,catalog,terms,phrase,vector)
    # Migration fallback while a legacy installation lacks the new tables.
    # The expression count is bounded by rewrite(). Terms remain bound parameters.
    def hits(field):
        return " + ".join([f"(strpos({field},%s)>0)::int"]*len(terms))
    sql = _SQL.format(keywords=hits("contents"),heading=hits("title"),excerpt=hits("excerpt"))
    with remote_db.connect() as db:
        rows = db.execute(sql, (terms, list(catalog), terms, query.lower(), phrase, index.MODEL,
                                 index._json(vector) if vector else None, *terms, *terms, *terms,
                                 len(catalog)==1)).fetchall()
    groups = defaultdict(list)
    for key,kind,part,text,section,section_summary,url,stamp,score,summary,exact,pos in rows:
        if key in catalog:
            groups[key].append(dict(repo=catalog[key]["repo"],kind=kind,part=part,text=text,
                section=section,sectionSummary=section_summary,url=url,updatedAt=stamp.isoformat(),
                score=float(score),summary=summary,exact=float(exact)))
    return groups


def _select(group, count):
    # Avoid identical copies across README / website and prefer complementary sections.
    picked, rest, sections, bodies = [], [], set(), set()
    for p in group:
        body = " ".join(p["text"].lower().split())[:220]
        if not body or body in bodies:
            continue
        bodies.add(body)
        key = p["kind"], p["section"]
        (rest if key in sections else picked).append(p)
        sections.add(key)
    return (picked + rest)[:count]


def _rerank(phrase, first):
    passages = [f"{p['repo']}\n{p['summary'][:140]}\n{p['section'][:120]}\n{p['text']}" for p in first]
    data = remote_db.inference(passages, query=phrase, rank=True)
    scores = data.get("scores")
    if (data.get("reranker") != remote_db.RANK_MODEL or not isinstance(scores,list)
            or len(scores)!=len(passages) or any(type(s) not in (int,float) or not math.isfinite(s) for s in scores)):
        raise ValueError("无效的重排结果")
    return scores


def retrieve(query, catalog, limit=8, stop=None):
    start = time.monotonic()
    phrase, terms = rewrite(query)
    warnings = []
    extra,mode=query_expansion.expand(query,stop) if catalog else ([], "rules")
    terms=list(dict.fromkeys(terms[:10]+extra+terms[10:]))[:20]
    if mode=="fallback":
        warnings.append("Codex 改写暂不可用，已使用词表扩展。")
    if stop and stop.is_set():
        raise InterruptedError()
    vector = None
    if catalog:
        try:
            vector = index._vectors([phrase], query=True)[0]
        except Exception:
            warnings.append("向量服务暂不可用，已使用其他召回方式。")
    groups = _candidates(query,catalog,terms,phrase,vector) if catalog else {}
    count = 5 if len(catalog)==1 else 3
    selected = {repo:_select(ps,count) for repo,ps in groups.items()}
    # Each shortlisted project receives at least one cross-encoder comparison.
    batch = [ps[i] for i in range(count) for ps in selected.values() if i<len(ps)][:24]
    ranked = False
    if batch:
        try:
            scores = _rerank(phrase,batch)
            ranked = True
        except Exception:
            warnings.append("远程重排暂不可用，已按混合检索结果排序。")
    peak = max((p["score"] for p in batch),default=1) or 1
    for ps in selected.values():
        for p in ps:
            p["score"] = p["score"]/peak
    if ranked:
        for p,logit in zip(batch,scores):
            p["relevance"] = 1/(1+math.exp(-max(-40,min(40,logit))/2))
    results = []
    for key, ps in selected.items():
        if not ps:
            continue
        for p in ps:
            if ranked:
                p["score"] = .40*p["score"] + .60*p.get("relevance",0)
            p["score"] = round(p["score"],5)
        ps.sort(key=lambda p:p["score"],reverse=True)
        score = ps[0]["score"]
        if ps[0]["exact"] >= 5:
            score = 1.0
        summary = ps[0]["summary"]
        routes=ps[0].get("routes",{})
        path=ps[0].get("path",[])
        for p in ps:
            p.pop("routes",None)
            p.pop("path",None)
            p.pop("summary")
            p.pop("exact")
        results.append(dict(repo=catalog[key]["repo"],source=catalog[key]["source"],
                            summary=summary,score=score,passages=ps,routes=routes,path=path))
    results.sort(key=lambda r:-r["score"])
    return dict(query=query,terms=terms,expansion=mode,expandedTerms=extra,results=results[:limit],reranked=ranked,
                warning=" ".join(warnings),elapsedMs=round((time.monotonic()-start)*1000))


# Public smoke-test queries with representative, non-exhaustive positive labels.
CASES = [
    ("用 React 生成视频", ["remotion-dev/remotion"]),
    ("多语言语音识别和转文字", ["openai/whisper"]),
    ("开源时间序列监控和告警", ["prometheus/prometheus"]),
    ("用自然语言控制浏览器自动化", ["browser-use/browser-use"]),
    ("将网页截图转换成前端代码", ["abi/screenshot-to-code"]),
    ("机器人动力学与物理仿真引擎", ["google-deepmind/mujoco"]),
    ("可视化工作流自动化平台", ["n8n-io/n8n"]),
    ("开源辅助驾驶系统", ["commaai/openpilot"]),
]


def compare(query, repo=None):
    from knowledge import _catalogue, _repo
    if not isinstance(query,str) or not 1<=len(query.strip())<=180 or "\x00" in query:
        raise ValueError("请输入 1 到 180 个字符的检索词。")
    query = query.strip()
    catalog = _catalogue([_repo(repo)] if repo is not None else None,True)
    result = retrieve(query,catalog)
    base_start = time.monotonic()
    old = index.search(query,list(catalog),limit=8)
    result["baseline"] = [catalog[d["repo"]]["repo"] for d in old]
    result["baselineMs"] = round((time.monotonic()-base_start)*1000)
    if index.last_warning():
        result["warning"] += " 对照组：" + index.last_warning()
    return result
