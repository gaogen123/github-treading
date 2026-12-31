"""Fixed, data-driven Web + REST runtime. Only the browser executes generated code."""
from contextlib import closing
from decimal import Decimal
import hashlib
import inspect
import ipaddress
import json
import os
import re
import sqlite3
import stat

import diy_api_runtime as api
from diy_api_runtime import _check, _json, _record, clean_spec, make_handler as _api_handler


def clean_site(site):
    _check(isinstance(site, bytes) and 0 < len(site) <= 2097152)
    payload = json.loads(site.decode("utf-8"))
    _check(isinstance(payload, dict) and set(payload) == {"html", "spec"})
    html = payload["html"]
    _check(isinstance(html, str) and html.strip() and "\0" not in html)
    html.encode("utf-8")
    return dict(html=html, spec=clean_spec(payload["spec"]))


def _state_file(directory):
    directory = os.path.abspath(directory)
    info = os.lstat(directory)
    _check(stat.S_ISDIR(info.st_mode) and not os.path.islink(directory))
    if os.name == "posix":
        _check(info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o700)
    path = os.path.join(directory, "state.sqlite3")
    for name in (path, path + "-journal", path + "-wal", path + "-shm"):
        if not os.path.lexists(name):
            continue
        info = os.lstat(name)
        _check(stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
        _check(name in (path, path + "-journal"))
        if os.name == "posix":
            _check(info.st_uid == os.getuid() and info.st_mode & 0o077 == 0)
    if not os.path.lexists(path):
        os.close(os.open(path, os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600))
    return path


def _storage(directory, tables):
    """Persist only validated records. Fail closed if a different schema owns the DB."""
    fields = sorted((name, f["name"], f["type"], f["required"])
                    for name, table in tables.items() for f in table["fields"])
    fingerprint = hashlib.sha256(_json(fields)).hexdigest()
    version = 0

    def save(before):
        nonlocal version
        with closing(sqlite3.connect(_state_file(directory), timeout=1)) as db, db:
            _check(db.execute("UPDATE meta SET version=version+1 WHERE schema_id=? AND version=?",
                              (fingerprint, version)).rowcount == 1)
            for name, table in tables.items():
                old = before.get(name, {}).get("rows", {})
                rows = table["rows"]
                db.executemany("DELETE FROM records WHERE resource=? AND id=?",
                               ((name, key) for key in old.keys() - rows.keys()))
                db.executemany("INSERT OR REPLACE INTO records VALUES(?,?,?)",
                               ((name, key, _json(row)) for key, row in rows.items()
                                if old.get(key) is not row))
                if table["next"] != before.get(name, {}).get("next"):
                    db.execute("INSERT OR REPLACE INTO counters VALUES(?,?)", (name, table["next"]))
        version += 1

    with closing(sqlite3.connect(_state_file(directory), timeout=1)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS meta(schema_id TEXT PRIMARY KEY,version INTEGER)")
        db.execute("CREATE TABLE IF NOT EXISTS counters(resource TEXT PRIMARY KEY,next_id INTEGER)")
        db.execute("CREATE TABLE IF NOT EXISTS records(resource TEXT,id INTEGER,body BLOB,PRIMARY KEY(resource,id))")
        state = db.execute("SELECT schema_id,version FROM meta").fetchone()
        if state is None:
            db.execute("INSERT INTO meta VALUES(?,0)", (fingerprint,))
        else:
            _check(state[0] == fingerprint)
            version = state[1]
        if version:
            counters = dict(db.execute("SELECT resource,next_id FROM counters"))
            _check(counters.keys() == tables.keys())
            for name, table in tables.items():
                _check(type(counters[name]) is int and 0 < counters[name] < 2**53)
                table.update(rows={}, size=0, next=counters[name])
            for name, key, raw in db.execute("SELECT resource,id,body FROM records ORDER BY resource,id"):
                _check(name in tables and type(key) is int and 0 < key < tables[name]["next"])
                table = tables[name]
                _check(len(raw) <= 16384 and len(table["rows"]) < 500)
                row = json.loads(raw.decode("utf-8"))
                _check(isinstance(row, dict) and row.pop("id", None) == key)
                table["rows"][key] = dict(_record(table["fields"], row), id=key)
                table["size"] += len(raw)
                _check(table["size"] <= 524288)
    if not version:
        save({})
    return save


def _shop(tables):
    """Only enable checkout for compatible resources, leaving other APIs unchanged."""
    required = {"products": {"name": "string", "price": "number", "stock": "integer"},
                "orders": {"items": "string", "total": "number", "status": "string"}}
    if "checkout" in tables:
        return False
    for name, types in required.items():
        if name not in tables:
            return False
        fields = tables[name]["fields"]
        actual = {f["name"]: f["type"] for f in fields}
        if not types.items() <= actual.items():
            return False
        if name == "orders" and any(f["required"] and f["name"] not in types for f in fields):
            return False
    return True


def _checkout(tables, data):
    _check(isinstance(data, dict) and set(data) == {"items"})
    items = data["items"]
    _check(isinstance(items, list) and 1 <= len(items) <= 20)
    products, orders = tables["products"], tables["orders"]
    cart = tables.get("cart")
    purchased = []
    changed, lines, total = {}, [], Decimal(0)
    size = products["size"]
    for line in items:
        _check(isinstance(line, dict) and set(line) - {"cart_id"} == {"product_id", "quantity"})
        key, qty = line["product_id"], line["quantity"]
        _check(type(key) is int and key > 0 and key not in changed)
        _check(type(qty) is int and 1 <= qty <= 9999)
        if "cart_id" in line:
            cid = line["cart_id"]
            _check(cart is not None and type(cid) is int and cid > 0)
            entry = cart["rows"].get(cid)
            if not entry or entry.get("product_id") != key or entry.get("quantity") != qty:
                return 409, {"error": "Cart changed. Refresh before checkout."}
            purchased.append(cid)
        record = products["rows"].get(key)
        if record is None or record.get("stock", 0) < qty:
            return 409, {"error": "Product unavailable or insufficient stock", "product_id": key}
        price = record.get("price", -1)
        _check(0 <= price <= 100000000)
        money = Decimal(str(price))
        _check(money == round(money, 2))
        total += money * qty
        lines.append(dict(product_id=key, quantity=qty, price=price))
        changed[key] = dict(record, stock=record["stock"] - qty)
        size += len(_json(changed[key])) - len(_json(record))
    row = _record(orders["fields"], dict(items=_json(lines).decode(), total=float(total), status="pending"))
    row["id"] = orders["next"]
    added = len(_json(row))
    if orders["size"] + added > 524288 or len(orders["rows"]) >= 500:
        return 409, {"error": "Order capacity exceeded"}
    products["rows"].update(changed)
    products["size"] = size
    orders["rows"][row["id"]] = row
    orders["size"] += added
    orders["next"] += 1
    for cid in purchased:
        cart["size"] -= len(_json(cart["rows"].pop(cid)))
    return 201, row


def _same_origin(headers):
    hosts = headers.get_all("Host", [])
    origins = headers.get_all("Origin", [])
    if len(hosts) != 1 or origins != ["http://" + hosts[0]]:
        return False
    if headers.get("Sec-Fetch-Site", "same-origin") != "same-origin":
        return False
    # Deployment publishes a private IP and a dedicated port. Do not allow DNS aliases.
    address = re.fullmatch(r"(localhost|[0-9.]+):([1-9][0-9]{0,4})", hosts[0])
    if not address or int(address[2]) > 65535:
        return False
    if address[1] == "localhost":
        return True
    try:
        ip = ipaddress.IPv4Address(address[1])
    except ValueError:
        return False
    return any(ip in ipaddress.ip_network(net) for net in
               ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def make_handler(site, token, storage=None):
    payload = clean_site(site)
    html = payload["html"].encode("utf-8")
    digest = hashlib.sha256(site).hexdigest()

    def extend(base, tables, lock, docs):
        save = _storage(storage, tables) if storage is not None else None
        docs["info"]["description"] = (
            ("Local SQLite storage. " if save else "In-memory demo. ")
            + "Shared intranet demo. Same-origin browser writes do not require a bearer token.")
        shop = _shop(tables)
        if shop:
            item = dict(type="object", required=["product_id", "quantity"], additionalProperties=False,
                        properties=dict(product_id=dict(type="integer", minimum=1),
                                        quantity=dict(type="integer", minimum=1, maximum=9999)))
            if "cart" in tables:
                item["properties"]["cart_id"] = dict(type="integer", minimum=1,
                    description="Remove this matching cart row atomically with the order.")
            shape = dict(type="object", required=["items"], additionalProperties=False,
                         properties=dict(items=dict(type="array", minItems=1, maxItems=20, items=item)))
            docs["paths"]["/api/checkout"] = {"post": {
                "summary": "Place a pending order and deduct stock atomically",
                "requestBody": {"required": True, "content": {"application/json": {"schema": shape}}},
                "responses": {"201": docs["paths"]["/api/orders"]["post"]["responses"]["201"],
                              "409": {"description": "Cart changed, insufficient stock or capacity"}},
                "security": [{"bearerAuth": []}]}}
        docs["components"]["securitySchemes"]["browserOrigin"] = {
            "type": "apiKey", "in": "header", "name": "Origin",
            "description": "Browser-supplied same-origin header on the private demo endpoint."}
        for path in docs["paths"].values():
            for verb, operation in path.items():
                if verb in ("post", "patch", "put", "delete"):
                    operation["security"] = [{"bearerAuth": []}, {"browserOrigin": []}]

        class FullStack(base):
            def authorized(self):
                if "Authorization" in self.headers:
                    return super().authorized()
                return _same_origin(self.headers)

            def extra_request(self, path, method, query, raw):
                if method == "GET":
                    if path in ("/", "/index.html"):
                        return 200, html
                    if path == "/__health":
                        return 200, {"digest": digest}
                if shop and path == "/api/checkout":
                    if method != "POST":
                        return 405, {"error": "Method not allowed"}
                    if not self.authorized():
                        return 401, {"error": "Same origin or bearer token required"}
                    if self.headers.get_content_type() != "application/json":
                        return 415, {"error": "Expected application/json"}
                    _check(not query)
                    return _checkout(tables, json.loads(raw.decode("utf-8")))

            def request_data(self):
                if self.command == "GET":
                    return super().request_data()
                with lock:
                    # CRUD and checkout replace immutable row objects. A shallow
                    # snapshot suffices to roll back an unsuccessful disk commit.
                    before = {k: dict(t, rows=t["rows"].copy()) for k, t in tables.items()} if save else None
                    status, body = super().request_data()
                    if save and 200 <= status < 300:
                        try:
                            save(before)
                        except (sqlite3.Error, OSError, ValueError):
                            for key, old in before.items():
                                tables[key].update(old)
                            return 503, {"error": "Could not commit changes"}
                    return status, body

            def reply(self, status, data):
                if data is not html:
                    return super().reply(status, data)
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Content-Security-Policy",
                                 "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                                 "connect-src 'self'; img-src data: blob:; base-uri 'none'; "
                                 "frame-ancestors 'none'; form-action 'none'; worker-src 'none'")
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(html)
                self.close_connection = True

        return FullStack

    return _api_handler(_json(payload["spec"]), token, extend=extend)


SERVER = (
    api.SERVER + "\n_api_handler=make_handler\n"
    "import os,sqlite3,stat\nfrom contextlib import closing\nfrom decimal import Decimal\n"
    + "\n".join(inspect.getsource(fn) for fn in (
        clean_site, _state_file, _storage, _shop, _checkout, _same_origin, make_handler
    ))
)

LOCAL_RUNNER = """
if __name__ == "__main__":
    import secrets
    from http.server import HTTPServer
    from pathlib import Path
    root = Path(__file__).resolve().parent
    os.umask(0o077)
    state = root / "state"
    state.mkdir(mode=0o700, exist_ok=True)
    site = _json({"html": (root / "index.html").read_bytes().decode("utf-8"),
                  "spec": json.loads((root / "spec.json").read_bytes().decode("utf-8"))})
    handler = make_handler(site, os.getenv("DIY_API_TOKEN") or secrets.token_hex(32), str(state))
    with HTTPServer(("127.0.0.1", 8080), handler) as server:
        print("http://127.0.0.1:8080/", flush=True)
        server.serve_forever()
"""
