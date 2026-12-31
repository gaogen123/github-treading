"""Short-lived web, API and full-stack previews on a selected deployment host.

The fixed remote program and bounded site payload use SSH stdin. Preview
bytes never appear in shell arguments, Docker metadata or application logs.
"""

import base64
import datetime as dt
import hashlib
import http.client
import ipaddress
import json
import re
import subprocess
import threading
import uuid

from diy_hosts import HOST_IPS, HOSTS, IMAGES, ssh_target

_ERRORS = {
    "site": "没有可部署的页面，或页面超过 2 MiB，请重新组装。",
    "changed": "页面版本已变化，请刷新后重新部署。",
    "owner": "实例名称被占用或隔离配置不符，已拒绝操作。",
    "missing": "远程实例不存在或已到期，请重新部署。",
    "limit": "服务器已有 4 个项目 DIY 实例，请先停止不用的实例。",
    "http": "远端 HTTP 读取或页面摘要校验未通过。",
    "infra": "远程静态服务不可用，请检查运行环境和 /data 目录。",
    "venv": "独立 Python 环境启动失败，请检查 venv、低权限账户和 /data 目录。",
    "image": "服务器缺少支持的本地静态服务镜像，请选择其他主机。",
    "hostkey": "SSH 主机密钥未验证或已变更，无法安全连接该主机。",
    "auth": "SSH 登录未获授权，请检查目标主机的访问权限。",
    "bind": "服务器未检测到匹配的公司内网地址，已拒绝发布。",
    "api": "API 服务需要可用的固定运行程序和 Python 环境。",
    "fetch": "需要后端服务的项目请通过内网地址访问。",
    "state": "已有业务数据与新版本的表结构或运行环境不兼容，请复制为新项目部署，或先备份并卸载旧服务。",
    "files": "项目目录含未知文件、链接或异常权限，已拒绝卸载。",
}

