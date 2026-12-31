"""Restore missing GitHub Trending snapshots without changing existing files or latest.json."""
import argparse
import calendar
import json
import os
import re
import subprocess
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

import requests


DATASET = "linmoxi33/github-trending-dataset"
HISTORY = "host452b/trending-on-github"
FALLBACK = "KBOZAI/github-trending-daily"
PERIODS = ("daily", "weekly", "monthly")
ERRORS = (ValueError, KeyError, TypeError, AttributeError, OSError, subprocess.SubprocessError)


def six_months_before(day):
    year, month = divmod(day.year * 12 + day.month - 7, 12)
    return date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], timeout=120,
                                   stderr=subprocess.PIPE).decode("utf-8")


def clone(folder, repo, *flags):
    subprocess.run(["git", "clone", "--bare", "--single-branch", "--quiet", *flags,
                    f"https://github.com/{repo}.git", str(folder)], check=True, timeout=240)
    return folder


def dataset(repo, sha, day):
    rel = f"data/{day}.json"
    snap = json.loads(git(repo, "show", f"{sha}:{rel}"))
    snap.update(archive_source=DATASET, archive_url=f"https://github.com/{DATASET}/blob/{sha}/{rel}")
    return snap


def ranked(rows):
    if [r["rank"] for r in rows] != list(range(1, len(rows) + 1)):
        raise ValueError("unexpected rank order")
    return rows


def history(repo, sha, day):
    # Weekly/monthly filenames are reused. Read all three from the day's commit.
    year, week, _ = date.fromisoformat(day).isocalendar()
    names = dict(daily=day, weekly=f"{year}-W{week:02}", monthly=day[:7])
    stamps, lists = {}, {}
    for p, key in names.items():
        blob = json.loads(git(repo, "show", f"{sha}:data/{p}/{key}.json"))
        stamps[p] = blob["run_date_utc"].replace("Z", "+00:00")
        if blob["period"]["end"] != day or blob["granularity"] != p or blob["count"] != len(blob["items"]):
            raise ValueError(f"inconsistent {p} metadata")
        lists[p] = [dict(repo=r["full_name"], url=r["url"], description=r.get("description"),
                         language=r.get("language"), stars_total=r["stars_total"],
                         forks_total=r["forks_total"], stars_period=r["period_stars"], built_by=[])
                    for r in ranked(blob["items"])]
    return dict(date=day, captured_at=stamps["daily"], captured_by_period=stamps, lists=lists,
                archive_source=HISTORY, source=f"https://github.com/{HISTORY}/tree/{sha}/data")


def fallback(day):
    rel = f"data/snapshots/{day[:4]}/{day}.json"
    url = f"https://raw.githubusercontent.com/{FALLBACK}/main/{rel}"
    response = requests.get(url, timeout=25)
    response.raise_for_status()
    snap = response.json()
    if snap.get("stale"):
        raise ValueError("stale snapshot")
    lists = {}
    for p in PERIODS:
        lists[p] = [dict(repo=r["repo"], url="https://github.com/" + r["repo"],
                         description=r.get("desc"), language=r.get("lang"), stars_total=r["stars"],
                         forks_total=r["forks"], stars_period=r["gained"], built_by=[])
                    for r in ranked(snap["lists"]["all:" + p])]
    return dict(date=snap["date"], captured_at=snap["captured_at"].replace("Z", "+00:00"),
                archive_source=FALLBACK, source=f"https://github.com/{FALLBACK}/blob/main/{rel}", lists=lists)


def validate(snap, day):
    if snap["date"] != day:
        raise ValueError("wrong date")
    for p in PERIODS:
        stamp = snap.get("captured_by_period", {}).get(p, snap["captured_at"])
        if datetime.fromisoformat(stamp.replace("Z", "+00:00")).date().isoformat() != day:
            raise ValueError(f"wrong {p} capture date")
        rows = snap["lists"][p]
        if not rows or len({row["repo"].lower() for row in rows}) != len(rows):
            raise ValueError(f"missing or duplicate {p} records")
        for row in rows:
            name = row["repo"]
            if not re.fullmatch(r"[\w-]+/[\w.-]+", name, re.ASCII) or row["url"] != "https://github.com/" + name:
                raise ValueError("invalid repository")
            for field in ("stars_total", "forks_total", "stars_period"):
                n = row[field]
                if n is not None and (type(n) is not int or n < 0):
                    raise ValueError(f"invalid {field}")


def publish(path, snap):
    # Link the completed file exclusively, even if the daily collector started concurrently.
    with NamedTemporaryFile(dir=path.parent, delete=False) as out:
        tmp = Path(out.name)
        try:
            out.write((json.dumps(snap, ensure_ascii=False, indent=2) + "\n").encode())
            out.close()
            os.link(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", type=date.fromisoformat, help="YYYY-MM-DD, inclusive (default: six months before end)")
    parser.add_argument("--end", type=date.fromisoformat, help="YYYY-MM-DD, inclusive (default: yesterday in Beijing)")
    parser.add_argument("--outdir", type=Path, default=Path(__file__).resolve().parents[1] / "data")
    parser.add_argument("--history-repo", type=Path, help="Prefer an existing host452b clone; never change it")
    args = parser.parse_args()
    end = args.end or datetime.now(timezone(timedelta(hours=8))).date() - timedelta(days=1)
    start = args.start or six_months_before(end)
    if start > end:
        parser.error("--start must not be after --end")
    args.outdir.mkdir(parents=True, exist_ok=True)
    days = [(start + timedelta(days=i)).isoformat() for i in range((end - start).days + 1)]
    todo = {day: args.outdir / f"{day}.json" for day in days if not (args.outdir / f"{day}.json").exists()}
    needed = len(todo)
    with TemporaryDirectory() as tmp:
        sources = [HISTORY, DATASET] if args.history_repo else [DATASET, HISTORY]
        for source in [*sources, FALLBACK]:
            if not todo:
                break
            try:
                if source == DATASET:
                    root = clone(Path(tmp) / "dataset", DATASET, "--depth=1")
                    sha = git(root, "rev-parse", "HEAD").strip()
                    available = set(git(root, "ls-tree", "--name-only", sha, "data/").splitlines())
                elif source == HISTORY:
                    since = start - timedelta(days=2)
                    root = args.history_repo or clone(Path(tmp) / "history", HISTORY, f"--shallow-since={since}")
                    commits = defaultdict(list)
                    for line in git(root, "log", "--all", "--pretty=%H %cI %s").splitlines():
                        commit, stamp, title = line.split(" ", 2)
                        if "data: trending snapshot" in title:
                            commits[stamp[:10]].append(commit)
            except ERRORS as exc:
                print(source, exc, file=sys.stderr)
                continue
            for day, path in list(todo.items()):
                if source == DATASET and f"data/{day}.json" not in available:
                    continue
                for ref in commits[day] if source == HISTORY else [None]:
                    try:
                        if source == HISTORY:
                            snap = history(root, ref, day)
                        elif source == DATASET:
                            snap = dataset(root, sha, day)
                        else:
                            snap = fallback(day)
                        validate(snap, day)
                    except ERRORS as exc:
                        print(day, source, exc, file=sys.stderr)
                        continue
                    try:
                        publish(path, snap)
                        print(day, source)
                    except FileExistsError:
                        print(day, "already saved")
                    del todo[day]
                    break
    print(f"{start} to {end}: {len(days) - needed} existing, {needed - len(todo)} recovered, {len(todo)} missing")
    if todo:
        print("Missing:", ", ".join(todo), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
