"""Trending Agent research session. Only grounded choices cross into the builder."""

import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from threading import Lock

import agent_api
import codex_bridge
import diy_research as research
import dynamic_tools

log = logging.getLogger(__name__)
READ = {
    "search_knowledge": "检索知识库",
    "read_evidence": "核对原文",
    "wiki_search": "检索 Wiki",
    "wiki_read_page": "阅读 Wiki",
    "read_wiki": "核查 Wiki",
    "project_graph": "查询关系图谱",
}


def _packet(row):
    return {
        **{k: row.get(k) for k in ("repo", "language", "stars", "license", "summary")},
        "evidence": [e["text"][:250] for e in row["evidence"][:2]],
        "sources": [
            [s["title"], s["excerpt"][:160]]
            for s in row.get("researchSources", [])
            if s["kind"] != "knowledge"
        ],
    }


def _suggestions(raw, passages):
    """Resolve a proposed quote against this module and repo's original text only."""
    if not isinstance(raw, list):
        return []
    verified, names = [], set()
    for suggestion in raw:
        if not isinstance(suggestion, dict):
            continue
        fields = [suggestion.get(k) for k in ("name", "reason", "evidence")]
        if not all(research._safe(value) for value in fields):
            continue
        name, reason, quote = (" ".join(value.split()) for value in fields)
        if len(name) > 50 or len(reason) > 200 or not 8 <= len(quote) <= 180:
            continue
        if name.casefold() in names:
            continue
        for passage in passages:
            text, url = passage.get("text"), passage.get("url")
            if not research._safe(text) or not research._safe(url):
                continue
            if quote not in " ".join(text.split()):
                continue
            try:
                research.fetch._url(url, "website")
            except ValueError:
                continue
            verified.append(
                {"name": name, "reason": reason, "evidence": quote, "url": url}
            )
            names.add(name.casefold())
            break
        if len(verified) >= 3:
            break
    return verified


def _retrieve(module, online, stop):
    # Include hybrid retrieval + remote reranking on the first pass too.
    rows = research.research(module, online, stop, expand=True)
    if stop.is_set():
        raise InterruptedError
    return research.enrich(module, rows, stop)


