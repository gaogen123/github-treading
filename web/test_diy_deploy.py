"""Exercise the fixed remote controller without contacting a host or Docker."""

import base64
import hashlib
import http.client
import http.server
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import types
import unittest
import uuid
from unittest.mock import MagicMock, patch

import diy_deploy as deploy
import diy_hosts

PROJECT = str(uuid.uuid4())
NAME = "trending-diy-" + uuid.UUID(PROJECT).hex
SITE = "<script>throw '仅传输，不执行'</script>\n".encode()
DIGEST = hashlib.sha256(SITE).hexdigest()
HOST = "demo-node"
CID = "d" * 64
IP = "10.0.0.3"
URL = f"http://{IP}:45023/"


class DeployClientTest(unittest.TestCase):
    def setUp(self):
        for module in (diy_hosts, deploy):
            mock = patch.multiple(module, HOSTS=(HOST,), HOST_IPS={HOST: IP})
            mock.start()
            self.addCleanup(mock.stop)

    def test_only_exact_host_lan_endpoint(self):
        self.assertEqual(deploy.endpoint(HOST, URL), (IP, 45023))
        for url in [
            "http://127.0.0.1:45023/",
            "http://0.0.0.0:45023/",
            URL + "?host=bad",
            URL + "path",
            URL.replace(IP, "10.0.0.4"),
            URL.replace("45023", "65536"),
            URL.replace(IP, "user@" + IP),
            URL.replace("45023", "443"),
        ]:
            with self.assertRaises(ValueError):
                deploy.endpoint(HOST, url)

    @patch.object(deploy, "_ssh")
    @patch.object(deploy, "_reachable", return_value=True)
    def test_api_token_only_returned_on_publish_or_deploy(self, reachable, ssh):
        from diy_api_runtime import sample

        body = json.dumps(sample()).encode()
        digest = hashlib.sha256(body).hexdigest()
        token = os.urandom(32).hex()
        ssh.return_value = {
            "kind": "api",
            "url": URL,
            "apiToken": token,
            "runtime": "docker",
            "container": NAME,
            "digest": digest,
            "expiresAt": "2099-01-01T00:00:00Z",
        }
        result = deploy.deploy(PROJECT, digest, HOST, body, "api")
        self.assertEqual(result["apiToken"], token)
        self.assertTrue(result["reachable"])
        self.assertEqual(deploy.publish(PROJECT, digest, HOST)["apiToken"], token)
        self.assertNotIn("apiToken", deploy.verify(PROJECT, digest, HOST))
        reachable.assert_called_with(HOST, URL, "api", digest)

    @patch.object(deploy, "_ssh")
    @patch.object(deploy.http.client, "HTTPConnection")
    def test_fullstack_requires_valid_bundle_and_verifies_complete_digest(self, client, ssh):
        from diy_api_runtime import sample

        for bad in (SITE, b"{}", b'{"html":"x","spec":{}}'):
            with self.assertRaises(ValueError):
                deploy.deploy(PROJECT, hashlib.sha256(bad).hexdigest(), HOST, bad, "fullstack")
        ssh.assert_not_called()
        body = json.dumps(dict(html="<p>Test</p>", spec=sample())).encode()
        digest = hashlib.sha256(body).hexdigest()
        ssh.return_value = dict(kind="fullstack", url=URL, container=NAME, digest=digest,
                                runtime="docker", expiresAt="2099-01-01T00:00:00Z")
        response = client.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = json.dumps(dict(digest=digest)).encode()
        result = deploy.deploy(PROJECT, digest, HOST, body, "fullstack")
        ssh.assert_called_once_with("fullstack", PROJECT, digest, HOST, body)
        client.return_value.request.assert_called_once_with("GET", "/__health")
        self.assertTrue(result["reachable"])
        self.assertNotIn("apiToken", result)
        response.read.return_value = json.dumps(dict(digest=DIGEST)).encode()
        self.assertFalse(deploy.verify(PROJECT, digest, HOST)["reachable"])

    @patch.object(deploy, "_ssh")
    def test_inventory_and_digest_guarded_controls(self, ssh):
        row = {
            "id": PROJECT,
            "container": NAME,
            "digest": DIGEST,
            "runtime": "docker",
            "status": "stopped",
            "expiresAt": "",
            "url": "",
            "kind": "web",
        }
        ssh.return_value = {"site": json.dumps([row]).encode()}
        self.assertEqual(deploy.inventory(HOST), [{**row, "host": HOST}])
        ssh.return_value = {"container": NAME, "runtime": "docker", "stopped": False}
        self.assertFalse(deploy.stop(PROJECT, HOST, DIGEST)["stopped"])
        ssh.assert_called_with("stop", PROJECT, DIGEST, HOST, b"")
        ssh.return_value = {"container": NAME, "runtime": "docker", "uninstalled": True}
        self.assertTrue(deploy.uninstall(PROJECT, DIGEST, HOST)["uninstalled"])
        ssh.assert_called_with("uninstall", PROJECT, DIGEST, HOST, b"")
        ssh.reset_mock()
        with self.assertRaises(ValueError):
            deploy.stop(PROJECT, HOST, "-")
        with self.assertRaises(ValueError):
            deploy.uninstall(PROJECT, "", HOST)
        with self.assertRaises(ValueError):
            deploy.inventory("unapproved")
        ssh.assert_not_called()

    def test_host_key_diagnostic(self):
        with (
            patch.object(
                deploy,
                "_ssh",
                return_value=deploy._response(
                    [b"Host key verification failed.\n"], "MARK", True
                ),
            ),
            self.assertRaisesRegex(ValueError, "SSH 主机密钥"),
        ):
            deploy.inventory(HOST)

    @patch.object(deploy, "_ssh")
    def test_bad_inputs_never_connect(self, ssh):
        for args in [
            (PROJECT, DIGEST, "other", SITE),
            (PROJECT, DIGEST, "-oProxyCommand=something", SITE),
            ("../" + PROJECT, DIGEST, HOST, SITE),
            (PROJECT, DIGEST, HOST, b"changed"),
            (PROJECT, DIGEST, HOST, b""),
            (PROJECT, DIGEST, HOST, b"x" * 2097153),
        ]:
            with self.assertRaises(ValueError):
                deploy.deploy(*args)
        with self.assertRaises(ValueError):
            deploy.verify(PROJECT, "a" * 64 + "\n", HOST)
        with self.assertRaises(ValueError):
            deploy.stop(PROJECT + ";exit", HOST)
        ssh.assert_not_called()

    @patch.object(deploy, "_reachable", return_value=True)
    @patch.object(deploy.subprocess, "Popen")
    def test_ssh_stdin_framing_and_result_marker(self, popen, reachable):
        proc = popen.return_value.__enter__.return_value
        proc.stdin = io.BytesIO()
        proc.poll.return_value = None
        result = {
            "container": NAME,
            "runtime": "docker",
            "url": URL,
            "kind": "web",
            "digest": DIGEST,
            "expiresAt": "2099-01-01T00:00:00Z",
        }

        def lines():
            marker = popen.call_args.args[0][-1].split()[-2]
            yield b"DIY_invalid{}\r\n"
            yield (marker + json.dumps(result) + "\r\n").encode()

        proc.stdout = lines()
        self.assertEqual(
            deploy.deploy(PROJECT, DIGEST, HOST, SITE),
            dict(result, host=HOST, reachable=True),
        )
        args = popen.call_args.args[0]
        self.assertIn("StrictHostKeyChecking=yes", args)
        self.assertNotIn(base64.b64encode(SITE).decode(), str(args))
        self.assertEqual(
            proc.stdin.getvalue(),
            ("TARGET=" + repr(IP) + "\n" + deploy._REMOTE).encode("ascii")
            + base64.b64encode(SITE),
        )
        proc.kill.assert_called_once()

    @patch.object(deploy, "_ssh")
    def test_reject_stale_or_untrusted_results(self, ssh):
        for payload in [
            {"container": NAME, "digest": DIGEST, "expiresAt": "2000-01-01T00:00:00Z"},
            {
                "container": NAME,
                "digest": "b" * 64,
                "expiresAt": "2099-01-01T00:00:00Z",
            },
            {
                "container": "unrelated",
                "digest": DIGEST,
                "expiresAt": "2099-01-01T00:00:00Z",
            },
            {"error": "private diagnostics"},
        ]:
            ssh.return_value = {**payload, "runtime": "docker"}
            with self.assertRaises(ValueError) as exc:
                deploy.verify(PROJECT, DIGEST, HOST)
            self.assertNotIn("private diagnostics", str(exc.exception))

    @patch.object(deploy, "_ssh")
    def test_recheck_downloaded_digest(self, ssh):
        ssh.return_value = {
            "container": NAME,
            "runtime": "venv",
            "digest": DIGEST,
            "expiresAt": "2099-01-01T00:00:00Z",
            "site": SITE,
        }
        self.assertEqual(deploy.fetch_site(PROJECT, DIGEST, HOST), SITE)
        ssh.return_value["site"] = SITE + b"x"
        with self.assertRaisesRegex(ValueError, "摘要"):
            deploy.fetch_site(PROJECT, DIGEST, HOST)


