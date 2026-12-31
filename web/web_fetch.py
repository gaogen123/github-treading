"""A per-question, public HTTPS reader. No session cookies, credentials or script execution."""
from html.parser import HTMLParser
import http.client
import ipaddress
import json
import re
import socket
import ssl
import time
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import quote, urljoin, urlsplit

_SEARCH = {
    ("api.github.com", "/search/issues"), ("api.github.com", "/search/repositories"),
    ("hn.algolia.com", "/api/v1/search"), ("cn.bing.com", "/search"),
    ("www.bing.com", "/search"), ("html.duckduckgo.com", "/html/"),
}
_GITHUB = {"github.com", "raw.githubusercontent.com", "api.github.com"}
_HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")
_NETWORK = ipaddress.ip_network("198.18.0.0/15")
_MAX = 512 * 1024
_resume = {"core": 0, "search": 0}


def _bucket(parts):
    if parts.hostname == "api.github.com":
        return "search" if parts.path.startswith("/search/") else "core"
    return None


def _rate_limit(bucket, response):
    if bucket and response.status in (403, 429):
        retry = response.getheader("Retry-After")
        if retry:
            now = int(time.time())
            try:
                seconds = (int(retry) if retry.isdecimal() else
                           int(parsedate_to_datetime(retry).timestamp()) - now)
            except (ValueError, TypeError, OverflowError, AttributeError):
                seconds = 60
            _resume[bucket] = max(_resume[bucket], now + max(1, min(86400, seconds)) + 1)
        elif response.status == 429:
            _resume[bucket] = max(_resume[bucket], int(time.time()) + 60)
    if bucket and response.getheader("X-RateLimit-Remaining") == "0":
        reset = response.getheader("X-RateLimit-Reset") or ""
        now = int(time.time())
        until = int(reset) if reset.isdecimal() and len(reset) <= 12 else now + 60
        _resume[bucket] = max(_resume[bucket], min(until + 1, now + 3601))
        if response.status in (403, 429):
            stamp = datetime.fromtimestamp(until if now < until < now + 3602 else now + 60,
                                           timezone(timedelta(hours=8))).strftime("%H:%M:%S")
            raise Unavailable(f"匿名额度已用完，预计北京时间 {stamp} 恢复")


class Unavailable(Exception):
    pass


def _url(url, kind):
    if (not isinstance(url, str) or len(url) > 1800 or re.search(r"[\s\\\x00-\x1f\x7f]", url)):
        raise ValueError
    p = urlsplit(url)
    host = p.hostname or ""
    if (p.scheme != "https" or p.netloc.lower() not in (host, host + ":443")
            or not _HOST.fullmatch(host) or host.endswith((".localhost", ".local", ".internal", ".lan", ".home", ".onion"))
            or re.search(r"(?i)(?:token|api[_-]?key|secret|password|signature|auth)=", p.query)):
        raise ValueError
    if kind in ("github", "release", "readme") and host not in _GITHUB:
        raise ValueError
    if kind == "search" and (host, p.path) not in _SEARCH:
        raise ValueError
    return p._replace(netloc=host, fragment="").geturl()


def _address(host):
    # Keep the system's virtual DNS route for the fixed GitHub CDN only.
    # Never allow a repository's homepage or a search result to select a private endpoint.
    addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    public = []
    for family, _, _, _, addr in addresses:
        ip = ipaddress.ip_address(addr[0])
        if family == socket.AF_INET6 and (ip.ipv4_mapped or ip.sixtofour or ip.teredo):
            continue
        if ((ip.is_global and not ip.is_multicast and not ip.is_reserved and not ip.is_loopback)
                or (host == "raw.githubusercontent.com" and ip in _NETWORK)):
            public.append(ip)
    if not public:
        raise Unavailable("目标未解析到公网地址")
    return str(min(public, key=lambda ip: ip.version))


class _HTTPS(http.client.HTTPSConnection):
    def connect(self):
        # Use the checked numeric address for the socket, the original name for SNI and TLS.
        addr = _address(self.host)
        raw = socket.create_connection((addr, 443), timeout=self.timeout)
        try:
            self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
        except Exception:
            raw.close()
            raise