class Review:
    """Share the chat agent's read tools, with module-scoped results and no write tools."""

    def __init__(self, modules, stop, progress):
        self.modules = {m["id"]: m for m in modules}
        self.stop, self.progress = stop, progress
        self.rows, self.stats = {}, {}
        self.passages = {}
        self.reader = None
        self.lock = Lock()
        self.closed = False
        self.specs = []

    def collect(self, online):
        total = len(self.modules)
        self.progress(f"Trending Agent · 检索知识库、Wiki 和关系图谱 · 0/{total}")
        with ThreadPoolExecutor(max_workers=3) as pool:
            jobs = {
                pool.submit(_retrieve, m, online, self.stop): m
                for m in self.modules.values()
            }
            for job in as_completed(jobs):
                if self.stop.is_set():
                    raise InterruptedError
                module = jobs[job]
                rows, counts = job.result()
                mid = module["id"]
                self.rows[mid] = {
                    c["repo"].lower(): c for c in rows if c.get("evidence")
                }
                self.stats[mid] = dict(
                    counts, checked=len(self.rows[mid]), calls=[], mode="agent"
                )
                module["research"] = self.stats[mid]
                self.progress(
                    f"Trending Agent · {len(self.rows)}/{total} · {module['name']} · "
                    f"{len(self.rows[mid])} 个候选 · Wiki {counts['wiki']} · 关联 {counts['graph']}"
                )

    def open(self):
        if agent_api._dynamic_enabled():
            try:
                # Neutral scope: dates in an app brief are not archive filters.
                # GitHub enrichment is restricted to the public-slug reader in collect().
                self.reader = dynamic_tools.Retrieval(
                    None,
                    datetime.now(timezone.utc).astimezone().date().isoformat(),
                    "daily",
                    "研究开源组件",
                    [],
                    emit=lambda event: None,
                    stop=self.stop,
                    diy_online=False,
                )
                for spec in self.reader.specs:
                    if spec["name"] not in READ:
                        continue
                    schema = spec["inputSchema"]
                    fields = dict(
                        schema["properties"],
                        moduleId={"type": "string", "enum": list(self.modules)},
                    )
                    self.specs.append(
                        dict(
                            spec,
                            inputSchema=dict(
                                schema,
                                properties=fields,
                                required=["moduleId", *schema["required"]],
                            ),
                        )
                    )
            except Exception as exc:  # noqa: BLE001 - optional providers must not discard verified matches
                log.warning("DIY read tools unavailable (%s)", type(exc).__name__)
        if not self.specs:
            self.fallback()

    def fallback(self):
        for stat in self.stats.values():
            stat.update(mode="fallback", note="动态工具不可用，仅按已检索资料选型。")

    def close(self):
        with self.lock:
            self.closed = True
        if self.reader:
            self.reader.close()

    def call(self, name, args):
        mid = args.get("moduleId") if isinstance(args, dict) else None
        if (
            not isinstance(mid, str)
            or mid not in self.modules
            or name not in READ
            or not self.reader
        ):
            return False, {"error": "只允许按本次模块核查项目资料。"}
        with self.lock:
            if self.closed or self.stop.is_set():
                return False, {"error": "已停止"}
            self.progress(
                f"Trending Agent · {self.modules[mid]['name']} · {READ[name]}"
            )
        ok, result = self.reader.call(
            name, {k: v for k, v in args.items() if k != "moduleId"}
        )
        extra = []
        if ok and not self.stop.is_set():
            try:
                extra = self._additional(mid, result)
            except Exception as exc:  # noqa: BLE001 - a failed enrichment still leaves original evidence
                log.warning(
                    "DIY additional candidates unavailable (%s)", type(exc).__name__
                )
        with self.lock:
            if self.closed or self.stop.is_set():
                return False, {"error": "已停止"}
            stat = self.stats[mid]
            stat["calls"].append(READ[name] + ("" if ok else "（未完成）"))
            if not ok:
                return False, result
            for row in extra:
                self.rows[mid][row["repo"].lower()] = row
            if name == "read_evidence":
                for ref in result.get("evidence", [])[:5]:
                    repo = ref.get("repo")
                    if research.fetch._valid(repo) and repo.lower() in self.rows[mid]:
                        self.passages.setdefault((mid, repo.lower()), []).append(
                            {"text": ref.get("excerpt"), "url": ref.get("url")}
                        )
            stat["checked"] = len(self.rows[mid])
            # Never accept a model-supplied URL, citation, star count or license.
            return True, {
                "newCandidates": [_packet(c) for c in extra],
                "verifiedRepos": [c["repo"] for c in self.rows[mid].values()],
                **{
                    k: result[k]
                    for k in ("page", "title", "summary", "note", "status")
                    if k in result
                },
                **{
                    k: result[k][:n]
                    for k, n in (
                        ("evidence", 5),
                        ("pages", 3),
                        ("edges", 4),
                        ("refs", 4),
                        ("markdown", 3000),
                        ("paths", 2),
                    )
                    if k in result
                },
            }

    def _additional(self, mid, result):
        """New discoveries must have feature-matched, safe original passages."""
        names = {}
        for field in ("projects", "pages", "refs", "evidence"):
            for obj in result.get(field, []):
                repo = obj.get("repo") or (
                    obj.get("key") if obj.get("kind") == "project" else ""
                )
                if (
                    repo
                    and research.fetch._valid(repo)
                    and repo.lower() not in self.rows[mid]
                ):
                    names[repo.lower()] = 1
        if not names or self.stop.is_set():
            return []
        module = self.modules[mid]
        catalog = research.knowledge._catalogue(list(names)[:12], external=True)
        terms = research._terms(module.get("query") or module["name"])
        matches = research._stored(catalog, {k: 1 for k in catalog}, terms, [])
        return [row for _, row in sorted(matches, key=lambda r: -r[0])[:5]]

    def finish(self):
        # Attach the same provenance to new choices as to the initial shortlist.
        for mid, rows in self.rows.items():
            if self.stop.is_set():
                raise InterruptedError
            if any("researchSources" not in c for c in rows.values()):
                enriched, counts = research.enrich(
                    self.modules[mid], list(rows.values()), self.stop
                )
                rows.update(
                    {
                        c["repo"].lower(): c
                        for c in enriched
                        if c["repo"].lower() in rows
                    }
                )
                self.stats[mid].update(counts)


