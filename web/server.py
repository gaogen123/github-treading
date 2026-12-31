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
import app_store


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
    if app_store.enabled():
        return list(reversed(app_store.snapshot_rows()))
    return sorted((p.stem for p in data.glob("????-??-??.json")
                   if is_day(p.stem) and not p.is_symlink() and p.is_file()), reverse=True)


def read_archive(data, day, remote=None):
    if app_store.enabled():
        row = (app_store.snapshot_rows() if remote is None else remote).get(day)
        if row is None:
            raise FileNotFoundError
        return row[1].encode("utf-8"), row[2]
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
    remote = app_store.snapshot_rows() if app_store.enabled() else None
    days = remote if remote is not None else reversed(archived_days(data))
    for day in days:
        _, snapshot = read_archive(data, day, remote)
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


def trend_payload(data, dates, remote=None):
    repos = {}
    for index, day in enumerate(dates):
        _, snapshot = read_archive(data, day, remote)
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
        remote = app_store.snapshot_rows() if app_store.enabled() else None
        signature = ([(day, row[0], 0) for day, row in remote.items()][-MAX_DAYS:]
                     if remote is not None else trend_signature(server.data))
        if server.trend_cache is None or server.trend_cache[0] != signature:
            payload = trend_payload(server.data, [day for day, _, _ in signature], remote)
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

    def reject_post(self, status, message):
        # An unread request body can make Windows reset the connection before
        # the browser receives the error. Discard only a small, bounded body.
        self.close_connection = True
        self.respond(status, {"error": message})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if 0 < size <= 65536 and "Transfer-Encoding" not in self.headers:
                self.connection.settimeout(.2)
                self.rfile.read1(size)
        except (OSError, ValueError):
            pass

    def do_POST(self):
        chat_action = CHAT_ROUTES.get(self.path)
        feature = re.fullmatch(r"/api/(quality|wiki|insights|diy)/([a-z]+|expand-modules)",self.path)
        if not feature and not chat_action and self.path not in ("/api/agent/ask", "/api/agent/cancel", "/api/agent/models",
                                                 "/api/agent/check", "/api/tags", "/api/personal",
                                                 "/api/knowledge/retry", "/api/knowledge/search"):
            return self.respond(501, {"error": "Unsupported endpoint"})
        host = self.local_host()
        if (not host or self.headers.get("Origin") != "http://" + host
                or self.headers.get("X-Trending-Agent") != "1"
                or self.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin"):
            return self.reject_post(403, "仅允许从本机榜单页面发起提问。")
        if self.headers.get_content_type() != "application/json" or "Transfer-Encoding" in self.headers:
            return self.reject_post(415, "需要 JSON 请求。")
        try:
            size = int(self.headers.get("Content-Length", "0"))
            limit = 16 * 1024 * 1024 if chat_action == "save" or self.path == "/api/personal" else 65536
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
            if feature:
                return self.feature(feature,body,True)
            if self.path.startswith("/api/knowledge/"):
                return self.knowledge(self.path, body)
            if self.path == "/api/personal":
                return self.respond(*app_store.personal(body))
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
                except app_store.Conflict as exc:
                    return self.respond(409, {"error": str(exc)})
                except (KeyError, OSError, RuntimeError):
                    return self.respond(503, {"error": "标签存储暂不可用。"})
            if self.path == "/api/agent/check":
                from agent_checks import handle_check
                return handle_check(self, body)
            if chat_action:
                from chat_store import handle_chat
                status, result = handle_chat(self.server, chat_action, body)
                return self.respond(status, result)
            from agent_api import handle
            handle(self, body)
        except app_store.StorageError as exc:
            self.respond(503, {"error": str(exc)})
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

    def feature(self,match,args,post):
        if not app_store.enabled():
            return self.respond(503,{"error":"未配置远程数据服务。"})
        try:
            import knowledge_wiki,knowledge_eval,agent_insights,project_diy
            if match[1] == "diy" and (self.headers.get("X-Trending-Agent") != "1"
                    or self.headers.get("Sec-Fetch-Site","same-origin") != "same-origin"):
                return self.respond(403,{"error":"仅允许从本机页面操作项目。"})
            modules={"wiki":knowledge_wiki,"quality":knowledge_eval,"insights":agent_insights,"diy":project_diy}
            result=modules[match[1]].handle(match[2],args,post)
            if isinstance(result,bytes):
                return self.respond(200,result,"application/zip")
        except ValueError as exc:
            return self.respond(400,{"error":str(exc)[:180]})
        except (TypeError,KeyError):
            return self.respond(400,{"error":"请检查操作参数。"})
        except Exception:
            return self.respond(503,{"error":"远程数据暂不可用，请稍后重试。"})
        return self.respond(200,result)

    def knowledge(self, path, args):
        if not app_store.enabled():
            return self.respond(503, {"error": "未配置远程知识库。"})
        try:
            import knowledge_admin as admin
            import knowledge_search as search
            import graph_recall
            routes = {
                "/api/knowledge/projects": (admin.projects, {"q","status","page"}),
                "/api/knowledge/detail": (admin.detail, {"repo","kind","page"}),
                "/api/knowledge/graph": (admin.graph, {"repo"}),
                "/api/knowledge/paths": (graph_recall.paths, {"repo","hops","kind"}),
                "/api/knowledge/search": (search.compare, {"query","repo"}),
                "/api/knowledge/retry": (admin.retry, {"repo"}),
                "/api/knowledge/evaluation": (lambda: {"cases": [
                    {"query":q,"expected":repos} for q,repos in search.CASES]}, set()),
            }
            method, fields = routes[path]
            if (not args.keys() <= fields or any(not isinstance(v,str) for v in args.values())
                      or path.endswith(("/retry","/detail","/paths")) and "repo" not in args
                    or path.endswith("/search") and "query" not in args):
                return self.respond(400, {"error":"请检查知识库参数。"})
            payload = method(**args)
        except ValueError:
            return self.respond(400, {"error":"查询条件无效，或当前范围未收录该项目。"})
        except Exception:
            return self.respond(503, {"error":"知识库操作暂不可用，请稍后重试。"})
        return self.respond(200, payload)

    def api(self, path, query):
        data = self.server.data
        feature=re.fullmatch(r"/api/(quality|wiki|insights|diy)/([a-z]+)",path)
        if feature:
            return self.feature(feature,{k:v[0] for k,v in query.items()},False)
        if path == "/api/health":
            if app_store.enabled():
                app_store.snapshot_rows()
                return self.respond(200, {"app": "github-trending-local", "storage": "postgres"})
            return self.respond(200, {"app": "github-trending-local"})
        if path == "/api/personal":
            if self.headers.get("X-Trending-Agent") != "1" or self.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin":
                return self.respond(403, {"error": "仅允许从本机页面读取个人资料。"})
            return self.respond(*app_store.personal())
        if path in ("/api/knowledge/projects","/api/knowledge/detail","/api/knowledge/graph",
                    "/api/knowledge/evaluation","/api/knowledge/paths"):
            return self.knowledge(path, {k:v[0] for k,v in query.items()})
        if path == "/api/knowledge/status":
            if not app_store.enabled():
                return self.respond(200, {"enabled": False})
            try:
                from knowledge import status
                return self.respond(200, status())
            except Exception:
                return self.respond(503, {"error": "远程知识库状态暂不可用。"})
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
            if path == "/sites.json" and app_store.enabled():
                return self.respond(200, app_store.state("sites", {})[0])
            self.asset(path)
        except FileNotFoundError:
            self.respond(404, {"error": "Not found"})
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except app_store.StorageError as exc:
            self.respond(503, {"error": str(exc)})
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
        if app_store.enabled():
            from knowledge import start_worker
            start_worker()
        server.serve_forever()
