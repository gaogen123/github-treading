"""Decide which public sources to read without sending conversation text to search sites."""
import json
import re
import threading
from datetime import datetime, timezone

from agent_context import _snapshots, LABEL
from agent_install import is_install_question, _command, _SLUG
from web_fetch import Reader
from web_projects import collect_project, _readme

_OFFLINE = re.compile(r"离线|不(?:用|必|需要|要|准)?(?:再)?(?:联网|上网|搜|查网|访问外部)|仅(?:用|看|根据|查)?(?:本机|归档|本地)|只(?:用|查|看|根据)(?:本机|归档|本地)|offline|do not (?:browse|search)", re.I)
_RELEASE = re.compile(r"版本|发版|发布说明|发行说明|更新(?:了|日志|内容|记录|说明)|最近更新|最新更新|有什么新|releases?|changelog|latest version|what.s new", re.I)
_SEARCH = re.compile(r"竞品|替代(?:品|方案|项目|工具)|同类(?:工具|项目|产品)|横评|测评|评价|评测|口碑|反馈|吐槽|社区讨论|使用体验|用户体验|实测|好用吗|值得用|别人的看法|全网|搜[索一下]|查一下网上|网上|alternatives?|reviews?|competitors?|feedback", re.I)
_DETAILS = re.compile(r"介绍|说明一下|讲讲|解读|详解|详情|功能|特性|用途|架构|原理|技术栈|怎么用|如何使用|能做|能干|干[什啥]|做[什啥]|是什么(?:项目|工具|软件)|使用方法|部署|官网|主页|文档|许可证|开源协议|优缺点|支持.{0,15}吗|readme|介绍下|features?|architecture|overview|how (?:to|does)|what (?:is|does)", re.I)
_COMPARE = re.compile(r"对比|比较|相比|差异|区别|选型|哪个更|哪个好|怎么选|\bvs\.?\b|compare", re.I)
_METRIC = re.compile(r"上榜|star|星标|涨幅|排名|涨星|增量|新增|排名变化|趋势|[日周月跨]榜|榜单|最近.{0,4}天|语言分布|活跃度|增长|名次|榜首", re.I)
_PATH = re.compile(r"(?<![\w./-])([a-z0-9-]+/[\w.-]+)", re.ASCII | re.I)
_ORDINAL = re.compile(r"第\s*([零一二两三四五六七八九十\d]+)\s*(?:个|项|条|行|名|位)")
_FIRST = re.compile(r"(?:前|top\s*)([一二两三四五六七八九十\d]+)", re.I)
_NUMBERS = dict(zip("一二两三四五六七八九十", (1, 2, 2, 3, 4, 5, 6, 7, 8, 9, 10)))


def _number(token):
    if token.isdecimal():
        return int(token[:4])
    if "十" in token:
        tens, _, ones = token.partition("十")
        return 10 * _NUMBERS.get(tens, 1) + _NUMBERS.get(ones, 0)
    return _NUMBERS.get(token, 0)


def intent_for(question):
    q = question.strip()
    if _OFFLINE.search(q):
        return ()
    if "标签" in q and not re.search("联网|网上|上网|官网|外部|github topics|readme", q, re.I):
        # Local label names like “搜索” and “文档解析” are not web lookup instructions.
        return ()
    install = is_install_question(q)
    release = bool(_RELEASE.search(q))
    search = bool(_SEARCH.search(q))
    project = bool(_DETAILS.search(q) or re.search(r"项目分析|分析一下这个项目|项目怎么样|项目如何", q))
    compare = bool(_COMPARE.search(q) and (project or not _METRIC.search(q)))
    if not (install or release or search or project or compare):
        project = bool(re.search(r"联网|上网|查官网|查阅|查资料", q)
                       or ("是什么" in q and not _METRIC.search(q) and _PATH.search(q)))
    return tuple(k for k, enabled in (("install", install), ("release", release), ("search", search or compare),
        ("compare", compare or search), ("project", project and not (compare or search)),
    ) if enabled)