class _Visible(HTMLParser):
    hidden = {"head", "script", "style", "svg", "noscript", "template", "iframe", "nav", "footer"}
    def __init__(self):
        super().__init__()
        self.skip = []
        self.parts = []
        self.description = ""

    def handle_starttag(self, tag, attrs):
        if tag == "meta" and self.skip == ["head"] and not self.description:
            fields = dict(attrs)
            label = fields.get("name") or fields.get("property") or ""
            if label.lower() in ("description", "og:description"):
                self.description = " ".join((fields.get("content") or "")[:1200].split())
        if tag in self.hidden:
            self.skip.append(tag)
        elif tag in ("relative-time", "time") and not self.skip:
            value = dict(attrs).get("datetime") or ""
            if re.fullmatch(r"[0-9TZ: .+-]{10,32}", value):
                self.parts.append(value)

    def handle_endtag(self, tag):
        if self.skip and self.skip[-1] == tag:
            self.skip.pop()

    def handle_data(self, text):
        if not self.skip:
            self.parts.append(text)


def _get(url, kind, stop, deadline):
    p = urlsplit(url)
    timeout = min(12 if kind == "website" else 6, max(.5, deadline - time.monotonic()))
    conn = _HTTPS(p.hostname, timeout=timeout, context=ssl.create_default_context())
    try:
        target = quote(p.path or "/", safe="/:@-._~!$&'()*+,;=%")
        if p.query:
            target += "?" + quote(p.query, safe="/?:@-._~!$&'()*+,;=%")
        headers = {"User-Agent": "GitHubTrending-Local/1.0", "Accept-Encoding": "identity",
                   "Accept": "application/vnd.github+json" if p.hostname == "api.github.com" else "*/*"}
        conn.request("GET", target, headers=headers)
        with conn.getresponse() as response:
            _rate_limit(_bucket(p), response)
            if response.status in (301, 302, 303, 307, 308):
                return "", urljoin(url, response.getheader("Location") or "")
            if response.status != 200:
                raise Unavailable("HTTP " + str(response.status))
            mime = response.headers.get_content_type()
            if not (mime.startswith("text/") or mime in ("application/json", "application/xml", "application/xhtml+xml")
                    or mime.endswith("+json")):
                raise Unavailable("不支持的内容格式")
            limit = 2 * 1024 * 1024 if kind == "release" else _MAX
            raw = bytearray()
            while len(raw) <= limit:
                if stop.is_set() or time.monotonic() >= deadline:
                    raise TimeoutError()
                block = response.read1(min(32768, limit + 1 - len(raw)))
                if not block:
                    break
                raw.extend(block)
            if len(raw) > limit:
                if kind in ("website", "result") and "html" in mime:
                    del raw[limit:]
                else:
                    raise Unavailable("响应超出大小限制")
            text = raw.decode("utf-8-sig", errors="replace")
    finally:
        conn.close()
    if p.hostname == "api.github.com" or kind == "search" and "json" in mime:
        json.loads(text)
    if "html" in mime:
        if re.search(r"(?i)<title[^>]*>\s*(?:Just a moment|Access denied|Captcha|Security check|Verify you are human)", text):
            raise Unavailable("网站需要验证")
        if kind in ("website", "result"):
            parser = _Visible()
            parser.feed(text)
            parser.close()
            text = " ".join(" ".join(parser.parts).split())
            if kind == "website" and len(text)<60 and len(parser.description)>=30:
                text = "官网页面摘要 " + parser.description + ("\n" + text if text else "")
        elif kind != "search":
            raise Unavailable("未返回预期格式")
    if not text.strip():
        raise Unavailable("未取得正文")
    return text, ""


def _source(url, kind):
    p = urlsplit(url)
    if p.hostname == "raw.githubusercontent.com" and kind == "readme":
        return "https://github.com/" + "/".join(p.path.split("/")[1:3]) + "#readme"
    if p.hostname == "api.github.com" and p.path.startswith("/repos/"):
        path = p.path.removeprefix("/repos/")
        if path.endswith("/readme"):
            path = path[:-7] + "#readme"
        return "https://github.com/" + path
    return url


