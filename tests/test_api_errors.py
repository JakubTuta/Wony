"""What a user sees when the AI service fails: a sentence and a fix, never raw SDK text."""
import unittest
from unittest import mock

from helpers.agent import run_agent
from helpers.errors import explain_api_error
from helpers import edition


class APIConnectionError(Exception):
    """Same name the anthropic SDK gives a network failure."""


class TestExplain(unittest.TestCase):
    def test_the_common_failures_say_what_to_do(self) -> None:
        cases = (
            (RuntimeError("Error code: 401 - {'error': {'type': 'authentication_error'}}"), edition.pick("Settings", "setup configure")),
            (RuntimeError("400 API key not valid. Please pass a valid API key."), edition.pick("Settings", "setup configure")),
            (RuntimeError("Error code: 529 - overloaded_error"), "Try again"),
            (RuntimeError("Failed to connect to Ollama. Please check that Ollama is downloaded"), edition.pick("Ollama app", "Ollama server")),
            (APIConnectionError("Connection error."), "internet"),
        )
        for error, fix in cases:
            with self.subTest(error=str(error)[:40]):
                self.assertIn(fix, explain_api_error(error))

    def test_something_unknown_is_not_made_up(self) -> None:
        self.assertIsNone(explain_api_error(RuntimeError("some new failure")))


class TestAgentLoop(unittest.TestCase):
    def test_a_rejected_key_reaches_the_user_as_advice_not_as_json(self) -> None:
        boom = RuntimeError("Error code: 401 - {'type': 'error', 'error': {'type': 'authentication_error'}}")
        with mock.patch("helpers.model.send_agent_messages", side_effect=boom):
            result = run_agent(object(), "hello", {}, "system", [])
        self.assertIn("did not accept your key", result.text)
        self.assertNotIn("authentication_error", result.text)


if __name__ == "__main__":
    unittest.main()
