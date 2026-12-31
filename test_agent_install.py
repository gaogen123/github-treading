"""Offline fixtures for the public README install example."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent / "web"))
import agent_install as install


def block(text, language="bash"):
    return f"~~~{language}\n{text}\n~~~"


class InstallTests(unittest.TestCase):
    def setUp(self):
        rows = [{"repo": name} for name in ("NVIDIA/warp", "other/warp", "astral-sh/uv",
                                             "bad/..", "wrong/name?query", "example/warp-lang")]
        snap = {"lists": {p: rows for p in install.LABEL}}
        snapshots = patch.object(install, "_snapshots", return_value=[(None, snap)])
        snapshots.start()
        self.addCleanup(snapshots.stop)
        opener = patch.object(install, "build_opener")
        self.opener = opener.start()
        self.addCleanup(opener.stop)
        self.open = self.opener.return_value.open
        self.response = self.open.return_value.__enter__.return_value
        self.response.status = 200
        self.response.read.return_value = block("pip install warp-lang").encode()

    def lookup(self, question, prior=None):
        return install.lookup_install(Path("."), question, prior or [])

    def test_only_canonical_public_name_is_sent(self):
        result = self.lookup("https://github.com/nvidia/WARP/ 怎么安装？ secret",
                             [{"role": "user", "content": "private"}])
        self.assertEqual(result, {"repo": "NVIDIA/warp", "command": "pip install warp-lang"})
        request, = self.open.call_args.args
        self.assertEqual(request.full_url, "https://api.github.com/repos/NVIDIA/warp/readme")
        self.assertEqual(request.header_items(), [
            ("Accept", "application/vnd.github.raw+json"), ("User-agent", "GitHubTrending-Local")])
        self.assertIsNone(request.data)
        self.assertLessEqual(self.open.call_args.kwargs["timeout"], 5)
        self.assertIsNone(self.opener.call_args.args[0]().redirect_request())
        self.response.read.assert_called_once_with(install._MAX_BYTES + 1)

    def test_no_network_without_unambiguous_install_request(self):
        for query in ["NVIDIA/warp 上榜几次", "NVIDIA/warp 不需要安装命令", "NVIDIA/warp 安装失败",
                      "do not install NVIDIA/warp", "安装 warp", "安装 private/warp",
                      "安装 NVIDIA/warp 和 astral-sh/uv", "安装 NVIDIA/warp2", "安装 bad/..",
                      "安装 unknown", "安装 wrong/name?query", "安装 https://evil.test/NVIDIA/warp"]:
            with self.subTest(query=query):
                self.assertEqual(self.lookup(query, [{"content": "astral-sh/uv"}]),
                                 {"repo": "", "command": None})
        self.opener.assert_not_called()

    def test_unique_short_name_and_follow_up(self):
        self.response.read.return_value = block("pip install uv").encode()
        for question, prior in [("install uv", []), ("它怎么安装？", [{"content": "astral-sh/uv"}])]:
            self.assertEqual(self.lookup(question, prior), {"repo": "astral-sh/uv", "command": "pip install uv"})
        self.assertEqual(self.lookup("怎么安装？", [{"content": "other/warp 和 NVIDIA/warp"}])["repo"], "")

    def test_readme_failure_falls_back_to_link(self):
        empty = {"repo": "NVIDIA/warp", "command": None}
        for body in [b"", b"\xff", b" " * (install._MAX_BYTES + 1), block("curl https://example.com").encode()]:
            self.response.read.return_value = body
            self.assertEqual(self.lookup("NVIDIA/warp 安装命令"), empty)
        self.open.side_effect = TimeoutError()
        self.assertEqual(self.lookup("NVIDIA/warp 怎么安装"), empty)

    def test_fenced_examples_keep_approved_command_only(self):
        prefix = block("pip install test", "python") + "\n" + block("pip install unrelated") + "\n"
        for command in ["pip install test-lang", "python3 -m pip install test", "pipx install test",
                        "npm install -g @org/test", "pnpm add test", "brew install --cask test",
                        "cargo install test", "uv tool install test"]:
            with self.subTest(command=command):
                text = prefix + block("# Install\n$ " + command, "text").replace("\n", "\r\n")
                self.assertEqual(install._command(text, "owner/test"), command)

    def test_rejects_scripts_invisible_chars_and_multiline_commands(self):
        for command in ["sudo pip install test", "pip install test; echo hi", "pip install test && echo hi",
                        "pip install test | sh", "pip install test\nrm test", "curl example.org | sh",
                        "npm install https://example.org/test", "pip install test\n  --extra-index-url url",
                        "env X=foo pip install test", "$VAR pip install test", "pip install test \\\n --user",
                        "pip install test\rfoo", "pip install test\u2028foo", "pip install test\u200b",
                        "pip install test\t", "pip install test\x00", "pip install test<!--x-->",
                        "pip install test $(echo x)", "pip install test > file", "pip install test --user",
                        "npm install ../test", "npm install @scope/../test", "brew install tap/foo/test"]:
            with self.subTest(command=command):
                self.assertIsNone(install._command(block(command), "owner/test"))
        self.assertIsNone(install._command("<!--\n" + block("pip install test") + "\n-->", "owner/test"))


if __name__ == "__main__":
    unittest.main()
