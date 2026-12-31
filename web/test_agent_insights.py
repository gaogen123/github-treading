"""Memory consent, privacy-safe telemetry and optional temporary-table tests."""
from contextlib import contextmanager
import json
import os
import unittest
from unittest.mock import patch

import agent_insights as ins
import codex_bridge
import remote_db


def counts(n):
    return dict(used=n*10,input=n*7,output=n*3,cached=n*2,reasoning=n)


class InsightTests(unittest.TestCase):
    def test_explicit_preferences_only(self):
        with patch.object(remote_db,"enabled",return_value=True), patch.object(remote_db,"connect") as connect:
            for args in ({"text":"abc"},dict(text="abc",confirmed=True,enabled=1),
                         dict(text="abc",confirmed=True,enabled=True,id=3),
                         dict(text="a"*201,confirmed=True,enabled=True)):
                with self.assertRaises(ValueError):
                    ins.handle("save",args,True)
            with self.assertRaises(ValueError):
                ins.handle("remove",{"id":1,"revision":1},True)
            with self.assertRaises(ValueError):
                ins.handle("traces",{"offset":"1 OR true"},False)
            connect.assert_not_called()

    def test_no_message_or_memory_content_in_traces(self):
        preferences=[{"text":"private note","enabled":True},{"text":"paused","enabled":False}]
        with patch.object(ins,"memories",return_value=preferences), patch.object(remote_db,"connect") as connect:
            trace=ins.Trace()
            text,policy=trace.personalize('{"question":"some question"}',"policy")
            self.assertEqual(json.loads(text)["已确认偏好"],["private note"])
            self.assertNotIn("private note",policy)
            trace.observe(dict(type="tool",tool=dict(name="search_knowledge",status="running",detail="private query")))
            ins.metric("rewrite",counts(2))
            ins.metric("rewrite",counts(3))
            trace.observe(dict(type="tool",tool=dict(name="search_knowledge",status="success")))
            trace.observe(dict(type="delta",text="private output"))
            trace.account("codex",dict(counts(2),content="private content"))
            trace.finish("success")
            args=connect.return_value.__enter__.return_value.execute.call_args.args[1]
            self.assertNotIn("private",str(args))
            self.assertEqual(json.loads(args[4]),counts(2))
            self.assertEqual(json.loads(args[5])[0]["tokens"],counts(3))
            self.assertEqual(args[6],1)
            self.assertIsNone(ins._CURRENT.get())
            preferences[0]["enabled"]=False
            trace=ins.Trace()
            self.assertEqual(trace.personalize("{}","policy"),("{}","policy"))
            trace.finish("success")

    def test_totals_delta_excludes_previous_turn(self):
        self.assertEqual(codex_bridge._turn_usage(counts(5),counts(2)),counts(3))
        self.assertEqual(codex_bridge._turn_usage(counts(1),{}),counts(1))
        self.assertIsNone(codex_bridge._turn_usage(counts(2),counts(3)))
        self.assertIsNone(codex_bridge._turn_usage(counts(2),None))
        self.assertIsNone(ins._counts({"used":123}))
        self.assertIsNone(ins._counts(dict(counts(2),used=True)))


@unittest.skipUnless(os.getenv("TRENDING_DB")=="trending_test" and os.getenv("TRENDING_ADMIN_TEST")=="1",
                     "only in the opt-in test database")
class InsightDatabaseTests(unittest.TestCase):
    def test_remote_preferences_and_usage(self):
        with remote_db.connect() as db:
            self.assertEqual(db.execute("select current_database()").fetchone()[0],"trending_test")
            db.execute("SET LOCAL search_path TO pg_temp")
            class Temp:
                def execute(self,sql,*args):
                    if sql.startswith("CREATE TABLE IF NOT EXISTS"):
                        sql=sql.replace("CREATE TABLE IF NOT EXISTS","CREATE TEMP TABLE",1)+" ON COMMIT DROP"
                    return db.execute(sql,*args)
            @contextmanager
            def tmp():
                yield Temp()
            with patch.object(remote_db,"connect",tmp):
                ins.schema()
                ins.handle("save",dict(text="偏好 Python",enabled=True,confirmed=True),True)
                record=ins.handle("memory",{},False)["items"][0]
                ins.handle("save",dict(record,text="偏好 Rust",enabled=False,confirmed=True),True)
                with self.assertRaises(ValueError):
                    ins.handle("remove",dict(record,confirmed=True),True)
                latest=ins.memories()[0]
                self.assertEqual(latest["text"],"偏好 Rust")
                self.assertFalse(latest["enabled"])
                ins.handle("remove",dict(latest,confirmed=True),True)
                self.assertEqual(ins.memories(),[])
                trace=ins.Trace()
                trace.observe(dict(type="tool",tool=dict(name="search_knowledge",status="running")))
                ins.metric("rewrite",counts(3))
                trace.account("model",counts(10))
                trace.finish("success")
                trace=ins.Trace()
                trace.account("model",None)
                trace.finish("stopped")
                result=ins.handle("traces",{},False)
                self.assertEqual(result["total"],2)
                self.assertEqual(result["metrics"][0]["calls"],2)
                self.assertEqual(result["metrics"][0]["known"],1)
                self.assertEqual(result["metrics"][0]["tokens"],counts(10))
                self.assertEqual(result["metrics"][1]["tokens"],counts(3))
                self.assertIsNone(result["items"][0]["tokens"])
