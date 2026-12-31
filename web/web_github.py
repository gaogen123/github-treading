"""Allowlisted GitHub reads for archived repositories. No model turn, shell or user prompt."""
from contextlib import ExitStack
import base64
import json
import re
import threading
import time

from codex_bridge import _client, _server, _Stopped

_REQUEST = re.compile(
    r"https://api\.github\.com/repos/([a-zA-Z0-9-]+/[\w.-]+)"
    r"(/readme|/releases/latest|/releases\?per_page=4)?", re.ASCII)

# A connector limit is independent of the anonymous GitHub limit.
_pause_until = 0
_pace = threading.Lock()
_next_call = 0


class Plugin:
    def __init__(self, stop, repos, *, batch=False):
        self.stop = stop
        self.allowed = set(repos)
        self.stack = ExitStack()
        self.rpc = None
        self.failed = False
        self.ident = 3
        self.checked = set()
        self.aliases = {}
        self.issue = ""
        self.batch = batch
        self.deadline = 0

    def close(self):
        self.stack.close()

    def _connect(self):
        proc, cwd = self.stack.enter_context(_server())
        self.deadline = time.monotonic() + (50 if self.batch else 26)
        rpc = _client(proc, self.stop, lambda: self.deadline)[0]
        session = rpc(3, "thread/start", {
            "ephemeral": True, "cwd": cwd, "modelProvider": "openai", "serviceTier": "default",
            "sandbox": "read-only", "approvalPolicy": "never",
            "config": {"web_search": "disabled", "features.apps": True},
            "baseInstructions": "No model turn. Only public GitHub repository metadata.",
            "developerInstructions": "Read-only connector session.",
        })
        if not (session["thread"]["ephemeral"] and session["approvalPolicy"] == "never"
                and session["sandbox"]["type"] == "readOnly"
                and session["sandbox"]["networkAccess"] is False):
            raise ValueError
        self.thread = session["thread"]["id"]
        self.rpc = rpc

    def _call(self, tool, arguments):
        global _pause_until, _next_call
        if self.stop.is_set() or time.monotonic() < _pause_until:
            return ""
        if self.batch:
            with _pace:
                if self.stop.wait(max(0, _next_call - time.monotonic())):
                    return ""
                if time.monotonic() < _pause_until:
                    return ""
                _next_call = time.monotonic() + .55
            self.deadline = time.monotonic() + 26
        self.ident += 1
        answer = self.rpc(self.ident, "mcpServer/tool/call", {
            "server": "codex_apps", "threadId": self.thread, "tool": tool, "arguments": arguments,
        })
        if answer.get("isError"):
            if re.search(r"rate.limit|too many requests|\b429\b", str(answer)[:2000], re.I):
                _pause_until = time.monotonic() + 300
                self.issue = "GitHub 插件限流"
            elif re.search(r"\b404\b", str(answer)[:2000]):
                self.issue = "GitHub 插件未找到公开资料（404）"
            return ""
        result = answer["structuredContent"]
        if tool=="github.get_repo":
            return json.dumps(result)
        raw = result.get("content")
        if not isinstance(raw, str) or len(raw)>2*1024*1024 or result.get("git_lfs_pointer"):
            return ""
        return raw

    def _readme(self, repo):
        # github.fetch does not expose /readme. Only allow README files in
        # the three conventional locations, never a path supplied by a model.
        root = "https://api.github.com/repos/" + repo + "/contents"
        paths = [""]
        for folder in paths:
            raw = self._call("github.fetch", {"url":root + folder})
            if not raw:
                continue
            items = json.loads(raw)
            if not isinstance(items,list):
                continue
            if not folder:
                directories = {x.get("name") for x in items if x.get("type")=="dir"}
                paths.extend("/"+d for d in (".github","docs") if d in directories)
            files = [x for x in items if x.get("type")=="file" and
                     re.fullmatch(r"readme(?:\.(?:md|mdx|markdown|rst|adoc|asc|asciidoc|txt|org|rdoc|textile))?",
                                  x.get("name",""),re.ASCII|re.I)]
            if not files:
                continue
            file = min(files,key=lambda x:x["name"].lower()!="readme.md")
            path = (folder+"/"+file["name"]).lstrip("/")
            args = {"repository_full_name":repo,"path":path}
            if file.get("size",0)>160000:
                parts=[]
                for start in (1,401,801,1201):
                    block=self._call("github.fetch_file",dict(args,start_line=start,end_line=start+399))
                    if not block or block in parts:
                        break
                    parts.append(block)
                    if sum(map(len,parts))>=160000 or len(block.splitlines())<400:
                        break
                body="\n".join(parts)
            else:
                body = self._call("github.fetch_file", args)
            if body:
                return json.dumps({"encoding":"base64","content":base64.b64encode(body.encode()).decode()})
        return ""

    def read(self, url):
        match = _REQUEST.fullmatch(url)
        if not match or match[1] not in self.allowed or self.failed or self.stop.is_set():
            return ""
        repo, suffix = match.groups()
        # A previously public repository might have become private.
        if suffix and repo not in self.checked:
            return ""
        if time.monotonic() < _pause_until:
            self.issue = "GitHub 插件限流"
            return ""
        try:
            if not self.rpc:
                self._connect()
            if suffix == "/readme":
                return self._readme(self.aliases.get(repo,repo))
            raw = self._call("github.fetch", {"url":url})
            if not raw:
                return ""
            data = json.loads(raw)
            if not suffix:
                # A renamed repo is accepted only when GitHub links the old
                # path to a stable numeric ID and both public reads agree.
                moved = re.fullmatch(r"https://api\.github\.com/repositories/([0-9]{1,18})",
                                     str(data.get("url","")))
                if moved and data.get("message")=="Moved Permanently":
                    identity = json.loads(self._call("github.get_repo", {"repository_id":int(moved[1])}) or "{}")
                    target = identity.get("repository_full_name","")
                    if (identity.get("visibility")!="public" or str(identity.get("id"))!=moved[1]
                            or not re.fullmatch(r"[a-zA-Z0-9-]+/[\w.-]+",target,re.ASCII)
                            or ".." in target or target.endswith(".")):
                        return ""
                    raw = self._call("github.fetch", {"url":"https://api.github.com/repos/"+target})
                    data = json.loads(raw or "{}")
                    if (str(data.get("id"))!=moved[1] or data.get("private") is not False
                            or data.get("visibility")!="public" or data.get("full_name")!=target):
                        return ""
                    self.aliases[repo]=target
                if (data.get("private") is not False or data.get("visibility","public") != "public"
                        or data.get("full_name", "").lower() != self.aliases.get(repo,repo).lower()):
                    return ""
                self.checked.add(repo)
            return raw
        except (_Stopped, RuntimeError, ValueError, OSError, TypeError, AttributeError, KeyError, RecursionError):
            self.failed = True
            return ""


