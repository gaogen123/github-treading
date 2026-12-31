"""Local GitHub Trending UI and read-only archive analysis (Python 3.10+)."""
import argparse
import datetime as dt
import json
import mimetypes
import os
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from archive_check import MAX_DAYS


ROOT = Path(__file__).resolve().parent
PERIODS = ("daily", "weekly", "monthly")
CHAT_ROUTES = {f"/api/agent/chats/{action}": action for action in ("list", "read", "save")}
MIME = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".woff2": "font/woff2",
}


def is_day(value):
    try:
        return dt.date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def archived_days(data):
    return sorted((p.stem for p in data.glob("????-??-??.json")
                   if is_day(p.stem) and not p.is_symlink() and p.is_file()), reverse=True)


def read_archive(data, day):
    path = data / f"{day}.json"
    if not is_day(day) or path.is_symlink() or not path.is_file():
        raise FileNotFoundError
    raw = path.read_bytes()
    snapshot = json.loads(raw)
    if snapshot["date"] != day:
        raise ValueError("Snapshot date mismatch")
    for period in PERIODS:
        rows = snapshot["lists"][period]
        if not isinstance(rows, list) or not rows:
            raise ValueError("Incomplete snapshot")
    return raw, snapshot


def history_for(data, repo):
    result = []
    for day in reversed(archived_days(data)):
        _, snapshot = read_archive(data, day)
        point = dict.fromkeys(PERIODS)
        point.update(date=day, stars_total=None)
        for period in PERIODS:
            for rank, row in enumerate(snapshot["lists"][period], 1):
                if row["repo"].casefold() == repo.casefold():
                    point[period] = rank
                    if point["stars_total"] is None:
                        point["stars_total"] = row.get("stars_total")
                    break
        result.append(point)
    return result


def trend_signature(data):
    entries = []
    with os.scandir(data) as files:
        for file in files:
            day = file.name.removesuffix(".json")
            if (file.name.endswith(".json") and is_day(day)
                    and file.is_file(follow_symlinks=False)):
                stat = file.stat(follow_symlinks=False)
                entries.append((day, stat.st_size, stat.st_mtime_ns))
    return sorted(entries)[-MAX_DAYS:]


