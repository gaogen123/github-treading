"""Evidence-backed DIY component discovery. Never download or execute source code."""
from collections import defaultdict
import logging
import re
import time

import knowledge
import knowledge_admin
import knowledge_fetch as fetch
import knowledge_index as index
import knowledge_search
import knowledge_structure
import remote_db
import wiki_retrieval
from web_fetch import Reader
from web_projects import _API, _json, _readme
from web_search import _SECRET


log = logging.getLogger(__name__)
_GH = "https://github.com/"
_PACKAGE = re.compile(
    r"\b(?:npm (?:i|install)|(?:pnpm|bun|yarn|uv|poetry|cargo) add|go get|pip3? install|"
    r"composer require|dotnet add package|gem install)[ \t]+[\w@'\"]"
    r"|\bfrom [\w.]+ import |\bimport [\w@{]|\b(?:from|require\() *['\"][\w@]"
    r"|\b(?:packages|components|modules|src|libs)/[\w.-]+", re.I)
_INTERFACE = re.compile(
    r"\b(?:api|sdk|integrat\w*|libraries|library|plugin|component|module|usage|example|quickstart|"
    r"install\w*|getting started|client|endpoint|adapter|import|extension|embed\w*)\b"
    r"|组件|接入|集成|示例|安装|模块|插件|接口|嵌入", re.I)
_NOISE = re.compile(
    r"ignore (?:all |any )?(?:previous|prior|above)|(?:system|developer) (?:message|prompt)"
    r"|忽略.{0,9}(?:指令|提示)|(?:^|\n)\s*(?:system|assistant|developer):|<script"
    r"|\b(?:curl|wget)\b[^\n]*\|\s*(?:sudo\s+)?(?:ba)?sh\b|BEGIN [A-Z ]*PRIVATE KEY", re.I)
_TRIVIAL = {"and", "or", "using", "sdk", "api", "tool", "library", "open", "source",
            "project", "app", "web", "framework", "开源", "项目", "应用", "组件", "软件", "工具"}


def _safe(text):
    return bool(isinstance(text, str) and text.strip() and not _SECRET.search(text) and not _NOISE.search(text))


def _terms(query):
    _, terms = knowledge_search.rewrite(query)
    return [t for t in terms if t and t not in _TRIVIAL]


def _matches(terms, text):
    # Short names such as UI and Go should not match "build" and "Django".
    lower = text.lower()
    return {t for t in terms if t in lower and (len(t)>3 or not t.isascii() or
            re.search(r"(?<![a-z0-9])"+re.escape(t)+r"(?![a-z0-9])",lower))}


def _select(rows, terms):
    """Return verbatim passages: one matching feature and one integration anchor."""
    choices = []
    for kind, url, text, section in rows:
        if not _safe(text) or len(text) < 12 or not _safe(section or "-"):
            continue
        if kind == "meta" and not any(not line.startswith(("GitHub ","语言 ","许可证 ","最近推送 "))
                                      for line in text.splitlines()[1:] if line.strip()):
            continue
        try:
            fetch._url(url, kind)
        except ValueError:
            continue
        if not _safe(url):
            continue
        header = (section or "")[:100]
        body = text[:440]
        raw = (header+" "+body).lower()
        matches = _matches(terms, raw)
        hook = 2 if _PACKAGE.search(body) else int(bool(_INTERFACE.search(raw)))
        if kind != "readme":
            hook = min(1, hook)
        choices.append((matches, hook, kind == "readme", dict(url=url, text=body, section=header)))
    if not choices:
        return [], set(), 0
    best = max(choices, key=lambda p:(len(p[0]), p[2], p[1], min(len(p[3]["text"]),180)))
    anchor = max(choices, key=lambda p:(p[1], len(p[0]), p[2]))
    evidence = [best[3]]
    if anchor[1] and anchor[3]["text"] != best[3]["text"]:
        evidence.append(anchor[3])
    return evidence, best[0] | anchor[0], anchor[1]


def _field(text, name):
    match = re.search("^"+name+r" ([^\r\n]{1,60})$", text, re.M)
    return match[1] if match and _safe(match[1]) else ""


