"""Read-only, bounded deployment probes for configured hosts."""
from concurrent.futures import ThreadPoolExecutor
import base64
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import subprocess
import threading
import uuid
import zlib


def _load_hosts(directory):
    if not directory:
        return {}, ()
    try:
        config = json.loads((Path(directory) / "diy-hosts.json").read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}, ()
    hosts = config.get("hosts") if isinstance(config, dict) else None
    if not isinstance(hosts, dict) or len(hosts) > 4:
        raise ValueError("请在 diy-hosts.json 配置最多四台部署服务器。")
    for alias, ip in hosts.items():
        if (not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}", alias)
                or alias.lower() in ("all", "auto") or not isinstance(ip, str)
                or not ip.startswith("10.") or str(ipaddress.IPv4Address(ip)) != ip):
            raise ValueError("部署主机别名或内网地址无效。")
    fallback = config.get("ipFallback", [])
    if not isinstance(fallback, list) or not all(isinstance(k, str) and k in hosts for k in fallback):
        raise ValueError("请检查 diy-hosts.json 中的 ipFallback。")
    return hosts, tuple(fallback)


HOST_IPS, IP_FALLBACK = _load_hosts(os.environ.get("TRENDING_TLS_DIR"))
HOSTS = tuple(HOST_IPS)
IMAGES = ("python:3.12-slim-bookworm", "python:3.11-slim", "nginx:v20.3.5-1.29.0-amd64")
API_IMAGES = IMAGES[:2]
_HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_ERRORS = {
    "python": "需要 Python 3.6 或更高版本",
    "root": "部署账户权限不足",
    "data": "/data 不存在或不可写",
    "owner": "部署目录权限或归属不符",
    "docker": "Docker 服务不可用",
    "image": "未预置兼容的容器镜像",
    "venv": "缺少 Python venv 支持",
    "sqlite": "Python 缺少 SQLite 支持",
    "nobody": "缺少可用的低权限 nobody 账户",
    "noexec": "/data 不允许低权限账户运行独立环境",
    "sample": "无法读取资源指标",
    "hostkey": "SSH 主机密钥未验证",
    "auth": "SSH 登录未获授权",
    "timeout": "SSH 采样超时",
    "ssh": "SSH 连接失败",
}

# Host Python 3.6. No container starts, environment creation or dependency installs.
# The only returned information is resource usage, readiness and an instance count.
_REMOTE = r"""
import json,os,re,shutil,stat,subprocess,sys,time

def cpu():
    with open('/proc/stat') as f:
        ticks = [int(x) for x in f.readline().split()[1:9]]
    return sum(ticks), ticks[3]

def active(path):
    try:
        run = os.path.join(path,'run.json')
        info = os.lstat(run)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_size > 8192:
            return False
        with open(run) as f:
            data = json.load(f)
        pid = int(data['pid'])
        if (data.get('owner') != 'github-trending.diy=static-v1'
                or pid < 2 or int(data['until']) <= time.time()):
            return False
        with open('/proc/%d/stat' % pid) as f:
            row = f.read().rsplit(')',1)[1].split()
        return row[0] != 'Z' and int(row[19]) == int(data['start'])
    except (OSError,ValueError,KeyError,IndexError,TypeError,OverflowError,AttributeError):
        return False

def check_runtime(out,directory,flags):
    binary = shutil.which('docker')
    if not binary and os.path.exists('/usr/bin/docker'):
        binary = '/usr/bin/docker'
    if not binary:
        if globals().get('FULLSTACK'):
            try:
                import sqlite3
            except ImportError:
                return 'sqlite'
        try:
            from venv import EnvBuilder
        except ImportError:
            return 'venv'
        try:
            import pwd
            account = pwd.getpwnam('nobody')
            if account.pw_uid <= 0 or account.pw_gid <= 0:
                return 'nobody'
        except (ImportError,KeyError):
            return 'nobody'
        parent = os.stat('/data')
        execute = (stat.S_IXUSR if parent.st_uid == account.pw_uid else
                   stat.S_IXGRP if parent.st_gid == account.pw_gid else stat.S_IXOTH)
        if flags & getattr(os,'ST_NOEXEC',8) or not parent.st_mode & execute:
            return 'noexec'
        count = 0
        if os.path.isdir(directory):
            with os.scandir(directory) as entries:
                for entry in entries:
                    if (re.fullmatch('[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}',entry.name)
                            and entry.is_dir(follow_symlinks=False) and active(entry.path)):
                        count += 1
                        if count >= 4:
                            break
        out.update(runtime='venv',count=count)
        return ''

    def docker(*args):
        return subprocess.check_output([binary]+list(args),timeout=4,stderr=subprocess.DEVNULL).strip()

    try:
        ids = docker('ps','-aq','--no-trunc','--filter','label=github-trending.diy=static-v1')
        out['count'] = len(ids.splitlines())
        for image in IMAGES:
            try:
                if docker('image','inspect','--format','{{.Id}}',image):
                    out['runtime'] = 'docker'
                    return ''
            except subprocess.CalledProcessError:
                continue
        return 'image'
    except (OSError,subprocess.SubprocessError):
        return 'docker'

def probe(out):
    if sys.version_info < (3,6):
        return 'python'
    if os.geteuid() != 0:
        return 'root'
    if not os.path.isdir('/data') or not os.access('/data',os.W_OK):
        return 'data'
    directory = '/data/github-trending-diy'
    if os.path.lexists(directory):
        info = os.lstat(directory)
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            return 'owner'
    before, idle = cpu()
    time.sleep(.6)
    after, now = cpu()
    if after <= before:
        return 'sample'
    out['cpuFree'] = 100.0*(now-idle)/(after-before)
    with open('/proc/meminfo') as f:
        out['memoryGB'] = int(next(l for l in f if l.startswith('MemAvailable:')).split()[1])/1048576
    fs = os.statvfs('/data')
    out['diskGB'] = fs.f_bavail*fs.f_frsize/1073741824
    return check_runtime(out,directory,fs.f_flag)

if __name__ == '__main__':
    out={}
    try:
        out['error']=probe(out)
    except Exception:
        out['error']='sample'
    print(sys.argv[1]+json.dumps(out),flush=True)
"""


