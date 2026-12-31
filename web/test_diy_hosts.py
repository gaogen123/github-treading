"""Isolated resource recommendation tests; no actual SSH sessions."""
import io
import json
from pathlib import Path
import tempfile
import stat
import subprocess
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import diy_hosts as hosts


def metrics(cpu=50, mem=8, disk=40, runtime="docker", **extras):
    return dict(cpuFree=cpu, memoryGB=mem, diskGB=disk, runtime=runtime, **extras)


class HostSelectionTests(unittest.TestCase):
    def setUp(self):
        nodes = {f"node{i}": f"10.0.0.{i}" for i in range(1,5)}
        mock = patch.multiple(hosts, HOSTS=tuple(nodes), HOST_IPS=nodes, IP_FALLBACK=("node4",))
        mock.start()
        self.addCleanup(mock.stop)

    def test_host_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(hosts._load_hosts(tmp), ({}, ()))
            path = Path(tmp) / "diy-hosts.json"
            path.write_text(json.dumps({"hosts": hosts.HOST_IPS, "ipFallback":["node4"]}), encoding="utf8")
            self.assertEqual(hosts._load_hosts(tmp), (hosts.HOST_IPS, ("node4",)))
            for bad in ({"-p":"10.0.0.1"},{"auto":"10.0.0.1"},{"node1":"127.0.0.1"}):
                path.write_text(json.dumps({"hosts":bad}), encoding="utf8")
                with self.assertRaises(ValueError):
                    hosts._load_hosts(tmp)

    def test_parallel_sampling_order_and_scoring(self):
        barrier = threading.Barrier(4,timeout=3)

        def sample(host,kind):
            barrier.wait()
            return [metrics(),metrics(95,12,runtime="venv"),metrics(0,40),metrics(error="image")][hosts.HOSTS.index(host)]

        with patch.object(hosts,"_sample",side_effect=sample):
            result = hosts.recommend()
        self.assertEqual(result["host"],hosts.HOSTS[1])
        self.assertEqual([n["host"] for n in result["nodes"]],list(hosts.HOSTS))
        self.assertEqual(result["nodes"][0]["score"],50)
        self.assertEqual([n["runtime"] for n in result["nodes"]],["docker","venv","docker",""])
        self.assertFalse(result["nodes"][3]["available"])
        self.assertIn("镜像",result["nodes"][3]["error"])

    def test_explicit_pin_never_probes_other_nodes(self):
        host = hosts.HOSTS[-1]
        for response in ({"error":"hostkey"},metrics()):
            with patch.object(hosts,"_sample",return_value=response) as probe:
                result = hosts.recommend(host)
                probe.assert_called_once_with(host,"web")
                self.assertEqual(len(result["nodes"]),1)
                self.assertEqual(result["host"],"" if response.get("error") else host)

    def test_low_capacity_and_invalid_readings(self):
        for bad in (metrics(mem=.24),metrics(disk=.49),metrics(101),metrics(mem=float("nan")),
                    metrics(-1),metrics(disk=True),metrics(runtime="unknown"),None,{},{"error":"confidential data"}):
            with self.subTest(bad=bad),patch.object(hosts,"_sample",return_value=bad):
                result = hosts.recommend()
                self.assertEqual(result["host"],"")
                self.assertTrue(all(not n["available"] and n["error"] for n in result["nodes"]))
                self.assertTrue(all(n["runtime"] == "" for n in result["nodes"]))
                self.assertNotIn("confidential",str(result))

    def test_full_host_not_recommended_but_can_replace(self):
        with patch.object(hosts,"_sample",return_value=metrics(count=4)):
            self.assertEqual(hosts.recommend()["host"],"")
            self.assertEqual(hosts.recommend(hosts.HOSTS[0])["host"],hosts.HOSTS[0])

    def test_timeout_and_login_failure_isolation(self):
        def sample(host,kind):
            if host == hosts.HOSTS[0]:
                return metrics()
            if host == hosts.HOSTS[1]:
                raise subprocess.TimeoutExpired(["ssh"],8)
            raise OSError("ssh private detail")

        with patch.object(hosts,"_sample",side_effect=sample):
            result = hosts.recommend()
            self.assertEqual(result["host"],hosts.HOSTS[0])
            self.assertIn("超时",result["nodes"][1]["error"])
            self.assertNotIn("private",str(result))

    def test_only_allow_listed_targets(self):
        with patch.object(hosts,"_sample") as probe,patch.object(subprocess,"run") as run:
            for arg in ("-p 22","example.invalid","10.0.0.4",None,[],hosts.HOSTS[0]+"; echo test"):
                with self.assertRaises(ValueError):
                    hosts.recommend(arg)
                with self.assertRaises(ValueError):
                    hosts.ssh_target(arg)
            probe.assert_not_called()
            run.assert_not_called()

    def test_fourth_host_prefers_configured_alias(self):
        host = hosts.HOSTS[-1]
        with patch.object(subprocess,"run") as run:
            run.return_value.stdout = b"hostname node4\r\n"
            self.assertEqual(hosts.ssh_target(host),["10.0.0.4"])
            run.return_value.stdout = b"hostname gateway.example.net\n"
            self.assertEqual(hosts.ssh_target(host),[host])

    def test_backend_requires_python_or_venv(self):
        def sample(host,kind):
            self.assertEqual(kind,expected)
            return metrics(runtime="venv") if host == hosts.HOSTS[0] else metrics(error="image")
        with patch.object(hosts,"_sample",side_effect=sample):
            for expected in ("api","fullstack"):
                result = hosts.recommend(kind=expected)
                self.assertEqual(result["host"],hosts.HOSTS[0])
                self.assertIn("Python",result["nodes"][1]["error"])
            with self.assertRaises(ValueError):
                hosts.recommend(kind="unknown")
        self.assertTrue(all(name.startswith("python:") for name in hosts.API_IMAGES))

    def test_ssh_options_and_private_output(self):
        with patch.object(subprocess,"Popen") as popen:
            proc = popen.return_value.__enter__.return_value
            proc.stdout = [b"private login detail\n",b"Host key verification failed.\n"]
            result = hosts.recommend(hosts.HOSTS[1])
            args = popen.call_args.args[0]
            for arg in ("BatchMode=yes","StrictHostKeyChecking=yes","ClearAllForwardings=yes"):
                self.assertIn(arg,args)
            self.assertIn("密钥",result["nodes"][0]["error"])
            self.assertNotIn("private",str(result))


