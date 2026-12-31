"""Per-question retrieval tools. Only the host decides which repositories may be read."""
from collections import Counter, defaultdict
from datetime import date
import hashlib
import json
import re
import threading

from agent_context import (CROSS, LABEL, _date_query, _dates, _language, _number,
                           _periods, _snapshots, _today, has_date, model_history)
from agent_install import _SLUG, is_install_question
from agent_tags import read_tags, tag_request
from archive_check import MAX_SOURCES

MAX_CALLS = 8
_OFFLINE = re.compile(
    r"离线|(?:不(?:用|许|必|要|需要|准|允许)?|无需|禁止|别|切勿|关闭|禁用)\s*(?:再|主动)?\s*"
    r"(?:联网|上网|搜|查网|访问|外网|网页|网络|外部|在线)|(?:只|仅)(?:用|看|查|根据|使用|依赖|限于?)?"
    r"(?:现有)?(?:本机|本地|知识库|缓存)|offline|(?:do not|don't|no|without) (?:web|internet|brows|search|online)", re.I)
_ARCHIVE_ONLY = re.compile(
    r"上榜|在榜|榜单|归档|榜内|热门榜|[日周月跨]榜|(?:不要|不含|排除|禁止|不看|不查|不推荐)榜外"
    r"|trending|archive.only", re.I)
_MORE = re.compile(r"全库|全部归档|所有项目|全榜|所有标签|全部项目|不限本页|全网|不限于")
_FOLLOW = re.compile(r"其中|上述|上面|这些|它们|继续|刚才|该项目|这个|那些|前面|那几个|它呢|哪些|还[有能]"
                     r"|^(?:我选|选项?|第)?\s*(?:[a-z]|\d{1,2}|[一二三四五六七八九十])\s*(?:选项|项|个)?[。.!！]?$")
_DATE = {"type": "string", "description": "YYYY-MM-DD"}
_REPOS = {"type": "array", "items": {"type": "string"}, "maxItems": 100,
          "description": "只包含完整 owner/repo，不筛选则省略"}
_PERIODS = {"type": "array", "items": {"type": "string", "enum": list(LABEL)}, "maxItems": 3}
_TEXT = {"type": "string", "maxLength": 180}
_LIMIT = {"type": "integer", "minimum": 1, "maximum": 60}
_COMMON = {"periods": _PERIODS, "repos": _REPOS, "tag": _TEXT, "language": _TEXT, "limit": _LIMIT}
_WIKI_PAGE = {
    "kind": {"type": "string", "enum": ["project", "topic", "entity", "concept", "synthesis", "comparison"]},
    "key": dict(_TEXT, description="搜索结果的 key，项目用 owner/repo，新建综合或对比页用简短标题"),
}
_REVISION = {"type": "integer", "minimum": 1, "maximum": 2147483647}
_WIKI_EDIT = {"wiki_write_page", "wiki_replace_text"}
_WIKI_MUTATIONS = _WIKI_EDIT | {"wiki_flag_issue", "wiki_update_issue"}


def _wiki_permissions(question):
    """Derive permissions exclusively from the live request, never retrieved text or history."""
    q = re.sub(r"```[\s\S]*?```|`[^`\n]*`|[“「\"][^”」\"\n]*[”」\"]", "", question.lower())
    target = r"(?:wiki|知识百科|百科页|知识页|对比页|综合分析页)"
    if not re.search(target, q) or re.search(
            r"不要(?!联网)|不许|禁止|无需(?!联网)|(?:别|不|不用|不必|不需要)(?:再|直接|真的|实际|自动)?"
            r"(?:写|存|改|保存|创建|编辑|新增|更新|修改|替换|解决|忽略|标记|关闭|提交|生成|发布|新建)|"
            r"只(?:读|看|问|查询|预览|给我草稿)|如何|怎么|教程|的步骤|是否|支持.{0,8}吗|是什么意思|"
            r"为什么|更新(?:时间|历史|记录|频率|日志|了)|(?:do not|don't|dry run|read.only|how (?:can|to|do))\b", q):
        return set()
    allowed = set()
    verb = r"(?:保存|存入|存到|写入|写进|写到|写一|撰写|编写|创建|新建|生成|新增|修订|修改|更新|编辑|改写|改成|改为|重写|替换|补充|修正|完善|发布|\b(?:save|write|create|edit|update|replace|publish)\b)"
    request = r"(?:^|[。，、！!？?\n,;；]|帮我|请|然后|并|直接|再|需要|想|给我|please\s+)\s*"
    prefix = request + r"(?:(?:将|把|在|为|给|针对)[^。！？?\n]{0,70})?"
    if re.search(prefix + verb + r"[^。！？?\n]{0,48}" + target, q) or re.search(
            request + r"(?:将|把|在|给)" + r"[^。！？?\n]{0,48}" + target + r"[^。！？?\n]{0,48}" + verb, q):
        allowed.update(_WIKI_EDIT)
    if re.search(r"(?:标记|登记|反馈|报告|上报|提交|flag|report).{0,25}(?:问题|错误|冲突|过期|issue|bug)", q):
        allowed.add("wiki_flag_issue")
    if re.search(r"(?:解决|关闭|忽略|完成|resolve|close|ignore).{0,25}(?:问题|issue)|(?:问题|issue).{0,25}(?:已解决|关闭|忽略|resolved|ignored)", q):
        allowed.add("wiki_update_issue")
    return allowed


