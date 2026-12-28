"""With every feature on, the model has to be sent the tool a request needs.

The cases are everyday phrases and the feature each is about, matched by words
alone (the way it works without the optional memory model). Lower MISSABLE when
the picker gets better; scripts/eval_tools.py asks the real model.
"""
import json
import os
import unittest
from unittest import mock

from tests import job_stubs

_CASES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tool_choice_cases.json")
MISSABLE = 2
MISSABLE_ON_PANEL = 2


class _Everything(unittest.TestCase):
    def setUp(self) -> None:
        from helpers.core.registry import ServiceRegistry

        self.jobs, self.modules = job_stubs.load()
        for patcher in (
            mock.patch.object(ServiceRegistry, "_jobs", self.jobs),
            mock.patch.object(ServiceRegistry, "_job_modules", self.modules),
            mock.patch("helpers.memory.semantic.ready", return_value=False),
            mock.patch("helpers.memory.semantic.warm"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)


class TestToolChoice(_Everything):
    def test_the_needed_feature_is_sent(self) -> None:
        from helpers.ai import toolset

        with open(_CASES, encoding="utf-8") as handle:
            cases = json.load(handle)
        # A phrase about a feature this edition lacks has nothing to be matched to.
        absent = len(cases)
        cases = [case for case in cases if case["feature"] in set(self.modules.values())]
        absent -= len(cases)
        missed = [
            f"{case['say']!r} needs {case['feature']}"
            for case in cases
            if case["feature"] not in {self.modules[name] for name in toolset.pick(case["say"])}
        ]
        allowed = MISSABLE if absent == 0 else MISSABLE_ON_PANEL
        self.assertLessEqual(len(missed), allowed, "\n".join(missed))


class TestAskingForAFeature(_Everything):
    def test_a_missed_feature_is_fetched_and_its_job_runs(self) -> None:
        from helpers.ai import agent, turn

        picked = {"use_feature": self.jobs["use_feature"]}
        self.assertNotIn("play_songs", picked)
        steps = iter([
            ("", [{"id": "1", "name": "use_feature", "args": {"feature": "Spotify"}}]),
            ("", [{"id": "2", "name": "play_songs", "args": {}}]),
            ("Playing.", []),
        ])
        sent = []

        def step(**kwargs):
            sent.append([f.__name__ for f in kwargs["available_tools"]])
            return next(steps)

        from helpers.ai import toolset

        self.jobs["use_feature"] = picked["use_feature"] = lambda feature: toolset.load_feature(feature)
        picked["use_feature"].__name__ = "use_feature"
        with mock.patch("helpers.ai.model.stream_agent_step", side_effect=step):
            result = agent.run_agent(
                client=None, user_input="music please", available_jobs=picked,
                system_instructions="", on_text=lambda _c: None, isolated=True,
                max_steps=2, more_jobs=turn._more_jobs, more_steps=turn._more_steps,
            )
        self.assertIn("play_songs", sent[1])
        # What was already sent stays first, so it stays cached.
        self.assertEqual(sent[1][0], "use_feature")
        self.assertEqual([c["name"] for c in result.calls], ["use_feature", "play_songs"])
        self.assertEqual(result.text, "Playing.")

    def test_the_other_provider_comes_along(self) -> None:
        from helpers.ai import toolset

        added = toolset.loaded(toolset.load_feature("Gmail"))
        self.assertIn("find_emails", added)
        self.assertIn("find_outlook_emails", added)

    def test_a_name_that_matches_nothing_lists_what_there_is(self) -> None:
        from helpers.ai import toolset

        out = toolset.load_feature("zzz")
        self.assertIn("Spotify", out)
        self.assertEqual(toolset.loaded(out), {})

    def test_it_is_not_offered_when_everything_is_sent(self) -> None:
        from helpers.ai import toolset

        with mock.patch.object(toolset, "_SELECT_ABOVE", 1000):
            self.assertNotIn("use_feature", toolset.pick("hello"))

    def test_the_tools_every_turn_gets_come_first(self) -> None:
        from helpers.ai import toolset

        for say in ("play some music", "any new email"):
            names = list(toolset.pick(say))
            stable = toolset.stable_prefix(names)
            self.assertEqual(
                names[:stable], [n for n in names if self.modules[n] in toolset._ALWAYS])
        self.assertEqual(
            list(toolset.pick("play some music"))[:stable], list(toolset.pick("any new email"))[:stable])


class TestCacheBreakpoints(_Everything):
    def test_claude_gets_at_most_four_and_the_history_is_one(self) -> None:
        from helpers.ai import model

        tools = [{"name": name, "description": "x" * 1200} for name in
                 ("get_datetime", "recall", "play_songs", "find_emails")]
        cached = model._cached_tools(tools)
        self.assertEqual([bool(t.get("cache_control")) for t in cached], [False, True, False, True])
        self.assertFalse(any("cache_control" in t for t in tools), "the schema cache was edited")

        for content in ("hello", [{"type": "tool_result", "tool_use_id": "1", "content": "ok"}]):
            messages = [{"role": "user", "content": content}]
            sent = model._cache_last_message(messages)
            self.assertIn("cache_control", sent[-1]["content"][-1])
            self.assertEqual(messages, [{"role": "user", "content": content}], "the original was edited")
        self.assertEqual(model._cache_last_message([]), [])
