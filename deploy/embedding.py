"""Private CPU inference service, isolated from business data. No request logging."""
import json
import ssl
import os
import threading
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

root = Path('/model')
version = 'e5-small/' + (root / 'revision').read_text().strip()
tokenizer = Tokenizer.from_file(str(root / 'tokenizer.json'))
tokenizer.enable_truncation(max_length=512)
tokenizer.no_padding()
opt=ort.SessionOptions()
opt.intra_op_num_threads=1
opt.inter_op_num_threads=1
opt.enable_cpu_mem_arena=False
session=ort.InferenceSession(str(root/'model.onnx'),opt,providers=['CPUExecutionProvider'])
names={entry.name for entry in session.get_inputs()}
lock=threading.BoundedSemaphore(2)
rank_lock=threading.Lock()
rank_root=Path('/rank')
rank_version=None
if (rank_root/'revision').exists():
    rank_version='mmarco-mMiniLMv2/'+(rank_root/'revision').read_text().strip()
    rank_tokenizer=Tokenizer.from_file(str(rank_root/'tokenizer.json'))
    rank_tokenizer.enable_truncation(max_length=384)
    rank_tokenizer.no_padding()
    rank_session=ort.InferenceSession(str(rank_root/'model.onnx'),opt,providers=['CPUExecutionProvider'])
    rank_names={entry.name for entry in rank_session.get_inputs()}

def inputs_for(enc,names):
    width=max(len(e.ids) for e in enc)
    return {name:np.array([getattr(e,k)+[pad]*(width-len(e.ids)) for e in enc],dtype=np.int64)
            for name,k,pad in [('input_ids','ids',1),('attention_mask','attention_mask',0),
                               ('token_type_ids','type_ids',0)] if name in names}

def rerank(query,texts):
    enc=rank_tokenizer.encode_batch([(query,t) for t in texts])
    out=np.zeros(len(enc),dtype=np.float32)
    order=sorted(range(len(enc)),key=lambda i:len(enc[i].ids))
    for start in range(0,len(order),4):
        positions=order[start:start+4]
        inputs=inputs_for([enc[i] for i in positions],rank_names)
        logits=rank_session.run(None,inputs)[0].reshape(-1)
        if not np.isfinite(logits).all() or logits.size!=len(positions):
            raise ValueError("invalid scores")
        out[positions]=logits
    return out.tolist()

def allow_backfill():
    # A shared CPU host needs headroom for PostgreSQL and existing services.
    with open('/proc/meminfo', encoding='ascii') as info:
        for line in info:
            if line.startswith('MemAvailable:'):
                return int(line.split()[1]) >= 1024 * 1024
    return False

def encode(texts, query):
    enc=tokenizer.encode_batch([('query: ' if query else 'passage: ') + text for text in texts])
    order=sorted(range(len(enc)),key=lambda i:len(enc[i].ids))
    vectors=np.zeros((len(enc),384),dtype=np.float32)
    while order:
        low=len(enc[order[0]].ids)
        positions=[i for i in order[:8] if len(enc[i].ids)<=max(low+24,low*1.35)]
        vectors[positions]=embed(inputs_for([enc[i] for i in positions],names))
        order=order[len(positions):]
    if not np.isfinite(vectors).all():
        raise ValueError("invalid vectors")
    return vectors.round(7).tolist()

def embed(inputs):
    vectors=session.run(None,inputs)[0]
    if vectors.ndim==3:
        mask=inputs['attention_mask'][...,None]
        vectors=(vectors*mask).sum(axis=1)/mask.sum(axis=1)
    vectors=vectors/np.maximum(np.linalg.norm(vectors,axis=1,keepdims=True),1e-10)
    return vectors

class API(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def respond(self,status,**data):
        out=json.dumps(dict(model=version,dimensions=384,**data),separators=(',',':')).encode()
        self.send_response(status)
        self.send_header("Content-Type","application/json")
        self.send_header("Content-Length",str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def do_GET(self):
        self.respond(200 if self.path=="/health" else 404,backfill=allow_backfill(),reranker=rank_version)

    def do_POST(self):
        rank=self.path=='/rerank' and rank_version
        if self.path!='/embed' and not rank:
            return self.respond(404)
        try:
            size=int(self.headers.get("Content-Length","0"))
            if not 0<size<=262144:
                return self.respond(413)
            body=json.loads(self.rfile.read(size))
            texts=body['texts']
            query=body.get('query',False)
            if (not isinstance(texts,list) or not 1<=len(texts)<=(32 if rank else 16) or
                    (not isinstance(query,str) or not 1<=len(query)<=512 if rank else type(query)!=bool) or
                    not all(isinstance(t,str) and 0<len(t)<=4096 for t in texts)):
                raise ValueError()
        except (TypeError,ValueError,KeyError,RecursionError):
            return self.respond(400)
        if rank:
            with rank_lock:
                scores=rerank(query,texts)
            return self.respond(200,reranker=rank_version,scores=scores)
        if not query and not allow_backfill():
            return self.respond(503)
        with lock:
            vectors=encode(texts,query)
        self.respond(200,vectors=vectors)

class Server(ThreadingHTTPServer):
    def get_request(self):
        sock,addr=super().get_request()
        sock.settimeout(6)
        try:
            return tls.wrap_socket(sock,server_side=True),addr
        except OSError:
            sock.close()
            raise

tls=ssl.create_default_context(ssl.Purpose.CLIENT_AUTH,cafile='/tls/ca.pem')
tls.verify_mode=ssl.CERT_REQUIRED
tls.load_cert_chain('/tls/inference.pem','/tls/inference.key')
encode(['ready'],True)
if rank_version:
    rerank("ready",["ready","test"])
Server((os.environ.get('BIND','127.0.0.1'),19485),API).serve_forever()