# Python 3.6 on the host. Only the fixed server runs in the container or,
# on Docker-free hosts, the private venv. User scripts are never executed.
_REMOTE = (
    "IMAGES = "
    + repr(IMAGES)
    + r"""
import base64, datetime, fcntl, hashlib, json, os, re, shutil, stat, subprocess, sys, tempfile, time, uuid

ROOT = '/data/github-trending-diy'
TARGET = globals().get('TARGET','')
API_SERVER = globals().get('API_SERVER','')
FULLSTACK_SERVER = globals().get('FULLSTACK_SERVER','')
DOCKER = shutil.which('docker') or ('/usr/bin/docker' if os.path.exists('/usr/bin/docker') else None)
LABEL = 'github-trending.diy'
OWNER = LABEL + '=static-v1'
SERVE = '''
import http.server,os,signal,socket,sys,time
def quit_now(*args):
    os._exit(0)
signal.signal(signal.SIGALRM, quit_now)
signal.signal(signal.SIGTERM, quit_now)
signal.alarm(max(1, int(sys.argv[1])-int(time.time())))
key=None
api='make_handler' in globals()
if len(sys.argv)>2:
    listener,lease,site=map(int,sys.argv[2:])
    key=os.read(lease,64).decode('ascii')
    if len(key)!=64 or os.getuid()==0:
        sys.exit(1)
elif api:
    with open('/site/.api-token','r') as source:
        key=source.read(64)
class Handler(http.server.BaseHTTPRequestHandler):
    timeout=2
    def log_message(self,*args): pass
    def do_GET(self):
        if self.path not in ('/','/index.html'):
            return self.send_error(404)
        if key:
            body=os.pread(site,2097153,0)
        else:
            with open('/site/index.html','rb') as f:
                body=f.read(2097153)
        self.send_response(200)
        self.send_header('Content-Type','text/html; charset=utf-8')
        self.send_header('Content-Length',str(len(body)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Content-Security-Policy','sandbox allow-scripts allow-downloads')
        self.end_headers()
        self.wfile.write(body)
if api:
    if len(sys.argv)>2:
        spec=os.pread(site,2097153,0)
    else:
        with open('/site/index.html','rb') as f:
            spec=f.read(2097153)
    if globals().get('FULLSTACK'):
        os.umask(0o077)
        storage=os.path.join(os.path.dirname(__file__),'state') if len(sys.argv)>2 else '/state'
        Handler=make_handler(spec,key,storage=storage)
    else:
        Handler=make_handler(spec,key)
    Handler.timeout=3
if len(sys.argv)>2:
    server=http.server.HTTPServer(('127.0.0.1',0),Handler,bind_and_activate=False)
    server.socket.close()
    server.socket=socket.socket(fileno=listener)
    server.socket.settimeout(2)
    server.timeout=.25
    while os.fstat(lease).st_nlink and time.time()<int(sys.argv[1]):
        server.handle_request()
else:
    host=socket.gethostbyname(socket.gethostname())
    http.server.HTTPServer((host,8080),Handler).serve_forever()
'''
NGINX = '''
daemon off;
master_process off;
error_log stderr;
pid /tmp/nginx.pid;
events { worker_connections 64; }
http {
    access_log off;
    client_body_temp_path /tmp/client;
    proxy_temp_path /tmp/proxy;
    fastcgi_temp_path /tmp/fastcgi;
    scgi_temp_path /tmp/scgi;
    uwsgi_temp_path /tmp/uwsgi;
    server {
        include /tmp/listen.conf;
        root /site;
        charset utf-8;
        default_type text/html;
        add_header Cache-Control no-store;
        add_header X-Content-Type-Options nosniff;
        add_header Content-Security-Policy "sandbox allow-scripts allow-downloads";
        location = / { rewrite ^ /index.html last; }
        location = /index.html { }
        location / { return 404; }
    }
}
'''
START = '''
set -eu
while read -r ip name rest; do
    if [ "$name" = "$HOSTNAME" ]; then
        case "$ip" in
            172.*|10.*|192.168.*) echo "listen $ip:8080;" > /tmp/listen.conf; break ;;
        esac
    fi
done < /etc/hosts
test -s /tmp/listen.conf
/usr/local/nginx/sbin/nginx -e stderr -c /site/nginx.conf &
pid=$!
(sleep "$1" && kill -TERM "$pid") &
wait "$pid"
'''
HTTP = '''
url=http://127.0.0.1:8080/index.html
if command -v curl >/dev/null; then
    exec curl -fsS --noproxy "*" --max-time 3 "$url"
elif command -v wget >/dev/null; then
    exec wget -qO- "$url"
elif command -v busybox >/dev/null; then
    exec busybox wget -qO- "$url"
else
    exit 1
fi
'''
CHECK = '''
import http.client,sys
c=http.client.HTTPConnection('127.0.0.1',8080,timeout=3)
c.request('GET','/index.html')
r=c.getresponse()
if r.status==200:
    sys.stdout.buffer.write(r.read(2097153))
'''

class Problem(Exception): pass

def check_bind():
    import ipaddress
    ip=ipaddress.ip_address(TARGET)
    if ip.version!=4 or not ip.is_private or ip.is_loopback or not TARGET.startswith('10.'):
        raise Problem('bind')
    addresses=subprocess.check_output(['ip','-o','-4','addr','show','scope','global'],timeout=4).decode()
    if not any((' inet '+TARGET+'/') in line for line in addresses.splitlines()):
        raise Problem('bind')

def url(port):
    if type(port) is not int or not 1024<=port<=65535:
        raise Problem('bind')
    return 'http://%s:%d/'%(TARGET,port)

def live_page(port,digest,kind,attempts=1):
    import http.client
    url(port)
    for attempt in range(attempts):
        conn=http.client.HTTPConnection(TARGET,port,timeout=3)
        try:
            conn.request('GET','/__health' if kind in ('api','fullstack') else '/')
            resp=conn.getresponse()
            body=resp.read(2097153)
            if resp.status==200 and 0<len(body)<=2097152:
                if kind in ('api','fullstack') and json.loads(body).get('digest')==digest:
                    return b''
                if kind=='web' and hashlib.sha256(body).hexdigest()==digest:
                    return body
        except (OSError,http.client.HTTPException,ValueError,AttributeError):
            pass
        finally:
            conn.close()
        if attempt+1<attempts:
            time.sleep(.25)
    raise Problem('http')

def docker(*args, **kwargs):
    out=subprocess.check_output([DOCKER]+list(args),
        stderr=subprocess.DEVNULL,timeout=12)
    return out if kwargs.get('binary') else out.strip().decode('utf-8')

def image(kind):
    for tag in IMAGES:
        if kind in ('api','fullstack') and not tag.startswith('python:'):
            continue
        try:
            docker('image','inspect','--format','{{.Id}}',tag)
            return tag
        except subprocess.CalledProcessError:
            pass
    raise Problem('image')

def directory(path,mode,create):
    if create:
        try:
            os.mkdir(path,mode)
        except FileExistsError:
            pass
    info=os.lstat(path)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid!=0 or (info.st_mode & 0o022):
        raise Problem('owner')
    if create:
        os.chmod(path,mode)

def atomic(path,content,mode):
    with tempfile.NamedTemporaryFile(dir=os.path.dirname(path),delete=False) as tmp:
        tmp.write(content)
    os.chmod(tmp.name,mode)
    os.replace(tmp.name,path)

def state_owner(runtime):
    if runtime=='docker':
        return 65534,65534
    import pwd
    account=pwd.getpwnam('nobody')
    return account.pw_uid,account.pw_gid

def check_state(parent,runtime,erase=False):
    # A single dedicated writable directory. No arbitrary subtree or links.
    uid,gid=state_owner(runtime)
    fd=os.open('state',os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=parent)
    try:
        info=os.fstat(fd)
        if (uid<=0 or gid<=0 or (info.st_uid,info.st_gid)!=(uid,gid)
                or info.st_dev!=os.fstat(parent).st_dev or stat.S_IMODE(info.st_mode)!=0o700):
            raise Problem('files')
        for name in os.listdir(fd):
            if name not in ('state.sqlite3','state.sqlite3-journal'):
                raise Problem('files')
            try:
                entry=os.stat(name,dir_fd=fd,follow_symlinks=False)
            except FileNotFoundError:
                if name.endswith('-journal') and not erase:
                    continue
                raise
            if (entry.st_uid!=uid or entry.st_dev!=info.st_dev or not stat.S_ISREG(entry.st_mode)
                    or entry.st_nlink!=1 or entry.st_mode&0o077):
                raise Problem('files')
            if erase:
                os.unlink(name,dir_fd=fd)
    finally:
        os.close(fd)
    if erase:
        os.rmdir('state',dir_fd=parent)

def schema_fields(body):
    # Must match the full-stack runtime's SQLite schema fingerprint. Do not
    # replace an old instance on a failed migration or reset existing records.
    try:
        spec=json.loads(body.decode('utf-8'))['spec']
        return sorted((res['name'],f['name'],f['type'],f.get('required',False))
                      for res in spec['resources'] for f in res['fields'])
    except (ValueError,KeyError,TypeError,AttributeError):
        raise Problem('state')

def publish(project,body,tag,kind='web',token=''):
    path=os.path.join(ROOT,project)
    directory(path,0o755,True)
    files={'index.html':body}
    if kind=='fullstack':
        runtime='venv' if tag=='venv' else 'docker'
        storage=path+'/state'
        if not os.path.lexists(storage):
            os.mkdir(storage,0o700)
            os.chown(storage,*state_owner(runtime),follow_symlinks=False)
        parent=os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            check_state(parent,runtime)
        finally:
            os.close(parent)
        files['server.py']=(FULLSTACK_SERVER+'\nFULLSTACK=True\n'+SERVE).encode()
    elif tag=='venv' or tag.startswith('python:'):
        files['server.py']=((API_SERVER+'\n' if kind=='api' else '')+SERVE).encode()
    else:
        files.update({'nginx.conf':NGINX.encode(),'serve.sh':START.encode()})
    for filename,content in files.items():
        atomic(os.path.join(path,filename),content,0o400 if tag=='venv' and filename=='index.html' else 0o444)
    if token:
        atomic(path+'/.api-token',token.encode(),0o440)
        os.chown(path+'/.api-token',0,65534,follow_symlinks=False)
    return path

def lookup(name,project,live_only=False):
    cid=docker('ps','-aq','--no-trunc','--filter','name=^/'+name+'$')
    if not cid:
        return None
    if not re.fullmatch('[0-9a-f]{64}',cid):
        raise Problem('owner')
    data=json.loads(docker('container','inspect',cid))[0]
    config=data['Config']
    labels=config.get('Labels') or {}
    host=data['HostConfig']
    if (data['Id']!=cid or data['Name']!='/'+name or labels.get(LABEL)!='static-v1'
            or labels.get(LABEL+'.project')!=project or config['Image'] not in IMAGES
            or config['User']!='65534:65534' or not host['ReadonlyRootfs']
            or host['NetworkMode'] not in ('none','bridge') or host.get('Binds')
            or host.get('Privileged') or host.get('CapAdd') or 'ALL' not in (host.get('CapDrop') or [])
            or not any(m.get('Type')=='bind' and m.get('Destination')=='/site'
                       and m.get('Source')==os.path.join(ROOT,project) and m.get('RW') is False
                       for m in data['Mounts'])
            or not re.fullmatch('[0-9a-f]{64}',labels.get(LABEL+'.sha256',''))
            or not labels.get(LABEL+'.until','').isdigit()):
        raise Problem('owner')
    if live_only:
        state=data['State']
        if not state['Running'] or state.get('Paused') or state.get('Restarting'):
            return None
    kind=labels.get(LABEL+'.kind','web')
    port=0
    if kind not in ('web','api','fullstack'):
        raise Problem('owner')
    if kind=='fullstack':
        if (not config['Image'].startswith('python:') or host['NetworkMode']!='bridge'
                or len(data['Mounts'])!=2 or not any(m.get('Type')=='bind'
                    and m.get('Destination')=='/state' and m.get('RW') is True
                    and m.get('Source')==os.path.join(ROOT,project,'state') for m in data['Mounts'])):
            raise Problem('owner')
    if host['NetworkMode']=='bridge':
        bindings=host.get('PortBindings') or {}
        active={k:v for k,v in (data['NetworkSettings'].get('Ports') or {}).items() if v}
        if (labels.get(LABEL+'.bind')!=TARGET or set(bindings)!={'8080/tcp'} or
                len(bindings['8080/tcp'])!=1 or bindings['8080/tcp'][0]['HostIp']!=TARGET or
                set(active)!={'8080/tcp'} or len(active['8080/tcp'])!=1 or
                active['8080/tcp'][0]['HostIp']!=TARGET):
            raise Problem('bind')
        port=int(active['8080/tcp'][0]['HostPort'])
        url(port)
    elif host.get('PortBindings'):
        raise Problem('owner')
    return cid,labels[LABEL+'.sha256'],int(labels[LABEL+'.until']),config['Image'],port,kind

def probe(cid,digest,tag,attempts=1):
    for i in range(attempts):
        try:
            if tag.startswith('python:'):
                body=docker('exec',cid,'python','-I','-B','-c',CHECK,binary=True)
            else:
                body=docker('exec',cid,'/bin/sh','-c',HTTP,binary=True)
            if 0<len(body)<=2097152 and hashlib.sha256(body).hexdigest()==digest:
                return body
        except subprocess.CalledProcessError:
            pass
        if i+1<attempts:
            time.sleep(.25)
    raise Problem('http')

def private_file(path):
    info=os.lstat(path)
    if (not stat.S_ISREG(info.st_mode) or info.st_uid!=0 or info.st_nlink!=1
            or info.st_mode & 0o077 or info.st_size>8192):
        raise Problem('owner')
    with open(path,'rb') as f:
        return f.read()

def start_time(pid):
    try:
        with open('/proc/%d/stat'%pid) as f:
            fields=f.read().rsplit(')',1)[1].split()
        return int(fields[19]) if fields[0]!='Z' else None
    except (FileNotFoundError,ProcessLookupError):
        return None

def venv_command(path,until,fds):
    return [path+'/.venv/bin/python3','-I','-B',path+'/server.py',str(until)]+list(map(str,fds))

def venv_state(path,account):
    try:
        directory(path,0,False)
        data=json.loads(private_file(path+'/run.json'))
    except FileNotFoundError:
        return None
    pid=data['pid']
    if type(pid) is not int or pid<=1 or data.get('owner')!=OWNER:
        raise Problem('owner')
    start=start_time(pid)
    if not start or start!=data['start']:
        return None
    proc='/proc/%d'%pid
    try:
        with open(proc+'/cmdline','rb') as f:
            command=f.read().rstrip(b'\0').decode().split('\0')
        if (os.stat(proc).st_uid!=account.pw_uid or not 1024<=data['port']<=65535
                or len(data['fds'])!=3 or any(type(n) is not int or n<3 for n in data['fds'])
                or command!=venv_command(path,data['until'],data['fds'])
                or not re.fullmatch('[a-f0-9]{64}',data['digest'])
                or os.lstat(path+'/.lease').st_ino!=data['lease']):
            raise Problem('owner')
    except (FileNotFoundError,ProcessLookupError):
        if start_time(pid)!=start:
            return None
        raise Problem('owner')
    return data

def release(path,state):
    # Never send a signal to a PID. Only this preview holds the private lease
    # descriptor; unlinking that inode asks the matching server to exit.
    lease=path+'/.lease'
    private_file(lease)
    if os.lstat(lease).st_ino!=state['lease']:
        raise Problem('owner')
    os.unlink(lease)
    for _ in range(40):
        if start_time(state['pid'])!=state['start']:
            os.unlink(path+'/run.json')
            return
        time.sleep(.1)
    raise Problem('venv')

def read_venv(path,state,digest):
    import http.client
    if state['until']<=time.time():
        raise Problem('missing')
    if state['digest']!=digest:
        raise Problem('changed')
    if state.get('ip'):
        if state['ip']!=TARGET:
            raise Problem('bind')
        return live_page(state['port'],digest,state.get('kind','web'),8 if state.get('kind')=='fullstack' else 3)
    token=private_file(path+'/.lease').decode('ascii')
    conn=http.client.HTTPConnection('127.0.0.1',state['port'],timeout=3)
    try:
        conn.request('GET','/index.html',headers={'X-Preview-Key':token})
        response=conn.getresponse()
        body=response.read(2097153)
        if response.status==200 and 0<len(body)<=2097152 and hashlib.sha256(body).hexdigest()==digest:
            return body
    except (OSError,http.client.HTTPException):
        pass
    finally:
        conn.close()
    raise Problem('http')

def launch_venv(path,account,digest,kind):
    import resource,socket
    def drop_permissions():
        os.setgroups([])
        os.setgid(account.pw_gid)
        os.setuid(account.pw_uid)
        resource.setrlimit(resource.RLIMIT_CORE,(0,0))
        resource.setrlimit(resource.RLIMIT_AS,(134217728,134217728))
        resource.setrlimit(resource.RLIMIT_NOFILE,(64,64))
    env={'PATH':'/usr/bin:/bin','HOME':path,'TMPDIR':path,'LANG':'C'}
    venv=path+'/.venv'
    if not os.path.lexists(venv):
        subprocess.check_call([sys.executable,'-I','-B','-m','venv','--without-pip','--copies',venv],
            env=env,cwd=path,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,timeout=20)
    for sub in (venv,venv+'/bin'):
        directory(sub,0,False)
    info=os.lstat(venv+'/bin/python3')
    if not stat.S_ISREG(info.st_mode) or info.st_uid!=0 or info.st_mode & 0o6022:
        raise Problem('owner')
    if kind=='fullstack':
        remember(os.path.basename(path),digest,'venv','',kind)
    lease=path+'/.lease'
    atomic(lease,os.urandom(32).hex().encode(),0o400)
    try:
        with socket.socket() as sock,open(lease,'rb') as token,open(path+'/index.html','rb') as page:
            sock.bind((TARGET,0))
            sock.listen(4)
            fds=[sock.fileno(),token.fileno(),page.fileno()]
            until=int(time.time())+7200
            child=subprocess.Popen(venv_command(path,until,fds),pass_fds=fds,
                env=env,cwd=path,preexec_fn=drop_permissions,start_new_session=True,
                stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            state=dict(owner=OWNER,pid=child.pid,start=start_time(child.pid),until=until,ip=TARGET,kind=kind,
                       port=sock.getsockname()[1],fds=fds,lease=os.fstat(token.fileno()).st_ino,digest=digest)
            atomic(path+'/run.json',json.dumps(state).encode(),0o600)
        if venv_state(path,account)!=state:
            raise Problem('venv')
        read_venv(path,state,digest)
        return state
    except Exception:
        os.unlink(lease)
        raise

def venv_run(action,project,name,digest,body,kind):
    import pwd
    account=pwd.getpwnam('nobody')
    if os.geteuid()!=0 or account.pw_uid<=0 or account.pw_gid<=0:
        raise Problem('venv')
    path=os.path.join(ROOT,project)
    state=venv_state(path,account)
    if action=='stop':
        if state:
            release(path,state)
        return dict(container=name,stopped=bool(state),runtime='venv')
    if action=='deploy':
        count=0
        for item in os.listdir(ROOT):
            if item!=project and re.fullmatch('[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}',item):
                if venv_state(os.path.join(ROOT,item),account):
                    count+=1
                    if count>=4:
                        raise Problem('limit')
        if state:
            release(path,state)
        os.umask(0o022)
        publish(project,body,'venv',kind)
        state=launch_venv(path,account,digest,kind)
    else:
        if not state:
            raise Problem('missing')
        kind=state.get('kind','web')
        if kind in ('api','fullstack') and action=='fetch':
            raise Problem('fetch')
        body=read_venv(path,state,digest)
    result=dict(container=name,digest=digest,runtime='venv',kind=kind,
                url=url(state['port']) if state.get('ip')==TARGET else '',
                expiresAt=datetime.datetime.utcfromtimestamp(state['until']).isoformat()+'Z')
    if kind=='api' and action=='deploy':
        result['apiToken']=private_file(path+'/.lease').decode('ascii')
    if action=='fetch':
        result['site']=body
    return result

def remember(project,digest,runtime,expires,kind='web'):
    until=int(datetime.datetime.strptime(expires,'%Y-%m-%dT%H:%M:%SZ').replace(
        tzinfo=datetime.timezone.utc).timestamp()) if expires else 0
    data=dict(owner=OWNER,project=project,digest=digest,runtime=runtime,until=until,kind=kind)
    if kind in ('api','fullstack'):
        data['program']=hashlib.sha256(asset(os.path.join(ROOT,project,'server.py'),262144)).hexdigest()
    atomic(os.path.join(ROOT,project,'.diy.json'),json.dumps(data).encode(),0o600)

def asset(path,limit):
    info=os.lstat(path)
    if (not stat.S_ISREG(info.st_mode) or info.st_uid!=0 or info.st_nlink!=1 or
            info.st_mode&0o022 or not 0<info.st_size<=limit):
        raise Problem('files')
    with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW),'rb') as f:
        return f.read(limit+1)

def describe(project,expected=None,live_names=None):
    path=os.path.join(ROOT,project)
    directory(path,0,False)
    files=set(os.listdir(path))
    meta=json.loads(private_file(path+'/.diy.json')) if '.diy.json' in files else {}
    kind=meta.get('kind','web')
    if kind not in ('web','api','fullstack'):
        raise Problem('owner')
    digest=hashlib.sha256(asset(path+'/index.html',2097152)).hexdigest()
    if expected and expected!=digest:
        raise Problem('changed')
    # Legacy installations have no manifest. Recognize only our exact fixed
    # server programs, never an arbitrary directory containing index.html.
    if 'server.py' in files:
        server=asset(path+'/server.py',262144)
        if kind in ('api','fullstack'):
            if hashlib.sha256(server).hexdigest()!=meta.get('program'):
                raise Problem('files')
        elif server!=SERVE.encode() and hashlib.sha256(server).hexdigest() not in (
                '4aba14efb97dd318282bbc40d1dd1687efd3aa0bdcd65f7136e44f51c8d23ebb',
                'aca5e9af64961d77822bb75104b98099e1bd2cb7ea94db1055b5475b374569a4',
                'f77c88a95b07145d2859363ef18cd4998bbd61af99dac2418b79668482858b7d',
                '99b004d56af8ba191dd8659e312dce8da7d9e83504929ddc212037c0c58512da'):
            raise Problem('files')
    elif not {'nginx.conf','serve.sh'}<=files or kind in ('api','fullstack'):
        raise Problem('files')
    if files.intersection({'nginx.conf','serve.sh'}):
        if not {'nginx.conf','serve.sh'}<=files:
            raise Problem('files')
        conf,script=asset(path+'/nginx.conf',8192),asset(path+'/serve.sh',8192)
        if (conf,script)!=(NGINX.encode(),START.encode()) and (
                hashlib.sha256(conf).hexdigest()!='329df3067d468058b4e54fcb57a89865fdd1b4480ab7914c371daf056477a960' or
                hashlib.sha256(script).hexdigest()!='e9bed58e37dd9e555225edd44da74d0f2eff0e4bbcd85ec1fa5f5d09eb3cd091'):
            raise Problem('files')
    runtime='venv' if '.venv' in files else 'docker'
    until=0
    if '.diy.json' in files:
        if (meta['owner']!=OWNER or meta['project']!=project or meta['digest']!=digest
                or meta['runtime']!=runtime or type(meta['until']) is not int or meta['until']<0):
            raise Problem('owner')
        until=meta['until']
    name='trending-diy-'+uuid.UUID(project).hex
    port=0
    if runtime=='venv':
        import pwd
        if 'server.py' not in files or (DOCKER and lookup(name,project)):
            raise Problem('owner')
        directory(path+'/.venv',0,False)
        if 'run.json' in files:
            raw=json.loads(private_file(path+'/run.json'))
            if raw['owner']!=OWNER or raw['digest']!=digest:
                raise Problem('owner')
            until=raw['until']
        state=venv_state(path,pwd.getpwnam('nobody'))
        if state and state.get('ip'):
            if state['ip']!=TARGET or state.get('kind')!=kind:
                raise Problem('bind')
            port=state['port']
    else:
        state=lookup(name,project,live_names is not None) if DOCKER and (
            live_names is None or name in live_names) else None
        if state:
            if state[1]!=digest or state[5]!=kind:
                raise Problem('changed')
            until=state[2]
            port=state[4]
    expired=until and until<=time.time()
    status='expired' if expired else ('running' if state else 'stopped')
    expires=datetime.datetime.utcfromtimestamp(until).isoformat()+'Z' if until else ''
    item=dict(id=project,container=name,digest=digest,runtime=runtime,status=status,expiresAt=expires,
              kind=kind,url=url(port) if port and status=='running' else '')
    return item,state

def inventory():
    rows=[]
    live=set(docker('ps','--filter','label='+OWNER,'--format','{{.Names}}').splitlines()) if DOCKER else set()
    for project in sorted(os.listdir(ROOT)):
        if not re.fullmatch('[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}',project):
            continue
        try:
            item,_=describe(project,live_names=live)
            rows.append(item)
        except (Problem,FileNotFoundError,ValueError,KeyError,TypeError,OverflowError):
            # Unrecognized, incomplete or tampered directories are never actionable.
            continue
    return rows

def check_tree(fd,runtime,relative='',erase=False,fullstack=False):
    # Walk by descriptors so a renamed directory or link cannot redirect
    # unlink/rmdir. Never follow links, including venv's normal lib64 -> lib.
    folders=r'\.venv(?:/(?:bin|include(?:/python3\.\d+)?|lib(?:/python3\.\d+(?:/site-packages)?)?))?'
    virtual=r'\.venv/(?:pyvenv\.cfg|\.gitignore|bin/(?:python(?:3(?:\.\d+)?)?|activate(?:\.(?:csh|fish))?|Activate\.ps1))'
    files={'index.html','.diy.json','server.py','nginx.conf','serve.sh','.api-token'}
    if runtime=='venv':
        files.update({'run.json','.lease'})
    for name in os.listdir(fd):
        rel=relative+'/'+name if relative else name
        info=os.stat(name,dir_fd=fd,follow_symlinks=False)
        if fullstack and rel=='state':
            if not stat.S_ISDIR(info.st_mode):
                raise Problem('files')
            check_state(fd,runtime,erase)
            continue
        if info.st_uid!=0 or info.st_dev!=os.fstat(fd).st_dev:
            raise Problem('files')
        if stat.S_ISLNK(info.st_mode):
            if (runtime!='venv' or rel!='.venv/lib64' or os.readlink(name,dir_fd=fd)!='lib'):
                raise Problem('files')
        elif info.st_mode&0o022:
            raise Problem('files')
        elif stat.S_ISDIR(info.st_mode):
            if runtime!='venv' or not re.fullmatch(folders,rel):
                raise Problem('files')
            sub=os.open(name,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd)
            try:
                check_tree(sub,runtime,rel,erase)
            finally:
                os.close(sub)
            if erase:
                os.rmdir(name,dir_fd=fd)
            continue
        elif (not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or
                (rel not in files and not (runtime=='venv' and re.fullmatch(virtual,rel)))):
            raise Problem('files')
        if erase:
            os.unlink(name,dir_fd=fd)

def remove_preview(lock,project,name,digest,uninstall):
    path=os.path.join(ROOT,project)
    result=dict(container=name,runtime='docker' if DOCKER else 'venv')
    field='uninstalled' if uninstall else 'stopped'
    result[field]=False
    if lock is None or not os.path.lexists(path):
        if DOCKER and lookup(name,project):
            raise Problem('owner')
        return result
    directory(path,0,False)
    fd=os.open(project,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=lock)
    try:
        item,state=describe(project,digest)
        runtime=result['runtime']=item['runtime']
        if not os.path.samestat(os.fstat(fd),os.lstat(path)):
            raise Problem('owner')
        if uninstall:
            check_tree(fd,runtime,fullstack=item['kind']=='fullstack')
        if state:
            if runtime=='venv':
                release(path,state)
            else:
                docker('rm','-f',state[0])
            result[field]=True
        if uninstall:
            if not os.path.samestat(os.fstat(fd),os.stat(project,dir_fd=lock,follow_symlinks=False)):
                raise Problem('owner')
            check_tree(fd,runtime,erase=True,fullstack=item['kind']=='fullstack')
            os.rmdir(project,dir_fd=lock)
            result[field]=True
        elif state:
            remember(project,digest,runtime,'',item['kind'])
        return result
    finally:
        os.close(fd)

def run(action,project,digest,body):
    name='trending-diy-'+uuid.UUID(project).hex
    kind='web'
    if action in ('api','fullstack'):
        action,kind='deploy',action
    if action not in ('deploy','stop','verify','fetch','inventory','uninstall','publish') or str(uuid.UUID(project))!=project:
        raise Problem('owner')
    if not (action=='stop' and digest=='-') and not re.fullmatch('[0-9a-f]{64}',digest):
        raise Problem('changed')
    if os.path.realpath(ROOT)!=ROOT:
        raise Problem('owner')
    if action=='deploy':
        if not 0<len(body)<=2097152:
            raise Problem('site')
        if hashlib.sha256(body).hexdigest()!=digest:
            raise Problem('changed')
        directory(ROOT,0o700 if DOCKER else 0o711,True)
    lock=None
    try:
        if os.path.lexists(ROOT):
            directory(ROOT,0,False)
            lock=os.open(ROOT,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
            fcntl.flock(lock,fcntl.LOCK_SH if action in ('verify','fetch','inventory') else fcntl.LOCK_EX)
        if action=='inventory':
            return dict(items=inventory() if lock is not None else [])
        if action=='uninstall' or (action=='stop' and digest!='-'):
            return remove_preview(lock,project,name,digest,action=='uninstall')
        if action=='publish':
            if lock is None or not os.path.lexists(os.path.join(ROOT,project)):
                raise Problem('missing')
            item,_=describe(project,digest)
            if (item['runtime']=='docker')!=bool(DOCKER):
                raise Problem('owner')
            kind=item['kind']
            body=asset(os.path.join(ROOT,project,'index.html'),2097152)
            if hashlib.sha256(body).hexdigest()!=digest:
                raise Problem('changed')
            action='deploy'
        if action=='deploy':
            check_bind()
            if kind=='api' and (not API_SERVER or not isinstance(json.loads(body),dict)):
                raise Problem('api')
            if kind=='fullstack' and (not FULLSTACK_SERVER or not isinstance(json.loads(body),dict)):
                raise Problem('api')
            path=os.path.join(ROOT,project)
            if os.path.lexists(path):
                directory(path,0,False)
                if os.path.lexists(path+'/state'):
                    item,_=describe(project)
                    if (kind!='fullstack' or item['kind']!=kind
                            or (item['runtime']=='docker')!=bool(DOCKER)):
                        raise Problem('state')
                    if (item['digest']!=digest and
                            schema_fields(asset(path+'/index.html',2097152))!=schema_fields(body)):
                        raise Problem('state')
                    fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
                    try:
                        check_state(fd,item['runtime'])
                    finally:
                        os.close(fd)
        if not DOCKER:
            try:
                result=venv_run(action,project,name,digest,body,kind)
            except Problem:
                raise
            except Exception:
                raise Problem('venv')
        else:
            result=docker_run(action,project,name,digest,body,kind)
            result['runtime']='docker'
        if action=='deploy':
            remember(project,digest,result['runtime'],result['expiresAt'],kind)
        elif action=='stop' and result['stopped'] and lock is not None:
            path=os.path.join(ROOT,project)
            directory(path,0,False)
            meta=json.loads(private_file(path+'/.diy.json')) if os.path.lexists(path+'/.diy.json') else {}
            remember(project,hashlib.sha256(asset(path+'/index.html',2097152)).hexdigest(),result['runtime'],'',meta.get('kind','web'))
        return result
    finally:
        if lock is not None:
            os.close(lock)

def docker_run(action,project,name,digest,body,kind):
    existing=lookup(name,project)
    token=''
    if action=='stop':
        if existing:
            docker('rm','-f',existing[0])
        return dict(container=name,stopped=bool(existing))
    if action in ('verify','fetch'):
        if not existing or existing[2]<=time.time():
            raise Problem('missing')
        cid,actual,until,tag,port,kind=existing
        if actual!=digest:
            raise Problem('changed')
        if kind in ('api','fullstack') and action=='fetch':
            raise Problem('fetch')
        body=live_page(port,digest,kind) if port else probe(cid,digest,tag)
    else:
        ids=docker('ps','-aq','--no-trunc','--filter','label='+OWNER).splitlines()
        if len(set(ids)-({existing[0]} if existing else set()))>=4:
            raise Problem('limit')
        tag=image(kind)
        if existing:
            docker('rm','-f',existing[0])
        token=os.urandom(32).hex() if kind in ('api','fullstack') else ''
        path=publish(project,body,tag,kind,token)
        if kind=='fullstack':
            remember(project,digest,'docker','',kind)
        until=int(time.time())+7200
        if tag.startswith('python:'):
            launch=['--entrypoint','python',tag,'-I','-B','/site/server.py',str(until)]
            if kind=='fullstack':
                launch=['--mount','type=bind,src='+path+'/state,dst=/state']+launch
        else:
            launch=['--tmpfs','/tmp:rw,noexec,nosuid,nodev,size=4m,mode=1777',
                    '--entrypoint','/bin/sh',tag,'/site/serve.sh','7200']
        cid=docker('run','--rm','--pull=never','-d','--name',name,'--label',OWNER,
            '--label',LABEL+'.project='+project,'--label',LABEL+'.sha256='+digest,
            '--label',LABEL+'.until='+str(until),'--label',LABEL+'.kind='+kind,
            '--label',LABEL+'.bind='+TARGET,'--network','bridge','--read-only',
            '--publish',TARGET+'::8080/tcp',
            '--user','65534:65534','--cap-drop','ALL','--security-opt','no-new-privileges',
            '--memory','64m','--memory-swap','64m','--pids-limit','16','--cpus','0.25',
            '--log-driver','none','--mount','type=bind,src='+path+',dst=/site,readonly',*launch)
        if not re.fullmatch('[0-9a-f]{64}',cid):
            raise Problem('infra')
        try:
            launched=lookup(name,project)
            if not launched or launched[:4]!=(cid,digest,until,tag) or not launched[4] or launched[5]!=kind:
                raise Problem('owner')
            port=launched[4]
            live_page(port,digest,kind,8)
        except Exception:
            if (lookup(name,project) or ())[:4]==(cid,digest,until,tag):
                docker('rm','-f',cid)
            raise
    result=dict(container=name,digest=digest,kind=kind,url=url(port) if port else '',
                expiresAt=datetime.datetime.utcfromtimestamp(until).isoformat()+'Z')
    if token and kind=='api':
        result['apiToken']=token
    if action=='fetch':
        result['site']=body
    return result

def respond(marker,result):
    if 'items' in result:
        result['site']=json.dumps(result.pop('items')).encode()
    if 'site' in result:
        body=result.pop('site')
        result['size']=len(body)
        for offset in range(0,len(body),768):
            # A sustained burst can overrun the SSH gateway output buffer.
            if offset and offset%49152==0:
                sys.stdout.flush()
                time.sleep(.05)
            print(marker+':'+str(offset)+':'+base64.b64encode(body[offset:offset+768]).decode('ascii'))
    print(marker+json.dumps(result),flush=True)

if __name__=='__main__':
    try:
        length=int(sys.argv[5])
        if not 0<=length<=2796204:
            raise Problem('site')
        result=run(*sys.argv[1:4],body=base64.b64decode(sys.stdin.buffer.read(length),validate=True))
    except Problem as exc:
        result=dict(error=str(exc))
    except Exception:
        result=dict(error='infra')
    respond(sys.argv[4],result)
"""
)