class ControllerTest(unittest.TestCase):
    def setUp(self):
        remote = {"__name__": "test_controller"}
        with patch.dict(sys.modules, {"fcntl": MagicMock()}):
            exec(deploy._REMOTE, remote)  # noqa: S102 - only the fixed controller under test
        self.remote = remote
        self.error = remote["Problem"]
        self.control = remote["run"]
        self.tag = remote["IMAGES"][0]
        self.active = False
        self.count = 0
        self.served = SITE
        self.bind_ip = IP
        self.commands = []
        self.labels = {}
        self.extra_mounts = []
        remote["docker"] = self.docker
        remote["DOCKER"] = "/usr/bin/docker"
        remote["TARGET"] = IP
        remote["check_bind"] = MagicMock()
        remote["live_page"] = MagicMock(side_effect=self.live_page)
        remote["directory"] = MagicMock()
        remote["os"] = types.SimpleNamespace(
            urandom=os.urandom,
            path=types.SimpleNamespace(
                lexists=lambda p: False, join=os.path.join, realpath=lambda p: p
            )
        )
        self.path = os.path.join(remote["ROOT"], PROJECT)
        remote["publish"] = MagicMock(return_value=self.path)
        remote["remember"] = MagicMock()
        remote["time"] = types.SimpleNamespace(
            time=lambda: 1800000000, sleep=lambda _: None
        )

    def live_page(self, port, digest, kind, attempts=1):
        self.assertEqual(port, 45023)
        self.assertEqual(kind, "web")
        if hashlib.sha256(self.served).hexdigest() != digest:
            raise self.error("http")
        return self.served

    def docker(self, *args, **kwargs):
        self.commands.append(args)
        if args[0] == "ps":
            if args[-1].startswith("name="):
                return CID if self.active else ""
            return "\n".join(str(i) for i in range(self.count))
        if args[0] == "image":
            if args[-1] != self.tag:
                raise subprocess.CalledProcessError(1, "inspect")
            return "sha256:" + "a" * 64
        if args[0] == "run":
            self.active = True
            self.labels = dict(
                args[i + 1].split("=", 1)
                for i, flag in enumerate(args)
                if flag == "--label"
            )
            return CID
        if args[0] == "container":
            return json.dumps(
                [
                    {
                        "Id": CID,
                        "Name": "/" + NAME,
                        "Config": {
                            "Labels": self.labels,
                            "Image": self.tag,
                            "User": "65534:65534",
                        },
                        "HostConfig": {
                            "ReadonlyRootfs": True,
                            "NetworkMode": "bridge",
                            "PortBindings": {
                                "8080/tcp": [{"HostIp": self.bind_ip, "HostPort": ""}]
                            },
                            "CapDrop": ["ALL"],
                        },
                        "NetworkSettings": {
                            "Ports": {
                                "8080/tcp": [
                                    {"HostIp": self.bind_ip, "HostPort": "45023"}
                                ]
                            }
                        },
                        "Mounts": [
                            {
                                "Source": self.path,
                                "Type": "bind",
                                "Destination": "/site",
                                "RW": False,
                            }
                        ] + self.extra_mounts,
                    }
                ]
            )
        if args[0] == "exec":
            self.assertEqual(args[1], CID)
            self.assertTrue(kwargs.get("binary"))
            if args[2] == "/bin/sh":
                self.assertIn("127.0.0.1:8080/index.html", args[-1])
            else:
                self.assertIn("c.request('GET','/index.html')", args[-1])
            return self.served
        if args[0] == "rm":
            self.assertEqual(args, ("rm", "-f", CID))
            self.active = False
            return CID
        self.fail(str(args))

    def test_python_and_nginx_lifecycle(self):
        for tag in self.remote["IMAGES"]:
            with self.subTest(tag=tag):
                self.tag = tag
                self.commands.clear()
                result = self.control("deploy", PROJECT, DIGEST, SITE)
                self.assertEqual(result["runtime"], "docker")
                self.assertEqual(result["container"], NAME)
                self.assertEqual(result["digest"], DIGEST)
                self.assertEqual(self.labels["github-trending.diy.until"], "1800007200")
                self.remote["publish"].assert_called_with(PROJECT, SITE, tag, "web", "")
                self.assertEqual(result["url"], URL)
                self.assertEqual(result["kind"], "web")
                launch = next(cmd for cmd in self.commands if cmd[0] == "run")
                for flag in (
                    "--rm",
                    "--read-only",
                    "--pull=never",
                    "no-new-privileges",
                    "--pids-limit",
                    "--memory",
                    "--cap-drop",
                    "ALL",
                    "65534:65534",
                    "type=bind,src=" + self.path + ",dst=/site,readonly",
                ):
                    self.assertIn(flag, launch)
                self.assertEqual(launch[launch.index("--network") + 1], "bridge")
                self.assertEqual(
                    launch[launch.index("--publish") + 1], IP + "::8080/tcp"
                )
                self.assertEqual(self.control("verify", PROJECT, DIGEST, b""), result)
                self.assertEqual(
                    self.control("fetch", PROJECT, DIGEST, b"")["site"], SITE
                )
                self.assertEqual(self.remote["live_page"].call_count, 3)
                self.remote["live_page"].reset_mock()
                self.assertTrue(self.control("stop", PROJECT, "-", b"")["stopped"])
                self.assertFalse(self.control("stop", PROJECT, "-", b"")["stopped"])

    def test_reject_wildcard_mapping(self):
        self.control("deploy", PROJECT, DIGEST, SITE)
        self.bind_ip = "0.0.0.0"
        with self.assertRaisesRegex(self.error, "bind"):
            self.control("verify", PROJECT, DIGEST, b"")

    def test_api_never_uses_nginx(self):
        self.tag = self.remote["IMAGES"][-1]
        for kind in ("api", "fullstack"):
            with self.assertRaisesRegex(self.error, "image"):
                self.remote["image"](kind)
        self.assertTrue(all(cmd[-1].startswith("python:") for cmd in self.commands))

    def test_fullstack_docker_restricts_writable_mount_and_never_discloses_token(self):
        self.remote["FULLSTACK_SERVER"] = "fixed"
        self.remote["live_page"] = MagicMock()
        self.extra_mounts.append(dict(Source=os.path.join(self.path, "state"), Type="bind",
                                      Destination="/state", RW=True))
        body = b'{"html":"test","spec":{}}'
        digest = hashlib.sha256(body).hexdigest()
        result = self.control("fullstack", PROJECT, digest, body)
        self.assertEqual(result["kind"], "fullstack")
        self.assertNotIn("apiToken", result)
        launch = next(cmd for cmd in self.commands if cmd[0] == "run")
        self.assertIn("type=bind,src="+self.path+"/state,dst=/state", launch)
        self.assertIn("type=bind,src="+self.path+",dst=/site,readonly", launch)
        self.assertNotIn(self.remote["publish"].call_args.args[-1], str(launch))
        self.assertEqual(self.control("verify", PROJECT, digest, b""), result)
        self.extra_mounts[0]["Source"] = "/unrelated"
        with self.assertRaisesRegex(self.error, "owner"):
            self.control("verify", PROJECT, digest, b"")

    def test_missing_lan_address_rejects_deploy_before_existing_instance_stops(self):
        self.control("deploy", PROJECT, DIGEST, SITE)
        self.remote["check_bind"].side_effect = self.error("bind")
        with self.assertRaisesRegex(self.error, "bind"):
            self.control("deploy", PROJECT, DIGEST, SITE)
        self.assertTrue(self.active)

    def test_corrupt_bytes_capacity_and_missing_image(self):
        with self.assertRaisesRegex(self.error, "changed"):
            self.control("deploy", PROJECT, DIGEST, SITE + b"x")
        self.assertFalse(self.commands)
        self.count = 4
        with self.assertRaisesRegex(self.error, "limit"):
            self.control("deploy", PROJECT, DIGEST, SITE)
        self.count, self.tag = 0, ""
        with self.assertRaisesRegex(self.error, "image"):
            self.control("deploy", PROJECT, DIGEST, SITE)
        self.remote["publish"].assert_not_called()

    def test_static_handler_and_actual_http_digest(self):
        # Exercise just the handler on an ephemeral loopback port. The production
        # process alarm and Linux signal handlers do not belong in this process.
        program = self.remote["SERVE"]
        source = program[program.index("class Handler") : program.index("\nif api:")]
        files = MagicMock(return_value=io.BytesIO(SITE))
        namespace = {"http": http, "open": files, "key": None}
        exec(source, namespace)  # noqa: S102 - only the fixed handler under test
        with http.server.HTTPServer(("127.0.0.1", 0), namespace["Handler"]) as server:
            server.timeout = 3
            thread = threading.Thread(target=server.handle_request, daemon=True)
            thread.start()
            check = self.remote["CHECK"].replace(",8080,", f",{server.server_port},")
            output = io.BytesIO()
            with patch.object(sys, "stdout", types.SimpleNamespace(buffer=output)):
                exec(check, {})  # noqa: S102 - only the fixed HTTP client under test
            thread.join(4)
        self.assertFalse(thread.is_alive())
        files.assert_called_once_with("/site/index.html", "rb")
        self.assertEqual(hashlib.sha256(output.getvalue()).hexdigest(), DIGEST)

    def test_gateway_frames_preserve_2mib_and_reject_corruption(self):
        body = bytes(range(256)) * 8192
        marker = "DIY_abc"
        with patch.object(sys, "stdout", io.StringIO()) as stdout:
            self.remote["respond"](marker, {"site": body})
        lines = stdout.getvalue().encode().splitlines()
        self.assertLess(max(map(len, lines)), 1100)
        self.assertEqual(deploy._response(lines, marker, True)["site"], body)
        for corrupted in (lines[1:], lines[:-2] + lines[-1:], [lines[0]] + lines):
            with self.assertRaises(ValueError):
                deploy._response(corrupted, marker, True)

    def test_protect_foreign_instance(self):
        self.control("deploy", PROJECT, DIGEST, SITE)
        self.labels["github-trending.diy.project"] = str(uuid.uuid4())
        for action in ("stop", "deploy", "verify"):
            with self.assertRaisesRegex(self.error, "owner"):
                self.control(action, PROJECT, "-" if action == "stop" else DIGEST, SITE)
        self.assertTrue(self.active)

    def test_failed_probe_cleans_up_only_own_instance(self):
        self.served = b"wrong body"
        with self.assertRaisesRegex(self.error, "http"):
            self.control("deploy", PROJECT, DIGEST, SITE)
        self.assertFalse(self.active)
        with self.assertRaisesRegex(self.error, "missing"):
            self.control("verify", PROJECT, DIGEST, b"")

    def test_docker_daemon_error_does_not_fall_back(self):
        self.remote["docker"] = MagicMock(
            side_effect=subprocess.CalledProcessError(1, "docker")
        )
        fallback = self.remote["venv_run"] = MagicMock()
        with self.assertRaises(subprocess.CalledProcessError):
            self.control("deploy", PROJECT, DIGEST, SITE)
        fallback.assert_not_called()

    def test_no_docker_venv_lifecycle(self):
        remote = self.remote
        remote["DOCKER"] = None
        remote["os"].geteuid = lambda: 0
        remote["os"].umask = lambda _: None
        remote["os"].listdir = lambda _: []
        account = types.SimpleNamespace(pw_uid=65534, pw_gid=65534)
        state = {"until": 1800007200, "ip": IP, "port": 45023, "kind": "web"}
        remote["venv_state"] = MagicMock(side_effect=[None, state, state, state, None])
        remote["launch_venv"] = MagicMock(return_value=state)
        remote["read_venv"] = MagicMock(return_value=SITE)
        remote["release"] = MagicMock()
        with patch.dict(
            sys.modules, {"pwd": types.SimpleNamespace(getpwnam=lambda _: account)}
        ):
            result = self.control("deploy", PROJECT, DIGEST, SITE)
            self.assertEqual(result["runtime"], "venv")
            self.assertEqual(result, self.control("verify", PROJECT, DIGEST, b""))
            self.assertEqual(self.control("fetch", PROJECT, DIGEST, b"")["site"], SITE)
            self.assertTrue(self.control("stop", PROJECT, "-", b"")["stopped"])
            self.assertFalse(self.control("stop", PROJECT, "-", b"")["stopped"])
        remote["launch_venv"].assert_called_once_with(self.path, account, DIGEST, "web")
        remote["release"].assert_called_once_with(self.path, state)
        self.assertEqual(self.commands, [])

    def test_refuse_to_release_unrelated_process(self):
        remote = self.remote
        remote["DOCKER"] = None
        remote["os"].geteuid = lambda: 0
        remote["os"].stat = lambda _: types.SimpleNamespace(st_uid=1003)
        account = types.SimpleNamespace(pw_uid=65534, pw_gid=65534)
        remote["private_file"] = lambda _: json.dumps(
            {"pid": 123, "start": 999, "owner": remote["OWNER"]}
        )
        remote["start_time"] = lambda _: 999
        remote["open"] = lambda *_: io.BytesIO(b"unrelated\0")
        remote["release"] = MagicMock()
        fake_user = types.SimpleNamespace(getpwnam=lambda _: account)
        with (
            patch.dict(sys.modules, {"pwd": fake_user}),
            self.assertRaisesRegex(self.error, "owner"),
        ):
            self.control("stop", PROJECT, "-", b"")
        remote["release"].assert_not_called()


