"""A fixed Python 3.6+ API. Projects supply data schemas, never executable handlers."""
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler
import inspect
import ipaddress
import json
import math
import re
import threading
from urllib.parse import parse_qsl, urlsplit


def sample():
    return {"title":"任务管理","resources":[{"name":"tasks","description":"任务",
        "fields":[{"name":"title","type":"string","required":True,"description":"任务名"},
                  {"name":"done","type":"boolean"}],
        "rows":[{"title":"示例","done":False}]}]}


def _json(value):
    return json.dumps(value,ensure_ascii=False,allow_nan=False,separators=(",",":")).encode("utf-8")


def _check(ok):
    if not ok:
        raise ValueError("Invalid API schema or record")


def _text(value,limit):
    _check(isinstance(value,str) and len(value)<=limit and not re.search(r"[\x00-\x08\x0b-\x1f\ud800-\udfff]",value))
    return value.strip()


def _record(fields,data,partial=False):
    _check(isinstance(data,dict) and data and data.keys() <= {f["name"] for f in fields})
    for field in fields:
        key,kind = field["name"],field["type"]
        if key not in data:
            _check(partial or not field["required"])
            continue
        value = data[key]
        if kind=="string":
            _text(value,2048)
            _check(not field["required"] or value.strip())
        elif kind=="boolean":
            _check(type(value) is bool)
        elif kind=="integer":
            _check(type(value) is int and abs(value)<2**53)
        else:
            _check(type(value) in (int,float) and -1e308<=value<=1e308 and math.isfinite(value))
    _check(len(_json(data))<=16384)
    return dict(data)


def clean_spec(spec):
    """Whitelist field definitions and validate all seeds. Drop unrelated model keys."""
    def name_of(item,seen):
        _check(isinstance(item,dict))
        name = item.get("name")
        _check(isinstance(name,str) and re.fullmatch("[a-z][a-z0-9_]{0,39}",name)
               and name not in seen and name not in ("prototype","constructor"))
        seen.add(name)
        return name

    _check(isinstance(spec,dict))
    resources = spec.get("resources")
    title = _text(spec.get("title","DIY API"),80)
    _check(title and isinstance(resources,list) and 1<=len(resources)<=8)
    out = {"title":title,"resources":[]}
    seen = set()
    for item in resources:
        name = name_of(item,seen)
        raw,rows = item.get("fields"),item.get("rows",[])
        _check(isinstance(raw,list) and 1<=len(raw)<=16 and isinstance(rows,list) and len(rows)<=20)
        names = {"id","offset","limit"}
        fields = []
        for field in raw:
            key = name_of(field,names)
            kind = field.get("type")
            required = field.get("required",False)
            _check(kind in ("string","boolean","integer","number") and type(required) is bool)
            fields.append(dict(name=key,type=kind,required=required,
                               description=_text(field.get("description",""),240)))
        out["resources"].append(dict(name=name,description=_text(item.get("description",""),240),
                                     fields=fields,rows=[_record(fields,row) for row in rows]))
    _check(len(_json(out))<=262144)
    return out