def _response(lines, marker, fetching):
    # Keep individual frames small for jump hosts and reject any missing,
    # duplicate, reordered, oversized, malformed or truncated payload.
    received = bytearray()
    for raw in lines:
        line = raw.decode("utf-8", "replace").strip()
        if not line.startswith(marker):
            if (
                "Host key verification failed" in line
                or "HOST IDENTIFICATION HAS CHANGED" in line
            ):
                return {"error": "hostkey"}
            if "Permission denied" in line or "match asset failed" in line:
                return {"error": "auth"}
            continue
        value = line[len(marker) :]
        if value.startswith(":"):
            _, offset, encoded = value.split(":", 2)
            if (
                not fetching
                or offset != str(len(received))
                or not 0 < len(encoded) <= 1024
            ):
                raise ValueError("Invalid SSH frame")
            received.extend(base64.b64decode(encoded, validate=True))
            if len(received) > 2097152:
                raise ValueError("Oversized SSH payload")
            continue
        payload = json.loads(value)
        if fetching and isinstance(payload, dict) and "error" not in payload:
            if not received or len(received) != payload.get("size"):
                raise ValueError("Incomplete SSH payload")
            payload["site"] = bytes(received)
        return payload
    raise OSError("No deployment result")


def _ssh(action, project_id, digest, host, site):
    marker = "DIY_" + uuid.uuid4().hex
    header = "TARGET=" + repr(HOST_IPS[host]) + "\n"
    if action in ("publish", "api"):
        from diy_api_runtime import SERVER

        header += "API_SERVER=" + ascii(SERVER) + "\n"
    if action in ("publish", "fullstack"):
        from diy_fullstack import SERVER as FULLSTACK_SERVER

        header += "FULLSTACK_SERVER=" + ascii(FULLSTACK_SERVER) + "\n"
    program = (header + _REMOTE).encode("ascii")
    data = base64.b64encode(site)
    command = (
        f"/usr/bin/python3 -I -B -c 'import sys;exec(sys.stdin.buffer.read({len(program)}))' "
        f"{action} {project_id} {digest} {marker} {len(data)}"
    )
    # The SSH gateway sometimes keeps its terminal open after the command.
    # A request-specific response marker lets us close it without polling.
    args = [
        "ssh",
        "-T",
        "-o",
        "BatchMode=yes",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        "ConnectTimeout=10",
        "-o",
        "ClearAllForwardings=yes",
        *ssh_target(host),
        command,
    ]
    with subprocess.Popen(
        args,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ) as proc:
        timer = threading.Timer(85, proc.kill)
        timer.daemon = True
        timer.start()
        try:
            try:
                proc.stdin.write(program + data)
                proc.stdin.flush()
            except BrokenPipeError:
                # Authentication or server key verification can fail before
                # OpenSSH accepts any input. Read its diagnostic below.
                pass
            return _response(proc.stdout, marker, action in ("fetch", "inventory"))
        finally:
            timer.cancel()
            if proc.poll() is None:
                proc.kill()


