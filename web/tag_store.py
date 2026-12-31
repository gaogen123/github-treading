"""Local project tags, separate from immutable daily snapshots."""
import json
import os
import threading
import time
import unicodedata
import app_store
from datetime import datetime, timedelta, timezone

BJ = timezone(timedelta(hours=8))
BATCH_SIZE = 12


def daily_reviews(items, assignments, today):
    """Rotate oldest assessments first, then the least certain on that day."""
    due = []
    for key in items:
        entry = assignments.get(key)
        if not entry or entry.get("manual"):
            continue
        day = entry.get("reviewedOn")
        if not day:
            try:
                stamp = str(entry.get("updatedAt", "")).replace("Z", "+00:00")
                day = datetime.fromisoformat(stamp).astimezone(BJ).date().isoformat()
            except (TypeError, ValueError):
                day = ""
        if day < today:
            due.append((day, entry.get("confidence") or 0, key))
    return [(k, items[k], assignments[k]) for _, _, k in sorted(due)[:BATCH_SIZE]]


DEFAULT_TAGS = [
    "金融", "人工智能", "智能体", "大模型", "开发工具", "数据分析", "数据库",
    "前端", "后端", "移动应用", "云原生", "运维", "网络安全", "网络通信",
    "办公效率", "知识管理", "自动化", "搜索", "设计", "图像视频", "音频",
    "游戏", "教育", "科研", "医疗健康", "机器人", "硬件", "区块链", "电商", "社交",
]
RESERVED = {"全部", "全部标签", "未标注", "未处理", "未识别"}


def save(path, data):
    path.parent.mkdir(exist_ok=True, parents=True)
    temp = path.with_suffix(".tmp")
    with temp.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    # Windows may briefly hold an open read handle during an Ask AI query.
    for attempt in range(5):
        try:
            temp.replace(path)
            return
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.05 * (attempt + 1))


def name_of(value):
    if not isinstance(value, str):
        raise ValueError("请输入标签名。")
    value = unicodedata.normalize("NFC", value.strip())
    if not 1 <= len(value) <= 16 or any(unicodedata.category(c).startswith("C") for c in value):
        raise ValueError("标签名应为 1 至 16 个可见字符。")
    if value in RESERVED:
        raise ValueError("此名称已用于系统筛选，请更换名称。")
    return value


def register_labels(tags, assessment):
    """Register only validated model suggestions; reuse existing canonical names."""
    known = {t.casefold(): t for t in tags}
    selected = []
    for label in assessment["tags"]:
        label = name_of(label)
        if label.casefold() not in known:
            known[label.casefold()] = label
            tags.append(label)
        selected.append(known[label.casefold()])
    return {**assessment, "tags": selected}