def _candidate(repo, origin, summary, meta, stars, rows, terms, hints, rank):
    if not fetch._valid(repo) or "GitHub 已归档" in meta.splitlines():
        return None
    evidence, hits, hook = _select(rows, terms)
    if not evidence:
        return None
    key = repo.lower()
    summary = " ".join(summary.split())[:230] if _safe(summary) else ""
    support = _matches(terms, repo+" "+summary+" "+meta[:450])
    suggested = key in hints
    # A passing mention in a gallery or a lone Chinese bigram is a poor component match.
    strong_passage = len(hits) > 1 and any(t.isascii() or len(t) >= 4 for t in hits)
    if not suggested and (not hits or not (support or strong_passage)):
        return None
    license_id = _field(meta, "许可证")
    if not re.fullmatch(r"[A-Za-z0-9.+-]+", license_id) or license_id in ("NOASSERTION", "OTHER"):
        license_id = "未知"
    score = rank + min(4, len(support)) * .65 + min(4, len(hits)) * .4 + hook * .45
    if suggested:
        score += 4.5 - .3 * hints.index(key)
    if license_id != "未知":
        score += .3
    if type(stars) != int or stars < 0:
        stars = None
    return score, dict(repo=repo, url=_GH+repo, language=_field(meta,"语言"),
        license=license_id, stars=stars, origin=origin, summary=summary, evidence=evidence)


def _ranks(query, catalog, stop):
    # The decomposition step already supplied a search query. Avoid a second Codex rewrite.
    ranks = defaultdict(float)
    if not catalog:
        return ranks
    for wiki in (True, False):
        if stop.is_set():
            break
        try:
            if wiki:
                pages = wiki_retrieval.search(query, limit=10)
                names = [p["key"] for p in pages if p["kind"] == "project"]
            else:
                names = [p["repo"] for p in index.search(query, list(catalog), limit=10)]
            for i, key in enumerate(names):
                if key.lower() in catalog:
                    ranks[key.lower()] += 1 / (1 + i / 4)
        except Exception as exc:
            log.warning("DIY search channel %s unavailable (%s)", "wiki" if wiki else "index", type(exc).__name__)
    return ranks


def _stored(catalog, ranks, terms, hints, width=12):
    keys = list(dict.fromkeys([k for k in hints if k in catalog] +
                                sorted(ranks, key=ranks.get, reverse=True)[:width]))
    if not keys:
        return []
    with remote_db.connect() as db:
        info = db.execute("""SELECT p.repo,coalesce(t.entry->>'brief',w.summary,m.summary,''),
                coalesce(m.body,''),a.stars_total
            FROM kb_projects p LEFT JOIN app_project_tags t ON t.repo_key=p.repo
            LEFT JOIN kb_wiki w ON w.kind='project' AND w.key=p.repo AND w.active
            LEFT JOIN kb_documents m ON m.kind='meta' AND m.repo=p.repo
            LEFT JOIN LATERAL (SELECT stars_total FROM app_appearances WHERE repo_key=p.repo
                ORDER BY day DESC,period LIMIT 1) a ON true
            WHERE p.repo=ANY(%s)""",(keys,)).fetchall()
        passages = defaultdict(list)
        for repo, kind, url, body, section in db.execute("""SELECT repo,kind,d.url,c.body,c.section
            FROM kb_chunks c JOIN kb_documents d USING(repo,kind)
            WHERE repo=ANY(%s) AND kind IN ('readme','meta','website')
            ORDER BY repo,kind,part""",(keys,)):
            passages[repo].append((kind,url,body,section))
    out = []
    for key, summary, meta, stars in info:
        origin = "archive" if catalog[key]["source"] == "榜单归档" else "knowledge"
        row = _candidate(catalog[key]["repo"],origin,summary,meta,stars,passages[key],
                         terms,hints,ranks.get(key,0))
        if row:
            out.append(row)
    return out


def _remember(name, docs):
    """An interactive discovery can race the scheduled importer. Never overwrite it."""
    key = knowledge._repo(name)
    with remote_db.connect() as db:
        created = db.execute("""INSERT INTO kb_projects(repo,name,origin,github_url)
            VALUES(%s,%s,'web',%s) ON CONFLICT(repo) DO NOTHING RETURNING repo""",
            (key,name,_GH+name)).fetchone()
        if not created:
            return
        new = []
        for kind, url, text in docs:
            if db.execute("""INSERT INTO kb_documents(repo,kind,url,body,digest)
                    VALUES(%s,%s,%s,%s,%s) ON CONFLICT(repo,kind) DO NOTHING""",
                    (key,kind,url,text,index._digest(text))).rowcount:
                new.append((key,kind,text))
        if new:
            index.record_versions(db,[(repo,kind) for repo,kind,_ in new])
            index._replace(db,new)


