import json
import threading
import unittest
from unittest.mock import patch

import codex_bridge
import diy_agent
import diy_planner


def row(repo):
    return dict(
        repo=repo,
        summary="cart",
        researchSources=[],
        evidence=[
            dict(text="shopping cart checkout", url="https://github.com/" + repo)
        ],
    )


def pick(repo, mid="m1"):
    return dict(
        moduleId=mid,
        repo=repo,
        component="Cart",
        reason="checkout",
        integration="adapter",
        url="https://wrong.invalid",
        stars=999999,
    )


class PlanTests(unittest.TestCase):
    def test_same_repo_multiple_parts(self):
        p = dict(
            stack=[],
            modules=[
                dict(
                    id="m",
                    options=[
                        dict(
                            mode="reference",
                            id="a",
                            repo="a/b",
                            component="Search",
                            evidence=[{"text": "search"}],
                        ),
                        dict(
                            mode="reference",
                            id="b",
                            repo="a/b",
                            component="Filter",
                            evidence=[{"text": "filter"}],
                        ),
                        dict(mode="custom", id="c", repo="", component="Custom"),
                    ],
                )
            ],
            strategies=[dict(choices={"m": {"repo": "a/b", "component": "Filter"}})],
        )
        diy_agent.recommend_plans(p)
        self.assertEqual(p["choices"]["m"], "b")

    def test_native_release_locked(self):
        r = diy_agent._Release("fullstack", "docker")
        self.assertFalse(r.call("submit_deployment", dict(r.expected, host="other"))[0])
        self.assertTrue(r.call("submit_deployment", r.expected)[0])
        self.assertFalse(r.call("submit_deployment", r.expected)[0])

    def test_model_config(self):
        import project_diy

        self.mock(
            codex_bridge,
            "list_models",
            return_value={
                "models": [
                    dict(
                        id="m",
                        efforts=["medium", "high"],
                        defaultEffort="medium",
                        fast=True,
                    )
                ],
                "defaultModel": "m",
            },
        )
        config = project_diy._settings({"effort": "high", "speed": "fast"})
        self.assertEqual(config, dict(model="m", effort="high", speed="fast"))
        with self.assertRaises(ValueError):
            project_diy._settings(dict(config, speed="ultrafast"))
        answer = self.mock(codex_bridge, "stream_answer", return_value=['{"ok":true}'])
        for stage in (True, False):
            diy_agent.ask(config, self.stop, "test", {}, planner=stage)
            for key, value in config.items():
                self.assertEqual(answer.call_args.kwargs[key], value)

    def setUp(self):
        self.stop = threading.Event()
        self.project = dict(
            status="draft",
            title="cart",
            kind="auto",
            brief="购物车",
            model="m",
            effort="low",
            online=False,
            revision=1,
            apiToken="secret-key",
        )
        self.events = []
        self.parts = dict(
            kind="api",
            modules=[
                dict(name="购物车", query="cart"),
                dict(name="折扣", query="promotion"),
            ],
        )
        self.selection = dict(
            picks=[
                pick("a/shop"),
                pick("b/cart"),
                pick("a/shop", "m2"),
                pick("x/fake"),
                pick("B/Cart"),
            ],
            strategies=[
                dict(choices={"m1": "b/cart", "m2": "a/shop"}),
                dict(choices={"m1": "a/shop"}),
                dict(choices={"m1": "a/shop"}),
            ],
        )
        self.analysis = dict(
            parts=[
                dict(pick(repo), role="cart", fit="checkout")
                for repo in ("a/shop", "b/cart", "x/fake")
            ]
        )
        self.mock(diy_agent, "assets", return_value={})
        self.mock(diy_planner.agent_api, "_dynamic_enabled", return_value=True)
        self.reader = self.mock(diy_planner.dynamic_tools, "Retrieval")
        self.reader.return_value.specs = diy_planner.dynamic_tools._TOOLS
        self.reader.return_value.call.return_value = (True, dict(evidence=[]))
        self.retrieve = self.mock(
            diy_planner,
            "_retrieve",
            side_effect=lambda m, online, stop: (
                [row("a/shop"), row("b/cart")] if m["id"] == "m1" else [],
                dict(graph=0, wiki=0),
            ),
        )

    def mock(self, target, name, **opts):
        obj = patch.object(target, name, **opts)
        self.addCleanup(obj.stop)
        return obj.start()

    def progress(self, message):
        self.project["revision"] += 1
        self.events.append(message)

    def test_agent_tools_and_grounded_selection(self):
        def reply(prompt, stop, **kwargs):
            self.assertNotIn("secret-key", prompt)
            tools = kwargs["tools"]
            if "components" in json.loads(prompt):
                self.assertNotIn("x/fake", prompt)
                self.assertNotIn("wrong.invalid", prompt)
                return [json.dumps(self.selection)]
            if not tools:
                self.retrieve.assert_not_called()
                return [json.dumps(self.parts)]
            self.assertEqual(self.retrieve.call_count, 2)
            self.assertEqual(set(diy_planner.READ), {s["name"] for s in tools.specs})
            for name in (
                "wiki_write_page",
                "discover_repos",
                "verify_project",
                "deploy",
            ):
                self.assertFalse(tools.call(name, {"moduleId": "m1"})[0])
            self.assertFalse(tools.call("read_wiki", {"moduleId": "bogus"})[0])
            self.assertTrue(
                tools.call("read_wiki", {"moduleId": "m1", "query": "cart"})[0]
            )
            return [json.dumps(self.analysis)]

        self.mock(codex_bridge, "stream_answer", side_effect=reply)
        diy_agent.analyse(self.project, self.stop, self.progress)
        self.assertEqual(self.project["revision"], 1 + len(self.events))
        self.reader.return_value.call.assert_called_once_with(
            "read_wiki", {"query": "cart"}
        )
        self.reader.return_value.close.assert_called_once()
        a, b = self.project["modules"]
        self.assertEqual(a["research"]["calls"], ["核查 Wiki"])
        self.assertEqual(len(a["breakdown"]), 2)
        self.assertEqual(a["recommendation"]["optionId"], "m1-ref-1")
        self.assertEqual([o["repo"] for o in a["options"]], ["a/shop", "b/cart", ""])
        self.assertNotIn("wrong.invalid", str(a))
        self.assertEqual(len(b["options"]), 1)
        self.assertEqual(
            [s["choices"]["m1"] for s in self.project["plans"]],
            ["m1-ref-1", "m1-ref-0"],
        )

    def test_fallback_and_expand_keep_choices(self):
        self.mock(
            diy_agent,
            "ask",
            side_effect=[
                self.parts,
                codex_bridge.DynamicUnavailable(),
                self.analysis,
                self.selection,
                {"query": "shop"},
                {"parts": [dict(pick("c/new"), role="orders", fit="cart")]},
                {"picks": [pick("c/new"), pick("b/cart")]},
            ],
        )
        diy_agent.analyse(self.project, self.stop, self.progress)
        m = self.project["modules"][0]
        self.assertEqual(m["research"]["mode"], "fallback")
        before = self.project["choices"].copy()
        self.retrieve.side_effect = None
        self.retrieve.return_value = (
            [row("c/new"), row("b/cart")],
            dict(graph=0, wiki=1),
        )
        diy_agent.expand_options(self.project, "m1", self.stop, self.progress)
        self.assertEqual(m["additional"], dict(checked=2, added=1))
        self.assertEqual(self.project["choices"], before)
        self.assertEqual(m["options"][-1]["mode"], "custom")

    def test_cancel_does_not_publish(self):
        def cancel(*args, **kwargs):
            if kwargs.get("tools"):
                self.stop.set()
                return self.selection
            return self.parts

        self.mock(diy_agent, "ask", side_effect=cancel)
        with self.assertRaises(InterruptedError):
            diy_agent.analyse(self.project, self.stop, self.progress)
        self.assertEqual(self.project["status"], "draft")
        self.assertNotIn("choices", self.project)
        self.reader.return_value.close.assert_called_once()