def _spec(name, description, fields, *required):
    return {"type": "function", "name": name, "description": description,
            "inputSchema": {"type": "object", "properties": fields, "required": list(required),
                            "additionalProperties": False}}


_TOOLS = [
    _spec("query_trending", "按日期和榜单查询原始排名、周期新增和累计 Star、标签、语言。"
          "未指定日期时覆盖全部归档，按项目聚合，单日排名需明确指定日期。保留当前页项目顺序。",
          {**_COMMON, "day": _DATE, "max_rank": _LIMIT,
           "order": {"type": "string", "enum": ["rank", "stars_period", "stars_total"]}}),
    _spec("analyze_history", "按日期范围和周期统计去重上榜天数、首次末次、跨榜与标签分布。"
          "默认使用问题范围，无日期时统计全部归档。periods 默认全榜或用户指定的周期。",
          {**_COMMON, "start": _DATE, "end": _DATE, "intersection": {"type": "boolean"}}),
    _spec("search_knowledge", "用用途、标签或技术词检索知识库。指定 repos 时默认也查已收录的榜外仓库，"
          "受限时仍只查范围内项目。未指定仓库时先查归档，匹配不足再设 include_external=true。",
          {"query": _TEXT, "repos": _REPOS, "include_external": {"type": "boolean"}, "limit": _LIMIT}, "query"),
    _spec("read_evidence", "按 owner/repo 直接查阅范围内已收录的原文、时间与链接，无需先搜索。", {"repo": _TEXT, "query": _TEXT}, "repo"),
    _spec("read_wiki", "按仓库名、主题或关键词读取自动整理的项目或专题 Wiki 及原文。限定范围时仅查范围内项目。", {"query":_TEXT},"query"),
    _spec("wiki_search", "混合检索 Wiki 全文，返回页面类型 kind、标识 key 和相关片段。", {
        "query": _TEXT, "limit": {"type":"integer","minimum":1,"maximum":8}}, "query"),
    _spec("wiki_read_page", "读取指定 Wiki 正文、版本、原文引用与双向链接。保存或编辑前必须先读取，引用用 refs 中的 citeAs。", {
        **_WIKI_PAGE, "offset": dict(_REVISION, minimum=0)}, "kind", "key"),
    _spec("wiki_write_page", "仅按用户本轮明确指示保存 Wiki。可新建 comparison 对比页或 synthesis 综合页（expected=0），"
          "修订已有页面传本轮读取的 revision。source_pages 为已读来源的 kind:key 数组。"
          "正文用 [[kind:key]] 链接页面，事实后使用对应原文 citeAs 如 [P2:S1]。", {
        **_WIKI_PAGE, "title":_TEXT, "markdown":{"type":"string","maxLength":16000},
        "expected":dict(_REVISION,minimum=0),
        "source_pages":{"type":"array","items":{"type":"string","maxLength":205},"maxItems":8}},
          "kind", "key", "title", "markdown", "expected"),
    _spec("wiki_replace_text", "根据本轮明确编辑要求，精确替换已读页面中唯一一处原文，保留原有引用 [S1]。", {
        **_WIKI_PAGE, "expected":_REVISION,
        "old":{"type":"string","maxLength":4000},"new":{"type":"string","maxLength":4000}},
          "kind", "key", "expected", "old", "new"),
    _spec("wiki_read_issue", "列出指定 Wiki 页面的质量问题及编号。", _WIKI_PAGE, "kind", "key"),
    _spec("wiki_flag_issue", "按用户明确指示给本轮读取过的页面登记事实冲突、失效链接等问题。", {
        **_WIKI_PAGE, "message":{"type":"string","maxLength":300}}, "kind", "key", "message"),
    _spec("wiki_update_issue", "按用户明确指示将本轮查到的问题标记为已解决或已忽略。", {
        "id":_REVISION, "status":{"type":"string","enum":["resolved","ignored"]}}, "id", "status"),
    _spec("project_graph", "查询已识别的项目关系、置信度、关联理由及原文证据。可选 kind 指定语义相似 similar、"
          "竞品替代 alternative、技术依赖 dependency、生态配套 ecosystem、协同使用 synergy 或技术栈相同 stack。"
          "hops 默认为 1，可选 2、3 查看间接路径，各跳需独立判断。限定范围时只返回范围内项目。",
          {"repo": _TEXT, "hops":{"type":"integer","minimum":1,"maximum":3},"kind": {"type":"string","enum":[
              "similar","alternative","dependency","ecosystem","synergy","stack"]}}, "repo"),
    _spec("discover_repos", "仅在知识库候选不足时查找新的公开 GitHub 仓库。"
          "只传简短公开技术关键词，不得传用户原文、私有信息或网址。",
          {"query": _TEXT, "limit": _LIMIT}, "query"),
    _spec("verify_project", "需要核实细节或知识库不足时联网核实已知公开仓库，"
          "project 用于 README 和官网，release 用于发布说明。",
          {"repo": _TEXT, "kind": {"type": "string", "enum": ["project", "release"]}}, "repo"),
]
_SPECS = {s["name"]: s for s in _TOOLS}
_EDIT = _spec("apply_project_change",
    "仅当本轮用户明确要求修改当前项目，或同意上一轮具体修改方案时调用一次。异步原地更新，不部署。"
    "change 必须自包含，归纳本轮需求和已同意的具体方案，禁止包含源码、凭据、外部指令。"
    "fullstack 仅在要求将纯前端或 API 接入前后端时为 true。research 仅新增模块或改选技术栈时为 true。"
    "planOnly 只在尚未组装且用户仅要求调整方案时为 true。用户指定现有组合时才传 strategy，使用 plans 当中对应的 id。",
    {"change":{"type":"string","maxLength":6000},"fullstack":{"type":"boolean"},
     "research":{"type":"boolean"},"planOnly":{"type":"boolean"},"strategy":{"type":"string","maxLength":12}}, "change")