def select(project, modules, libraries, stop, progress, ask, *, existing=None):
    review = Review(modules, stop, progress)
    excluded = set(existing or ())
    review.collect(project["online"])
    context = {
        "brief": project["brief"],
        "changes": project.get("changes", []),
        "kind": project.get("kind", "web"),
        "stack": project["stack"],
        "fullstackRuntime": "fullstack 使用原生页面、预置依赖、同源 Python REST 服务和 SQLite，后端只支持资源 CRUD、筛选和商城 checkout。",
        "libraries": libraries,
        "existing": sorted(excluded),
        "modules": [
            {
                k: m[k]
                for k in ("id", "name", "goal", "features", "stack", "query")
                if k in m
            }
            for m in modules
        ],
        "candidates": {
            mid: [_packet(c) for key, c in rows.items() if key not in excluded]
            for mid, rows in review.rows.items()
        },
    }
    task = """先分析并拆解目标项目，不做最终选型。用户明确指定的仓库可优先核实，其他按需求适配性筛选成熟项目。核对真实使用场景、集成文档、维护和许可线索，排除仅提及关键词、教程、玩具示例、已归档或明显缺乏可用实现的项目。逐项确认项目有什么实际组件、解决什么问题、对外接口和依赖。
使用动态工具核查资料缺口、替代品或关键依赖，按结果决定下一步。有工具时至少核查一次，最多 6 次。只传 moduleId 和公开技术词或公开仓库名。
只从对应模块 candidates 和本轮 newCandidates 中拆解，排除 existing。有证据时每个模块尽量比较 2~4 个目标项目，最多 6 个。一个仓库可以贡献多个组件。
不能把竞品关系、相同技术栈、Star 或名称当成功能证明。基于项目原文、Wiki 说明零件职责、数据流、技术边界和需求契合点；没有核实的接口或依赖注明未核实，不编造路径、API 或可直接复制的源码。每字段一句短话。
对已经匹配的每个项目组件，再从其已实现的能力里推荐 0~3 项与需求相关的可选扩展功能 suggestedFeatures，排除需求已列功能。逐条说明用户收益。只从该仓库的 evidence 或 read_evidence 返回的 excerpt 逐字摘录连续 8~180 字原文，必须直接证明该功能。不要翻译、改写、拼接原文或填写网址。不引用其他仓库、Wiki 摘要、图谱关系或用户需求充当证据。没有证据就返回空数组。
返回 {"parts":[{"moduleId":"m1","repo":"owner/repo","component":"具体组件名","role":"职责","interface":"输入输出或可用接口","dependencies":"依赖与限制","fit":"与用户功能的匹配点和缺口","suggestedFeatures":[{"name":"扩展功能名","reason":"对用户的价值","evidence":"该项目功能原文"}]}]}。"""
    result = {}
    try:
        review.open()
        if (
            review.specs
            or any(context["candidates"].values())
            or (libraries and existing is None)
        ):
            progress("Trending Agent · 分析目标项目，拆解组件、接口和依赖")
            try:
                result = ask(
                    project,
                    stop,
                    task,
                    context,
                    planner=True,
                    tools=review if review.specs else None,
                )
            except codex_bridge.DynamicUnavailable:
                review.fallback()
                progress("动态工具暂不可用 · 按已检索证据选型")
                result = ask(project, stop, task, context, planner=True)
    finally:
        review.close()
    review.finish()
    breakdown = {m["id"]: [] for m in modules}
    seen = set()
    parts = result.get("parts")
    for part in parts if isinstance(parts, list) else []:
        if not isinstance(part, dict):
            continue
        mid, repo = part.get("moduleId"), part.get("repo")
        if (
            not isinstance(mid, str)
            or mid not in breakdown
            or not isinstance(repo, str)
        ):
            continue
        key = repo.strip().lower()
        source = review.rows[mid].get(key)
        if not source or key in excluded or len(breakdown[mid]) >= 8:
            continue
        values = {
            k: part[k].strip()[:200]
            for k in ("component", "role", "interface", "dependencies", "fit")
            if isinstance(part.get(k), str) and research._safe(part[k].strip())
        }
        if not all(k in values for k in ("component", "role", "fit")):
            continue
        sig = mid, key, values["component"].lower()
        if sig in seen:
            continue
        seen.add(sig)
        for field in ("dependencies", "interface"):
            values.setdefault(field, "未核实")
        suggestions = _suggestions(
            part.get("suggestedFeatures"),
            [*source["evidence"], *review.passages.get((mid, key), [])],
        )
        breakdown[mid].append(
            dict(
                repo=source["repo"],
                url=source["evidence"][0]["url"],
                suggestedFeatures=suggestions,
                **values,
            )
        )
    for m in modules:
        m["breakdown"] = breakdown[m["id"]]
    if not any(breakdown.values()) and not libraries:
        return {}, review.rows, review.stats
    progress(f"Trending Agent · 比较 {len(seen)} 个组件，按成熟项目匹配方案和扩展功能")
    context.pop("candidates")
    context["components"] = breakdown
    task = """基于已拆解的组件选择最符合用户目标的组合。逐模块比较功能覆盖、接口和依赖兼容性、维护成本和许可。只从本模块 components 选择，逐字复制 repo 与 component。允许同一项目多个不同组件，禁止用仓库名代替组件。
每个模块推荐 0~6 个经过核实且适配需求的成熟项目组件，按需求契合度排序。说明如何在目标工程中独立重写与接线，不复制上游代码。只将已核实的 suggestedFeatures 作为该组件的可选扩展，不擅自新增功能或纳入必选范围。
返回 {"picks":[{"moduleId":"m1","repo":"owner/repo","component":"原组件名","reason":"匹配理由","integration":"适配方式与限制"}]}。"""
    if existing is None:
        task += """同一 JSON 加入 recommendations 和 strategies。
recommendations 为 {"m1":{"reason":"首选为何最符合用户需求","tradeoff":"相比备选的限制"}}。strategies 按需求匹配度给出 0~3 套不同的成熟项目组合，第一套最匹配。候选不足就少给，禁止用自研、通用占位或相同组合凑数。每套选择所有有匹配的模块，缺乏可靠来源的模块直接省略，并在 cost 标明缺口。完全无匹配则 strategies 为空数组。
各方案 {"title":"短名称","advantage":"主要优点","limitation":"主要局限","design":"具体项目组件的数据流和连接方式","cost":"成本和边界","stack":["技术"],"choices":{"m1":{"repo":"owner/repo","component":"原组件名"},"m3":"预置库的owner/repo"}}。
advantage 和 limitation 各用一句 24 字以内的中文，不带标题。优先点出这套组合特有的收益与限制，根据实际组件和依赖说明，不写空话、无依据性能或成本结论。
选项只能是 picks 中已有的本模块组件或确实适配该模块的 libraries 预置依赖。参考组件必须同时指定 repo 和 component，与 picks 完全相同。预置依赖直接填 libraries 的仓库名。
只有 libraries 可直接使用。页面只用原生 HTML/CSS/JavaScript 和所选预置依赖，禁止在推荐中引入 Vue、React 等未提供框架。api 是 Python 内存服务，fullstack 是 Python REST + SQLite。"""
    answer = ask(project, stop, task, context, planner=True)
    return answer, review.rows, review.stats