class BatchSession:
    """Serialize background GitHub calls through one disposable App Server."""
    def __init__(self, stop):
        self.stop = stop
        self.lock = threading.Lock()
        self.client = None
        self.retry_after = 0
        self.last_used = 0

    def close_idle(self):
        with self.lock:
            if self.client and time.monotonic() - self.last_used > 40:
                self.client.close()
                self.client = None

    def read(self, request, url):
        with self.lock:
            if self.stop.is_set() or time.monotonic() < self.retry_after:
                return ""
            if self.client is None:
                self.client = Plugin(self.stop, (), batch=True)
            # Public visibility and allowed names belong to this request only.
            self.client.allowed = request.allowed
            self.client.checked = request.checked
            self.client.aliases = request.aliases
            self.client.issue = ""
            raw = self.client.read(url)
            request.issue = self.client.issue
            self.last_used = time.monotonic()
            if self.client.failed:
                self.client.close()
                self.client = None
                self.retry_after = self.last_used + 30
            return raw


class BatchRequest:
    def __init__(self, session):
        self.session = session
        self.checked = set()
        self.allowed = set()
        self.aliases = {}
        self.failed = False
        self.issue = ""

    def select(self, repo):
        self.allowed = {repo}
        self.checked.clear()
        self.aliases.clear()

    def read(self, url):
        return self.session.read(self, url)
