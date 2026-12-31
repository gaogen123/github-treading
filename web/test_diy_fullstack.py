"""Exercise the shipped, standalone Web + REST server on an ephemeral port."""
import ast
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from http.client import HTTPConnection
from http.server import HTTPServer
import json
import os
from pathlib import Path
import secrets
import sqlite3
import tempfile
import threading
import unittest

import diy_api_runtime as api
import diy_fullstack as app


def shop():
    def resource(name, fields, rows):
        return {"name": name, "fields": [dict(name=k, type=v, required=True)
                for k, v in fields.items()], "rows": rows}

    return {"title": "商城", "resources": [
        resource("products", dict(name="string", price="number", stock="integer"), [
            dict(name="茶", price=11.30, stock=5), dict(name="杯", price=6.15, stock=1)]),
        resource("orders", dict(items="string", total="number", status="string"), []),
    ]}


class ThreadedServer(HTTPServer):
    request_queue_size = 10

    def process_request(self, request, client_address):
        threading.Thread(target=super().process_request, args=(request, client_address), daemon=True).start()


class FullStackTests(unittest.TestCase):
    def setUp(self):
        self.token = secrets.token_hex(32)
        self.html = "<!doctype html><h1>商城</h1>"
        self.site = self.encode(shop())
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.storage = self.directory.name
        self.ns = {}
        exec(app.SERVER, self.ns)
        self.addr = self.serve()

    def encode(self, spec):
        return json.dumps({"html": self.html, "spec": spec}, ensure_ascii=False).encode()

    def serve(self, site=None, persist=True):
        handler = self.ns["make_handler"](site or self.site, self.token, self.storage if persist else None)
        server = ThreadedServer(("127.0.0.1", 0), handler)
        thread = threading.Thread(target=server.serve_forever, args=(.01,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server.server_address

    def req(self, method, url, data=None, code=200, headers=None, addr=None):
        addr = addr or self.addr
        headers = headers if headers is not None else {"Origin": "http://%s:%d" % addr}
        conn = HTTPConnection(*addr, timeout=4)
        try:
            raw = json.dumps(data).encode() if data is not None else b""
            conn.request(method, url, raw, {"Content-Type": "application/json", **headers})
            res = conn.getresponse()
            body = res.read().decode()
            self.assertIn(res.status, code if isinstance(code, tuple) else (code,), body[:100])
            self.assertNotIn(self.token, str(res.getheaders()) + body)
            self.assertIsNone(res.getheader("Access-Control-Allow-Origin"))
            if url in ("/", "/index.html"):
                self.assertIn("text/html", res.getheader("Content-Type"))
                self.assertIn("connect-src 'self'", res.getheader("Content-Security-Policy"))
                return body
            return json.loads(body)
        finally:
            conn.close()

    def test_standalone_site_and_health(self):
        self.assertTrue((app.SERVER + app.LOCAL_RUNNER).isascii())
        ast.parse(app.SERVER + app.LOCAL_RUNNER, feature_version=(3, 6))
        self.assertEqual(self.req("GET", "/"), self.html)
        self.assertEqual(self.req("GET", "/index.html"), self.html)
        self.assertEqual(self.req("GET", "/health"), {"status": "ok"})
        self.assertEqual(self.req("GET", "/__health"), {"digest": sha256(self.site).hexdigest()})
        docs = self.req("GET", "/openapi.json")
        self.assertIn("/api/checkout", docs["paths"])
        self.assertNotIn("茶", str(docs))
        self.req("GET", "/state/state.sqlite3", code=404)
        self.req("GET", "/.api-token", code=404)
        for invalid in (b"", b"[]", b"{}", self.site + b" " * 2097152,
                        b'{"html":"","spec":{}}', self.encode({})):
            with self.assertRaises(ValueError):
                app.clean_site(invalid)

    def test_guarded_writes_and_crud(self):
        path = "/api/products"
        product = dict(name="新商品", price=2.5, stock=2)
        host = "%s:%d" % self.addr
        for headers in ({}, {"Origin": "null"}, {"Origin": "http://example.test"},
                        {"Host": "test.invalid:80", "Origin": "http://test.invalid:80"},
                        {"Origin": "http://" + host, "Sec-Fetch-Site": "cross-site"},
                        {"Origin": "http://" + host, "Authorization": "Bearer bad"}):
            self.req("POST", path, product, 401, headers)
            self.req("POST", "/api/checkout", {}, 401, headers)
        self.req("OPTIONS", path, code=405)
        self.assertEqual(self.req("POST", path, product, 201)["id"], 3)
        self.assertEqual(self.req("GET", path + "?stock=2&limit=1")["items"], [dict(product, id=3)])
        self.req("PUT", path + "/3", dict(product, stock=3))
        self.req("PATCH", path + "/3", {"stock": 4}, headers={"Authorization": "Bearer " + self.token})
        self.assertEqual(self.req("DELETE", path + "/3")["stock"], 4)
        other = self.serve()
        self.req("GET", path + "/3", code=404, addr=other)
        self.assertEqual(self.req("POST", path, product, 201, addr=other)["id"], 4)
        demo = self.serve(self.encode(api.sample()), False)
        self.assertNotIn("/api/checkout", self.req("GET", "/openapi.json", addr=demo)["paths"])
        self.assertEqual(self.req("POST", "/api/tasks", {"title": "task"}, 201, addr=demo)["id"], 2)

    def test_checkout_rollback_prices_and_reload(self):
        tea = dict(product_id=1, quantity=2)
        cup = dict(product_id=2, quantity=1)
        for items in ([], [tea, tea], [dict(tea, quantity=True)], [dict(tea, quantity=0)],
                      [dict(tea, quantity=1.5)], [dict(tea, price=0)]):
            self.req("POST", "/api/checkout", {"items": items}, 400)
        self.req("POST", "/api/checkout", {"items": [tea, dict(cup, quantity=2)]}, 409)
        self.assertEqual(self.req("GET", "/api/products/1")["stock"], 5)
        self.assertEqual(self.req("GET", "/api/orders")["total"], 0)
        order = self.req("POST", "/api/checkout", {"items": [tea, cup]}, 201)
        self.assertEqual(order["total"], 28.75)
        self.assertEqual(order["status"], "pending")
        self.assertEqual(json.loads(order["items"])[0], dict(tea, price=11.3))
        other = self.serve()
        self.assertEqual(self.req("GET", "/api/products/1", addr=other)["stock"], 3)
        self.assertEqual(self.req("GET", "/api/products/2", addr=other)["stock"], 0)
        self.assertEqual(self.req("GET", "/api/orders/1", addr=other), order)
        with self.assertRaises(ValueError):
            self.serve(self.encode(api.sample()))

    def test_cart_checkout_only_consumes_matching_rows_once(self):
        spec = shop()
        spec["resources"].append(dict(name="cart", fields=[
            dict(name=k, type="integer", required=True) for k in ("product_id", "quantity")],
            rows=[dict(product_id=1, quantity=2), dict(product_id=1, quantity=1)]))
        site = self.encode(spec)
        with tempfile.TemporaryDirectory() as directory:
            self.storage = directory
            addr = self.serve(site)
            line = dict(product_id=1, quantity=2, cart_id=1)
            self.req("POST", "/api/checkout", {"items": [dict(line, quantity=1)]}, 409, addr=addr)
            self.req("POST", "/api/checkout", {"items": [line]}, 201, addr=addr)
            addr = self.serve(site)
            self.req("POST", "/api/checkout", {"items": [line]}, 409, addr=addr)
            self.assertEqual(self.req("GET", "/api/cart", addr=addr)["items"],
                             [dict(product_id=1, quantity=1, id=2)])
            self.assertEqual(self.req("GET", "/api/products/1", addr=addr)["stock"], 3)
            self.assertEqual(self.req("GET", "/api/orders", addr=addr)["total"], 1)

    def test_concurrent_checkout(self):
        def buy(_):
            return self.req("POST", "/api/checkout", {"items": [{"product_id": 2, "quantity": 1}]},
                            (201, 409)).get("id")
        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(list(pool.map(buy, range(4))).count(1), 1)
        self.assertEqual(self.req("GET", "/api/products/2")["stock"], 0)
        self.assertEqual(self.req("GET", "/api/orders")["total"], 1)

    def test_disk_failure_does_not_mutate_state(self):
        db = sqlite3.connect(os.path.join(self.storage, "state.sqlite3"))
        try:
            with db:
                db.execute("CREATE TRIGGER reject BEFORE INSERT ON records BEGIN SELECT RAISE(ABORT,'busy'); END")
        finally:
            db.close()
        self.req("POST", "/api/checkout", {"items": [{"product_id": 2, "quantity": 1}]}, 503)
        self.assertEqual(self.req("GET", "/api/products/2")["stock"], 1)
        self.assertEqual(self.req("GET", "/api/orders")["total"], 0)

    def test_storage_link_rejected(self):
        path = Path(self.storage) / "state.sqlite3"
        os.link(path, path.with_name("alias"))
        with self.assertRaises(ValueError):
            self.serve()


if __name__ == "__main__":
    unittest.main()