def trend_payload(data, dates):
    repos = {}
    for index, day in enumerate(dates):
        _, snapshot = read_archive(data, day)
        for period in PERIODS:
            for rank, row in enumerate(snapshot["lists"][period], 1):
                key = row["repo"].casefold()
                if key not in repos:
                    repos[key] = {p: [None] * len(dates) for p in PERIODS}
                    repos[key]["first"] = day
                entry = repos[key]
                # Prefer the daily row when multiple windows contain the repo on the same day.
                if entry.get("last") != day:
                    entry.update(last=day, item=row)
                if entry[period][index] is None:
                    entry[period][index] = rank
    return json.dumps({"dates": dates, "repos": list(repos.values())},
                      ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def cached_trends(server):
    with server.trend_lock:
        signature = trend_signature(server.data)
        if server.trend_cache is None or server.trend_cache[0] != signature:
            payload = trend_payload(server.data, [day for day, _, _ in signature])
            server.trend_cache = (signature, payload)
        return server.trend_cache[1]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        # A scheduled task launched via pythonw.exe has no console or stderr.
        pass

    def local_host(self):
        port = self.server.server_port
        host = self.headers.get("Host", "").lower()
        return host if host in (f"127.0.0.1:{port}", f"localhost:{port}") else None

    def do_POST(self):
        chat_action = CHAT_ROUTES.get(self.path)
        if not chat_action and self.path not in ("/api/agent/ask", "/api/agent/cancel", "/api/agent/models",
                                                 "/api/agent/check", "/api/tags"):
            return self.respond(501, {"error": "Unsupported endpoint"})
        host = self.local_host()
        if (not host or self.headers.get("Origin") != "http://" + host
                or self.headers.get("X-Trending-Agent") != "1"
                or self.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin"):
            return self.respond(403, {"error": "仅允许从本机榜单页面发起提问。"})
        if self.headers.get_content_type() != "application/json" or "Transfer-Encoding" in self.headers:
            return self.respond(415, {"error": "需要 JSON 请求。"})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            limit = 16 * 1024 * 1024 if chat_action == "save" else 65536
            if not 0 < size <= limit:
                error = "对话内容超过 16 MiB，请新建对话。" if chat_action == "save" else "请求大小超出限制。"
                return self.respond(413, {"error": error})
            self.connection.settimeout(12)
            body = json.loads(self.rfile.read(size).decode("utf-8"))
            if not isinstance(body, dict):
                raise ValueError()
        except (ValueError, RecursionError, TimeoutError):
            return self.respond(400, {"error": "请求格式错误。"})
        try:
            if self.path == "/api/tags":
                try:
                    items = {}
                    if body.get("action") in ("start", "refresh", "daily", "assign"):
                        rows = json.loads(cached_trends(self.server))["repos"]
                        items = {r["item"]["repo"].lower(): r["item"]
                                 for r in sorted(rows, key=lambda row: row["last"], reverse=True)}
                    return self.respond(200, self.server.tags.handle(body, items))
                except ValueError as exc:
                    return self.respond(400, {"error": str(exc)})
                except (KeyError, OSError, RuntimeError):
                    return self.respond(503, {"error": "本机标签存储暂不可用。"})
            if self.path == "/api/agent/check":
                from agent_checks import handle_check
                return handle_check(self, body)
            if chat_action:
                from chat_store import handle_chat
                status, result = handle_chat(self.server, chat_action, body)
                return self.respond(status, result)
            from agent_api import handle
            handle(self, body)
        except (ConnectionError, TimeoutError):
            pass

    def respond(self, status, body, mime="application/json; charset=utf-8"):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def api(self, path, query):
        data = self.server.data
        if path == "/api/health":
            return self.respond(200, {"app": "github-trending-local"})
        if path == "/api/dates":
            return self.respond(200, {"dates": archived_days(data)})
        if path == "/api/trends":
            return self.respond(200, cached_trends(self.server))
        if path == "/api/tags":
            return self.respond(200, self.server.tags.snapshot())
        if path == "/api/snapshot":
            if "date" in query:
                day = query["date"][0]
                if not is_day(day):
                    return self.respond(400, {"error": "Expected YYYY-MM-DD"})
            else:
                days = archived_days(data)
                if not days:
                    return self.respond(404, {"error": "No snapshots yet"})
                day = days[0]
            raw, _ = read_archive(data, day)
            return self.respond(200, raw)
        if path == "/api/history":
            repo = query.get("repo", [""])[0]
            if not re.fullmatch(r"[\w-]{1,100}/[\w.-]{1,150}", repo):
                return self.respond(400, {"error": "Expected owner/repository"})
            return self.respond(200, {"repo": repo, "history": history_for(data, repo)})
        return self.respond(404, {"error": "Unknown endpoint"})

    def asset(self, path):
        root = self.server.dist
        parts = path.strip("/").split("/")
        if any(c in path for c in "\\:\0") or any(
            part.startswith(".") or part.endswith((" ", ".")) or Path(part).is_reserved()
            for part in parts
        ):
            raise FileNotFoundError
        target = root.joinpath(*parts)
        if not target.resolve().is_relative_to(root):
            raise FileNotFoundError
        if not target.is_file() and not target.suffix and parts[0] != "assets":
            target = root / "index.html"
        if not target.resolve().is_relative_to(root) or not target.is_file():
            raise FileNotFoundError
        mime = MIME.get(target.suffix.lower()) or mimetypes.guess_type(target.name)[0]
        self.respond(200, target.read_bytes(), mime or "application/octet-stream")

    def do_GET(self):
        if not self.local_host():
            return self.respond(403, {"error": "Local requests only"})
        try:
            url = urlsplit(self.path)
            path = unquote(url.path)
            if path == "/api" or path.startswith("/api/"):
                return self.api(path, parse_qs(url.query, keep_blank_values=True))
            self.asset(path)
        except FileNotFoundError:
            self.respond(404, {"error": "Not found"})
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError):
            self.respond(503, {"error": "Unable to read local files"})

    do_HEAD = do_GET


def create_server(port, data, dist):
    from tag_store import TagStore
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    httpd.data = Path(data).resolve()
    httpd.tags = TagStore(httpd.data.parent / "tags" / "projects.json")
    httpd.dist = Path(dist).resolve()
    httpd.trend_lock = threading.Lock()
    httpd.trend_cache = None
    httpd.agent_lock = threading.Lock()
    httpd.agent_requests = {}
    httpd.check_slots = threading.BoundedSemaphore(2)
    return httpd


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18763)
    parser.add_argument("--data", type=Path, default=ROOT.parent / "data")
    parser.add_argument("--dist", type=Path, default=ROOT / "dist")
    opts = parser.parse_args()
    with create_server(opts.port, opts.data, opts.dist) as server:
        server.serve_forever()