class TagStore:
    def __init__(self, path):
        self.path = path
        self.lock = threading.RLock()
        self.job = dict(running=False, total=0, done=0, failed=0, error="")
        self.cancel = threading.Event()
        self.state = None
        self.revision = 0

    def _load(self):
        if app_store.enabled():
            if self.state is None or not self.job["running"]:
                fresh, revision = app_store.state("tags", {"tags": DEFAULT_TAGS, "assignments": {}})
                if self.state is None or revision != self.revision:
                    self.state, self.revision = fresh, revision
            return self.state
        if self.state is None:
            if self.path.exists():
                self.state = json.loads(self.path.read_text(encoding="utf-8"))
            else:
                self.state = {"tags": DEFAULT_TAGS, "assignments": {}}
        return self.state

    def _commit(self, tags, assignments, generated=None, reviewed_on=None):
        if generated is None:
            generated = self.state.get("generated", [])
        state = dict(self.state, tags=tags, assignments=assignments, generated=generated)
        if reviewed_on:
            state["lastReviewDay"] = reviewed_on
        if app_store.enabled():
            self.revision = app_store.save_state("tags", state, self.revision)
        else:
            save(self.path, state)
        self.state = state

    def snapshot(self):
        with self.lock:
            return {**self._load(), "job": self.job.copy()}

    def handle(self, body, items):
        with self.lock:
            tags = self._load()["tags"].copy()
            assignments = self.state["assignments"].copy()
            generated = self.state.get("generated", []).copy()
            action = body.get("action")
            if action == "stop":
                self.cancel.set()
                return self.snapshot()
            if self.job["running"] and action != "assign":
                raise ValueError("Codex 正在识别，请先停止或等待完成。")
            repo = body.get("repo", "")
            if not isinstance(repo, str):
                raise ValueError("无效的项目名称。")
            key = repo.lower()
            if (action == "assign" or "repo" in body) and key not in items:
                raise ValueError("未在最近的本机归档中找到该项目。")
            if action in ("start", "refresh", "daily"):
                if action == "daily" and repo:
                    raise ValueError("定时复核不能指定单个项目。")
                # Use identity to detect edits made while a batch is in flight.
                pending = [(k, item, assignments.get(k)) for k, item in items.items()
                           if (k == key if key else k not in assignments or
                               (action == "refresh" and not assignments[k]["manual"]))]
                reviews = []
                today = datetime.now(BJ).date().isoformat()
                if action == "daily" and self.state.get("lastReviewDay") != today:
                    reviews = daily_reviews(items, assignments, today)
                if not pending and not reviews:
                    raise ValueError("没有需要识别的项目。")
                self.cancel = threading.Event()
                self.job = dict(running=True, total=len(pending) + len(reviews),
                                reviews=len(reviews), done=0, failed=0, error="")
                if repo:
                    self.job["repo"] = repo
                batches = [(pending[i:i + BATCH_SIZE], None) for i in range(0, len(pending), BATCH_SIZE)]
                if reviews:
                    batches.append((reviews, today))
                threading.Thread(target=self._run, args=(batches, tags), daemon=True).start()
                return self.snapshot()
            if action == "assign":
                chosen = body.get("tags")
                if (not isinstance(chosen, list) or len(chosen) > 8
                        or any(t not in tags for t in chosen) or len(set(chosen)) != len(chosen)):
                    raise ValueError("请最多选择 8 个现有标签。")
                entry = {"tags": chosen, "manual": True}
                if assignments.get(key, {}).get("brief"):
                    entry["brief"] = assignments[key]["brief"]
                assignments[key] = entry
            elif action in ("create", "rename", "delete"):
                name = name_of(body.get("name"))
                if action != "create" and name not in tags:
                    raise ValueError("此标签已不存在，请刷新页面。")
                new = name_of(body.get("newName")) if action == "rename" else name
                if action != "delete" and any(t.casefold() == new.casefold() for t in tags
                                               if action == "create" or t != name):
                    raise ValueError("此标签已存在。")
                if action == "create":
                    tags.append(name)
                else:
                    if name in generated:
                        if action == "delete":
                            generated.remove(name)
                        else:
                            generated[generated.index(name)] = new
                    if action == "delete":
                        tags.remove(name)
                    else:
                        tags[tags.index(name)] = new
                    for k, entry in assignments.items():
                        if name in entry["tags"]:
                            chosen = [new if t == name else t for t in entry["tags"]
                                      if action != "delete" or t != name]
                            assignments[k] = {**entry, "tags": chosen}
            else:
                raise ValueError("未知的标签操作。")
            self._commit(tags, assignments, generated)
            return self.snapshot()

    def _run(self, batches, tags):
        try:
            from tag_classifier import archived_descriptions, assess
            from tag_evidence import enrich
            for batch, review_day in batches:
                if self.cancel.is_set():
                    break
                with self.lock:
                    self.job["stage"] = "读取 Topics 和 README"
                    # The queued projects already have user approval for classification.
                    # Keep generating a missing brief even if a manual assignment wins
                    # the race before this worker has picked up the first batch.
                    rows = [item.copy() for k, item, before in batch
                            if self.state["assignments"].get(k) is before
                            or not self.state["assignments"].get(k, {}).get("brief")]
                # Always collect both sets. The GitHub response can supply the official URL.
                github = enrich(rows, 2, self.cancel)
                if self.cancel.is_set():
                    break
                with self.lock:
                    self.job["stage"] = "查阅官网和搜索结果"
                web = enrich(rows, 3, self.cancel)
                if self.cancel.is_set():
                    break
                with self.lock:
                    self.job["stage"] = "复核已有标签" if review_day else "生成中文简介和标签"
                past = archived_descriptions(rows, self.path.parent.parent / "data")
                result = assess(rows, tags, self.cancel, (github, web), past)
                with self.lock:
                    if self.cancel.is_set():
                        break
                    tags = tags.copy()
                    assignments = self.state["assignments"].copy()
                    failed = 0
                    for k, item, before in batch:
                        if assignments.get(k) is not before:
                            # A manual edit wins, but a new synopsis is still useful.
                            if item["repo"] in result and assignments[k].get("manual"):
                                assignments[k] = {**assignments[k], "brief": result[item["repo"]]["brief"]}
                            continue
                        chosen = result.get(item["repo"])
                        if chosen is None:
                            failed += 1
                        elif review_day and before["tags"] and "待核实" not in before["tags"] and (
                            "待核实" in chosen["tags"] or
                            chosen["confidence"] < min(before.get("confidence") or 0, 90) or
                            (len(chosen["sources"]) == 1 and len(before.get("sources", [])) > 1)
                        ):
                            # Do not replace a supported classification after a retrieval outage.
                            assignments[k] = {**before, "reviewedOn": review_day}
                        else:
                            assignments[k] = register_labels(tags, chosen)
                    created = tags[len(self.state["tags"]):]
                    self._commit(tags, assignments, self.state.get("generated", []) + created,
                                 review_day if failed < len(batch) else None)
                    self.job["failed"] += failed
                    self.job["done"] += len(batch)
        except Exception as exc:
            with self.lock:
                if not self.cancel.is_set():
                    self.job["failed"] += self.job["total"] - self.job["done"]
                    self.job["error"] = str(exc)[:180] if isinstance(exc, RuntimeError) else "识别或保存失败，请重试。"
        finally:
            with self.lock:
                self.job["running"] = False
                self.job.pop("stage", None)
