"""Read public classification evidence for repository names from the archive only."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import re
import threading
import time

from agent_install import _SLUG
from web_fetch import Reader, _source
from web_projects import _API, _cached_site, _homepage, _json, _readme, _text
from web_search import _SECRET, collect_search


_LABELS = {2: ("GitHub Topics", "README"), 3: ("项目官网", "联网搜索")}
_TOPIC = re.compile(r"[a-z0-9][a-z0-9-]{0,49}", re.ASCII)


def _ignore(event):
    pass


class _Backup:
    """One serialized connector at a time. Never extend a session's timeout or call budget."""
    def __init__(self, cancel, allowed):
        self.lock = threading.Lock()
        self.cancel, self.allowed = cancel, allowed
        self.reader = None
        self.remaining = max(2, (len(allowed) + 7) // 8)

    def close(self):
        if self.reader:
            self.reader.close()
            self.reader = None

    def read(self, url, label, kind):
        with self.lock:
            if self.cancel.is_set():
                return ""
            if self.reader and (self.reader.count >= 15 or
                                self.reader.plugin and self.reader.plugin.failed):
                self.close()
            if not self.reader:
                if not self.remaining:
                    return ""
                self.remaining -= 1
                self.reader = Reader(_ignore, self.cancel, self.allowed)
            return self.reader._backup(url, label, kind)


class _TagReader(Reader):
    def __init__(self, cancel, fallback):
        super().__init__(_ignore, cancel)
        self.fallback = fallback

    def _backup(self, url, label, kind):
        text = self.fallback.read(url, label, kind)
        if text:
            self.sources[url] = _source(url, kind)
            self.cache[url] = text
        return text


def _topics(row, reader, cancel):
    repo = row["repo"]
    url = _API + repo
    meta = _json(reader(url, repo + " · GitHub Topics", "github"))
    if (isinstance(meta, dict) and meta.get("private") is False
            and str(meta.get("full_name", "")).lower() == repo.lower()):
        site = _homepage(meta.get("homepage"))
        if site:
            row["homepage"] = site
        values = meta.get("topics")
        if isinstance(values, list):
            topics = [t for t in values[:20] if isinstance(t, str) and _TOPIC.fullmatch(t)]
            if topics:
                yield "GitHub Topics", url, ", ".join(topics)


def _documentation(row, reader, cancel):
    url, raw = _readme(row["repo"], reader, cancel)
    yield "README", url, _text(raw, 1500)


def _official(row, reader, cancel):
    repo = row["repo"]
    site = _homepage(row.get("homepage")) or _homepage(_cached_site(repo))
    if site and not _SECRET.search(site):
        yield "项目官网", site, _text(reader(site, repo + " · 项目官网", "website"), 900)


def _search(row, reader, cancel):
    repo = row["repo"]

    def fetch(url, label, kind):
        # Issue titles and HN stories are already returned by their public search API.
        if kind == "result" and url.startswith(("https://github.com/", "https://news.ycombinator.com/")):
            return ""
        return reader(url, label, kind)

    # Only the public owner/name and a fixed term may be sent to search providers.
    data = _json(collect_search("", [repo], fetch, cancel))
    if isinstance(data, dict):
        for result in data.get("搜索结果", [])[:2]:
            # Do not describe an indexed snippet as a page we read.
            body = _text(result.get("网页节选"), 600)
            if body:
                yield "联网搜索", result["来源"], body
                continue
            text = " ".join(filter(None, [result.get(k) for k in ("标题", "搜索摘要", "议题", "讨论")]))
            if text:
                yield "搜索摘要", result["来源"], _text(text, 320)


def enrich(repos: list[dict], tier: int, cancel: threading.Event) -> dict[str, dict]:
    """Return excerpts and traceable links. Do not pass descriptions, tags or prompts online."""
    labels = _LABELS[tier]
    rows = {r["repo"]: r for r in repos if isinstance(r.get("repo"), str)}
    output = {repo: {"sources": [], "unavailable": list(labels)} for repo in rows}
    allowed = [repo for repo in rows if _SLUG.fullmatch(repo) and ".." not in repo
               and not repo.endswith(".") and not _SECRET.search(repo)]
    if not allowed or cancel.is_set():
        return output

    def read(task):
        repo, getter = task
        sources = []
        if cancel.is_set():
            return repo, sources
        reader = _TagReader(cancel, fallback)
        reader.deadline = time.monotonic() + (8 if getter == _search else 5)
        try:
            for label, url, text in getter(rows[repo], reader, cancel):
                source = url if label == "搜索摘要" else reader.sources.get(url)
                if (cancel.is_set() or not text or not source or _SECRET.search(text)
                        or _SECRET.search(source)):
                    continue
                sources.append(dict(label=label, url=source, text=text))
        except Exception:
            # Isolate malformed web responses without losing prior evidence or other projects.
            pass
        finally:
            reader.close()
        return repo, sources

    getters = (_documentation, _topics) if tier == 2 else (_search, _official)
    with closing(_Backup(cancel, allowed)) as fallback:
        with ThreadPoolExecutor(max_workers=4, thread_name_prefix="tag-evidence") as pool:
            tasks = [(repo, getter) for repo in allowed for getter in getters]
            for repo, sources in pool.map(read, tasks):
                result = output[repo]
                for source in sources:
                    label = "联网搜索" if source["label"] == "搜索摘要" else source["label"]
                    if label in result["unavailable"]:
                        result["unavailable"].remove(label)
                    if not any((s["label"], s["url"]) == (source["label"], source["url"])
                               for s in result["sources"]):
                        result["sources"].append(source)
    for result in output.values():
        result["sources"].sort(key=lambda s: s["label"] != labels[0])
    return output
