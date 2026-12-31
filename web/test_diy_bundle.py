"""Build and inspect local DIY exports without running model-generated code."""
from io import BytesIO
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

import diy_bundle as bundle


def sample():
    return {
        "id": "demo", "title": "我的编辑器", "brief": "欢迎使用", "stack": ["Python"],
        "modules": [{"id":"m1","name":"编辑器","goal":"编写文档"},
                    {"id":"m2","name":"主题"}, {"id":"m3","name":"未选项"}],
        "selected": [
            {"moduleId":"m1","repo":"org/tool","component":"转换器","license":"MIT",
             "mode":"dependency","reason":"支持导入","integration":"接入公开接口",
             "evidence":[{"url":"https://github.com/org/tool#readme","text":"提供格式转换接口"}]},
            {"moduleId":"m2","component":"本地主题","mode":"custom"}],
        "plan": {"overview":"文档工作台","interfaces":["转换接口"],"steps":["增加适配器"],"tests":["检查导入"]},
        "files": [{"path":"src/main.py","content":"raise SystemExit('must not run')\n"},
                  {"path":"package.json","content":'{"name":"demo"}'}],
        "prototype": {"html":"<p>文本</p>", "css":"p{color:blue}", "js":"console.log('demo')"}
    }


class BundleTests(unittest.TestCase):
    def test_sources_paths_and_duplicates(self):
        names = ["../file.py","/x.ts",r"..\x.py","C:/x.py","src/.env.yml","src/./a.js","note.txt:x.txt",
                 "README.md/../code.js","unsafe.cmd","NUL.ts","aux .txt","Com1.py","test/lpt6/ok.ts",
                 "test/com¹/app.py","evil\u202e.js","src//main.js","src. /file.ts","AGENTS.md","bin.dll",
                 "src/CLAUDE.md",".git/config.ts","src/main.ts","Src/Main.ts","src/main.ts/index.ts",
                 "src/app/[slug]/page.tsx","说明.md"]
        found = bundle.clean_files([dict(path=name,content="内容") for name in names])
        self.assertEqual([x["path"] for x in found],["src/main.ts","src/app/[slug]/page.tsx","说明.md"])
        self.assertEqual(bundle.clean_files({}),[])
        self.assertEqual(bundle.clean_files([None,{},dict(path="a.js",content="A\0B")]),[])
        self.assertEqual(bundle.clean_files([dict(path="a.js",content="文"*60000)]),[])
        self.assertEqual(len(bundle.clean_files([dict(path=f"{n}.js",content="X") for n in range(30)])),16)
        self.assertEqual(len(bundle.clean_files([dict(path=f"{n}.js",content="X"*131072) for n in range(10)])),6)

    def test_project_manifest(self):
        project=sample()
        project["token"]="should-not-be-here"
        project["selected"][0].update(private="no",url="https://someone:secret@elsewhere.invalid/")
        project["files"].append(dict(path="../unwanted.py",content="x"))
        archive=bundle.build(project)
        self.assertEqual(bundle.build(project),archive)
        with ZipFile(BytesIO(archive)) as zip:
            self.assertIsNone(zip.testzip())
            manifest=json.loads(zip.read("project.json"))
            self.assertEqual(manifest["title"],"我的编辑器")
            self.assertEqual(len(manifest["selected"]),2)
            self.assertNotIn("token",manifest)
            self.assertNotIn("private",manifest["selected"][0])
            self.assertNotIn("未选项",zip.read("README.md").decode())
            self.assertEqual(manifest["selected"][0]["url"],"https://github.com/org/tool")
            self.assertIn("转换接口",zip.read("docs/PLAN.md").decode())
            self.assertIn("提供格式转换接口",zip.read("docs/SOURCES.md").decode())
            self.assertEqual(zip.read("prototype/app.js").decode(),project["prototype"]["js"])
            self.assertNotIn("unwanted",",".join(zip.namelist()))
            for name in manifest["files"]:
                self.assertIn(name,zip.namelist())

    def test_static_checker(self):
        # The implementation raises immediately if imported; the checker must only parse it.
        with tempfile.TemporaryDirectory() as tmp, ZipFile(BytesIO(bundle.build(sample()))) as zip:
            zip.extractall(tmp)
            def check():
                return subprocess.run([sys.executable,"-I","-S","-X","utf8","verify.py"],
                                      cwd=tmp,capture_output=True,encoding="utf-8",timeout=12)
            self.assertEqual(check().returncode,0)
            Path(tmp,"implementation/src/main.py").write_text("def 123(",encoding="utf-8")
            result=check()
            self.assertEqual(result.returncode,1)
            self.assertIn("SyntaxError",result.stdout)

    def test_trusted_site_and_notices(self):
        site = '<!DOCTYPE html>\n<meta charset="utf-8">正文\n'
        notices = '第三方许可\n\nCopyright attribution\r\n'
        project = dict(sample(),site=site,notices=notices)
        with ZipFile(BytesIO(bundle.build(project))) as archive:
            self.assertEqual(archive.read("prototype/index.html"),site.encode())
            self.assertNotIn("prototype/app.js",archive.namelist())
            self.assertNotIn("prototype/style.css",archive.namelist())
            self.assertEqual(archive.read("THIRD_PARTY_NOTICES.txt"),notices.encode())
            readme=archive.read("README.md").decode()
            self.assertIn("THIRD_PARTY_NOTICES.txt",readme)
            self.assertNotIn("app.js",readme)

    def test_invalid_selection_and_optional_files(self):
        project=sample()
        del project["files"],project["prototype"]
        with ZipFile(BytesIO(bundle.build(project))) as archive:
            self.assertFalse(any(p.startswith(("prototype/","implementation/")) for p in archive.namelist()))
        item=project["selected"][0]
        for choices in ([],[item,item],[dict(item,moduleId="missing")],[dict(item,repo="../bad")],
                        [dict(item,mode="not-a-type")]):
            with self.assertRaises(ValueError):
                bundle.build(dict(project,selected=choices))

    def test_restrict_markup(self):
        project=sample()
        project["title"]='</title><script>danger()</script>'
        project["prototype"]["html"] = """<html><head><title>original</title>
        <meta http-equiv="refresh" content="0;url=https://remote.invalid"></head><body>
        <script>danger()</script><iframe src="https://remote.invalid"></iframe>
        <img onerror='danger()' src='https://remote.invalid'><a href='javascript:danger()'>go</a>
        <p>Visible &amp; clear</p></body></html>"""
        project["selected"][0]["evidence"]=[dict(url="javascript:danger()",text='![x](https://remote.invalid)')]
        with ZipFile(BytesIO(bundle.build(project))) as archive:
            text=archive.read("prototype/index.html").decode()
            self.assertEqual(text.count("<script"),1)
            self.assertIn("Visible &amp; clear",text)
            self.assertIn("connect-src 'none'",text)
            for t in ("remote.invalid","original","onerror","<iframe","javascript:","refresh"):
                self.assertNotIn(t,text)
            doc=archive.read("docs/SOURCES.md").decode()
            self.assertNotIn("![x]",doc)
            self.assertNotIn("javascript:",doc)
