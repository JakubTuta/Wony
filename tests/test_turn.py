"""The one path a turn takes, whoever started it."""
import threading
import time
import unittest
from unittest import mock


class TestOneTurnPath(unittest.TestCase):
    """Web and voice turns share one implementation."""

    def test_both_entry_points_go_through_run_turn(self) -> None:
        import inspect

        from helpers.web import web_app
        from modules.employer import Employer

        self.assertIn("run_turn", inspect.getsource(Employer.job_on_command))
        self.assertIn("run_turn", inspect.getsource(web_app.build_app))

    def test_the_ledger_starts_empty_on_every_turn(self) -> None:
        """The tool-outcome ledger outlives a turn on its thread, so every turn resets
        it."""
        from helpers.ai.turn import run_turn
        from helpers.core import decorators

        decorators.record_tool_outcome("stale", quiet=True, ok=True)
        self.assertTrue(decorators.turn_is_quiet_success())

        seen = {}

        def _fake_agent(**kwargs):
            from helpers.ai.agent import AgentResult

            seen["ledger"] = list(decorators._outcomes())
            return AgentResult(text="hi", calls=[])

        with mock.patch("helpers.ai.agent.run_agent", _fake_agent), \
                mock.patch("helpers.system.bootstrap.get_ai_client", return_value=None), \
                mock.patch("modules.ai.build_agent_system_prompt", return_value=""), \
                mock.patch("helpers.memory.conversation.Conversation.get_messages", return_value=[]):
            result = run_turn("anything")

        self.assertEqual(result.text, "hi")
        self.assertEqual(seen["ledger"], [])

    def test_a_failed_turn_comes_back_as_a_sentence(self) -> None:
        """run_turn never raises: a caller that only wants something to show
        the user must not have to catch."""
        from helpers.ai.turn import run_turn

        with mock.patch("helpers.ai.agent.run_agent", side_effect=RuntimeError("boom")), \
                mock.patch("helpers.system.bootstrap.get_ai_client", return_value=None), \
                mock.patch("modules.ai.build_agent_system_prompt", return_value=""), \
                mock.patch("helpers.core.diagnostics.add"), \
                mock.patch("helpers.memory.conversation.Conversation.get_messages", return_value=[]):
            result = run_turn("anything")

        self.assertTrue(result.error)
        self.assertIn("boom", result.text)
        self.assertEqual(result.calls, [])


class TestStopWhileQueued(unittest.TestCase):
    def test_a_turn_waiting_for_another_is_stopped_too(self) -> None:
        from helpers.ai.turn import run_turn
        from helpers.core import events
        from helpers.core.decorators import agent_lock

        results = []
        with mock.patch("helpers.ai.agent.run_agent") as model:
            with agent_lock:
                waiting = threading.Thread(target=lambda: results.append(run_turn("hello")))
                waiting.start()
                time.sleep(0.5)
                events.request_cancel()
            waiting.join(10)
        events.clear_cancel()

        self.assertEqual(results[0].text, "Stopped.")
        model.assert_not_called()
