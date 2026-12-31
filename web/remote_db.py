"""Only the local application opens verified connections to the two private services."""
import contextlib
import http.client
import json
import os
import queue
import ssl
from pathlib import Path

_config=Path(__file__).resolve().parent.parent / "remote.json"
if _config.exists():
    settings=json.loads(_config.read_text(encoding="utf-8-sig"))
    for key in ("TRENDING_REMOTE_HOST","TRENDING_TLS_DIR","TRENDING_DB","TRENDING_DYNAMIC_TOOLS",
                "TRENDING_PG_PORT","TRENDING_EMBED_PORT","TRENDING_BACKGROUND"):
        if key in settings:
            os.environ.setdefault(key,str(settings[key]))
    if not os.environ.get("TRENDING_REMOTE_HOST"):
        raise RuntimeError("缺少远程存储地址，拒绝回退到旧文件。")

def enabled():
    return bool(os.environ.get("TRENDING_REMOTE_HOST"))

def _cert(name):
    return str(Path(os.environ["TRENDING_TLS_DIR"]) / name)

_pool = queue.LifoQueue(maxsize=5)

@contextlib.contextmanager
def connect():
    import psycopg
    if not enabled():
        raise RuntimeError("远程数据库未配置")
    try:
        db = _pool.get_nowait()
        try:
            db.execute("SELECT 1")
        except psycopg.Error:
            db.close()
            raise queue.Empty
    except queue.Empty:
        db = psycopg.connect(
            host=os.environ["TRENDING_REMOTE_HOST"],
            port=int(os.environ.get("TRENDING_PG_PORT", "19484")),
            dbname=os.environ.get("TRENDING_DB","trending"),
            user="trending",connect_timeout=6,sslmode="verify-full",
            sslrootcert=_cert("ca.pem"),sslcert=_cert("trending.pem"),
            sslkey=_cert("trending.key"), autocommit=True,prepare_threshold=None,
            options="-c statement_timeout=25000 -c lock_timeout=5000 -c idle_in_transaction_session_timeout=45000",
            keepalives_idle=15,keepalives_interval=4,keepalives_count=3)
    try:
        with db.transaction():
            yield db
    except BaseException:
        db.close()
        raise
    try:
        _pool.put_nowait(db)
    except queue.Full:
        db.close()

RANK_MODEL = "mmarco-mMiniLMv2/1427fd652930e4ba29e8149678df786c240d8825"


def inference(texts=None, query=False, *, rank=False):
    ctx=ssl.create_default_context(cafile=_cert("ca.pem"))
    ctx.load_cert_chain(_cert("trending.pem"),_cert("trending.key"))
    conn=http.client.HTTPSConnection(os.environ["TRENDING_REMOTE_HOST"],
        int(os.environ.get("TRENDING_EMBED_PORT","19485")),timeout=18 if rank else (5 if query or texts is None else 35),context=ctx)
    try:
        if texts is None:
            conn.request("GET","/health")
        else:
            conn.request("POST","/rerank" if rank else "/embed",json.dumps(dict(texts=texts,query=query),
                         ensure_ascii=False).encode(),{"Content-Type":"application/json"})
        res=conn.getresponse()
        if res.status!=200:
            raise RuntimeError("远程向量服务暂不可用")
        return json.loads(res.read(2000000))
    finally:
        conn.close()
