"""Read-only local archive checks. Run with python -I -B -u -X utf8 archive_check.py.

Read one UTF-8 JSON object from stdin: {"data":"<archive directory>",
"sources":[{"id":1,"day":"2026-12-29","period":"daily"}]}.
Output NDJSON lines and suites. Exit 0 = no failures, 1 = failed checks, 2 = runtime error.
"""
import datetime as dt
import json
from pathlib import Path
import re
import sys


PERIODS = {"daily": "日榜", "weekly": "周榜", "monthly": "月榜"}
# Six calendar months, including both endpoints (e.g. June 30 to December 31).
MAX_DAYS = 185
MAX_SOURCES = 24
MAX_BYTES = 2 * 1024 * 1024
REPO = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?/[A-Za-z0-9._-]{1,100}")


def _date(value):
    if not isinstance(value, str) or len(value) != 10:
        raise ValueError
    day = dt.date.fromisoformat(value)
    if value != day.isoformat():
        raise ValueError
    return day


def _timestamp(value):
    if isinstance(value, str) and re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-9]{2})", value):
        try:
            return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            pass
    return None


def schedule(sources):
    """Map dates to requested periods and exact source timestamps; collapse overlap."""
    if not isinstance(sources, list) or not 1 <= len(sources) <= MAX_SOURCES:
        raise ValueError
    dates = {}
    for item in sources:
        if (not isinstance(item, dict) or item.keys() - {"id", "day", "period", "start", "capturedAt"}
                or type(item.get("id")) is not int or not 1 <= item["id"] <= 99
                or not isinstance(item.get("period"), str) or item["period"] not in PERIODS):
            raise ValueError
        end = _date(item.get("day"))
        first = _date(item["start"]) if "start" in item else end
        if not 0 <= (end - first).days < MAX_DAYS:
            raise ValueError
        for offset in range((end - first).days + 1):
            day = (first + dt.timedelta(days=offset)).isoformat()
            expected = dates.setdefault(day, {}).setdefault(item["period"], set())
            if len(dates) > MAX_DAYS:
                raise ValueError
        if "capturedAt" in item:
            stamp = _timestamp(item["capturedAt"])
            if stamp is None:
                raise ValueError
            # The citation timestamp belongs to its day, never to the entire range.
            expected.add(stamp)
    return dates


def _read(root, day):
    path = root / (day + ".json")
    try:
        if path.is_symlink() or path.resolve().parent != root:
            return None, "快照路径异常"
        if not path.is_file():
            return None, "缺少快照"
        with path.open("rb") as f:
            raw = f.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            return None, "快照超过 2 MiB"
        snap = json.loads(raw)
    except (OSError, ValueError, RecursionError, RuntimeError):
        return None, "文件无法读取或 JSON 无效"
    if not isinstance(snap, dict) or snap.get("date") != day or not isinstance(snap.get("lists"), dict):
        return None, "日期或榜单结构不符"
    return snap, None


class Check:
    """Keep aggregate counts and the first two locators instead of raw input."""
    def __init__(self, name):
        self.name = name
        self.checked = self.failed = 0
        self.examples = []

    def add(self, problem=None):
        self.checked += 1
        if problem:
            self.failed += 1
            if len(self.examples) < 2:
                self.examples.append(problem)

    def result(self):
        if self.failed:
            status = "failed"
            detail = f"{self.failed}/{self.checked} 项异常 · " + "；".join(self.examples)
        elif self.checked:
            status, detail = "passed", f"已核对 {self.checked} 项"
        else:
            status, detail = "skipped", "没有可比的来源时间" if self.name == "来源时间一致" else "没有可检查的记录"
        return {"name": self.name, "status": status, "detail": detail}


class Suite:
    def __init__(self, period):
        self.period = period
        self.snapshot = Check("快照和榜单完整")
        self.names = Check("仓库名称格式")
        self.unique = Check("同日同榜无重复仓库")
        self.total = Check("累计 Star 为非负整数")
        self.gain = Check("周期新增 Star 为非负整数")
        self.stamps = Check("采集时间可解析")
        self.source = Check("来源时间一致")

    def inspect(self, day, snap, error, expected):
        rows = snap["lists"].get(self.period) if snap else None
        if not isinstance(rows, list) or not 1 <= len(rows) <= 1000:
            self.snapshot.add(day + " " + (error or "榜单缺失、为空或条数异常"))
            return
        self.snapshot.add()
        captures = snap.get("captured_by_period")
        value = captures.get(self.period) if isinstance(captures, dict) else None
        stamp = _timestamp(value or snap.get("captured_at"))
        self.stamps.add(None if stamp else day + " 采集时间缺失或无效")
        for reference in expected:
            self.source.add(None if stamp == reference else day + " 当前采集时间与回答来源不符")
        seen = set()
        for rank, row in enumerate(rows, 1):
            row = row if isinstance(row, dict) else {}
            repo = row.get("repo")
            point = f"{day} 第 {rank} 行"
            if (isinstance(repo, str) and REPO.fullmatch(repo)
                    and repo.split("/")[1] not in (".", "..")):
                point += " " + repo
                self.names.add()
                self.unique.add(point + " 重复" if repo.lower() in seen else None)
                seen.add(repo.lower())
            else:
                self.names.add(point + " 仓库名无效")
            for check, key in ((self.total, "stars_total"), (self.gain, "stars_period")):
                number = row.get(key)
                if number is None:
                    check.add(point + " 缺失")
                elif type(number) is not int or number < 0:
                    check.add(point + " 数值无效")
                else:
                    check.add()

    def result(self):
        tests = [check.result() for check in (self.snapshot, self.names, self.unique,
                                              self.total, self.gain, self.stamps, self.source)]
        return {"name": PERIODS[self.period], "tests": tests}


def _emit(kind, **fields):
    print(json.dumps({"type": kind, **fields}, ensure_ascii=False), flush=True)


def run(root, sources, archives=None):
    dates = schedule(sources)
    root = root.resolve()
    suites = {}
    count = sum(len(periods) for periods in dates.values())
    source = "远程" if archives is not None else "本机"
    _emit("line", text=f"仅校验{source}归档 · {len(dates)} 天 · 去重后 {count} 份榜单，不查询实时 GitHub")
    for i, day in enumerate(sorted(dates), 1):
        if archives is None:
            snap, error = _read(root, day)
        else:
            snap = archives.get(day)
            error = None if snap else "缺少快照"
            if snap and (snap.get("date") != day or not isinstance(snap.get("lists"), dict)):
                snap, error = None, "日期或榜单结构不符"
        for period, expected in dates[day].items():
            if period not in suites:
                suites[period] = Suite(period)
            suites[period].inspect(day, snap, error, expected)
        if i == 1 or i == len(dates) or i % 10 == 0 or error:
            _emit("line", text=f"[{i}/{len(dates)}] {day} · " + (error or "已检查"))
    results = [suites[p].result() for p in PERIODS if p in suites]
    failed = 0
    for suite in results:
        for test in suite["tests"]:
            if test["status"] == "failed":
                failed += 1
                _emit("line", text=f"{suite['name']} · {test['name']} · {test['detail']}")
    _emit("line", text=f"校验完成 · {len(results)} 个榜单周期 · {failed} 项失败")
    _emit("results", suites=results)
    return int(bool(failed))


if __name__ == "__main__":
    try:
        request = json.loads(sys.stdin.buffer.read(MAX_BYTES * MAX_DAYS + 65537))
        code = run(Path(request["data"]), request["sources"], request.get("archives"))
    except Exception:
        _emit("error", text="无法读取本机校验参数或归档。")
        code = 2
    raise SystemExit(code)