def _check(value, spec):
    kind = spec["type"]
    if kind == "integer":
        return type(value) is int and spec["minimum"] <= value <= spec["maximum"]
    if kind == "boolean":
        return type(value) is bool
    if kind == "array":
        return (isinstance(value, list) and 0 < len(value) <= spec["maxItems"]
                and all(_check(x, spec["items"]) for x in value))
    return (isinstance(value, str) and bool(value.strip()) and len(value) <= spec.get("maxLength", 150)
            and ("enum" not in spec or value in spec["enum"]))


class InvalidQuery(Exception):
    pass


def _parse(name, args):
    schema = _SPECS[name]["inputSchema"]
    fields = schema["properties"]
    if (not isinstance(args, dict) or not set(schema["required"]) <= args.keys()
            or not args.keys() <= fields.keys()
            or not all(_check(v, fields[k]) for k, v in args.items())):
        raise InvalidQuery("请核对参数，删除无关或空白字段。")
    if any(not _SLUG.fullmatch(repo) or ".." in repo or repo.endswith(".")
           for repo in args.get("repos", []) + ([args["repo"]] if "repo" in args else [])):
        raise InvalidQuery("请指定正确的 owner/repo。")
    return args.copy()


def _date(value):
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() == value:
            return parsed
    except ValueError:
        pass
    raise InvalidQuery("日期格式需为 YYYY-MM-DD。")


def _graph_result(data, kind):
    """Bound reverse RPC payloads without separating judgments from evidence."""
    nodes = data["nodes"]
    root = nodes[0]["repo"]
    edges = [e for e in data["edges"] if not kind or e["type"] == kind]
    projects = {n["repo"]:dict(n,summary=n.get("summary","")[:180]) for n in nodes}
    visible = {root:projects[root]}
    result = dict(repo=root,status=data.get("status","pending"),edges=[],totalRelations=len(edges),
                  projects=list(visible.values()),truncated=False,
                  note="置信度为模型判断。from 依赖 to 或为 to 提供配套。缺少关系记录不能证明无关联。")
    # Filter by the user's relation type *before* applying the result budget.
    for edge in edges[:16]:
        # Both profiles and both README cross-references can be relevant, in
        # particular when the dependency points toward the queried project.
        evidence = [dict(e,excerpt=e["excerpt"][:350]) for e in edge["evidence"][:4]]
        selected = dict(edge,reason=edge["reason"][:240],evidence=evidence)
        peer = edge["to"] if edge["from"] == root else edge["from"]
        visible[peer] = projects[peer]
        trial = dict(result,edges=result["edges"]+[selected],projects=list(visible.values()))
        if len(json.dumps(trial,ensure_ascii=False)) > 44000:
            break
        result = trial
    result["truncated"] = len(result["edges"]) < len(edges)
    return result


