import hashlib
import io
import json
import threading
import unittest
import zipfile
from unittest.mock import patch

import diy_agent as ag
import project_diy as api


class ProjectDIYTests(unittest.TestCase):
    def test_expand_modules_preserves_choices_and_filters(self):
        p = self.prepare()
        p["features"] = {"m1-lib": ["排序"]}
        original = json.dumps(p, ensure_ascii=False)
        response = {
            "modules": [
                {"name": "拖拽模块"},
                {"name": "通知"},
                {"name": "通知"},
                {"name": "归档"},
            ]
        }

        def select(project, modules, *args):
            self.assertEqual([m["name"] for m in modules], ["通知", "归档"])
            part = {"repo": "demo/notify", "component": "收件箱"}
            modules[0]["breakdown"] = [part]
            rows = {
                "m3": {
                    "demo/notify": {
                        "repo": "demo/notify",
                        "evidence": [
                            {
                                "text": "inbox notifications",
                                "url": "https://github.com/demo/notify",
                            }
                        ],
                    }
                },
                "m4": {},
            }
            result = {
                "picks": [
                    dict(part, moduleId="m3", reason="接收通知", integration="事件")
                ]
            }
            return result, rows, {"m3": {}, "m4": {}}

        with (
            patch.object(ag, "assets", return_value={}),
            patch.object(ag, "ask", return_value=response),
            patch.object(ag.diy_planner, "select", side_effect=select),
        ):
            ag.expand_modules(p, threading.Event(), lambda _: None)
        self.assertEqual(p.pop("moduleExpansion"), {"checked": 2, "added": 1})
        new = p["modules"].pop()
        self.assertTrue(new["suggested"])
        self.assertEqual(new["suggestionReason"], "接收通知")
        self.assertEqual(json.dumps(p, ensure_ascii=False), original)

    def test_module_expansion_cancel_and_empty(self):
        p = self.prepare()
        with patch.object(api, "_launch") as launch:
            api._action(p, "expand-modules", {"revision": 1})
            launch.assert_called_once_with(p, "expand-modules")
        stop = threading.Event()
        with patch.object(ag, "ask", return_value={"modules": []}):
            ag.expand_modules(p, stop, lambda _: None)
            self.assertEqual(p["moduleExpansion"], {"checked": 0, "added": 0})
            stop.set()
            with self.assertRaises(InterruptedError):
                ag.expand_modules(p, stop, lambda _: None)

    def test_edit_keeps_id_and_old_deployment(self):
        original = self.prepare(False)
        original["choices"] = {"m1": "m1-own"}
        original.update(
            status="built",
            deployment={"host": "node2"},
            files=[{"path": "app/app.js", "content": "document.title='first'"}],
            plan={},
        )
        edit = {"path": "app/app.js", "before": "first", "after": "second"}
        with (
            patch.object(ag, "assets", return_value={}),
            patch.object(ag, "ask", return_value={"edits": [edit]}),
        ):
            updated, site = api._edit(
                original, {"change": "改一下标题"}, threading.Event(), lambda _: None
            )
        self.assertEqual(updated["id"], original["id"])
        self.assertEqual(updated["deployment"], original["deployment"])
        self.assertNotIn("parentId", updated)
        self.assertNotIn("baseFiles", updated)
        self.assertIn(b"second", site)
        self.assertIn("first", original["files"][0]["content"])
        with self.assertRaises(ValueError):
            ag._apply_edits(original["files"], [{**edit, "path": "../server.py"}])

    def test_api_secrets_stay_out_of_bundle(self):
        from diy_api_runtime import sample

        p = self.prepare(False)
        p.update(
            kind="api", apiToken="test-secret-never-export", choices={"m1": "m1-own"}
        )
        with (
            patch.object(ag, "assets", return_value={}),
            patch.object(ag, "ask", return_value={"spec": sample()}),
        ):
            site = ag.assemble(p, threading.Event(), lambda _: None)
        self.assertEqual(json.loads(site), p["apiSpec"])
        with zipfile.ZipFile(io.BytesIO(ag.diy_bundle.build(p))) as archive:
            self.assertIn("implementation/spec.json", archive.namelist())
            self.assertNotIn("prototype/index.html", archive.namelist())
            for name in archive.namelist():
                self.assertNotIn(b"test-secret-never-export", archive.read(name))

    def test_testapi_rejects_invalid_paths(self):
        p = {
            "kind": "api",
            "deployment": {
                "url": "http://127.0.0.1:99/",
                "expiresAt": "2099-10-10T09:00:00Z",
            },
        }
        with self.assertRaises(ValueError):
            api._test_api(p, "../")

    def prepare(self, candidates=True):
        p = {
            "id": "p",
            "model": "codex",
            "effort": "low",
            "online": True,
            "brief": "任务看板",
            "title": "看板",
        }
        repo = "SortableJS/Sortable"
        lib = {
            "version": "1",
            "repo": repo,
            "api": "Sortable",
            "license": "MIT",
            "name": "sortablejs",
            "file": "app.js",
            "source": "",
            "notice": "license",
        }
        data = [
            {
                "modules": [
                    {"name": "拖拽", "library": repo if candidates else ""},
                    {"name": "工单编号"},
                ]
            },
            {
                "parts": [
                    {
                        "moduleId": "m1",
                        "repo": "x/board",
                        "component": "看板",
                        "role": "任务排序",
                        "fit": "拖拽",
                    }
                ]
            },
            {
                "strategies": [
                    {"choices": {"m1": repo if candidates else "custom"}},
                    {},
                    {},
                ],
                "picks": [
                    {
                        "moduleId": "m1",
                        "repo": "x/board",
                        "component": "看板",
                        "reason": "拖拽",
                        "integration": "移植交互",
                    },
                    {
                        "moduleId": "m2",
                        "repo": "unknown/fake",
                        "component": "不可信项目",
                    },
                ],
            },
        ]
        source = {
            "repo": "x/board",
            "stars": 20,
            "language": "JS",
            "evidence": [{"text": "Drag", "url": "https://github.com/x/board"}],
            "summary": "board",
        }
        with (
            patch.object(ag, "assets", return_value={repo.lower(): lib}),
            patch.object(ag, "ask", side_effect=data),
            patch.object(
                ag.diy_planner.agent_api, "_dynamic_enabled", return_value=False
            ),
            patch.object(
                ag.diy_planner,
                "_retrieve",
                return_value=(
                    [dict(source, researchSources=[])] if candidates else [],
                    dict(graph=0, wiki=0),
                ),
            ),
        ):
            ag.analyse(p, threading.Event(), lambda _: None)
        p.update(revision=1, task="")
        return p

    def test_compare_and_self_build(self):
        p = self.prepare()
        self.assertEqual(len(p["plans"]), 2)
        for plan, expected in zip(p["plans"], ["dependency", "reference"], strict=True):
            choices = ag.selected(p, plan["choices"])
            self.assertEqual([x["mode"] for x in choices], [expected])
            for field in ("advantage", "limitation"):
                self.assertTrue(0 < len(plan[field]) <= 32)
        self.assertNotIn("recommendation", p["modules"][1])
        self.assertIn("未检索", p["modules"][1]["options"][0]["integration"])
        self.assertEqual(ag.selected(p, {"m1": ""}), [])
        with self.assertRaises(ValueError):
            ag.selected(p, {"m2": "m1-lib"})

    def test_unavailable_sources(self):
        p = self.prepare(False)
        self.assertEqual((p["plans"], p["choices"], p["strategy"]), ([], {}, ""))

    @patch.object(api, "_save")
    def test_preset_and_custom(self, _save):
        p = self.prepare()
        api._action(p, "choose", {"revision": 1, "strategy": "2"})
        api._action(p, "choose", {"revision": 1, "choices": {"m1": "m1-lib"}})
        self.assertEqual(p["plans"][1]["choices"]["m1"], "m1-ref-0")
        with self.assertRaises(ValueError):
            api._action(p, "choose", {"revision": 0, "choices": {}})

    def test_assembly(self):
        p = self.prepare(False)
        p["choices"] = {"m1": "m1-own"}
        raw = {
            "prototype": {
                "html": '<h1 onclick="evil()">Hi</h1><script>bad()</script>',
                "css": "body{margin:0}",
                "js": "document.title='OK'",
            },
            "plan": {"overview": "自研看板"},
            "files": [{"path": "../app.py", "content": "unsafe"}],
        }
        with (
            patch.object(ag, "assets", return_value={}),
            patch.object(ag, "ask", return_value=raw),
        ):
            site = ag.assemble(p, threading.Event(), lambda _: None)
        self.assertNotIn(b"bad()", site)
        self.assertNotIn(b"onclick", site)
        self.assertIn(b"connect-src 'none'", site)
        self.assertEqual(hashlib.sha256(site).hexdigest(), p["digest"])
        self.assertEqual(len(p["files"]), 3)
        self.assertEqual(p["plan"]["overview"], "自研看板")

    @patch.object(api, "_save")
    def test_extensions_follow_choice(self, _save):
        p = self.prepare()
        opt = p["modules"][0]["options"][1]
        opt["suggestedFeatures"] = [
            dict(
                name="排序",
                url="https://github.com/x/board",
                reason="拖拽",
                evidence="Drag to sort",
            )
        ]
        settings = dict(revision=1, strategy="2", features={opt["id"]: ["排序"]})
        api._action(p, "choose", settings)
        self.assertEqual(p["features"], settings["features"])
        with self.assertRaises(ValueError):
            api._action(
                p, "choose", dict(revision=1, features={opt["id"]: ["虚构功能"]})
            )
        with (
            patch.object(
                ag, "ask", return_value={"prototype": {"js": "document.title='Test'"}}
            ) as ask,
            patch.object(ag, "assets", return_value={}),
        ):
            ag.assemble(dict(p), threading.Event(), lambda _: None)
            self.assertEqual(
                ask.call_args.args[3]["selected"][0]["selectedExtensions"],
                opt["suggestedFeatures"],
            )
        api._action(p, "choose", dict(revision=1, strategy="1"))
        self.assertEqual(p["features"], {})

    def test_existing_custom_is_not_recommended(self):
        p = self.prepare()
        p.pop("matchVersion")
        p.update(status="built", choices={"m1": "m1-own"})
        p["plans"].append(dict(id="3", choices=p["choices"]))
        ag.refresh_matches(p)
        self.assertEqual(p["choices"], {"m1": "m1-own"})
        self.assertFalse(
            any("m1-own" in plan["choices"].values() for plan in p["plans"])
        )

    def test_refuse_missed_dependency(self):
        with self.assertRaises(ValueError):
            ag.pack(
                "看板",
                {"js": "console.log(0)"},
                [{"name": "sortablejs", "api": "Sortable"}],
            )

    def test_guards(self):
        p = {
            "id": "p",
            "status": "built",
            "task": "",
            "revision": 1,
            "deployment": {"host": "node3"},
        }
        for action in ("deploy", "reset"):
            with self.assertRaises(ValueError):
                api._action(p, action, {"revision": 1})
        del p["deployment"]
        with self.assertRaises(ValueError):
            api._action(p, "deploy", {"revision": 1, "host": "other"})
