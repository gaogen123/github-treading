"""Cache project websites from the About sections on public GitHub repositories."""
import argparse
import json
import logging
import os
from pathlib import Path
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

import requests
from lxml import html

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "web"))
import app_store
REPO = re.compile(r"[a-zA-Z0-9][\w-]*/[\w.-]+", re.ASCII)
local = threading.local()
stop = threading.Event()


def ordered_repos(data):
    seen = set()
    remote = app_store.all_snapshots() if app_store.enabled() else None
    paths = (reversed(remote) if remote is not None else sorted(data.glob("????-??-??.json"), reverse=True))
    for path in paths:
        if remote is None and path.is_symlink():
            continue
        try:
            lists = (remote[path] if remote is not None else json.loads(path.read_bytes()))['lists']
            for period in ('daily', 'weekly', 'monthly'):
                for row in lists[period]:
                    repo = row['repo']
                    if REPO.fullmatch(repo) and repo.split('/')[1] not in ('.', '..') and repo.lower() not in seen:
                        seen.add(repo.lower())
                        yield repo
        except (ValueError, OSError, KeyError, TypeError):
            logging.warning("Skipped invalid archive %s", path if remote is not None else path.name)


def about(content):
    doc = html.fromstring(content, parser=html.HTMLParser(encoding='utf-8'))
    sections = doc.xpath('//h2[normalize-space(.)="About"]/parent::div')
    for section in sections:
        if not section.xpath('.//h3[normalize-space(.)="Resources"] | .//*[contains(@class, "octicon-star")]'):
            continue
        anchors = section.xpath('.//div[contains(@class, "websiteRow") or ./*[contains(@class, "octicon-link")]]//a[@href]')
        if not anchors:
            return None
        url = anchors[0].get('href').strip()
        parts = urlsplit(url)
        if (parts.scheme in ('http', 'https') and parts.hostname and not parts.username
                and not parts.password and not re.search(r'[\x00-\x20\\]', url)):
            return url
        raise ValueError("Unsupported website")
    raise ValueError("About not found")


def fetch(repo):
    if stop.is_set():
        return
    try:
        if not hasattr(local, 'session'):
            local.session = requests.Session()
            local.session.trust_env = False
            if os.getenv('HTTPS_PROXY'):
                local.session.proxies['https'] = os.environ['HTTPS_PROXY']
            local.session.headers.update({'Accept-Language': 'en', 'User-Agent': 'GitHubTrendingLocal/1.0'})
        session = local.session
        url = "https://github.com/" + repo
        for _ in range(3):
            response = session.get(url, timeout=(5, 9), allow_redirects=False)
            if response.status_code in (403, 429):
                stop.set()
            if not response.is_redirect:
                response.raise_for_status()
                return repo.lower(), about(response.content)
            url = response.headers['Location']
            if not url.startswith('https://github.com/') or not REPO.fullmatch(url.removeprefix('https://github.com/')):
                raise ValueError("Unsupported redirect")
    except Exception as ex:
        logging.warning("Unresolved website %s: %s", repo, str(ex)[:95])


def save(output, sites):
    tmp = output.with_suffix('.tmp')
    tmp.write_text(json.dumps(sites, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    # Windows may briefly hold the previous file open while serving it.
    for attempt in range(6):
        try:
            os.replace(tmp, output)
            return
        except PermissionError:
            if attempt == 5:
                raise
            time.sleep(.2 * (attempt + 1))


def update(data, output, limit, workers, refresh=0):
    if app_store.enabled():
        sites, revision = app_store.state("sites", {})
    else:
        sites = json.loads(output.read_bytes()) if output.is_file() else {}
    repos = {r.lower(): r for r in ordered_repos(data)}
    # Check newly listed projects first. Rotate through older entries to catch
    # changed links and projects which have since added a website.
    pending = [r for k, r in repos.items() if k not in sites][:limit]
    pending.extend([repos[k] for k in sites if k in repos][:min(refresh, limit - len(pending))])
    logging.info("Checking %d project websites, %d cached", len(pending), len(sites))
    stop.clear()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for i in range(0, len(pending), workers * 3):
            if stop.is_set():
                break
            for result in pool.map(fetch, pending[i:i+workers*3]):
                if result:
                    sites.pop(result[0], None)
                    sites[result[0]] = result[1]
            if app_store.enabled():
                revision = app_store.save_state("sites", sites, revision)
            else:
                save(output, sites)
            logging.info("Verified %d, with links %d",len(sites),sum(bool(s) for s in sites.values()))
            time.sleep(0.5)


if __name__ == "__main__":
    logging.basicConfig(format='%(asctime)s %(message)s', level=logging.INFO)
    parser = argparse.ArgumentParser()
    parser.add_argument('--data', type=Path, default=ROOT/'data')
    parser.add_argument('--output', type=Path, default=ROOT/'web'/'dist'/'sites.json')
    parser.add_argument('--limit', type=int, default=60)
    parser.add_argument('--workers', type=int, default=2)
    parser.add_argument('--refresh', type=int, default=0)
    args = parser.parse_args()
    update(args.data, args.output, args.limit, args.workers, args.refresh)