def _openapi(spec):
    bearer = [{"bearerAuth":[]}]
    identity = {"type":"integer","minimum":1}
    doc = {"openapi":"3.0.3","info":{"title":spec["title"],"version":"1.0.0",
           "description":"In-memory data. Restarting the service restores its initial records."},
           "components":{"securitySchemes":{"bearerAuth":{"type":"http","scheme":"bearer"}}},"paths":{}}

    def content(schema):
        return {"application/json":{"schema":schema}}

    def op(summary,code,schema,body=None,write=False):
        response = {"description":"Success","content":content(schema)}
        result = {"summary":summary,"responses":{str(code):response}}
        if body is not None:
            result["requestBody"] = {"required":True,"content":content(body)}
        if write:
            result.update(security=bearer)
            result["responses"]["401"] = {"description":"Bearer token required"}
        return result

    for res in spec["resources"]:
        path = "/api/"+res["name"]
        props = {f["name"]:dict(type=f["type"],description=f["description"]) for f in res["fields"]}
        for prop in props.values():
            if prop["type"]=="string":
                prop["maxLength"]=2048
        patch = dict(type="object",properties=props,additionalProperties=False,minProperties=1)
        body = dict(patch)
        required = [f["name"] for f in res["fields"] if f["required"]]
        if required:
            body["required"] = required
        row = dict(body,properties=dict(props,id=identity),required=["id"]+required)
        listing = dict(type="object",properties=dict(items=dict(type="array",items=row),
                       total=dict(type="integer"),limit=dict(type="integer"),offset=dict(type="integer")))
        read = op("List "+res["name"],200,listing)
        read["description"] = res["description"] or res["name"]
        params = dict(props,id=identity,limit=dict(type="integer",minimum=1,maximum=100,default=20),
                      offset=dict(type="integer",minimum=0,default=0))
        read["parameters"] = [{"name":k,"in":"query","schema":v} for k,v in params.items()]
        doc["paths"][path] = {"get":read,"post":op("Create",201,row,body,True)}
        doc["paths"][path+"/{id}"] = {
            "parameters":[{"name":"id","in":"path","required":True,"schema":identity}],
            "get":op("Read",200,row),"put":op("Replace",200,row,body,True),
            "patch":op("Update",200,row,patch,True),"delete":op("Delete",200,row,write=True)}
    return doc


