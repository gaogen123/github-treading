"""Condense public project evidence. All outbound requests go through the caller's fetch."""
import base64
import html
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

from agent_install import _SLUG


_ROOT = Path(__file__).resolve().parent
_SITES = _ROOT / "dist" / "sites.json"
if _ROOT.name == "ui-backend" and not _SITES.exists():
    _SITES = _ROOT.parent / "github-rank" / "dist" / "sites.json"
_API = "https://api.github.com/repos/"


def _json(raw):
    try:
        return json.loads(raw)
    except (ValueError, TypeError, RecursionError):
        return None


def _text(value, limit):
    """Only send compact public text. Do not follow links embedded in Markdown."""
    if not isinstance(value, str):
        return ""
    text = re.sub(r"<!--.*?(?:-->|\Z)", " ", value[:min(65536, limit * 10)], flags=re.S)
    text = re.sub(r"<(script|style)\b[^>]*>.*?(?:</\1\s*>|\Z)", " ", text, flags=re.I | re.S)
    text = re.sub(r"<[^<>\n]{1,2048}>|!\[[^\[\]\n]*\]\([^)\n]*\)", " ", text)
    text = re.sub(r"\[([^\[\]\n]*)\]\([^)\n]*\)", r"\1", text)
    text = " ".join(html.unescape(text).split())
    return text if len(text) <= limit else text[:limit] + "…"


def _cached_site(repo):
    # Populated by repo_sites.py from the links in GitHub's About section.
    import app_store
    try:
        sites = (app_store.state("sites", {})[0] if app_store.enabled() else
                 _json(_SITES.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return None
    if isinstance(sites, dict):
        return sites.get(repo.lower())


def _homepage(url):
    # Treat even the repository owner's About field as untrusted. The network
    # layer additionally checks public IP addresses, DNS and every redirect.
    if not isinstance(url, str) or len(url) > 1024 or re.search(r"[\s\x00-\x1f\\]", url):
        return ""
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        if (parts.scheme not in ("http", "https") or parts.port not in (None, 443)
                or parts.username is not None or parts.password is not None
                or "." not in host or not host.isascii() or host.rsplit(".", 1)[1].isdigit()
                or host.endswith((".internal", ".local", ".localhost", ".", ".github.com"))
                or host == "github.com"):
            return ""
    except ValueError:
        return ""
    return parts._replace(scheme="https", query="", fragment="").geturl()


def _readme(repo, fetch, stop):
    # HEAD follows the actual default branch, including ones other than main.
    url = f"https://raw.githubusercontent.com/{repo}/HEAD/README.md"
    text = fetch(url, f"{repo} · README", "readme")
    if text.strip() or (stop and stop.is_set()):
        return url, text
    # GitHub picks its preferred README, including .rst and non-root locations.
    url = _API + repo + "/readme"
    raw = fetch(url, f"{repo} · GitHub 默认 README", "readme")
    obj = _json(raw)
    if not isinstance(obj, dict):
        return url, raw
    if obj.get("encoding") == "base64" and isinstance(obj.get("content"), str):
        try:
            content = base64.b64decode("".join(obj["content"].split()), validate=True)
            return url, content.decode("utf-8-sig")
        except ValueError:
            pass
    return url, ""


def _project(repo, compare, fetch, stop):
    url = _API + repo
    info = _json(fetch(url, f"{repo} · GitHub 仓库信息", "github"))
    result = {}
    if isinstance(info, dict) and isinstance(info.get("full_name"), str):
        license_info = info.get("license")
        result["仓库信息"] = {
            "来源": url, "名称": _text(info["full_name"], 150),
            "简介": _text(info.get("description"), 400),
            "主要语言": _text(info.get("language"), 60),
            "许可证": _text(license_info.get("spdx_id"), 60) if isinstance(license_info, dict) else "",
            "最近推送": _text(info.get("pushed_at"), 40),
            "已归档": info.get("archived") if isinstance(info.get("archived"), bool) else None,
        }
        site = _homepage(info.get("homepage"))
    else:
        result["仓库信息"] = "未能读取 GitHub 仓库元数据。"
        site = _homepage(_cached_site(repo))
    if stop and stop.is_set():
        return result
    source, raw = _readme(repo, fetch, stop)
    readme = _text(raw, 1900 if compare else 3900)
    result["README"] = {"来源": source, "节选": readme} if readme else "未取得可用 README 正文。"
    if not site:
        result["项目官网"] = "未找到可访问的独立官网地址。"
    elif not (stop and stop.is_set()):
        excerpt = _text(fetch(site, f"{repo} · 项目官网", "website"), 700 if compare else 1300)
        result["项目官网"] = {"来源": site, "节选": excerpt} if excerpt else "未取得官网正文。"
    return result


def _release(item, limit):
    if (not isinstance(item, dict) or item.get("draft") or not isinstance(item.get("tag_name"), str)
            or not item["tag_name"] or not isinstance(item.get("published_at"), str)):
        return None
    row = {"版本": _text(item["tag_name"], 120), "名称": _text(item.get("name"), 150),
           "发布时间": _text(item["published_at"], 40), "预发布": item.get("prerelease") is True,
           "说明节选": _text(item.get("body"), limit) or "未提供发布说明。"}
    link = item.get("html_url")
    if isinstance(link, str) and re.fullmatch(
            r"https://github\.com/[\w-]+/[\w.-]+/releases/tag/[^\s\\?#]{1,400}", link):
        row["发布页"] = link
    return row


def _releases(repo, fetch, stop):
    url = _API + repo + "/releases"
    latest = _release(_json(fetch(url + "/latest", f"{repo} · 最新正式版", "release")), 2250)
    result = {}
    if latest and not latest["预发布"]:
        result["GitHub 最新正式版"] = {"来源": url + "/latest", **latest}
    else:
        result["GitHub 最新正式版"] = "未能确认最新正式版，不可把预发布版或最近一条记录当成正式版。"
    if stop and stop.is_set():
        return result
    recent_url = url + "?per_page=4"
    items = _json(fetch(recent_url, f"{repo} · 近期 Releases", "release"))
    rows = [row for item in items[:4] if (row := _release(item, 670))] if isinstance(items, list) else []
    if rows or items == []:
        for row in rows:
            if latest and row["版本"] == latest["版本"] and not latest["预发布"]:
                row.pop("说明节选")
        result["近期 Releases"] = {"来源": recent_url, "记录": rows or "列表为空，未查到公开发布记录。"}
    else:
        result["近期 Releases"] = "未取得可验证的发布列表，不能据此断言没有版本。"
        if not latest and not (stop and stop.is_set()):
            public = f"https://github.com/{repo}/releases"
            body = fetch(public, f"{repo} · GitHub 发布页", "result")
            if body:
                result["GitHub 发布页"] = {
                    "来源": public, "节选": _text(body, 4500),
                    "说明": "API 不可用，以网页标注 Latest 的版本为准。日期不完整时不要推断年份。"}
    return result


def collect_project(repo: str, intent: str, fetch, stop) -> str:
    """Return JSON evidence, with exact request URLs for the caller's source map."""
    if (intent not in ("project", "release", "compare") or not isinstance(repo, str)
            or not _SLUG.fullmatch(repo) or ".." in repo or repo.endswith(".") or (stop and stop.is_set())):
        return ""
    facts = (_releases(repo, fetch, stop) if intent == "release"
             else _project(repo, intent == "compare", fetch, stop))
    return json.dumps({"项目": repo, **facts}, ensure_ascii=False, separators=(",", ":"))
