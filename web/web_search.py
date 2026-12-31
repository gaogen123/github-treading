"""Bounded public search. Never send the prompt or browsing state to a search engine."""
import json
import re
from urllib.parse import urlencode, urlsplit

from bs4 import BeautifulSoup

from agent_install import _SLUG


_REVIEW = re.compile(r"评[价测论]|口碑|反馈|体验|实际使用|缺点|槽点|吐槽|踩坑|社区|review|feedback", re.I)
_COMPARE = re.compile(r"替代|竞品|同类|类似|对比|比较|平替|alternative|versus|compare|\bvs\b", re.I)
_DATE = re.compile(r"20\d\d[年./-]\d{1,2}[月./-]\d{1,2}日?")
_HOST = re.compile(r"(?:[a-z0-9-]{1,63}\.)+[a-z]{2,24}")
_EXCLUDE = ("github.com", "github.io", "bing.com", "microsoft.com", "localhost", "local", "internal", "lan")
_SECRET = re.compile(r"(?i)(?:gh[pousr]_|github_pat_|sk-[a-z0-9_-]{12}|(?:token|password|secret|api[-_]?key)[=/])")


def _text(value, limit=180):
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:limit]


def _external(url):
    # The shared transport independently checks DNS, addresses and redirects.
    # Only follow direct article links, never search redirects or signed URLs.
    if not isinstance(url, str) or len(url) > 500 or re.search(r"[\x00-\x20\\%?#@]", url) or _SECRET.search(url):
        return False
    try:
        parsed = urlsplit(url)
        host = parsed.hostname or ""
        return (parsed.scheme == "https" and parsed.netloc.lower() == host
                and _HOST.fullmatch(host) and parsed.path not in ("", "/")
                and not any(host == s or host.endswith("." + s) for s in _EXCLUDE))
    except ValueError:
        return False


def _bing(raw, repos, intent):
    candidates = []
    for item in BeautifulSoup(raw, "html.parser").select("li.b_algo")[:15]:
        node = item.select_one("h2 a[href]")
        if not node or not _external(node["href"]):
            continue
        title = _text(node.get_text(" ", strip=True), 100)
        description = item.select_one("p")
        snippet = _text(description.get_text(" ", strip=True)) if description else ""
        match = _DATE.search(snippet)
        text = (title + " " + snippet + " " + node["href"]).lower()
        if _SECRET.search(text):
            continue
        related = [slug for slug in repos if slug.lower() in text or
                   all(part.lower() in text for part in slug.split("/"))]
        if not related:
            continue
        score = 4 * len(related) + 2 * bool(intent.search(text)) + bool(match)
        candidates.append((score, {"来源": node["href"], "标题": title, "搜索摘要": snippet,
                                   "索引显示日期": match[0] if match else "未知"}))
    return [row for _, row in sorted(candidates, key=lambda pair: -pair[0])]


def _records(raw, key):
    try:
        data = json.loads(raw)
    except (ValueError, TypeError, RecursionError):
        return []
    rows = data.get(key) if isinstance(data, dict) else None
    return [row for row in rows[:5] if isinstance(row, dict)] if isinstance(rows, list) else []


def _issues(repo, fetch):
    url = "https://api.github.com/search/issues?" + urlencode({
        "q": f"repo:{repo} is:issue comments:>0", "sort": "comments", "per_page": 5})
    rows = _records(fetch(url, f"GitHub Issues · {repo} 用户反馈", "search"), "items")
    for item in rows:
        number, title = item.get("number"), _text(item.get("title"), 100)
        if type(number) is not int or not title or _SECRET.search(title):
            continue
        yield {"来源": f"https://github.com/{repo}/issues/{number}", "议题": title,
               "创建时间": _text(item.get("created_at"), 20), "状态": _text(item.get("state"), 10)}


def _hn(repo, fetch):
    url = "https://hn.algolia.com/api/v1/search?" + urlencode({
        "query": repo, "tags": "story", "hitsPerPage": 5})
    rows = _records(fetch(url, f"Hacker News · {repo} 讨论", "search"), "hits")
    for hit in rows:
        ident, title = hit.get("objectID"), _text(hit.get("title"), 100)
        if (not isinstance(ident, str) or not re.fullmatch(r"\d{1,15}", ident)
                or not title or _SECRET.search(title)
                or repo.lower() not in (title + " " + _text(hit.get("url"), 250)).lower()):
            continue
        yield {"来源": f"https://news.ycombinator.com/item?id={ident}", "讨论": title,
               "创建时间": _text(hit.get("created_at"), 20)}


def collect_search(query: str, repos: list[str], fetch, stop) -> str:
    """Search at most two already-resolved public repository names and read two pages."""
    repos = list(dict.fromkeys(repo for repo in repos if isinstance(repo, str) and
                               _SLUG.fullmatch(repo) and ".." not in repo and not _SECRET.search(repo)))[:2]
    if not repos:
        return "未确认公开仓库名，未发起搜索。请提供 owner/repo。"
    if stop and stop.is_set():
        return ""
    review = bool(_REVIEW.search(query))
    compare = bool(_COMPARE.search(query))
    term = "对比 同类项目" if compare else "使用评价 体验" if review else "开源项目"
    keywords = " ".join(f'"{repo}"' for repo in repos) + " " + term
    url = "https://cn.bing.com/search?" + urlencode({"q": keywords})
    raw = fetch(url, "必应 · " + keywords, "search")
    results = _bing(raw, repos, _COMPARE if compare else _REVIEW) if raw else []
    if (review or not results) and not (stop and stop.is_set()):
        issues = list(_issues(repos[0], fetch))
        results[1:1] = issues
    if not results and not (stop and stop.is_set()):
        results = list(_hn(repos[0], fetch))

    evidence, domains = [], set()
    for item in results:
        if len(evidence) >= 2 or (stop and stop.is_set()):
            break
        link = item["来源"]
        domain = urlsplit(link).hostname
        if domain in domains:
            continue
        domains.add(domain)
        body = _text(fetch(link, f"查阅 · {domain}", "result"), 700)
        if body and not _SECRET.search(body):
            item["网页节选"] = body
        else:
            item["限制"] = "只取得搜索索引信息，未核验网页正文。"
        evidence.append(item)
    if not evidence:
        return "未得到匹配仓库的可用公开搜索结果，无法确认外部评价或竞品。"
    return json.dumps({"搜索结果": evidence,
                       "说明": "仅引用相关内容。单条反馈不代表整体口碑。索引日期未经核实，未提及的竞品或功能不可推断。"},
                      ensure_ascii=False)