def make_handler(site,token,*,extend=None):
    """Create isolated storage once per server instance; the launcher owns the listener."""
    _check(isinstance(site,bytes) and len(site)<=524288)
    _check(isinstance(token,str) and re.fullmatch(r"[A-Za-z0-9_-]{32,128}",token))
    spec = clean_spec(json.loads(site.decode("utf-8")))
    digest = hashlib.sha256(site).hexdigest()
    docs = _openapi(spec)
    tables = {}
    lock = threading.RLock()
    for res in spec["resources"]:
        rows = {i:dict(row,id=i) for i,row in enumerate(res["rows"],1)}
        tables[res["name"]] = dict(fields=res["fields"],rows=rows,next=len(rows)+1,
                                   size=sum(len(_json(row)) for row in rows.values()))
    networks = tuple(ipaddress.ip_network(net) for net in
                     ("127.0.0.0/8","10.0.0.0/8","172.16.0.0/12","192.168.0.0/16","::1/128","fc00::/7"))

    class Handler(BaseHTTPRequestHandler):
        server_version = "ProjectAPI"
        sys_version = ""
        timeout = 5

        def log_message(self,*args):
            pass

        def reply(self,status,data):
            body = _json(data)
            self.send_response(status)
            self.send_header("Content-Type","application/json; charset=utf-8")
            self.send_header("Content-Length",str(len(body)))
            self.send_header("Cache-Control","no-store")
            self.send_header("X-Content-Type-Options","nosniff")
            self.send_header("Content-Security-Policy","default-src 'none'; frame-ancestors 'none'")
            self.send_header("Connection","close")
            if status==401:
                self.send_header("WWW-Authenticate","Bearer")
            self.end_headers()
            if getattr(self,"command",None)!="HEAD":
                self.wfile.write(body)
            self.close_connection = True

        def send_error(self,code,*args,**kwargs):
            self.reply(405 if code==501 else code,{"error":"Unsupported request"})

        def listing(self,table,query):
            _check(query.count("&")<=18)
            pairs = parse_qsl(query,keep_blank_values=True,strict_parsing=True,errors="strict") if query else []
            params = dict(pairs)
            _check(len(params)==len(pairs))
            offset,limit = int(params.pop("offset","0")),int(params.pop("limit","20"))
            _check(0<=offset<2**53 and 1<=limit<=100)
            types = {f["name"]:f["type"] for f in table["fields"]}
            types["id"]="integer"
            _check(params.keys()<=types.keys())
            for key,value in params.items():
                if types[key]!="string":
                    parsed = json.loads(value)
                    _record([dict(name=key,type=types[key],required=True)],{key:parsed})
                    params[key]=parsed
            with lock:
                matches = [row for row in table["rows"].values()
                           if all(row.get(k)==v for k,v in params.items())]
            return 200,dict(items=matches[offset:offset+limit],total=len(matches),limit=limit,offset=offset)

        def authorized(self):
            auth = self.headers.get_all("Authorization",[])
            return len(auth)==1 and hmac.compare_digest(auth[0].encode("utf-8"),("Bearer "+token).encode("ascii"))

        def request_data(self):
            address = ipaddress.ip_address(self.client_address[0])
            if not any(address in net for net in networks):
                return 403,{"error":"Intranet only"}
            if len(self.path)>4096:
                return 414,{"error":"URI too long"}
            _check("Transfer-Encoding" not in self.headers)
            lengths = self.headers.get_all("Content-Length",[])
            _check(len(lengths)<=1)
            length = int(lengths[0]) if lengths else 0
            if length>16384:
                return 413,{"error":"Maximum request size is 16384 bytes"}
            _check(length>=0)
            raw = self.rfile.read(length) if length else b""
            _check(len(raw)==length)
            url = urlsplit(self.path)
            _check(not url.scheme and not url.netloc and not url.fragment)
            path,method = url.path,self.command
            if extend is not None:
                extra = self.extra_request(path,method,url.query,raw)
                if extra is not None:
                    return extra
            if method=="GET":
                if path=="/__health":
                    return 200,{"digest":digest}
                if path=="/health":
                    return 200,{"status":"ok"}
                if path=="/openapi.json":
                    return 200,docs
                if path=="/":
                    return 200,{"title":spec["title"],"openapi":"/openapi.json","health":"/health",
                                "resources":["/api/"+name for name in tables],"storage":"memory"}
            match = re.fullmatch(r"/api/([a-z][a-z0-9_]{0,39})(?:/([1-9][0-9]{0,14}))?",path)
            if not match or match[1] not in tables:
                return 404,{"error":"Unknown resource"}
            table = tables[match[1]]
            key = int(match[2]) if match[2] else None
            if key is None and method=="GET":
                return self.listing(table,url.query)
            _check(not url.query)
            if (key is None) != (method=="POST"):
                return 405,{"error":"Method not allowed"}
            data = {}
            if method!="GET":
                if not self.authorized():
                    return 401,{"error":"Bearer token required"}
                if method!="DELETE":
                    if self.headers.get_content_type()!="application/json":
                        return 415,{"error":"Expected application/json"}
                    _check(length>0)
                    data = _record(table["fields"],json.loads(raw.decode("utf-8")),method=="PATCH")
                else:
                    _check(length==0)
            with lock:
                rows = table["rows"]
                old = rows.get(key)
                if key is not None and old is None:
                    return 404,{"error":"Record not found"}
                if method=="GET":
                    return 200,old
                size = table["size"] - (len(_json(old)) if old else 0)
                if method=="DELETE":
                    table["size"]=size
                    return 200,rows.pop(key)
                if method=="POST":
                    key=table["next"]
                row = dict(old if method=="PATCH" else {},**data)
                row["id"]=key
                new_size = len(_json(row))
                if new_size>16384 or size+new_size>524288 or (method=="POST" and len(rows)>=500):
                    return 409,{"error":"Resource capacity exceeded"}
                table["size"]=size+new_size
                rows[key]=row
                if method=="POST":
                    table["next"]+=1
                return (201 if method=="POST" else 200),row

        def dispatch(self):
            try:
                code,data = self.request_data()
            except (ValueError,TypeError,UnicodeError,RecursionError,OverflowError):
                code,data = 400,{"error":"Invalid query or record"}
            self.reply(code,data)

        do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = dispatch

    return extend(Handler,tables,lock,docs) if extend is not None else Handler


# Only these fixed functions are shipped to the isolated launcher. Neither
# project data nor the bearer credential is interpolated into the source.
SERVER = (
    "import hashlib,hmac,ipaddress,json,math,re,threading\n"
    "from http.server import BaseHTTPRequestHandler\n"
    "from urllib.parse import parse_qsl,urlsplit\n"
    + "\n".join(inspect.getsource(fn) for fn in (_json,_check,_text,_record,clean_spec,_openapi,make_handler))
)