def ssh_target(host):
    """Resolve only the approved deployment targets, respecting local SSH aliases."""
    if host not in HOSTS:
        raise ValueError("不支持的部署服务器。")
    if host in IP_FALLBACK:
        config = subprocess.run(["ssh", "-G", host], stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, timeout=3, creationflags=_HIDDEN)
        if b"hostname " + host.encode() in config.stdout.splitlines():
            return [HOST_IPS[host]]
    return [host]


def _sample(host, kind="web"):
    marker = "DY_" + uuid.uuid4().hex
    images = API_IMAGES if kind in ("api", "fullstack") else IMAGES
    script = "IMAGES=" + repr(images) + "\nFULLSTACK=" + repr(kind == "fullstack") + "\n" + _REMOTE
    encoded = base64.b64encode(zlib.compress(script.encode("ascii"))).decode("ascii")
    command = ("/usr/bin/python3 -I -B -c 'import base64,zlib;exec(zlib.decompress(base64.b64decode(\""
               + encoded + "\")))' " + marker)
    args = ["ssh","-nT","-o","BatchMode=yes","-o","StrictHostKeyChecking=yes",
            "-o","ConnectTimeout=7","-o","ClearAllForwardings=yes",*ssh_target(host),command]
    # Some SSH gateways keep the connection open after the command has exited.
    with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          creationflags=_HIDDEN) as proc:
        timer = threading.Timer(16, proc.kill)
        timer.daemon = True
        timer.start()
        try:
            for raw in proc.stdout:
                line = raw.decode("utf-8","replace").strip()
                if line.startswith(marker):
                    return json.loads(line[len(marker):])
                if "Host key verification failed" in line or "HOST IDENTIFICATION HAS CHANGED" in line:
                    return {"error":"hostkey"}
                if "Permission denied" in line or "match asset failed" in line:
                    return {"error":"auth"}
                if "/usr/bin/python3:" in line:
                    return {"error":"python"}
            return {"error":"timeout" if not timer.is_alive() else "ssh"}
        finally:
            timer.cancel()
            if proc.poll() is None:
                proc.kill()


def _node(host,kind):
    row = dict(host=host, available=False, runtime="", cpuFree=0, memoryGB=0, diskGB=0, score=0, error="")
    try:
        sample = _sample(host,kind)
        if not isinstance(sample,dict):
            raise ValueError()
        for key in ("cpuFree","memoryGB","diskGB"):
            value = sample.get(key,0 if sample.get("error") else None)
            if type(value) not in (int,float) or not math.isfinite(value) or value < 0:
                raise ValueError()
            row[key] = round(value,2)
        cpu, mem, disk = sample.get("cpuFree",0), sample.get("memoryGB",0), sample.get("diskGB",0)
        count = sample.get("count",0)
        if cpu > 100 or type(count) is not int or count < 0:
            raise ValueError()
        if sample.get("error"):
            row["error"] = _ERRORS.get(sample["error"],_ERRORS["sample"])
            if kind in ("api", "fullstack") and sample["error"] == "image":
                row["error"] = "未预置可运行 API 的 Python 镜像"
        elif sample.get("runtime") not in ("docker","venv"):
            raise ValueError()
        elif mem < .25 or disk < .5:
            row["error"] = "可用内存不足 256 MiB" if mem < .25 else "/data 可用空间不足 512 MiB"
        else:
            # Absolute headroom with diminishing returns; avoid overvaluing huge idle disks.
            score = cpu*.50 + 30*mem/(mem+8) + 20*disk/(disk+40)
            row.update(available=True, runtime=sample["runtime"], score=round(score,2))
            if count >= 4:
                # Replacing the same project remains possible on a full host.
                row.update(score=0, error="已有 4 个实例，仅可替换已有项目")
    except subprocess.TimeoutExpired:
        row["error"] = _ERRORS["timeout"]
    except (OSError,subprocess.SubprocessError):
        row["error"] = _ERRORS["ssh"]
    except (TypeError,ValueError,OverflowError):
        row["error"] = _ERRORS["sample"]
    return row


def recommend(host="auto",kind="web"):
    """Probe all four hosts concurrently or only the explicit host. Never auto-fallback for a pin."""
    if kind not in ("web","api","fullstack"):
        raise ValueError("不支持的部署类型。")
    if host == "auto":
        if not HOSTS:
            raise ValueError("请先配置 diy-hosts.json。")
        with ThreadPoolExecutor(max_workers=len(HOSTS),thread_name_prefix="diy-host") as pool:
            nodes = list(pool.map(_node,HOSTS,[kind]*len(HOSTS)))
        eligible = [n for n in nodes if n["available"] and not n["error"]]
    elif host in HOSTS:
        nodes = [_node(host,kind)]
        eligible = [n for n in nodes if n["available"]]
    else:
        raise ValueError("不支持的部署服务器。")
    best = max(eligible,key=lambda n:n["score"],default=None)
    return dict(host=best["host"] if best else "",nodes=nodes)
