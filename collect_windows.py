"""Windows wrapper for linmoxi33/github-trending-dataset ff080a9."""
import json
import logging
import msvcrt
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
import subprocess
import sys
import time
from http.client import HTTPConnection
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "web"))
import app_store
DATA = ROOT / "data"
BJ = timezone(timedelta(hours=8))
PY = ROOT / ".venv" / "Scripts" / "python.exe"
SYSTEM32 = Path(os.environ["SystemRoot"]) / "System32"
PS = SYSTEM32 / "WindowsPowerShell/v1.0/powershell.exe"
PERIODS = ("daily", "weekly", "monthly")
WEB_PORT = 18763
logging.basicConfig(filename=ROOT / "collect.log", level=logging.INFO, encoding="utf-8",
                    format="%(asctime)s %(levelname)s %(message)s")


def snapshot(path, day):
    obj = json.loads(path.read_bytes())
    stamp = datetime.fromisoformat(obj["captured_at"])
    if obj["date"] != day or stamp.astimezone(BJ).date().isoformat() != day:
        raise ValueError("Wrong capture date")
    counts = {}
    for period in PERIODS:
        rows = obj["lists"][period]
        if not isinstance(rows, list) or not rows:
            raise ValueError("Empty " + period)
        for row in rows:
            if not row.get("repo") or row["url"] != "https://github.com/" + row["repo"]:
                raise ValueError("Invalid entry in " + period)
        counts[period] = len(rows)
    return counts


def github_env():
    env = os.environ.copy()
    # Resolve the Windows proxy for this destination only, including PAC.
    cmd = ("$u=[uri]'https://github.com/trending?since=daily';"
           "$p=[System.Net.WebRequest]::GetSystemWebProxy().GetProxy($u);"
           "if($p -and $p -ne $u){$p.AbsoluteUri}")
    proxy = subprocess.check_output([str(PS), "-NoProfile", "-NonInteractive", "-Command", cmd],
                                    timeout=45, creationflags=subprocess.CREATE_NO_WINDOW,
                                    text=True).strip()
    if proxy:
        env["HTTPS_PROXY"] = proxy
    return env


def request_tags(port):
    # Use the same single writer as the UI. The Web task runs without a browser.
    conn = HTTPConnection("127.0.0.1", port, timeout=12)
    try:
        conn.request("POST", "/api/tags", b'{"action":"daily"}', {
            "Content-Type": "application/json",
            "Origin": f"http://127.0.0.1:{port}",
            "X-Trending-Agent": "1",
        })
        response = conn.getresponse()
        state = json.loads(response.read())
        if response.status == 200:
            job = state["job"]
            logging.info("Codex tags: submitted %d new projects, %d for review",
                         job["total"] - job["reviews"], job["reviews"])
        elif response.status == 400 and state.get("error") == "没有需要识别的项目。":
            logging.info("Codex tags: no unprocessed projects or reviews due")
        elif response.status == 400 and state.get("error") == "Codex 正在识别，请先停止或等待完成。":
            logging.info("Codex tags: job already running; deferred to next check")
        else:
            raise RuntimeError(f"Codex tag service returned HTTP {response.status}")
    finally:
        conn.close()


def update_tags():
    try:
        try:
            request_tags(WEB_PORT)
        except ConnectionRefusedError:
            # At sign-in a missed collection can run before the local Web task.
            subprocess.run([str(SYSTEM32 / "schtasks.exe"), "/Run", "/TN", "GitHubTrending-Web"],
                           creationflags=subprocess.CREATE_NO_WINDOW, check=True, timeout=15,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            for delay in (1, 2, 4, 8):
                time.sleep(delay)
                try:
                    request_tags(WEB_PORT)
                    return
                except ConnectionRefusedError:
                    continue
            raise
    except Exception:
        logging.exception("Codex tags deferred to next check; saved rankings are unaffected")


def update_sites():
    sites = ROOT / "web" / "dist" / "sites.json"
    if not sites.parent.is_dir():
        return
    if app_store.enabled():
        progress, revision = app_store.state("site_refresh", {})
        current = datetime.now(BJ).date().isoformat()
        if progress.get("day") == current:
            return
    elif sites.exists() and sites.stat().st_mtime >= (DATA / "latest.json").stat().st_mtime:
        return
    with (ROOT / "collect.log").open("ab") as log:
        subprocess.run([str(PY), "-X", "utf8", str(ROOT / "repo_sites.py"), "--refresh", "16"],
                       cwd=ROOT, env=github_env(), timeout=180, check=True,
                       stdout=log, stderr=subprocess.STDOUT,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    if app_store.enabled():
        app_store.save_state("site_refresh", {"day": current}, revision)


def collect(day, tmp):
    dated, latest = DATA / (day + ".json"), DATA / "latest.json"
    if app_store.enabled():
        if "--force" not in sys.argv and day in app_store.snapshot_rows():
            logging.info("Already saved remotely %s", day)
            return
    elif dated.exists() and "--force" not in sys.argv:
        try:
            counts = snapshot(dated, day)
        except (ValueError, KeyError, TypeError, AttributeError):
            logging.warning("Invalid snapshot, fetching again: %s", day)
        else:
            if not latest.exists() or latest.read_bytes() != dated.read_bytes():
                (tmp / "latest.json").write_bytes(dated.read_bytes())
                os.replace(tmp / "latest.json", latest)
            logging.info("Already saved %s %s", day, counts)
            return
    env = github_env()
    logging.info("Fetching %s using %s", day, "system proxy" if env.get("HTTPS_PROXY") else "default network")
    with (ROOT / "collect.log").open("ab") as log:
        subprocess.run([str(PY), "-X", "utf8", str(ROOT / "scripts/fetch_trending.py"),
                        "--date", day, "--outdir", str(tmp)], cwd=ROOT, env=env,
                       stdout=log, stderr=subprocess.STDOUT, timeout=600, check=True,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    fresh = tmp / dated.name
    counts = snapshot(fresh, day)
    if fresh.read_bytes() != (tmp / "latest.json").read_bytes():
        raise ValueError("latest.json does not match dated file")
    if app_store.enabled():
        app_store.save_snapshot(day, fresh.read_bytes())
    else:
        os.replace(fresh, dated)
        os.replace(tmp / "latest.json", latest)
    logging.info("Saved %s %s", day, counts)


if __name__ == "__main__":
    try:
        if not app_store.enabled():
            DATA.mkdir(exist_ok=True)
        with (ROOT / "collect.lock").open("a+b") as lock:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            with TemporaryDirectory(dir=ROOT, prefix="staging-") as tmp:
                collect(datetime.now(BJ).date().isoformat(), Path(tmp))
            update_tags()
            try:
                update_sites()
            except Exception:
                logging.exception("Website refresh failed, saved rankings are unaffected")
    except Exception:
        logging.exception("Collection failed")
        sys.exit(1)