def _targets(data, question, prior, page, day, period, intents):
    names = {}
    ranking = []
    for d, snap in _snapshots(data):
        if str(d) == day:
            ranking = [r["repo"] for r in snap["lists"][period]]
        for p in LABEL:
            for row in snap["lists"][p]:
                repo = row["repo"]
                if _SLUG.fullmatch(repo) and ".." not in repo and not repo.endswith("."):
                    names.setdefault(repo.lower(), repo)
    visible = [names.get(r.lower()) for r in (page["repos"] if page else ranking)]

    def matches(text):
        text = re.sub(r"(?:https?://)?(?:www\.)?github\.com/", " ", text.lower())
        paths = [m[1].rstrip(".") for m in _PATH.finditer(text) if not m[1][0].isdigit() or not m[1].replace("/", "").isdigit()]
        if paths:
            return list(dict.fromkeys(names[p] for p in paths if p in names)), True
        found = []
        for token in re.findall(r"[a-z0-9._-]+", text, re.ASCII):
            token = token.strip(".")
            if len(token) < 2 or token in {"ai", "vs", "readme", "github", "star", "stars", "api", "top", "release", "releases"}:
                continue
            hits = [name for key, name in names.items() if key.split("/")[1] == token]
            if len(hits) > 1:
                hits = [name for name in hits if name in visible]
            if len(hits) == 1:
                found.append(hits[0])
        return list(dict.fromkeys(found)), False

    found, explicit = matches(question)
    if found or explicit:
        return found
    ordinals = [_number(m[1]) for m in _ORDINAL.finditer(question)]
    if ordinals:
        return list(dict.fromkeys(visible[i-1] for i in ordinals if 0 < i <= len(visible) and visible[i-1]))
    if match := _FIRST.search(question):
        return [r for r in visible[:_number(match[1])] if r]
    if re.search("榜首|第一名|排第一", question):
        return visible[:1] if visible and visible[0] else []
    if page and (len(visible) == 1 or re.search(r"本页|这页|当前页|这几|这些|当前列表|当前项目", question)):
        return [r for r in visible if r]
    if re.search(r"它|上述|上面|刚才|这个|该项目|那|呢|再|继续|最新|版本|官网|功能|评价|架构|README|竞品|安装", question, re.I):
        for item in reversed(prior[-8:]):
            relevant, _ = matches(item.get("content", ""))
            if relevant:
                return relevant if "compare" in intents else relevant[:1]
    return []


def research(data, day, period, question, prior, page, intents, emit, stop):
    stop = stop or threading.Event()
    repos = _targets(data, question, prior, page, day, period, intents)
    selected = repos[:3]
    reader = Reader(emit, stop, selected)
    try:
        return _collect(question, repos, selected, intents, emit, stop, reader)
    finally:
        reader.close()


def _collect(question, repos, selected, intents, emit, stop, reader):
    evidence = {"查询时间UTC": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "查询项目": selected, "资料": []}
    if not selected:
        evidence["说明"] = "无法确定归档中的公开项目，未联网。请用户指定完整的 owner/repo 或本页序号。"
    elif len(repos) > len(selected):
        evidence["说明"] = "本次只联网核实前 3 个项目，其他项目仅有归档数据。"
    if "install" in intents:
        install = {"repo": selected[0] if len(repos) == 1 else "", "command": None}
        if install["repo"]:
            _, raw = _readme(install["repo"], reader, stop)
            install["command"] = _command(raw, install["repo"])
        emit({"type": "install", "install": install})
        evidence["安装信息"] = {"仓库": install["repo"], "页面已单独展示README命令": bool(install["command"])}
    for intent in intents:
        if stop.is_set() or not selected:
            break
        if intent in ("project", "compare", "release"):
            for repo in selected:
                if stop.is_set():
                    break
                raw = collect_project(repo, intent, reader, stop)
                if raw:
                    evidence["资料"].append(json.loads(raw))
        elif intent == "search":
            from web_search import collect_search
            result = collect_search(question, selected, reader, stop)
            evidence["公开搜索"] = result[:5300] or "未找到可核实的相关公开结果。"
    evidence["已读取来源"] = reader.sources
    if reader.failures:
        evidence["未能读取"] = reader.failures
    return evidence