@unittest.skipUnless(
    sys.platform == "linux" and os.geteuid() == 0, "Needs Linux with privilege drop"
)
class VenvIntegrationTest(unittest.TestCase):
    def test_fullstack_same_origin_writes_survive_stop_and_redeploy(self):
        from diy_api_runtime import sample
        from diy_fullstack import SERVER

        remote = {"__name__": "test_controller", "FULLSTACK_SERVER": SERVER}
        exec(deploy._REMOTE, remote)  # noqa: S102 - fixed controller only
        html = "<main>tasks</main>"
        body = json.dumps(dict(html=html, spec=sample())).encode()
        digest = hashlib.sha256(body).hexdigest()
        children = []

        def spawn(*args, **kwargs):
            child = subprocess.Popen(*args, **kwargs)
            children.append(child)
            return child

        def request(url, path, data=None, origin=None):
            port = int(url.rstrip("/").split(":")[-1])
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
            try:
                conn.request("POST" if data else "GET", path, body=data,
                             headers={"Content-Type":"application/json", "Origin":origin or url.rstrip("/")})
                resp = conn.getresponse()
                return resp.status, resp.read()
            finally:
                conn.close()

        with tempfile.TemporaryDirectory() as root:
            remote.update(
                ROOT=root, DOCKER=None, TARGET="127.0.0.1", check_bind=lambda: None,
                subprocess=types.SimpleNamespace(Popen=spawn, check_call=subprocess.check_call,
                                                 DEVNULL=subprocess.DEVNULL),
            )
            run = remote["run"]
            old = os.umask(0o022)
            try:
                result = run("fullstack", PROJECT, digest, body)
                self.assertEqual(result["kind"], "fullstack")
                self.assertNotIn("apiToken", result)
                self.assertEqual(run("verify", PROJECT, digest, b""), result)
                url = result["url"]
                self.assertEqual(request(url, "/"), (200, html.encode()))
                data = b'{"title":"persistent item"}'
                self.assertGreaterEqual(request(url, "/api/tasks", data, "http://other.invalid")[0], 400)
                self.assertEqual(request(url, "/api/tasks", data)[0], 201)
                self.assertTrue(run("stop", PROJECT, digest, b"")["stopped"])
                self.assertEqual(run("inventory", PROJECT, digest, b"")["items"][0]["kind"], "fullstack")
                with self.assertRaisesRegex(remote["Problem"], "state"):
                    run("deploy", PROJECT, DIGEST, SITE)
                changed = sample()
                changed["resources"][0]["fields"][0]["name"] = "new_field"
                incompatible = json.dumps(dict(html=html, spec=changed)).encode()
                with self.assertRaisesRegex(remote["Problem"], "state"):
                    run("fullstack", PROJECT, hashlib.sha256(incompatible).hexdigest(), incompatible)
                html = "<main>new version</main>"
                body = json.dumps(dict(html=html, spec=sample())).encode()
                digest = hashlib.sha256(body).hexdigest()
                url = run("fullstack", PROJECT, digest, body)["url"]
                self.assertEqual(request(url, "/"), (200, html.encode()))
                records = json.loads(request(url, "/api/tasks")[1])
                self.assertEqual(records["total"], 2)
                self.assertEqual(records["items"][1]["title"], "persistent item")
                state = os.path.join(root, PROJECT, "state")
                wrong = os.path.join(state, "state.sqlite3-journal")
                os.symlink(os.path.join(root, PROJECT, "index.html"), wrong)
                with self.assertRaisesRegex(remote["Problem"], "files"):
                    run("uninstall", PROJECT, digest, b"")
                os.unlink(wrong)
            finally:
                os.umask(old)
                run("uninstall", PROJECT, digest, b"")
                for child in children:
                    child.wait(timeout=5)
            self.assertEqual(os.listdir(root), [])

    def test_uninstall_legacy_site_preserves_unrelated_files_and_rejects_links(self):
        remote = {"__name__": "test_controller"}
        exec(deploy._REMOTE, remote)  # noqa: S102 - only the fixed controller under test
        with tempfile.TemporaryDirectory() as root:
            remote.update(
                ROOT=root,
                DOCKER="unused",
                docker=MagicMock(return_value=""),
                lookup=MagicMock(return_value=None),
            )
            run = remote["run"]
            directory = remote["publish"](PROJECT, SITE, remote["IMAGES"][-1])
            # Pre-LAN nginx launchers had a loopback-only listener and no manifest.
            old_conf = (
                remote["NGINX"]
                .replace("include /tmp/listen.conf;", "listen 127.0.0.1:8080;")
                .replace(
                    '        add_header Content-Security-Policy "sandbox allow-scripts allow-downloads";\n',
                    "",
                )
            )
            old_start = (
                remote["START"].split("while read")[0]
                + remote["START"].split("test -s /tmp/listen.conf\n")[1]
            )
            for name, content in (("nginx.conf", old_conf), ("serve.sh", old_start)):
                remote["atomic"](os.path.join(directory, name), content.encode(), 0o444)
            target = os.path.join(root, "keep")
            with open(target, "wb") as f:
                f.write(b"keep")
            rows = run("inventory", PROJECT, DIGEST, b"")["items"]
            self.assertEqual([row["status"] for row in rows], ["stopped"])
            self.assertEqual(rows[0]["url"], "")
            self.assertEqual(rows[0]["kind"], "web")
            remote["remember"](PROJECT, DIGEST, "docker", "2020-01-01T00:00:00Z")
            self.assertEqual(
                run("inventory", PROJECT, DIGEST, b"")["items"][0]["status"], "expired"
            )
            for action in ("stop", "uninstall"):
                with self.assertRaisesRegex(remote["Problem"], "changed"):
                    run(action, PROJECT, "0" * 64, b"")
            unknown = os.path.join(directory, "unknown")
            with open(unknown, "wb") as f:
                f.write(b"x")
            with self.assertRaisesRegex(remote["Problem"], "files"):
                run("uninstall", PROJECT, DIGEST, b"")
            os.unlink(unknown)
            os.symlink(target, unknown)
            with self.assertRaisesRegex(remote["Problem"], "files"):
                run("uninstall", PROJECT, DIGEST, b"")
            os.unlink(unknown)
            alternate = str(uuid.uuid4())
            os.symlink(directory, os.path.join(root, alternate))
            with self.assertRaisesRegex(remote["Problem"], "owner"):
                run("uninstall", alternate, DIGEST, b"")
            self.assertTrue(run("uninstall", PROJECT, DIGEST, b"")["uninstalled"])
            self.assertFalse(run("uninstall", PROJECT, DIGEST, b"")["uninstalled"])
            self.assertFalse(os.path.exists(directory))
            with open(target, "rb") as f:
                self.assertEqual(f.read(), b"keep")

    def test_real_isolated_preview_and_cooperative_stop(self):
        # The test changes only a temporary directory. Never invoke Docker.
        remote = {"__name__": "test_controller"}
        exec(deploy._REMOTE, remote)  # noqa: S102 - only the fixed controller under test
        with tempfile.TemporaryDirectory() as root:
            remote.update(
                ROOT=root, DOCKER=None, TARGET="127.0.0.1", check_bind=lambda: None
            )
            run = remote["run"]
            children = []

            def spawn(*args, **kwargs):
                child = subprocess.Popen(*args, **kwargs)
                children.append(child)
                return child

            remote["subprocess"] = types.SimpleNamespace(
                Popen=spawn,
                check_call=subprocess.check_call,
                DEVNULL=subprocess.DEVNULL,
            )
            old = os.umask(0o022)
            try:
                result = run("deploy", PROJECT, DIGEST, SITE)
                self.assertEqual(result["runtime"], "venv")
                self.assertEqual(
                    run("inventory", PROJECT, DIGEST, b"")["items"][0]["status"],
                    "running",
                )
                with self.assertRaisesRegex(remote["Problem"], "changed"):
                    run("stop", PROJECT, "0" * 64, b"")
                stray = os.path.join(root, PROJECT, ".venv", "bin", "unrecognized")
                with open(stray, "wb") as f:
                    f.write(b"x")
                with self.assertRaisesRegex(remote["Problem"], "files"):
                    run("uninstall", PROJECT, DIGEST, b"")
                os.unlink(stray)
                with open(
                    os.path.join(root, PROJECT, "run.json"), encoding="utf-8"
                ) as f:
                    state = json.load(f)
                self.assertNotEqual(os.stat(f"/proc/{state['pid']}").st_uid, 0)
                client = http.client.HTTPConnection(
                    "127.0.0.1", state["port"], timeout=2
                )
                try:
                    client.request("GET", "/index.html")
                    self.assertEqual(client.getresponse().status, 200)
                finally:
                    client.close()
                self.assertEqual(run("verify", PROJECT, DIGEST, b""), result)
                self.assertEqual(run("fetch", PROJECT, DIGEST, b"")["site"], SITE)
                published = run("publish", PROJECT, DIGEST, b"")
                self.assertTrue(published["url"].startswith("http://127.0.0.1:"))
                self.assertEqual(run("verify", PROJECT, DIGEST, b""), published)
                self.assertFalse(
                    os.path.exists(os.path.join(root, PROJECT, ".venv", "bin", "pip"))
                )
            finally:
                os.umask(old)
                stopped = run("stop", PROJECT, DIGEST, b"")
                for child in children:
                    child.wait(timeout=5)
            self.assertTrue(stopped["stopped"])
            self.assertFalse(run("stop", PROJECT, "-", b"")["stopped"])
            self.assertEqual(
                run("inventory", PROJECT, DIGEST, b"")["items"][0]["status"], "stopped"
            )
            self.assertTrue(run("uninstall", PROJECT, DIGEST, b"")["uninstalled"])
            self.assertEqual(os.listdir(root), [])

    def test_live_api_public_health_and_write_credential(self):
        from diy_api_runtime import SERVER, sample

        remote = {"__name__": "test_controller", "API_SERVER": SERVER}
        exec(deploy._REMOTE, remote)  # noqa: S102 - fixed controller only
        body = json.dumps(sample()).encode()
        digest = hashlib.sha256(body).hexdigest()
        children = []

        def spawn(*args, **kwargs):
            child = subprocess.Popen(*args, **kwargs)
            children.append(child)
            return child

        with tempfile.TemporaryDirectory() as root:
            remote.update(
                ROOT=root,
                DOCKER=None,
                TARGET="127.0.0.1",
                check_bind=lambda: None,
                subprocess=types.SimpleNamespace(
                    Popen=spawn,
                    check_call=subprocess.check_call,
                    DEVNULL=subprocess.DEVNULL,
                ),
            )
            run = remote["run"]
            old = os.umask(0o022)
            try:
                result = run("api", PROJECT, digest, body)
                self.assertEqual(result["kind"], "api")
                verified = run("verify", PROJECT, digest, b"")
                self.assertNotIn("apiToken", verified)
                listing = run("inventory", PROJECT, digest, b"")["items"][0]
                self.assertEqual(listing["url"], result["url"])
                self.assertNotIn("apiToken", listing)
                with self.assertRaisesRegex(remote["Problem"], "fetch"):
                    run("fetch", PROJECT, digest, b"")
                port = int(result["url"].rstrip("/").split(":")[-1])
                for token, status in (("", 401), (result["apiToken"], 201)):
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                    try:
                        conn.request(
                            "POST",
                            "/api/tasks",
                            body=b'{"title":"test"}',
                            headers={
                                "Content-Type": "application/json",
                                "Authorization": "Bearer " + token,
                            },
                        )
                        self.assertEqual(conn.getresponse().status, status)
                    finally:
                        conn.close()
                fresh = run("publish", PROJECT, digest, b"")
                self.assertNotEqual(result["apiToken"], fresh["apiToken"])
            finally:
                os.umask(old)
                run("uninstall", PROJECT, digest, b"")
                for child in children:
                    child.wait(timeout=5)
            self.assertEqual(os.listdir(root), [])


if __name__ == "__main__":
    unittest.main()
