"""Versioned chat snapshots and branch history for the Codex bridge."""
from contextlib import closing
import json
import re
import sqlite3
import time

from agent_api import valid_trace
import app_store


_UUID = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")
_PERIODS = ("daily", "weekly", "monthly")
_SCHEMA = """
CREATE TABLE IF NOT EXISTS chats (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    updated_at INTEGER NOT NULL,
    revision INTEGER NOT NULL,
    branch_count INTEGER NOT NULL,
    archived INTEGER NOT NULL,
    document BLOB NOT NULL
)
"""


def _uuid(value):
    return isinstance(value, str) and _UUID.fullmatch(value) is not None


def _number(value):
    return type(value) is int and 0 <= value < 2**53


class BranchHistory(list):
    """The bridge can identify the saved path without exposing IDs to the model."""

    def __init__(self, messages, *, chat_id, branch_id, turn_id, ids, parent_id):
        super().__init__(messages)
        self.chat_id = chat_id
        self.branch_id = branch_id
        self.turn_id = turn_id
        self.ids = tuple(ids)
        self.parent_id = parent_id


def _branch_history(chat, ids, *, branch=None, turn_id=None):
    """Rebuild all successful pairs in branch order, skipping interrupted turns."""
    messages, completed = [], []
    for key in ids:
        turn = chat["turns"][key]
        answer = turn["answer"]
        if turn.get("error") or not answer.strip():
            continue
        question = turn["question"]
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", turn["day"]):
            question = f'[{turn["day"]} {turn["period"]}] {question}'
        completed.append(key)
        messages.append({"role": "user", "content": question})
        messages.append({"role": "assistant", "content": answer})
    if branch is None:
        return messages
    return BranchHistory(messages, chat_id=chat["id"], branch_id=branch["id"],
                         turn_id=turn_id, ids=completed, parent_id=branch["from"])


def saved_history(server, ref, turn_id, question, *, diy_id=None):
    """Read the exact snapshot saved by the sender, never a different tab's active path."""
    if (not isinstance(ref, dict) or not _uuid(ref.get("id")) or not _uuid(ref.get("branch"))
            or not _number(ref.get("revision"))):
        return 400, {"error": "对话或分支编号无效。"}
    lookup = {"id": ref["id"]}
    if diy_id is not None:
        lookup["diyId"] = diy_id
    status, document = handle_chat(server, "read", lookup)
    if status != 200:
        return status, document
    chat = json.loads(document)
    branch = next((b for b in chat["branches"] if b["id"] == ref["branch"]), None)
    if (chat["revision"] != ref["revision"] or chat["active"] != ref["branch"]
            or not branch or branch["ids"][-1:] != [turn_id]
            or chat["turns"][turn_id]["question"] != question):
        return 409, {"error": "对话或分支已更新，请刷新后重试。"}
    return 200, _branch_history(chat, branch["ids"][:-1], branch=branch, turn_id=turn_id)


def _strings(obj, *keys):
    return isinstance(obj, dict) and all(isinstance(obj.get(key), str) for key in keys)


def _valid_check(check):
    if (not _strings(check, "command") or not _number(check.get("checkedAt"))
            or type(check.get("code")) is not int or check["code"] not in (0, 1)
            or not isinstance(check.get("lines"), list)
            or not all(isinstance(line, str) for line in check["lines"])
            or not isinstance(check.get("suites"), list) or not 1 <= len(check["suites"]) <= 3):
        return False
    failed = False
    for suite in check["suites"]:
        if (not _strings(suite, "name") or not isinstance(suite.get("tests"), list)
                or not 1 <= len(suite["tests"]) <= 32):
            return False
        for test in suite["tests"]:
            if (not _strings(test, "name", "status") or not isinstance(test.get("detail", ""), str)
                    or test["status"] not in ("passed", "failed", "skipped")):
                return False
            failed |= test["status"] == "failed"
    return check["code"] == int(failed)


def _valid_turn(key, turn):
    # Older clients have only the core fields. A failed request may have no day yet.
    if (not _uuid(key) or not _strings(turn, "day", "question", "answer")
            or turn.get("id") != key or turn.get("period") not in _PERIODS):
        return False
    if not all(isinstance(turn.get(name, ""), str) for name in ("error", "summary")):
        return False
    if "trace" in turn and (not turn.get("error") or not valid_trace(turn["trace"])):
        return False
    if "elapsedMs" in turn and not _number(turn["elapsedMs"]):
        return False
    if "check" in turn and not _valid_check(turn["check"]):
        return False
    visits = turn.get("visits", [])
    if not isinstance(visits, list) or len(visits) > 16:
        return False
    for visit in visits:
        if (not _strings(visit, "id", "label", "url", "kind", "status")
                or visit["kind"] not in ("github", "readme", "website", "release", "search", "result")
                or visit["status"] not in ("running", "success", "error", "stopped")
                or not isinstance(visit.get("detail", ""), str)
                or not all(isinstance(url, str) and url.startswith("https://") and len(url) <= 1900
                           for url in (visit["url"], visit.get("sourceUrl", visit["url"])))):
            return False
    steps, sources = turn.get("steps", []), turn.get("sources", [])
    if (not isinstance(steps, list) or not all(isinstance(s, str) for s in steps)
            or not isinstance(sources, list) or not _number(turn.get("step", 0))
            or not isinstance(turn.get("expanded", False), bool)):
        return False
    for source in sources:
        if (not _strings(source, "day") or source.get("period") not in _PERIODS
                or not _number(source.get("id")) or not isinstance(source.get("start", ""), str)
                or not isinstance(source.get("capturedAt", ""), str)):
            return False
    if "settings" in turn and not _strings(turn["settings"], "model", "effort", "speed"):
        return False
    if "usage" in turn:
        usage = turn["usage"]
        if (not isinstance(usage, dict) or not all(_number(usage.get(k))
                for k in ("used", "input", "output", "cached", "reasoning"))
                or (usage.get("limit") is not None and not _number(usage["limit"]))):
            return False
    if "install" in turn:
        info = turn["install"]
        if not _strings(info, "repo") or not isinstance(info.get("command"), (str, type(None))):
            return False
    return True