def _public_candidate(reader, name, terms, hints, stop):
    # Only allow a verified public repository identity and its README, not arbitrary links.
    data = _json(reader(_API+name,name+" · GitHub","github"))
    if not fetch._public(data) or data["full_name"].lower()!=name.lower() or data.get("archived"):
        return None
    if stop.is_set():
        return None
    repo = data["full_name"]
    license_info = data.get("license") or {}
    spdx = license_info.get("spdx_id") if isinstance(license_info,dict) else ""
    desc = " ".join(fetch._clean(data.get("description"),600).split())
    lines = [repo, desc]
    for label, value in (("语言",data.get("language")), ("许可证",spdx), ("最近推送",data.get("pushed_at"))):
        value = fetch._clean(value,60)
        if value and "\n" not in value:
            lines.append(label+" "+value)
    meta = "\n".join(filter(None, lines))
    if not _safe(meta):
        return None
    docs = [("meta",_GH+repo,meta)]
    url, raw = _readme(name,reader,stop)
    if stop.is_set():
        return None
    if raw and reader.sources.get(url,"").lower()==(_GH+repo+"#readme").lower():
        readme = fetch._clean(raw,markdown=True)
        if readme:
            docs.append(("readme",_GH+repo+"#readme",readme))
    rows = [(kind,url,p["body"],p["section"]) for kind,url,text in docs
            for p in knowledge_structure.document(text)[1]]
    item = _candidate(repo,"web",desc,meta,data.get("stargazers_count"),rows,terms,hints,0)
    if item and not stop.is_set():
        try:
            _remember(repo,docs)
        except Exception as exc:
            log.warning("DIY public source not archived (%s)", type(exc).__name__)
    return item


def research(module, online, stop, *, expand=False):
    """Collect bounded candidates, never passing the user's project description to GitHub."""
    if stop.is_set():
        return []
    names = {}
    for name in module.get("repos",[]) or []:
        if fetch._valid(name):
            names.setdefault(name.lower(),name)
    hints = list(names)[:5]
    query = (module.get("query") or module.get("name") or "").replace("\0","").strip()[:180]
    terms = _terms(query)
    catalog, results = {}, []
    try:
        catalog = knowledge._catalogue(external=True)
        ranks = _ranks(query,catalog,stop) if query else {}
        if expand and catalog and not stop.is_set():
            try:
                ranked=knowledge_search.retrieve(query,catalog,limit=14,stop=stop)
                for i,row in enumerate(ranked["results"]):
                    key=row["repo"].lower()
                    if key in catalog:
                        ranks[key]=ranks.get(key,0)+2/(1+i/5)
            except InterruptedError:
                raise
            except Exception as exc:
                log.warning("DIY extra retrieval unavailable (%s)",type(exc).__name__)
        if not stop.is_set():
            results = _stored(catalog,ranks,terms,hints,26 if expand else 16)
    except Exception as exc:
        log.warning("DIY local catalogue unavailable (%s)", type(exc).__name__)
    missing = [names[k] for k in hints if k not in catalog][:(4 if expand else 2)]
    if online and missing and not stop.is_set():
        reader = Reader(lambda event:None,stop,set(missing))
        reader.deadline = time.monotonic()+(28 if expand else 14)
        try:
            for name in missing:
                if stop.is_set() or time.monotonic() >= reader.deadline:
                    break
                try:
                    item = _public_candidate(reader,name,terms,hints,stop)
                    if item:
                        results.append(item)
                except Exception as exc:
                    log.warning("DIY GitHub lookup unavailable (%s)", type(exc).__name__)
        finally:
            reader.close()
    if stop.is_set():
        return []
    results.sort(key=lambda x:(-x[0],-(x[1]["stars"] or 0),x[1]["repo"]))
    return [item for _,item in results[:(20 if expand else 10)]]


def _source(kind, title, url, excerpt):
    if not all(_safe(v) for v in (title, url, excerpt)):
        return None
    try:
        fetch._url(url, "website")
    except ValueError:
        return None
    return dict(kind=kind, title=title[:150], url=url, excerpt=" ".join(excerpt.split())[:320])


def _wiki_source(key, revision, page, terms):
    """Use the published revision's own citations, never a guessed Wiki URL."""
    choices = []

    def add(label, text, ref):
        source = _source("wiki", f"{key} · Wiki v{revision} · {label}", ref.get("url"), text)
        if source:
            score = len(_matches(terms, str(label)+" "+text))
            choices.append(((score, ref.get("kind")=="readme", bool(_INTERFACE.search(text))), source))

    refs = {r["id"]: r for r in page.get("refs", []) if isinstance(r, dict)
            and r.get("repo") == key and isinstance(r.get("id"), str) and _safe(r.get("text"))}
    heading = "项目说明"
    for line in (page.get("markdown") or "").splitlines():
        if line.startswith("#"):
            heading = line.lstrip("# ").strip()[:60]
            continue
        for cite in re.findall(r"\[(S\d+)\]", line):
            if cite in refs:
                add(heading, re.sub(r"\[S\d+\]", "", line).strip(), refs[cite])
                break
    if not choices:
        # Before compilation, sections are distilled from README chunks only.
        sources = {s.get("kind"): s for s in page.get("sources", []) if isinstance(s, dict)}
        if "readme" in sources:
            for section in page.get("sections", []):
                if isinstance(section, dict):
                    add(section.get("label", "README"), section.get("text"), sources["readme"])
        for kind, ref in sources.items():
            add(ref.get("label", kind), ref.get("text"), ref)
    return max(choices, key=lambda row: row[0])[1] if choices else None