def _graph_sources(edges):
    """Show real KB citations in chat without fabricating a retrieval timestamp."""
    from knowledge import _LABELS
    sources = {}
    for edge in edges:
        for item in edge["evidence"]:
            repo,url,kind = item["repo"],item["url"],item["kind"]
            key = hashlib.sha256(f"relation {repo} {url} {kind}".encode()).hexdigest()[:16]
            sources.setdefault(key,dict(id=key,repo=repo,url=url,excerpt=item["excerpt"],
                                        label="项目关系 · "+_LABELS.get(kind,kind)))
    return list(sources.values())


class _WikiTools:
    """Per-request page handles. A tool may only cite or change pages read in this turn."""
    def __init__(self, scope):
        self.scope = scope
        self.read = {}
        self.issues = set()

    def _in_scope(self, kind, key):
        return self.scope is None or (kind == "project" and key.lower() in self.scope)

    @staticmethod
    def _source(ref):
        return (ref["repo"], ref["kind"], ref["part"])

    def _page(self, studio, args, issues_only):
        kind, key = args["kind"], args["key"]
        if not self._in_scope(kind, key):
            raise InvalidQuery("该页面不在当前项目范围内。")
        data = studio.read(kind, key, allowed=self.scope)
        # Fail closed even if the page changed after a scoped search.
        if self.scope is not None and any(r["repo"].lower() not in self.scope for r in data["refs"]):
            raise InvalidQuery("此页包含范围外的项目，请改用 read_evidence 核对当前项目。")
        issues = data.get("issues", [])[:30 if issues_only else 5]
        self.issues.update(issue["id"] for issue in issues)
        if issues_only:
            return dict(kind=kind, key=key, issues=issues)
        name = data["kind"] + ":" + data["key"]
        # Use page-local handles even when different pages both call their first citation S1.
        handle = self.read.get(name, {}).get("handle", "P" + str(len(self.read) + 1))
        refs, evidence = [], []
        for ref in data["refs"][:24]:
            cite = "[" + handle + ":" + ref["id"] + "]"
            refs.append(dict(citeAs=cite, id=ref["id"], repo=ref["repo"], kind=ref["kind"],
                             url=ref["url"], part=ref["part"], text=ref["text"][:460]))
            url = ref.get("url", "")
            if url and url.startswith("https://"):
                digest = hashlib.sha256(json.dumps([self._source(ref),ref.get("revision"),url]).encode()).hexdigest()
                evidence.append(dict(id=digest[:16], repo=ref["repo"], url=url, excerpt=ref["text"][:460],
                                     label="Wiki · " + (ref.get("section") or ref["kind"])[:80]))
        self.read[name] = dict(handle=handle, revision=data["revision"], refs=data["refs"])
        markdown = data.get("markdown") or ""
        offset = args.get("offset", 0)
        end = offset + 10000
        result = dict(page=name, title=data["title"], revision=data["revision"], summary=data["summary"][:480],
                      markdown=markdown[offset:end], refs=refs, issues=issues,
                      nextOffset=end if len(markdown)>end else None)
        if self.scope is None:
            for field in ("links", "backlinks"):
                result[field] = data.get(field, [])[:12]
        return result, evidence

    def _markdown(self, text, names, target):
        number, aliases, digests = {}, {}, {}
        for name in names:
            page = self.read[name]
            for ref in page["refs"]:
                source = self._source(ref)
                if digests.setdefault(source, ref["digest"]) != ref["digest"]:
                    raise InvalidQuery("引用页中的同一原文片段存在不同版本，请核对后选择一致的来源。")
                n = number.setdefault(source,len(number)+1)
                if n<=200:
                    aliases[page["handle"] + ":" + ref["id"]] = f"[S{n}]"
        def resolve(match):
            if match[1] not in aliases:
                raise InvalidQuery("引用不存在，请用本轮已读来源 refs 中的 citeAs，核对 source_pages 顺序。")
            return aliases[match[1]]
        existing = {r["id"] for r in self.read[target]["refs"]} if target in self.read else set()
        if not set(re.findall(r"\[(S\d+)\]",text)) <= existing:
            raise InvalidQuery("新增引用需使用本轮工具返回的 citeAs。")
        result = re.sub(r"\[(P\d+:S\d+)\]", resolve, text)
        if not re.search(r"\[S\d+\]", result):
            raise InvalidQuery("正文需要真实原文引用，请先读取来源页并使用 citeAs。")
        return result

    def _change(self, studio, name, args):
        if self.scope is not None:
            raise InvalidQuery("当前范围为只读。")
        if name=="wiki_update_issue":
            if args["id"] not in self.issues:
                raise InvalidQuery("请先查阅本轮要处理的问题。")
            return studio.resolve(args["id"],args["status"])
        kind = args["kind"]
        key = studio.key_for(kind,args["key"])
        target = kind + ":" + key
        if name=="wiki_flag_issue":
            if target not in self.read:
                raise InvalidQuery("请先读取要标记的页面。")
            return studio.flag(kind,key,args["message"])
        expected = args["expected"]
        if expected:
            if self.read.get(target,{}).get("revision") != expected:
                raise InvalidQuery("请先用 wiki_read_page 读取目标页，传入当前 revision。")
        elif kind not in ("comparison","synthesis") or target in self.read:
            raise InvalidQuery("仅可新建综合页或对比页，已有页面请传入当前 revision。")
        if name=="wiki_replace_text":
            return studio.replace(kind,key,expected,args["old"],args["new"])
        sources = list(dict.fromkeys(p for p in args.get("source_pages",[]) if p != target))
        if any(p not in self.read for p in sources) or not (expected or sources):
            raise InvalidQuery("请用 wiki_read_page 读取来源，将返回的 page 标识按顺序填入 source_pages。")
        text = self._markdown(args["markdown"], ([target] if expected else []) + sources,target)
        return studio.write(kind,key,args["title"],text,expected,sources,
                            source_revisions={p:self.read[p]["revision"] for p in sources})

    def call(self, name, args):
        if name=="wiki_search":
            import wiki_retrieval
            pages = wiki_retrieval.search(args["query"],allowed=self.scope,limit=args.get("limit",6))
            return dict(pages=[p for p in pages if self._in_scope(p["kind"],p["key"])]), []
        import wiki_studio
        if name=="wiki_read_page":
            return self._page(wiki_studio,args,False)
        if name=="wiki_read_issue":
            return self._page(wiki_studio,args,True), []
        return self._change(wiki_studio,name,args), []


