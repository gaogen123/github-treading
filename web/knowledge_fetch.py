"""Collect bounded public documents using the application's HTTPS and plugin policy."""
from contextlib import contextmanager
import json
import re
import time
from urllib.parse import urlencode

from agent_install import _SLUG, _command
from web_fetch import Reader, _resume, _url
from web_projects import _API, _homepage, _json, _readme, _releases, _text
from web_search import _SECRET

_SEARCH = "https://api.github.com/search/repositories?"
_TOPIC = re.compile(r"[a-z0-9][a-z0-9-]{0,49}")
_QUERY = re.compile(r"[\w #+.\-]{2,70}")
_MAX_DOC = 160000
_FENCE = re.compile(r"^\s{0,3}(\x60{3,}|~{3,})")
_REPO_URL = re.compile(
    r"""(?<![\w.:/?%=&-])https?://(?:www\.)?github\.com/([A-Za-z0-9-]+/[A-Za-z0-9_.-]+)"""
    r"""(?=$|[\s/#?\]\[)(",;:'<>！。，、：）】])""", re.I | re.ASCII)


def _valid(repo):
    return bool(isinstance(repo, str) and _SLUG.fullmatch(repo) and
                ".." not in repo and not repo.endswith(".") and not _SECRET.search(repo))


def _site(value):
    try:
        site = _url(_homepage(value), "website")
        return "" if _SECRET.search(site) else site
    except (TypeError, ValueError):
        return ""


def _public(item):
    return (isinstance(item, dict) and item.get("private") is False and
            item.get("visibility", "public") == "public" and _valid(item.get("full_name")))


def readme_repos(text):
    """Extract repository identities, never credentials, subpaths or query strings."""
    for match in _REPO_URL.finditer(text):
        slug = match.group(1).rstrip(".")
        if slug.lower().endswith(".git"):
            slug = slug[:-4]
        if _valid(slug):
            yield slug


def _canonical_link(match):
    slug = next(readme_repos(match[0]), None)
    return "https://github.com/" + slug if slug else ""


def _markdown_lines(raw):
    fence = None
    for line in raw.splitlines():
        if _SECRET.search(line):
            continue
        match = _FENCE.match(line)
        if fence:
            if match and match[1][0] == fence[0] and len(match[1]) >= len(fence) and not line[match.end():].strip():
                fence = None
            yield line
        elif match:
            fence = match[1]
            yield line
        else:
            # The generic HTML cleaner discards Markdown link targets. Restore
            # only their canonical public GitHub paths, never issue requests.
            clean = _text(line, 65536)
            if _SECRET.search(clean):
                continue
            refs = dict.fromkeys(readme_repos(line))
            clean = re.sub(r"""https?://(?:www\.)?github\.com/[^\s<>\])"']+""",
                           _canonical_link, clean, flags=re.I)
            present = set(readme_repos(clean))
            refs = ["https://github.com/" + name for name in refs if name not in present]
            yield " ".join(filter(None, [clean, *refs]))


def _clean(raw, limit=_MAX_DOC, *, markdown=False):
    """Retain paragraphs for chunking. Never fetch images or follow Markdown links."""
    if not isinstance(raw, str):
        return ""
    raw = re.sub(r"<!--.*?(?:-->|\Z)", " ", raw, flags=re.S)
    raw = re.sub(r"<(script|style|iframe|template)\b[^>]*>.*?(?:</\1\s*>|\Z)", " ",
                 raw, flags=re.I | re.S)
    raw = raw.replace("\x00", "")
    if markdown:
        lines, n = [], 0
        for line in _markdown_lines(raw):
            lines.append(line)
            n += len(line) + 1
            if n >= limit:
                break
        return "\n".join(lines).strip()[:limit]
    lines, n = [], 0
    for line in raw.splitlines():
        # _text also removes links, HTML, images and decodes entities.
        line = _text(line, min(65536, limit))
        if not line or _SECRET.search(line):
            continue
        lines.append(line)
        n += len(line) + 1
        if n >= limit:
            break
    return "\n".join(lines)[:limit]


