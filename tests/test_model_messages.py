"""Claude's replies travel back into the tool loop unchanged. Rebuilding them
from the tool calls alone dropped the thinking blocks Anthropic requires back,
which is why thinking was off for every turn.

Run directly: python tests/test_model_messages.py
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import anthropic  # noqa: E402


def _reply():
    import anthropic

    return anthropic.types.Message.model_validate({
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "claude-haiku-4-5",
        "stop_reason": "tool_use",
        "stop_sequence": None,
        "usage": {"input_tokens": 1, "output_tokens": 1},
        "content": [
            {"type": "thinking", "thinking": "Need the weather first.", "signature": "sig"},
            {"type": "tool_use", "id": "toolu_1", "name": "weather", "input": {"city": "Oslo"}},
        ],
    })


class TestRawRepliesReplay(unittest.TestCase):
    def test_the_thinking_block_goes_back_with_the_call(self) -> None:
        from helpers import model

        calls = model._anthropic_tool_calls(_reply())
        self.assertEqual(calls[0]["name"], "weather")

        neutral = [
            {"role": "user", "content": "weather?"},
            {"role": "tool_call", **calls[0]},
            {"role": "tool_result", "id": "toolu_1", "name": "weather", "content": "Sunny."},
        ]
        converted = model._to_anthropic_messages(neutral)
        assistant = converted[1]["content"]
        self.assertEqual([block.type for block in assistant], ["thinking", "tool_use"])
        self.assertEqual(converted[2]["content"][0]["tool_use_id"], "toolu_1")


def _message(stop_reason: str, *blocks: dict):
    import anthropic

    return anthropic.types.Message.model_validate({
        "id": "msg_2",
        "type": "message",
        "role": "assistant",
        "model": "claude-haiku-5-5",
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {"input_tokens": 1, "output_tokens": 1},
        "content": list(blocks),
    })


class TestThinkingChoice(unittest.TestCase):
    def test_spoken_turns_ask_for_low_effort_typed_ones_think(self) -> None:
        """Haiku 5.5 thinks whenever `thinking` is left out, so a spoken turn
        that sent nothing paid for thinking before its first word."""
        from helpers import model

        self.assertEqual(model._anthropic_options(True, think=False), {"output_config": {"effort": "low"}})
        self.assertEqual(model._anthropic_options(True, think=True), {"thinking": {"type": "adaptive"}})

    def test_a_rate_limit_does_not_turn_thinking_on_for_good(self) -> None:
        """Any Gemini error used to mark the model as unable to turn thinking
        off, so one 429 made every later spoken turn think."""
        from helpers import model

        class Rejected(Exception):
            def __init__(self, code: int, text: str) -> None:
                super().__init__(text)
                self.code = code

        self.assertTrue(model._rejects_thinking(Rejected(400, "Thinking budget 0 is invalid for this model")))
        self.assertFalse(model._rejects_thinking(Rejected(429, "Resource exhausted: thinking quota")))
        self.assertFalse(model._rejects_thinking(Rejected(400, "Image is too large")))
        self.assertFalse(model._rejects_thinking(TimeoutError("timed out")))


class TestEarlyEndings(unittest.TestCase):
    def test_a_cut_off_reply_says_so_and_runs_no_half_written_call(self) -> None:
        from helpers import model

        message = _message(
            "max_tokens",
            {"type": "text", "text": "Here is the plan"},
            {"type": "tool_use", "id": "t1", "name": "note", "input": {"text": "half"}},
        )
        self.assertEqual(model._anthropic_tool_calls(message), [])
        self.assertEqual(
            model.get_text_from_response(message), "Here is the plan That answer got cut off."
        )

    def test_a_refusal_with_no_text_still_gets_a_sentence(self) -> None:
        from helpers import model

        self.assertEqual(model.get_text_from_response(_message("refusal")), "I can't help with that one.")


class TestOnlyARejectedSettingIsRetried(unittest.TestCase):
    class Refused(Exception):
        def __init__(self, status: int, message: str) -> None:
            super().__init__(message)
            self.status_code = status

    def _calls(self, error: Exception) -> int:
        from helpers import model

        client = mock.Mock(spec=anthropic.Anthropic)
        client.messages = mock.Mock()
        client.messages.create.side_effect = error
        with mock.patch.object(model, "_get_anthropic_model", return_value="claude-haiku-5-5"), \
                self.assertRaises(type(error)):
            model.send_message(client, "hi")
        return client.messages.create.call_count

    def test_a_timeout_a_bad_key_and_a_rate_limit_are_sent_once(self) -> None:
        self.assertEqual(self._calls(TimeoutError("timed out")), 1)
        self.assertEqual(self._calls(self.Refused(401, "invalid x-api-key")), 1)
        self.assertEqual(self._calls(self.Refused(429, "rate limit")), 1)

    def test_a_model_that_refuses_the_setting_is_asked_without_it(self) -> None:
        self.assertEqual(self._calls(self.Refused(400, "output_config.effort is not supported")), 2)


class TestOllamaContext(unittest.TestCase):
    def test_the_window_fits_the_prompt_and_never_shrinks(self) -> None:
        from helpers import model

        with mock.patch.object(model, "_ollama_context", model._OLLAMA_CONTEXT_STEPS[0]):
            small = [{"role": "user", "content": "hi"}]
            long = [{"role": "system", "content": "x" * 30000}]
            self.assertEqual(model._ollama_options(small), {"num_ctx": 8192})
            self.assertEqual(model._ollama_options(long), {"num_ctx": 16384})
            self.assertEqual(model._ollama_options(small), {"num_ctx": 16384})


if __name__ == "__main__":
    sys.exit(0 if unittest.main(exit=False).result.wasSuccessful() else 1)