class Reader:
    def __init__(self, emit, stop, repos=()):
        self.emit, self.stop = emit, stop
        self.repos = repos
        self.plugin = None
        self.borrowed_plugin = False
        self.plugin_sources = set()
        self.deadline = time.monotonic() + 28
        self.count = 0
        self.sources = {}
        self.failures = []
        self.skipped = set()
        self.cache = {}

    def close(self):
        if self.plugin and not self.borrowed_plugin:
            self.plugin.close()

    def _backup(self, url, label, kind):
        if not self.repos or self.stop.is_set() or self.count >= 16:
            return ""
        from web_github import Plugin, _REQUEST
        match = _REQUEST.fullmatch(url)
        if not match or match[1] not in self.repos:
            return ""
        if self.plugin is None:
            self.plugin = Plugin(self.stop, self.repos)
            self.deadline += 26
        repo = match[1]
        if match[2] and repo not in self.plugin.checked:
            if not self._backup("https://api.github.com/repos/" + repo, repo + " · 确认公开仓库", "github"):
                return ""
        if self.plugin.failed or self.count >= 16 or self.stop.is_set():
            return ""
        self.count += 1
        info = dict(id=str(self.count), label="Codex GitHub 插件 · " + label, url=url, kind=kind)
        self.emit({"type":"web", "visit":dict(info, status="running", detail="匿名接口限流，使用只读插件")})
        started = time.monotonic()
        raw = self.plugin.read(url)
        if self.borrowed_plugin:
            self.deadline += time.monotonic() - started
        if raw:
            self.plugin_sources.add(url)
            self.cache[url] = raw
            self.sources[url] = _source(url, kind)
            result = dict(info, status="success", sourceUrl=self.sources[url])
        else:
            result = dict(info, status="error", detail="插件未返回可用的公开数据")
            self.failures.append([info["label"], result["detail"]])
        self.emit({"type":"web","visit":result})
        return raw

    def __call__(self, url, label, kind):
        original = url
        if url in self.cache:
            return self.cache[url]
        for hop in range(4):
            if self.stop.is_set() or self.count >= 16:
                return ""
            try:
                url = _url(url, kind)
            except (ValueError, TypeError):
                return ""
            bucket = _bucket(urlsplit(url))
            if bucket and _resume[bucket] > time.time():
                if bucket not in self.skipped:
                    self.skipped.add(bucket)
                    self.failures.append([label, "匿名额度已用完，暂时跳过该类 API"])
                return self._backup(url, label, kind) if bucket == "core" else ""
            self.count += 1
            info = dict(id=str(self.count), label=label[:155], url=url, kind=kind)
            def report(status, detail, **extras):
                self.emit({"type": "web", "visit": dict(info, status=status, detail=detail, **extras)})
            report("running", "")
            try:
                if time.monotonic() >= self.deadline:
                    raise TimeoutError()
                text, redirect = _get(url, kind, self.stop, self.deadline)
                if redirect:
                    if hop == 3 or redirect == url:
                        raise Unavailable("重定向次数过多")
                    try:
                        nxt = _url(redirect, kind)
                    except ValueError:
                        raise Unavailable("已拦截不安全的跳转") from None
                    report("success", "已重定向", sourceUrl=nxt)
                    url = nxt
                    continue
                source = _source(url, kind)
                self.sources[original] = source
                self.cache[original] = text
                report("success", "", sourceUrl=source)
                return text
            except Unavailable as exc:
                reason = str(exc)
            except TimeoutError:
                reason = "读取超时"
            except ssl.SSLError:
                reason = "安全连接失败"
            except (OSError, http.client.HTTPException):
                reason = "网络连接失败"
            except (ValueError, RecursionError, AssertionError):
                reason = "无法解析返回内容"
            self.failures.append([label, reason])
            report("error", reason)
            if bucket == "core" and _resume[bucket] > time.time():
                return self._backup(original, label, kind)
            return ""
        return ""