class RuntimeProbeTests(unittest.TestCase):
    def setUp(self):
        scope = dict(__name__="probe_tests",IMAGES=hosts.IMAGES)
        exec(hosts._REMOTE,scope)
        self.os = scope["os"] = Mock()
        self.os.path.exists.return_value = False
        self.os.path.isdir.return_value = False
        self.os.stat.return_value = SimpleNamespace(st_uid=0,st_gid=0,st_mode=0o755)
        self.os.ST_NOEXEC = 8
        scope["shutil"] = Mock()
        self.which = scope["shutil"].which
        self.which.return_value = None
        self.scope = scope
        self.check = lambda out,flags=0: scope["check_runtime"](out,"/data/test",flags)

    def test_missing_docker_uses_existing_python_only(self):
        account = SimpleNamespace(pw_uid=65534,pw_gid=65534)
        pwd = Mock()
        pwd.getpwnam.return_value = account
        out = {}
        with patch.dict(sys.modules,{"pwd":pwd}),patch("venv.EnvBuilder") as builder, \
                patch("subprocess.check_output") as command:
            self.assertEqual(self.check(out),"")
            self.assertEqual(out,dict(runtime="venv",count=0))
            builder.assert_not_called()
            command.assert_not_called()
            self.assertEqual(self.check({},8),"noexec")
            self.os.stat.return_value.st_mode = 0o700
            self.assertEqual(self.check({}),"noexec")
            account.pw_uid = 0
            self.assertEqual(self.check({}),"nobody")
        with patch.dict(sys.modules,{"venv":None}):
            self.assertEqual(self.check({}),"venv")

    def test_present_docker_never_falls_back_to_venv(self):
        self.which.return_value = "/usr/bin/docker"
        with patch("subprocess.check_output",side_effect=OSError()):
            self.assertEqual(self.check({}),"docker")
        with patch("subprocess.check_output",side_effect=[b"id\n",b"sha256:ok"]):
            out = {}
            self.assertEqual(self.check(out),"")
            self.assertEqual(out,dict(runtime="docker",count=1))

    def test_count_only_active_venv_processes(self):
        self.os.lstat.return_value = SimpleNamespace(st_mode=stat.S_IFREG,st_uid=0,st_size=60)
        for state,start,expected in (("S",11,True),("Z",11,False),("R",12,False)):
            self.scope["open"] = Mock(side_effect=[
                io.StringIO('{"owner":"github-trending.diy=static-v1","pid":123,"until":9999999999,"start":11}'),
                io.StringIO("123 (python) " + state + " 0"*18 + " " + str(start))])
            self.assertEqual(self.scope["active"]("/data/test"),expected)


if __name__ == "__main__":
    unittest.main()
