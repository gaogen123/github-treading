"""Find a public README example on explicit request. Never run the command."""
from http.client import HTTPException
from pathlib import Path
import re
from urllib.request import HTTPRedirectHandler, Request, build_opener

from agent_context import LABEL, _snapshots


_SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}")
_TOKEN = re.compile(r"[A-Za-z0-9_./-]+")
_INSTALL = re.compile(r"安装(?:命令|方式|步骤|方法|教程|指南|流程|它|这个|一下|$|[？?])"
                      r"|(?:如何|怎么|怎样|帮我|能否|想要)安装|^安装\s*[A-Za-z0-9]"
                      r"|(?<![\w./-])install(?:ation|ing)?(?![\w./-])", re.ASCII | re.I)
_NEGATIVE = re.compile(r"(?:不要|不用|不想|无需|不需|不必|禁止|取消|已|已经|免|未|别|不)\s*(?:再|帮我|提供|给我|需要)?\s*安装"
                       r"|安装(?:过|了|后|完|失败|错误|报错)|\b(?:no|never|without|not|don't)\s+install", re.I)
_MAX_BYTES = 256 * 1024


def is_install_question(question: str) -> bool:
    return bool(_INSTALL.search(question.strip()) and not _NEGATIVE.search(question))


def _resolve(data, question, prior):
    names = {}
    for _, snapshot in _snapshots(data):
        for period in LABEL:
            for row in snapshot["lists"][period]:
                repo = row["repo"]
                if _SLUG.fullmatch(repo) and ".." not in repo and not repo.endswith("."):
                    names.setdefault(repo.lower(), repo)

    def matches(text):
        text = re.sub(r"(?<![A-Za-z0-9_./-])(?:https?://)?(?:www\.)?github\.com/", " ", text.lower())
        tokens = {m.rstrip(".").removesuffix("/") for m in _TOKEN.findall(text)}
        paths = {t for t in tokens if "/" in t}
        if paths - names.keys():
            return set(), True  # Never resolve unknown owner/name as a bare name.
        return paths | {k for k in names if k.split("/")[1] in tokens}, False

    found, blocked = matches(question)
    if not found and not blocked:
        # A bare follow-up ("它怎么安装？") may refer to the last discussion.
        # An unrecognised identifier must never silently select a previous repo.
        rest = re.sub(r"\b(?:how|do|i|to|it|this|project|the|please|command|install|installation)\b",
                      "", question, flags=re.I | re.ASCII)
        if not re.search(r"[A-Za-z0-9]", rest):
            for turn in reversed(prior[-6:]):
                found, blocked = matches(turn.get("content", ""))
                if found or blocked:
                    break
    return names[next(iter(found))] if len(found) == 1 and not blocked else ""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _readme(repo):
    # The path comes solely from a validated archive record. No query, user text,
    # private tokens, cookies or conversation history are sent to GitHub.
    request = Request(f"https://api.github.com/repos/{repo}/readme", headers={
        "Accept": "application/vnd.github.raw+json", "User-Agent": "GitHubTrending-Local",
    })
    with build_opener(_NoRedirect).open(request, timeout=5) as response:
        if response.status != 200:
            return ""
        payload = response.read(_MAX_BYTES + 1)
        return payload.decode("utf-8") if len(payload) <= _MAX_BYTES else ""


_NAME = r"[a-z0-9]+(?:[._-][a-z0-9]+)*"
_COMMAND = re.compile(
    rf"(?:(?:python3? -m )?(?:pip3?|pipx|uv pip|uv tool) install |"
    rf"brew install (?:--cask )?|cargo install |"
    rf"(?:npm (?:install|i)|pnpm add|yarn add|bun add) (?:-g )?(?:@{_NAME}/)?)"
    rf"(?P<package>{_NAME})"
)
_FENCE = re.compile(r" *(\x60{3,}|~{3,})(.*)")
_SHELL = {"", "sh", "shell", "bash", "console", "zsh", "text", "powershell", "cmd"}


def _command(readme, repo):
    # Only self-contained, single-command code blocks. Do not cut a safe-looking
    # substring out of a shell expression, hidden comment or multi-step script.
    leaf = repo.split("/")[1].lower().replace("_", "-")
    fence, block = None, []
    visible = re.sub(r"<!--.*?(?:-->|\Z)", "[comment]", readme, flags=re.S)
    for line in visible.replace("\r\n", "\n").split("\n"):
        if fence is None:
            if match := _FENCE.fullmatch(line):
                fence = match[1]
                language = match[2].strip(" ").lower()
            continue
        line = line.strip(" ")
        if line != fence:
            if line and not line.startswith("#"):
                block.append(line)
            continue
        if language in _SHELL and len(block) == 1 and len(block[0]) <= 180:
            command = block[0].removeprefix("$ ")
            match = _COMMAND.fullmatch(command)
            if match:
                package = match["package"].replace("_", "-")
                if package == leaf or package.startswith(leaf + "-"):
                    return command
        fence, block = None, []
    return None


def lookup_install(data: Path, question: str, prior: list[dict]) -> dict:
    repo, command = "", None
    if is_install_question(question):
        try:
            repo = _resolve(data, question, prior)
            if repo:
                command = _command(_readme(repo), repo)
        except (OSError, HTTPException, ValueError):
            pass
    return {"repo": repo, "command": command}