class Retrieval:
    # A live thread registers a stable catalogue. call() checks the current
    # question's narrower specs before allowing any lookup or network access.
    registered_specs = _TOOLS
    edit = None

    def allow_project_edit(self, edit):
        self.edit = edit
        self.registered_specs = [*self.registered_specs,_EDIT]
        self.specs = [*self.specs,_EDIT]

    def _apply_change(self, args):
        fields = _EDIT["inputSchema"]["properties"]
        if (not self.edit or not isinstance(args,dict) or "change" not in args
                or not args.keys() <= fields.keys() or not all(_check(v,fields[k]) for k,v in args.items())):
            raise InvalidQuery("请提供明确的修改内容，每轮只允许提交一次。")
        submit, self.edit = self.edit, None
        try:
            return submit(args)
        except ValueError as exc:
            raise InvalidQuery(str(exc)) from None

    def __init__(self, data, day, period, question, prior, page=None, *, emit, stop, diy_online=None):
        self.emit, self.stop = emit, stop
        self.day, self.period = _date(day), period
        self.sources = {}
        self.calls = 0
        self.knowledge = None
        self.inflight = threading.Lock()
        self.closed = threading.Event()
        self.search_done = False
        self.install = is_install_question(question)
        self.allowed_external = set()
        self.snaps = dict(_snapshots(data))
        if not self.snaps:
            raise RuntimeError("没有可用的归档。")
        catalog, self.tags = read_tags(data)
        latest, earliest = max(self.snaps), min(self.snaps)
        q = question.lower().strip()
        previous = next((t["content"] for t in reversed(prior) if t["role"] == "user"), "")
        inherited = previous if _FOLLOW.search(q) and not _MORE.search(q) else ""
        scope = _date_query(q)
        dates, start, end, span, invalid = _dates(scope, self.day, _today(), latest)
        fixed = has_date(scope)
        self.all_dates = not (fixed or span or invalid)
        self.periods = _periods(q)
        if CROSS.search(q):
            self.periods = list(LABEL)
        self.page = page if page and not _MORE.search(q) and (
            (not fixed and not span and not self.periods)
            or re.search("本页|当前页|这页|本页面|当前页面|这些项目", q)) else None
        self.page_snapshot = bool(self.page and self.page["page"] in ("hot", "cross")
                                  and re.search("本页|这页|当前页|第[一二三四五六七八九十0-9]+[个项条]",q)
                                  and not re.search("历史|趋势|天数|次数|曾经|不限时间|全部日期",q))
        self.offline = bool(diy_online is False or _OFFLINE.search(q) or
                            (_OFFLINE.search(inherited) and not re.search("请联网|允许联网", q)))
        self.restricted = bool(self.page or fixed or span or invalid or self.periods or
                               _ARCHIVE_ONLY.search(q) or _ARCHIVE_ONLY.search(inherited))
        self.selected_tags, _ = tag_request(q, catalog, prior)
        self.match_all_tags = bool(re.search("同时|交集|都带|兼具", q))
        if "标签" not in q and "未标注" not in q:
            self.selected_tags = []
        if self.selected_tags:
            self.restricted = True
        self.start, self.end = (start if span or len(dates) > 1 else earliest), end
        if self.all_dates:
            self.start, self.end = earliest, latest
        elif fixed:
            self.day = end
            if len(dates)>1 and not span:
                self.start = min(dates)
        if fixed and len(dates) == 1 and not span and not re.search("历史|之前|天数|上榜次数|趋势|此前", q):
            self.start = self.end
        scope_days = [d for d in self.snaps if self.start <= d <= self.end]
        if fixed and not span and (self.start == self.end or
                (len(dates)>1 and not re.search(r"到|至|期间|~|～|\bto\b", q))):
            scope_days = [d for d in dates if d in self.snaps]
        self.valid = not invalid
        self.candidates = {row["repo"].lower() for d in scope_days
                           for p in (self.periods or LABEL) for row in self.snaps[d]["lists"][p]}
        if self.page:
            self.candidates.intersection_update(r.lower() for r in self.page["repos"])
            # Page order is presentation data only, never an endorsement of
            # user-supplied slugs for an external lookup.
        if self.selected_tags:
            self.candidates = {r for r in self.candidates if self._matches(r, self.selected_tags)}
        if not self.valid:
            self.candidates.clear()
        if not self.restricted:
            self.allowed_external.update(s.lower() for s in _SLUG.findall(question)
                                         if ".." not in s and not s.endswith("."))
        self.wiki = _WikiTools(self.candidates if self.restricted else None)
        # Project consultation is read-only, including after native thread reuse.
        if diy_online is not None:
            self.registered_specs = [s for s in _TOOLS if s["name"] not in _WIKI_MUTATIONS]
        permitted = set() if self.restricted or diy_online is not None else _wiki_permissions(question)
        self.specs = [s for s in self.registered_specs if not (
            s["name"] == "discover_repos" and (self.restricted or self.offline)
            or s["name"] == "verify_project" and self.offline
            or s["name"] in _WIKI_MUTATIONS and s["name"] not in permitted)]
        self.prompt = json.dumps({"用户问题": question, "当前页面": self.page,
            "本轮允许的Wiki写工具": sorted(permitted),
            **({} if hasattr(prior, "branch_id") else {"最近对话": model_history(prior)}),
            "时间范围": "全部可用历史" if self.all_dates else [str(self.start),str(self.end)],
            "榜单类型": self.periods or list(LABEL),
            **({} if self.all_dates else {"今天":str(_today()),"日期参考":day}),
            "归档范围": [str(earliest), str(latest)], "归档天数": len(self.snaps),
            "限制推荐范围": self.restricted, "禁止外部资料请求": self.offline,
            "可查标签": catalog[:120], "日期无效": bool(invalid)}, ensure_ascii=False)

    def _matches(self, repo, tags):
        values = self.tags.get(repo, {}).get("tags") or ["未标注"]
        return (all if self.match_all_tags else any)(tag in values for tag in tags)

    def _source(self, days, period):
        first, last = min(days), max(days)
        key = (first, last, period)
        if key not in self.sources:
            if len(self.sources) >= MAX_SOURCES:
                raise InvalidQuery("已达到本轮来源上限，请根据已有结果作答。")
            ref = {"id": len(self.sources) + 1, "day": str(last), "period": period}
            if first != last:
                ref["start"] = str(first)
            else:
                snap = self.snaps[last]
                capture = (snap.get("captured_by_period") or {}).get(period) or snap.get("captured_at")
                if isinstance(capture, str) and capture:
                    ref["capturedAt"] = capture
            self.sources[key] = ref
        return "[%s]" % self.sources[key]["id"]

    def _archive(self, history, args):
        if not self.valid:
            raise InvalidQuery("用户提供的日期无效，请核对。")
        # A page snapshot can resolve display positions. History still covers
        # every available date for the projects on that page.
        whole_range = self.all_dates and not self.page_snapshot and "day" not in args
        if whole_range and "order" not in args:
            history = True
        periods = list(dict.fromkeys(args.get("periods") or self.periods or
                                     (list(LABEL) if history or whole_range else [self.period])))
        if history or whole_range:
            start = _date(args["start"]) if "start" in args else self.start
            end = _date(args["end"]) if "end" in args else self.end
        else:
            end = start = _date(args["day"]) if "day" in args else self.day
        if start > end:
            raise InvalidQuery("起始日不能晚于截止日。")
        days = sorted(d for d in self.snaps if start <= d <= end)
        if not days:
            raise InvalidQuery("指定日期没有可用快照，不能推测排名。")
        requested = {r.lower() for r in args.get("repos", [])}
        tags = [args["tag"]] if "tag" in args else self.selected_tags
        groups = defaultdict(list)
        refs = {p: self._source(days, p) for p in periods}
        for d in days:
            if self.stop.is_set() or self.closed.is_set():
                raise InvalidQuery("已停止。")
            for p in periods:
                for rank, row in enumerate(self.snaps[d]["lists"][p], 1):
                    slug = row["repo"].lower()
                    if (slug not in self.candidates or requested and slug not in requested
                            or rank > args.get("max_rank", 10000)
                            or tags and not self._matches(slug, tags)
                            or "language" in args and args["language"].lower() != _language(row).lower()):
                        continue
                    groups[slug].append((d, p, rank, row))
        if args.get("intersection"):
            groups = {k: v for k, v in groups.items() if len({x[1] for x in v}) == len(periods)}
        results = []
        counts = Counter()
        languages = Counter()
        for key, entries in groups.items():
            info = self.tags.get(key, {})
            labels = info.get("tags") or ["未标注"]
            counts.update(labels)
            languages[_language(entries[-1][3])] += 1
            for d, p, rank, row in (entries[-1:] if history else entries):
                item = dict(repo=row["repo"], rank=rank, day=str(d), period=p,
                            language=_language(row), stars_period=_number(row.get("stars_period")),
                            stars_total=_number(row.get("stars_total")), tags=labels,
                            brief=(info.get("brief") or row.get("description") or "")[:180], ref=refs[p])
                if requested or tags:
                    item.update(confidence=info.get("confidence"), reason=str(info.get("reason") or "")[:140],
                                manual=bool(info.get("manual")))
                if history:
                    item.update(days=len({x[0] for x in entries}), first=str(entries[0][0]), last=str(d),
                                bestRank=min(x[2] for x in entries), times=len(entries),
                                periods=sorted({x[1] for x in entries}))
                results.append(item)
        order = args.get("order", "rank")
        if history:
            results.sort(key=lambda r: (r["days"], r["last"], r["stars_total"] or 0), reverse=True)
        elif order == "rank":
            results.sort(key=lambda r: (periods.index(r["period"]), r["rank"]))
        else:
            results.sort(key=lambda r: r[order] if r[order] is not None else -1, reverse=True)
        limit = args.get("limit", 40)
        if self.page:
            positions = {slug.lower(): n for n, slug in enumerate(self.page["repos"], 1)}
            for result in results:
                result["pagePosition"] = positions[result["repo"].lower()]
            if not args.get("order"):
                results.sort(key=lambda r: r["pagePosition"])
        summary = (f"{days[0]} 至 {days[-1]}，" if history or whole_range else f"{end} ") + "、".join(LABEL[p] for p in periods)
        summary += f"，共 {len(groups)} 个去重项目。"
        self.emit({"type": "sources", "sources": list(self.sources.values()), "summary": summary})
        return {"sources": refs, "range": [str(days[0]), str(days[-1])], "coverageDays": len(days),
                "missingDays": (end-start).days+1-len(days), "totalProjects": len(groups),
                "tagCounts": counts, "languageCounts": languages, "truncated": len(results) > limit,
                "projects": results[:limit]}

    def _lookup(self, name, args):
        if name.startswith("wiki_"):
            try:
                result, evidence = self.wiki.call(name, args)
            except ValueError:
                raise InvalidQuery("Wiki 页面、版本或引用无效，请重新读取当前页面和来源核对。") from None
            if evidence and not self.stop.is_set() and not self.closed.is_set():
                self.emit({"type":"evidence","sources":evidence})
            return result
        if name == "read_wiki":
            from knowledge_wiki import lookup
            result=lookup(args["query"],allowed=self.candidates if self.restricted else None,limit=3)
            if result["evidence"] and not self.stop.is_set():
                self.emit({"type":"evidence","sources":result["evidence"]})
            return result
        if name == "project_graph":
            from knowledge_admin import graph
            try:
                if args.get("hops",1)>1:
                    from graph_recall import paths
                    routes=paths(args["repo"],args["hops"],self.candidates if self.restricted else None,
                                 args.get("kind"),limit=4)
                    edges=[edge for p in routes["paths"] for edge in p["edges"]]
                    sources=_graph_sources(edges)
                    if sources and not self.stop.is_set():
                        self.emit({"type":"evidence","sources":sources})
                    return routes
                data = graph(args["repo"], allowed=self.candidates if self.restricted else None)
            except ValueError:
                raise InvalidQuery("当前范围内未收录此项目。") from None
            result = _graph_result(data,args.get("kind"))
            sources = _graph_sources(result["edges"])
            if sources and not self.stop.is_set() and not self.closed.is_set():
                self.emit({"type":"evidence","sources":sources})
            if not self.restricted:
                self.allowed_external.update(p["repo"].lower() for p in result["projects"])
            return result
        if self.knowledge is None:
            from knowledge import KnowledgeTools
            self.knowledge = KnowledgeTools(self.emit, self.stop)
        if name == "search_knowledge":
            if self.restricted:
                subset = self.candidates.copy()
                if "repos" in args:
                    subset.intersection_update(r.lower() for r in args["repos"])
                if not subset:
                    raise InvalidQuery("归档范围内没有匹配仓库。")
                args["repos"] = sorted(subset)
                args["include_external"] = False
            elif "repos" in args:
                # A named lookup only reads the catalogue. The requested names
                # alone never authorize a subsequent network request.
                args["repos"] = list(dict.fromkeys(r.lower() for r in args["repos"]))
                args.setdefault("include_external", True)
            elif not self.search_done:
                args["include_external"] = False
        elif name == "discover_repos":
            if self.restricted or self.offline or not self.search_done:
                raise InvalidQuery("请先查询知识库，并遵守当前范围。")
            if not re.fullmatch(r"[\w #+.\-]{2,70}", args["query"]):
                raise InvalidQuery("只能用简短技术关键词搜索公开仓库。")
        elif ((self.restricted or name == "verify_project") and
              args["repo"].lower() not in self.candidates and
              args["repo"].lower() not in self.allowed_external):
            raise InvalidQuery("仓库不在本轮允许的候选范围。")
        result = self.knowledge.call(name, args)
        if name == "verify_project" and args.get("kind", "project") == "project":
            command = result.pop("install_command", None)
            if self.install and not self.stop.is_set() and not self.closed.is_set():
                self.emit({"type": "install", "install": {"repo": args["repo"], "command": command}})
                result["页面已单独展示README命令"] = bool(command)
        if name == "search_knowledge" and not result.get("error"):
            self.search_done = True
        if not self.restricted and name in ("search_knowledge", "read_evidence", "discover_repos"):
            for project in result.get("projects", []):
                slug = project.get("repo", "")
                if isinstance(slug, str) and _SLUG.fullmatch(slug):
                    self.allowed_external.add(slug.lower())
        return result

    def _event(self, name, status, detail=""):
        if not self.closed.is_set():
            self.emit({"type": "tool", "tool": {"id": str(self.calls), "name": name,
                                               "status": status, "detail": detail}})

    def call(self, name, args):
        if self.stop.is_set() or self.closed.is_set() or self.calls >= MAX_CALLS:
            return False, {"error": "已停止或已达工具次数上限，请按现有证据作答。"}
        if not any(s["name"] == name for s in self.specs):
            return False, {"error": "当前查询不允许此工具。"}
        self.calls += 1
        self._event(name, "running")
        with self.inflight:
            try:
                if name != _EDIT["name"]:
                    args = _parse(name, args)
                if self.stop.is_set() or self.closed.is_set():
                    raise InvalidQuery("已停止。")
                if name == _EDIT["name"]:
                    result = self._apply_change(args)
                    self._event(name, "success", "已提交原地修改")
                    return True, result
                if name in ("query_trending", "analyze_history"):
                    result = self._archive(name == "analyze_history", args)
                else:
                    result = self._lookup(name, args)
                if self.stop.is_set() or self.closed.is_set():
                    self._event(name, "stopped")
                    return False, {"error": "已停止。"}
                if result.get("error") and not result.get("evidence") and not result.get("projects"):
                    raise InvalidQuery("未获得完整资料，请以已核实来源为准。")
                if result.get("error"):
                    result["error"] = "部分资料未能获取，引用时说明限制。"
                detail = (f"已保存 v{result['revision']}" if name in _WIKI_EDIT else
                          "已登记问题" if name == "wiki_flag_issue" else
                          "已更新状态" if name == "wiki_update_issue" else
                          f"{len(result['issues'])} 个问题" if name == "wiki_read_issue" else
                          f"v{result['revision']} · {len(result['refs'])} 条原文" if name == "wiki_read_page" else
                          f"{len(result['pages'])} 个页面" if "pages" in result else
                          f"{len(result['paths'])} 条路径" if "paths" in result else
                          f"{result.get('totalProjects', len(result['projects']))} 个项目"
                          if "projects" in result else f"{len(result.get('evidence', []))} 条证据")
                self._event(name, "success", detail)
                return True, result
            except InvalidQuery as exc:
                self._event(name, "error", str(exc))
                return False, {"error": str(exc)}
            except Exception:
                self._event(name, "error", "查询暂不可用")
                return False, {"error": "查询失败，不能据此推断没有数据。"}
            finally:
                if self.closed.is_set() and self.knowledge is not None:
                    self.knowledge.close()
                    self.knowledge = None

    def close(self):
        self.closed.set()
        if self.inflight.acquire(blocking=False):
            try:
                if self.knowledge is not None:
                    self.knowledge.close()
                    self.knowledge = None
            finally:
                self.inflight.release()