def endpoint(host: str, url: str) -> tuple[str, int]:
    """Validate a published origin before sending any HTTP requests or credentials."""
    ip = HOST_IPS.get(host) if isinstance(host, str) else None
    match = (
        re.fullmatch(r"http://([0-9.]+):([1-9][0-9]{3,4})/", url)
        if isinstance(url, str)
        else None
    )
    if not (
        match
        and ip
        and match[1] == ip
        and ip.startswith("10.")
        and ipaddress.ip_address(ip).is_private
        and 1024 <= int(match[2]) <= 65535
    ):
        raise ValueError(_ERRORS["bind"])
    return ip, int(match[2])


def _reachable(host, url, kind, digest):
    ip, port = endpoint(host, url)
    conn = http.client.HTTPConnection(ip, port, timeout=4)
    try:
        backend = kind in ("api", "fullstack")
        conn.request("GET", "/__health" if backend else "/")
        response = conn.getresponse()
        data = response.read(2097153)
        if response.status != 200 or len(data) > 2097152:
            return False
        return (
            json.loads(data).get("digest")
            if backend
            else hashlib.sha256(data).hexdigest()
        ) == digest
    except (OSError, http.client.HTTPException, AttributeError, ValueError):
        return False
    finally:
        conn.close()


def _call(action, project_id, host, digest=None, site=b""):
    if host not in HOSTS:
        raise ValueError("请选择支持的部署主机。")
    try:
        if not isinstance(project_id, str) or str(uuid.UUID(project_id)) != project_id:
            raise ValueError()
        if action == "stop" and digest is None:
            digest = "-"
        elif not isinstance(digest, str) or not re.fullmatch("[a-f0-9]{64}", digest):
            raise ValueError()
    except ValueError:
        raise ValueError("项目编号或页面摘要不正确。") from None
    try:
        payload = _ssh(action, project_id, digest, host, site)
    except (OSError, ValueError, subprocess.SubprocessError):
        raise ValueError("远程部署通道未返回结果，请稍后重新验证。") from None
    if not isinstance(payload, dict) or not payload:
        raise ValueError(_ERRORS["infra"])
    if "error" in payload:
        raise ValueError(_ERRORS.get(str(payload["error"]), _ERRORS["infra"]))
    if action == "inventory":
        try:
            items = json.loads(payload["site"])
            if not isinstance(items, list):
                raise TypeError()
            rows = []
            for item in items:
                project = uuid.UUID(item["id"])
                if (
                    str(project) != item["id"]
                    or item["container"] != "trending-diy-" + project.hex
                    or item["runtime"] not in ("docker", "venv")
                    or item["status"] not in ("running", "stopped", "expired")
                    or not re.fullmatch("[0-9a-f]{64}", item["digest"])
                ):
                    raise ValueError()
                if item["expiresAt"] != "":
                    dt.datetime.strptime(item["expiresAt"], "%Y-%m-%dT%H:%M:%S%z")
                if item["kind"] not in ("web", "api", "fullstack"):
                    raise ValueError()
                if item["url"] != "":
                    endpoint(host, item["url"])
                rows.append(
                    {
                        key: item[key]
                        for key in (
                            "id",
                            "container",
                            "runtime",
                            "digest",
                            "expiresAt",
                            "status",
                            "url",
                            "kind",
                        )
                    }
                )
                rows[-1]["host"] = host
            return rows
        except (AttributeError, KeyError, TypeError, ValueError):
            raise ValueError("远程项目清单校验失败。") from None
    name = "trending-diy-" + uuid.UUID(project_id).hex
    runtime = payload.get("runtime")
    if payload.get("container") != name or runtime not in ("docker", "venv"):
        raise ValueError(_ERRORS["owner"])
    if action in ("stop", "uninstall"):
        field = "uninstalled" if action == "uninstall" else "stopped"
        if not isinstance(payload.get(field), bool):
            raise ValueError(_ERRORS["infra"])
        return {
            "container": name,
            "host": host,
            "runtime": runtime,
            field: payload[field],
        }
    try:
        expires = payload["expiresAt"]
        stamp = dt.datetime.strptime(expires, "%Y-%m-%dT%H:%M:%S%z")
        if payload.get("digest") != digest or stamp <= dt.datetime.now(dt.timezone.utc):
            raise ValueError()
    except (KeyError, TypeError, ValueError):
        raise ValueError("远端实例已过期或验证结果不匹配。") from None
    if action == "fetch":
        body = payload.get("site")
        if (
            not isinstance(body, bytes)
            or not 0 < len(body) <= 2097152
            or hashlib.sha256(body).hexdigest() != digest
        ):
            raise ValueError(_ERRORS["http"])
        return body
    kind = payload.get("kind")
    url = payload.get("url")
    if kind not in ("web", "api", "fullstack") or not isinstance(url, str):
        raise ValueError(_ERRORS["infra"])
    if action in ("deploy", "api", "fullstack") and kind != ("web" if action == "deploy" else action):
        raise ValueError(_ERRORS["owner"])
    if action in ("publish", "deploy", "api", "fullstack") and not url:
        raise ValueError(_ERRORS["bind"])
    result = {
        "container": name,
        "host": host,
        "runtime": runtime,
        "digest": digest,
        "expiresAt": expires,
        "kind": kind,
        "url": url,
        "reachable": bool(url) and _reachable(host, url, kind, digest),
    }
    if kind == "api" and action in ("publish", "api"):
        if not re.fullmatch("[a-f0-9]{64}", payload.get("apiToken", "")):
            raise ValueError(_ERRORS["api"])
        result["apiToken"] = payload["apiToken"]
    return result


