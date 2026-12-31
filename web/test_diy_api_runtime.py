"""Run the exact shipped handler against a temporary loopback HTTP server."""
import ast
from hashlib import sha256
from http.client import HTTPConnection
from http.server import HTTPServer
import json
import secrets
import threading
import unittest
from urllib.parse import urlencode

import diy_api_runtime as api


class SchemaTests(unittest.TestCase):
    def test_data_only_and_idempotent(self):
        spec = api.sample()
        spec.update(token="secret",code="not executable")
        spec["resources"][0]["fields"][0].update(callback="evil")
        clean = api.clean_spec(spec)
        self.assertEqual(clean,api.clean_spec(clean))
        self.assertNotIn("callback",str(clean))
        self.assertNotIn("secret",str(clean))
        self.assertNotIn("executable",str(clean))
        self.assertTrue(api.SERVER.isascii())
        ast.parse(api.SERVER,feature_version=(3,6))

    def test_reject_invalid_specs(self):
        row = api.sample()["resources"][0]
        invalid = [None,[],{},{"resources":[]},{"resources":[row,row]}]
        for name in ("x/../z","UPPER","_private","a"*41,"constructor"):
            invalid.append({"resources":[dict(row,name=name)]})
        for field in ({"name":"id","type":"integer"},{"name":"limit","type":"integer"},
                      {"name":"a","type":"python"},{"name":"title","type":"string","required":1}):
            invalid.append({"resources":[dict(row,fields=[field],rows=[])]})
        for rows in ([{"title":"x","id":1}],[{"title":" "}],[{"done":1}],
                     [{"title":"x","done":"false"}],[{"title":"x"}]*21):
            invalid.append({"resources":[dict(row,rows=rows)]})
        for spec in invalid:
            with self.subTest(spec=spec),self.assertRaises(ValueError):
                api.clean_spec(spec)


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        spec = api.sample()
        spec["resources"][0]["fields"].extend([dict(name="cost",type="number"),dict(name="qty",type="integer")])
        spec["resources"].append(dict(name="notes",fields=[dict(name="text",type="string")]))
        self.site = json.dumps(api.clean_spec(spec),ensure_ascii=False).encode()
        self.token = secrets.token_urlsafe(32)
        ns = {}
        exec(api.SERVER,ns)
        self.factory = ns["make_handler"]
        self.server = self.start(self.token)

    def start(self,token):
        server = HTTPServer(("127.0.0.1",0),self.factory(self.site,token))
        worker = threading.Thread(target=server.serve_forever,args=(.01,),daemon=True)
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def request(self,method,path,body=None,status=200,*,token=True,headers=None,server=None):
        hdrs = {"Content-Type":"application/json",**(headers or {})}
        if token:
            hdrs["Authorization"]="Bearer "+(self.token if token is True else token)
        data = json.dumps(body).encode() if body is not None else b""
        conn = HTTPConnection(*(server or self.server).server_address,timeout=4)
        try:
            conn.request(method,path,data,headers=hdrs)
            response = conn.getresponse()
            text = response.read().decode()
            self.assertNotIn(self.token,text)
            self.assertNotIn(self.token,str(response.getheaders()))
            self.assertIsNone(response.getheader("Access-Control-Allow-Origin"))
            self.assertEqual(response.status,status,(method,path,text[:200]))
            return json.loads(text)
        finally:
            conn.close()

    def test_discovery_docs_and_health(self):
        root = self.request("GET","/",token=False)
        self.assertEqual(root["resources"],["/api/tasks","/api/notes"])
        verify = self.request("GET","/__health",token=False)
        self.assertEqual(verify,{"digest":sha256(self.site).hexdigest()})
        self.assertEqual(self.request("GET","/health",token=False),{"status":"ok"})
        docs = self.request("GET","/openapi.json",token=False)
        self.assertEqual(docs["openapi"],"3.0.3")
        self.assertIn("patch",docs["paths"]["/api/tasks/{id}"])
        self.assertEqual(docs["paths"]["/api/tasks"]["post"]["security"],[{"bearerAuth":[]}])
        self.assertNotIn("示例",str(docs))

    def test_crud_pagination_filters_and_limits(self):
        path = "/api/tasks"
        created = self.request("POST",path,dict(title="采购",cost=1.5,qty=2,done=True),201)
        self.assertEqual(created["id"],2)
        url = path+"?"+urlencode(dict(title="采购",done="true",qty=2,cost=1.5))
        self.assertEqual(self.request("GET",url,token=False)["items"],[created])
        self.assertEqual(self.request("GET",path+"?offset=1&limit=1")["items"],[created])
        self.assertEqual(self.request("GET","/api/notes")["total"],0)
        item = path+"/2"
        self.assertEqual(self.request("GET",item,token=False),created)
        self.assertEqual(self.request("PATCH",item,{"done":False}),dict(created,done=False))
        self.assertEqual(self.request("PUT",item,{"title":"新标题"}),dict(title="新标题",id=2))
        self.assertEqual(self.request("DELETE",item)["id"],2)
        self.request("GET",item,status=404)
        self.assertEqual(self.request("POST",path,{"title":"next"},201)["id"],3)

    def test_per_project_state_and_write_credentials(self):
        path = "/api/tasks"
        other_token = secrets.token_urlsafe(32)
        other = self.start(other_token)
        self.request("POST",path,{"title":"first"},201)
        self.assertEqual(self.request("GET",path,server=other)["total"],1)
        self.request("POST",path,{"title":"second"},401,server=other)
        for method in ("POST","PUT","PATCH","DELETE"):
            url = path if method=="POST" else path+"/1"
            for auth in (False,other_token):
                self.request(method,url,{"title":"test"},401,token=auth)
        self.request("OPTIONS",path,status=405,headers={"Origin":"https://external.invalid"})
        self.assertEqual(self.request("GET",path,token=False)["total"],2)

    def test_invalid_queries_records_and_limits(self):
        path = "/api/tasks"
        for query in ("limit=101","offset=-1","foo=123","id=1&id=2","qty=true","cost=NaN"):
            self.request("GET",path+"?"+query,status=400)
        for data in ({},{"id":1},{"done":"no"},{"title":"a","qty":True},
                     {"title":"a","cost":float("inf")},{"title":"a"*2049},{"title":"a","x":2},[]):
            self.request("POST",path,data,400)
        self.request("POST",path,{"title":"a"*16400},413)
        self.request("POST",path,{"title":"b"},415,headers={"Content-Type":"text/plain"})
        self.request("GET","/api/not_found",status=404)
        self.request("PATCH",path,{"title":"x"},405)
        self.assertEqual(self.request("GET",path)["total"],1)

    def test_reject_non_private_address(self):
        handler = object.__new__(self.server.RequestHandlerClass)
        handler.client_address = ("203.0.113.1",1000)
        self.assertEqual(handler.request_data()[0],403)


if __name__=="__main__":
    unittest.main()