class Fetcher:
    """One request budget per chat turn, or one independent background job."""
    def __init__(self, emit, stop, background=False, *, plugin=None, existing=()):
        self.stop = stop
        self.background = background
        self.existing = set(existing) if background else set()
        self.reader = Reader(emit or (lambda event: None), stop, set())
        if plugin is not None:
            self.reader.plugin = plugin
            self.reader.borrowed_plugin = True
        self.error = ""
        self.retry_at = 0
        self.remaining = 18 if background else 28

    def close(self):
        self.reader.close()

    @contextmanager
    def _budget(self):
        # Model generation between calls is not network time.
        started = time.monotonic()
        self.reader.deadline = started + self.remaining
        try:
            yield
        finally:
            self.remaining = max(0, self.remaining - (time.monotonic() - started))

    def _start(self):
        self.error, self.retry_at = "", 0
        if self.stop.is_set():
            self.error = "已取消。"
        elif self.remaining <= 0 or self.reader.count >= 16:
            self.error = "本轮联网查询已达上限。"
        return not self.error

    def _cooldown(self, bucket):
        if _resume[bucket] > time.time():
            self.retry_at = int(_resume[bucket])
            detail = getattr(self.reader.plugin,"issue","")
            if bucket == "core" and self.reader.plugin:
                if isinstance(detail,str) and detail:
                    self.error = detail
            else:
                self.error = "GitHub 接口限流，待额度恢复后补查。"

    def discover(self, query, limit=5):
        if not self._start():
            return []
        if (not isinstance(query, str) or not _QUERY.fullmatch(query) or _SECRET.search(query)
                or not query.strip() or type(limit) is not int or limit < 1):
            self.error = "请使用简短的公开技术关键词。"
            return []
        limit = min(limit, 15)
        url = _SEARCH + urlencode({"q": query.strip() + " is:public", "per_page": limit})
        with self._budget():
            data = _json(self.reader(url, "GitHub · 检索公开仓库", "search"))
        if not isinstance(data, dict) or not isinstance(data.get("items"), list):
            self.error = "未能核实 GitHub 仓库搜索结果。"
            self._cooldown("search")
            return []
        seen, projects = set(), []
        for item in data["items"]:
            if self.stop.is_set():
                self.error = "已取消。"
                return []
            if not _public(item):
                continue
            repo = item["full_name"]
            if repo.lower() in seen:
                continue
            seen.add(repo.lower())
            projects.append({"repo": repo, "url": "https://github.com/" + repo,
                             "description": _clean(item.get("description"), 800),
                             "homepage": _site(item.get("homepage"))})
            if len(projects) == limit:
                break
        return projects

    def _releases(self, repo, result):
        records = _releases(repo, self.reader, self.stop)
        base = "https://github.com/" + repo + "/releases"
        pieces = []
        for label, item in records.items():
            if not isinstance(item, dict):
                continue
            source = self.reader.sources.get(item.get("来源", ""))
            if not source or source.lower() not in {base.lower(), base.lower() + "/latest"}:
                continue
            text = _clean(label + "\n" + json.dumps(item, ensure_ascii=False), 18000)
            if text:
                pieces.append((source, text))
        if pieces:
            result["verified"] = True
            result["documents"].append({"kind": "release", "url": pieces[0][0] if len(pieces) == 1 else base,
                                        "text": "\n\n".join(t for _, t in pieces)})
        else:
            self.error = "未能取得可核实的版本记录。"
            self._cooldown("core")

    def _project(self, repo, homepage, result):
        api, base = _API + repo, "https://github.com/" + repo
        previous_home = homepage
        info = None if "meta" in self.existing else _json(self.reader(api, repo + " · 仓库与 Topics", "github"))
        documents = result["documents"]
        if "meta" in self.existing:
            result["verified"] = True
        elif isinstance(info, dict) and ("private" in info or "full_name" in info):
            aliases = getattr(self.reader.plugin, "aliases", None)
            canonical = aliases.get(repo,repo) if isinstance(aliases,dict) else repo
            if not _public(info) or info["full_name"].lower() != canonical.lower():
                self.error = "仓库名称或公开状态不匹配。"
                return
            base = "https://github.com/" + canonical
            result["verified"] = True
            homepage = _site(info.get("homepage")) or homepage
            license_info = info.get("license")
            desc = _clean(info.get("description"), 1200)
            lines = [repo, desc]
            if canonical != repo:
                lines.insert(1, "GitHub 当前仓库名 " + canonical)
            for label, value in (("语言", info.get("language")),
                                 ("许可证", license_info.get("spdx_id") if isinstance(license_info, dict) else ""),
                                 ("最近推送", info.get("pushed_at"))):
                field = _clean(value, 120)
                if field:
                    lines.append(label + " " + field)
            if info.get("archived") is True:
                lines.append("GitHub 已归档")
            documents.append({"kind":"meta", "url":base, "text":"\n".join(filter(None, lines))})
            topics = info.get("topics")
            if isinstance(topics, list):
                tags = [t for t in topics[:30] if isinstance(t, str) and _TOPIC.fullmatch(t)]
                if tags:
                    documents.append({"kind":"topics", "url":base, "text":", ".join(tags)})
        else:
            self.error = "未能取得公开仓库元数据。"
            self._cooldown("core")
        result["homepage"] = homepage
        if self.stop.is_set():
            return
        if "readme" not in self.existing:
            self._read_project_readme(repo, base, result)
        if (homepage and result["verified"] and not self.stop.is_set()
                and ("website" not in self.existing or previous_home != homepage)):
            before = len(self.reader.failures)
            html = self.reader(homepage, repo + " · 项目官网", "website")
            link = self.reader.sources.get(homepage)
            text = _clean(html, 32000)
            if link and text and not _SECRET.search(link):
                documents.append({"kind":"website", "url":link, "text":text})
            elif not self.error:
                reason = self.reader.failures[-1][1] if len(self.reader.failures)>before else "未取得正文"
                self.error = "项目官网 · " + reason
        if not documents and not self.existing:
            self.error = "未能取得公开项目资料。"
            self._cooldown("core")

    def _read_project_readme(self, repo, base, result):
        documents = result["documents"]
        path, raw = _readme(repo, self.reader, self.stop)
        source = self.reader.sources.get(path, "")
        if raw and source.lower() in (base.lower()+"#readme","https://github.com/"+repo.lower()+"#readme"):
            # Anonymous raw access proves public visibility even on API cooldown.
            # The interactive connector requires a separate public identity check.
            result["verified"] = True
            body = _clean(raw, markdown=True)
            if body:
                documents.append({"kind":"readme", "url":base+"#readme", "text":body})
                result["install_command"] = _command(raw, repo)
        elif not self.error and (not self.reader.failures or self.reader.failures[-1][1] != "HTTP 404"
                                 or _resume["core"] > time.time()):
            self.error = "未能读取完整 README。"
            self._cooldown("core")

    def project(self, repo, kind="project", homepage=""):
        result = {"repo":repo, "verified":False, "homepage":"", "documents":[], "install_command":None}
        if self._start():
            if not _valid(repo) or kind not in ("project", "release"):
                self.error = "仓库名称或查询类型无效。"
            else:
                self.reader.repos.add(repo)
                if self.reader.borrowed_plugin:
                    self.reader.plugin.select(repo)
                elif self.reader.plugin is not None:
                    self.reader.plugin.allowed.add(repo)
                with self._budget():
                    if kind == "release":
                        self._releases(repo, result)
                    else:
                        self._project(repo, _site(homepage), result)
        if self.stop.is_set():
            return {"repo":repo, "verified":False, "homepage":"", "documents":[],
                    "install_command":None, "error":"已取消。"}
        if self.retry_at:
            result["retry_at"] = self.retry_at
        if self.error:
            result["error"] = self.error
        return result