def _valid_chat(chat):
    turns, branches = chat.get("turns"), chat.get("branches")
    if (not _uuid(chat.get("id")) or not _strings(chat, "title") or not _uuid(chat.get("active"))
            or len(chat["title"]) > 80 or not _number(chat.get("revision")) or not _number(chat.get("updatedAt"))
            or not isinstance(chat.get("archived"), bool) or not isinstance(branches, list)
            or not isinstance(turns, dict) or not all(_valid_turn(k, t) for k, t in turns.items())):
        return False
    by_id = {}
    for branch in branches:
        if (not _strings(branch, "title") or len(branch["title"]) > 80
                or not _uuid(branch.get("id")) or branch["id"] in by_id
                or not _number(branch.get("at")) or "from" not in branch
                or (branch["from"] is not None and not _uuid(branch["from"]))):
            return False
        ids = branch.get("ids")
        if (not isinstance(ids, list) or branch["at"] > len(ids)
                or not all(isinstance(key, str) and key in turns for key in ids)
                or len(set(ids)) != len(ids)):
            return False
        by_id[branch["id"]] = branch
    if chat["active"] not in by_id:
        return False
    # Iterative ancestry check keeps deep branches linear, independent of input order.
    checked = set()
    for key in by_id:
        path = set()
        while key is not None and key not in checked:
            if key in path or key not in by_id:
                return False
            path.add(key)
            branch = by_id[key]
            key, at = branch["from"], branch["at"]
            if at and (key not in by_id or by_id[key]["ids"][:at] != branch["ids"][:at]):
                return False
        checked.update(path)
    return True


def _save(db, chat):
    # Reserve the writer before comparing revisions, including first creation.
    db.execute("BEGIN IMMEDIATE")
    current = db.execute("""SELECT revision, json_extract(CAST(document AS TEXT),'$.diyId')
                            FROM chats WHERE id = ?""", (chat["id"],)).fetchone()
    if (chat["revision"] != (current[0] if current else 0)
            or current and current[1] != chat.get("diyId")):
        return 409, {"error": "此对话已在其他页面更新，请重新加载后再试。"}
    latest = db.execute("SELECT COALESCE(MAX(updated_at), 0) FROM chats").fetchone()[0]
    result = {"revision": chat["revision"] + 1, "updatedAt": max(time.time_ns() // 1_000_000, latest + 1)}
    # Store one complete snapshot so unknown metadata survives round-trips.
    document = json.dumps({**chat, **result}, ensure_ascii=False, allow_nan=False,
                          separators=(",", ":")).encode("utf-8")
    db.execute("""INSERT OR REPLACE INTO chats
                  (id, title, updated_at, revision, branch_count, archived, document)
                  VALUES (?, ?, ?, ?, ?, ?, ?)""",
               (chat["id"], chat["title"], result["updatedAt"], result["revision"],
                len(chat["branches"]), chat["archived"], document))
    return 200, result


def handle_chat(server, action, body):
    try:
        if "diyId" in body and not _uuid(body["diyId"]):
            return 400, {"error": "项目编号无效。"}
        if action == "save" and not _valid_chat(body):
            return 400, {"error": "对话或分支数据无效。"}
        if action == "read" and not _uuid(body.get("id")):
            return 400, {"error": "对话编号无效。"}
        if app_store.enabled():
            return app_store.chat(action, body)
        path = server.data.parent / "chat" / "conversations.sqlite3"
        if path.is_symlink() or any(path.resolve().is_relative_to(p) for p in (server.dist, server.data)):
            return 503, {"error": "本机对话存储位置无效。"}
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path, timeout=5)) as db, db:
            db.execute(_SCHEMA)
            if action == "save":
                return _save(db, body)
            if action == "read":
                row = db.execute("""SELECT document FROM chats WHERE id = ?
                    AND json_extract(CAST(document AS TEXT),'$.diyId') IS ?""",
                    (body["id"],body.get("diyId"))).fetchone()
                return (200, row[0]) if row else (404, {"error": "未找到该对话。"})
            rows = db.execute("""SELECT id, title, updated_at, revision, branch_count, archived
                                 FROM chats WHERE json_extract(CAST(document AS TEXT),'$.diyId') IS ?
                                 ORDER BY updated_at DESC""",(body.get("diyId"),))
            return 200, {"chats": [
                {"id": ident, "title": title, "updatedAt": updated, "revision": revision,
                 "branchCount": count, "archived": bool(archived)}
                for ident, title, updated, revision, count, archived in rows
            ]}
    except (ValueError, RecursionError):
        return 400, {"error": "对话数据格式无效。"}
    except app_store.StorageError as exc:
        return 503, {"error": str(exc)}
    except (sqlite3.Error, OSError, RuntimeError):
        return 503, {"error": "本机对话存储暂不可用，请稍后重试。"}
