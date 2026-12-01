"""Claude's replies travel back into the tool loop unchanged. Rebuilding them
from the tool calls alone dropped the thinking blocks Anthropic requires back,
which is why thinking was off for every turn.

Run directly: python tests/test_model_messages.py
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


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

    def test_a_call_without_a_raw_reply_is_still_rebuilt(self) -> None:
        from helpers import model

        converted = model._to_anthropic_messages([
            {"role": "user", "content": "x"},
            {"role": "tool_call", "id": "t1", "name": "weather", "args": {}},
            {"role": "tool_result", "id": "t1", "name": "weather", "content": "ok"},
        ])
        self.assertEqual(converted[1]["content"][0]["type"], "tool_use")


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

    def test_pure_generation_thinks_unless_it_is_a_quick_background_call(self) -> None:
        from helpers import model

        self.assertEqual(model._anthropic_options(False), {"thinking": {"type": "adaptive"}})
        self.assertEqual(model._anthropic_options(False, quick=True), {"output_config": {"effort": "low"}})
        self.assertIsNone(model._ollama_think(False, quick=True))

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

    def test_a_normal_reply_is_untouched_and_joins_every_text_block(self) -> None:
        from helpers import model

        message = _message("end_turn", {"type": "text", "text": "One. "}, {"type": "text", "text": "Two."})
        self.assertEqual(model.get_text_from_response(message), "One. Two.")


if __name__ == "__main__":
    sys.exit(0 if unittest.main(exit=False).result.wasSuccessful() else 1)
