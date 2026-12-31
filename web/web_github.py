"""Allowlisted GitHub reads for archived repositories. No model turn, shell or user prompt."""
from contextlib import ExitStack
import json
import re
import time

from codex_bridge import _client, _server, _Stopped

_REQUEST = re.compile(
    r"https://api\.github\.com/repos/([a-zA-Z0-9-]+/[\w.-]+)"
    r"(/readme|/releases/latest|/releases\?per_page=4)?", re.ASCII)


class Plugin:
    def __init__(self, stop, repos):
        self.stop = stop
        self.allowed = set(repos)
        self.stack = ExitStack()
        self.rpc = None
        self.failed = False
        self.ident = 3
        self.checked = set()

    def close(self):
        self.stack.close()

    def _connect(self):
        proc, cwd = self.stack.enter_context(_server())
        rpc = _client(proc, self.stop, time.monotonic() + 26)[0]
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

    def read(self, url):
        match = _REQUEST.fullmatch(url)
        if not match or match[1] not in self.allowed or self.failed or self.stop.is_set():
            return ""
        repo, suffix = match.groups()
        # A previously public repository might have become private.
        if suffix and repo not in self.checked:
            return ""
        try:
            if not self.rpc:
                self._connect()
            self.ident += 1
            answer = self.rpc(self.ident, "mcpServer/tool/call", {
                "server": "codex_apps", "threadId": self.thread, "tool": "github.fetch",
                "arguments": {"url": url},
            })
            if answer.get("isError"):
                return ""
            raw = answer["structuredContent"]["content"]
            if not isinstance(raw, str) or len(raw) > 2 * 1024 * 1024:
                return ""
            data = json.loads(raw)
            if not suffix:
                if data.get("private") is not False or data.get("full_name", "").lower() != repo.lower():
                    return ""
                self.checked.add(repo)
            return raw
        except (_Stopped, RuntimeError, ValueError, OSError, TypeError, AttributeError, KeyError, RecursionError):
            self.failed = True
            return ""