def _graph_edges(keys):
    """Read direct relations for the shortlist in one indexed query, preserving direction."""
    with remote_db.connect() as db:
        rows = db.execute("""SELECT r.src,r.dst,r.kind,r.confidence,r.reason,r.evidence
            FROM kb_relations r JOIN kb_relation_jobs j ON j.repo=r.owner
            WHERE j.status='done' AND r.confidence>=80 AND r.kind<>'stack'
                AND (r.src=ANY(%s) OR r.dst=ANY(%s))
            ORDER BY r.confidence DESC,r.kind,r.src,r.dst,r.owner LIMIT 200""", (keys, keys)).fetchall()
    seen = set()
    for src, dst, kind, confidence, reason, proof in rows:
        if not (fetch._valid(src) and fetch._valid(dst) and _safe(reason)
                and isinstance(proof, list) and kind in knowledge_admin.RELATION_LABELS):
            continue
        directed = kind in ("dependency", "ecosystem")
        pair = (kind, src, dst) if directed else (kind, *sorted((src, dst)))
        if pair in seen:
            continue
        edge = knowledge_admin._edge({src: src, dst: dst}, src, dst, kind, confidence, reason, proof)
        if not edge:
            continue
        arrow = "→" if directed else "↔"
        title = f"{src} {arrow} {dst} · {edge['label']} {confidence}%"
        citations = {}
        for ref in edge["evidence"]:
            source = _source("graph", title, ref["url"], edge["reason"]+" · "+ref["excerpt"])
            if source:
                citations[ref["repo"]] = source
        if src in citations and dst in citations:
            seen.add(pair)
            yield src, dst, confidence, citations


def enrich(module, candidates, stop):
    """Expand once via verified peers and collect traceable evidence for the Agent."""
    stats = dict(graph=0, wiki=0)
    if not candidates or stop.is_set():
        return [], stats
    items = {c["repo"].lower(): dict(c, researchSources=[]) for c in candidates}
    terms = _terms((module.get("query") or module.get("name") or "")[:180])
    edges = []
    try:
        edges = list(_graph_edges(list(items)))
        ranks = {}
        for src, dst, confidence, _ in edges:
            for peer in (src, dst):
                if peer not in items:
                    ranks.setdefault(peer, confidence/100)
        if ranks and terms and not stop.is_set():
            # A graph edge is a lead, never a hint that bypasses feature matching.
            ranks = dict(list(ranks.items())[:12])
            catalog = knowledge._catalogue(list(ranks), external=True)
            matches = _stored(catalog, {k:v for k,v in ranks.items() if k in catalog}, terms, [])
            for _, item in sorted(matches, key=lambda row: -row[0])[:4]:
                items[item["repo"].lower()] = dict(item, researchSources=[])
    except Exception as exc:
        log.warning("DIY graph enrichment unavailable (%s)", type(exc).__name__)
    if stop.is_set():
        return [], stats
    for src, dst, _, citations in edges:
        if src not in items or dst not in items:
            continue
        attached = False
        for key in (src, dst):
            sources = items[key]["researchSources"]
            if len(sources) < 2:
                sources.append(citations[key])
                attached = True
        stats["graph"] += int(attached)
    try:
        with remote_db.connect() as db:
            pages = db.execute("""SELECT key,revision,content - 'relations' FROM kb_wiki w
                JOIN kb_wiki_versions v USING(kind,key,revision)
                WHERE w.kind='project' AND w.active AND w.key=ANY(%s)""", (list(items),)).fetchall()
        for key, revision, page in pages:
            if stop.is_set():
                return [], dict(graph=0, wiki=0)
            try:
                source = _wiki_source(key, revision, page, terms)
            except (AttributeError, TypeError, ValueError):
                continue
            if source:
                items[key]["researchSources"].insert(0, source)
                stats["wiki"] += 1
    except Exception as exc:
        log.warning("DIY Wiki enrichment unavailable (%s)", type(exc).__name__)
    for item in items.values():
        if item.get("origin") in ("knowledge", "archive") and item.get("evidence"):
            ref = item["evidence"][0]
            source = _source("knowledge", item["repo"]+" · 项目资料", ref["url"], ref["text"])
            if source:
                item["researchSources"].append(source)
    return list(items.values()), stats
