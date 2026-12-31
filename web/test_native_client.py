"""Offline checks for multiple sequential turns on one App Server connection."""
import io
import json
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import codex_bridge as bridge


def process(*events, account="chatgpt"):
    rows = [{"id": 1, "result": {}}, {"id": 2, "result": {"account": {"type": account}}}, *events]
    output = "".join(json.dumps(row) + "\n" for row in rows)
    return SimpleNamespace(stdin=io.BytesIO(), stdout=io.BytesIO(output.encode()))


class NativeClientTests(unittest.TestCase):
    def test_rebind_reuses_handshake_and_ignores_duplicate_response(self):
        callback = {"method": "item/tool/call", "id": 4, "params": {"threadId": "thread", "turnId": "b"}}
        proc = process({"id": 3, "result": "thread"}, {"id": 4, "result": "a"},
                       {"id": 4, "result": "stale"}, {"id": 5, "result": "b"}, callback)
        first = threading.Event()
        with patch.object(bridge, "_read", wraps=bridge._read) as read:
            channel = bridge._Channel(proc)
            rpc, old_send, old_receive = channel.bind(first, float("inf"))
            self.assertEqual(rpc(3, "thread/start", {}), "thread")
            self.assertEqual(rpc(4, "turn/start", {"threadId": "thread"}), "a")
            first.set()
            rpc, send, receive = channel.bind(threading.Event(), lambda: float("inf"))
            self.assertEqual(rpc(4, "turn/start", {"threadId": "thread"}), "b")
            self.assertEqual(receive(allow_call=True), callback)
            self.assertEqual(send("turn/interrupt", {}, 5), 6)
            read.assert_called_once()
        with self.assertRaises(bridge._Stopped):
            old_send("turn/interrupt", {}, 5)
        with self.assertRaises(bridge._Stopped):
            old_receive()
        rows = [json.loads(line) for line in proc.stdin.getvalue().splitlines()]
        self.assertEqual([r["method"] for r in rows],
                         ["initialize", "initialized", "account/read", "thread/start",
                          "turn/start", "turn/start", "turn/interrupt"])
        self.assertEqual([r["id"] for r in rows if "id" in r], [1, 2, 3, 4, 5, 6])

    def test_cancellation_and_deadline_are_bound_to_each_turn(self):
        channel = bridge._Channel(process())
        old, _, _ = channel.bind(threading.Event(), float("inf"))
        stop = threading.Event()
        rpc, _, receive = channel.bind(stop, 0)
        with self.assertRaises(bridge._Stopped):
            old(3, "turn/start", {})
        with self.assertRaisesRegex(RuntimeError, "超时"):
            receive()
        stop.set()
        with self.assertRaises(bridge._Stopped):
            rpc(4, "turn/start", {})
        self.assertNotIn(b"turn/start", channel.proc.stdin.getvalue())

    def test_failed_auth_and_eof_cannot_be_rebound(self):
        for account in ("apiKey", "chatgpt"):
            channel = bridge._Channel(process(account=account))
            with self.assertRaises(RuntimeError):
                _, _, receive = channel.bind(threading.Event(), float("inf"))
                self.assertEqual(account, "chatgpt")
                receive()
            with self.assertRaises(RuntimeError):
                channel.bind(threading.Event(), float("inf"))
            self.assertEqual(channel.proc.stdin.getvalue().count(b'"initialize"'), 1)

    def test_rebind_keeps_reverse_rpc_isolation(self):
        channel = bridge._Channel(process({"method": "item/commandExecution/requestApproval", "id": 42}))
        channel.bind(threading.Event(), float("inf"))
        _, _, receive = channel.bind(threading.Event(), float("inf"))
        with self.assertRaisesRegex(RuntimeError, "只读"):
            receive(allow_call=True)
