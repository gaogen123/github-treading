import unittest
import uuid
from unittest.mock import patch

import diy_deploy
import diy_hosts
import project_diy as api


class ServiceTests(unittest.TestCase):
    def setUp(self):
        nodes = patch.object(diy_hosts, "HOSTS", ("node1","node2","node3","node4"))
        nodes.start()
        self.addCleanup(nodes.stop)
        self.key = str(uuid.uuid4())
        self.args = {
            "id": self.key,
            "host": diy_hosts.HOSTS[1],
            "digest": "a" * 64,
            "operation": "stop",
        }
        mock = patch.object(api.remote_db, "connect")
        self.addCleanup(mock.stop)
        self.connect = mock.start()
        self.db = self.connect.return_value.__enter__.return_value

    @patch.object(diy_deploy, "inventory")
    def test_real_instance_list_and_title_join(self, inventory):
        def reader(host):
            if host == diy_hosts.HOSTS[-1]:
                raise ValueError("主机密钥未验证")
            if host == self.args["host"]:
                return [{"id": self.key}, {"id": str(uuid.uuid4())}]
            return []

        inventory.side_effect = reader
        self.db.execute.return_value.fetchall.return_value = [(self.key, "看板")]
        nodes = api._services("all")["nodes"]
        self.assertEqual(len(nodes), 4)
        self.assertTrue(nodes[-1]["error"])
        self.assertEqual(nodes[1]["services"][0]["title"], "看板")
        self.assertFalse(nodes[1]["services"][1]["linked"])
        self.assertEqual(inventory.call_count, 4)

    @patch.object(diy_deploy, "uninstall")
    @patch.object(diy_deploy, "stop")
    def test_stop_and_uninstall_use_exact_version(self, stop, uninstall):
        for operation in ("stop", "uninstall"):
            self.assertEqual(
                api._manage(self.key, dict(self.args, operation=operation)),
                {"ok": True},
            )
        stop.assert_called_once_with(self.key, self.args["host"], self.args["digest"])
        uninstall.assert_called_once_with(
            self.key, self.args["digest"], self.args["host"]
        )
        self.assertEqual(
            self.db.execute.call_args.args[1],
            (self.key, self.args["host"], self.args["digest"]),
        )
        self.assertNotIn(self.key, api._jobs)

    @patch.object(diy_deploy, "uninstall", side_effect=ValueError("摘要不匹配"))
    def test_failure_never_clears_active_state(self, uninstall):
        with self.assertRaisesRegex(ValueError, "摘要"):
            api._manage(self.key, dict(self.args, operation="uninstall"))
        self.assertNotIn(self.key, api._jobs)
        self.connect.assert_not_called()

    @patch.object(diy_deploy, "stop")
    def test_block_unsafe_target_or_running_job(self, stop):
        for invalid in (
            {"host": "all"},
            {"host": "../prod"},
            {"digest": ""},
            {"operation": "delete"},
        ):
            with self.assertRaises(ValueError):
                api._manage(self.key, {**self.args, **invalid})
        with patch.dict(api._jobs, {self.key: True}), self.assertRaises(ValueError):
            api._manage(self.key, self.args)
        stop.assert_not_called()
        self.connect.assert_not_called()