def deploy(
    project_id: str, digest: str, host: str, site: bytes, kind: str = "web"
) -> dict:
    if not isinstance(site, bytes) or not 0 < len(site) <= 2097152:
        raise ValueError(_ERRORS["site"])
    if hashlib.sha256(site).hexdigest() != digest:
        raise ValueError(_ERRORS["changed"])
    if kind == "fullstack":
        from diy_fullstack import clean_site

        try:
            clean_site(site)
        except (ValueError, TypeError, RecursionError, OverflowError):
            raise ValueError("前后端项目包无效，请重新组装。") from None
        return _call("fullstack", project_id, host, digest, site)
    if kind == "api":
        from diy_api_runtime import clean_spec

        try:
            if len(site) > 524288:
                raise ValueError()
            clean_spec(json.loads(site.decode("utf-8")))
        except (ValueError, TypeError, RecursionError, OverflowError):
            raise ValueError("API 规范无效，请重新组装。") from None
        return _call("api", project_id, host, digest, site)
    if kind != "web":
        raise ValueError("请选择网页、前后端一体或 API 服务。")
    return _call("deploy", project_id, host, digest, site)


def publish(project_id: str, digest: str, host: str) -> dict:
    return _call("publish", project_id, host, digest)


def verify(project_id: str, digest: str, host: str) -> dict:
    return _call("verify", project_id, host, digest)


def fetch_site(project_id: str, digest: str, host: str) -> bytes:
    """Read a verified live web page, never a saved draft or API specification."""
    return _call("fetch", project_id, host, digest)


def stop(project_id: str, host: str, digest: str | None = None) -> dict:
    return _call("stop", project_id, host, digest)


def inventory(host: str) -> list[dict]:
    return _call("inventory", str(uuid.UUID(int=0)), host, "0" * 64)


def uninstall(project_id: str, digest: str, host: str) -> dict:
    return _call("uninstall", project_id, host, digest)
