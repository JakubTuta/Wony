"""Claude's replies go back into the tool loop unchanged: Anthropic requires the
thinking blocks, which rebuilding from the tool calls would drop.
"""
import unittest
from unittest import mock

import anthropic


def _reply():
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
        from helpers.ai import model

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
        from helpers.ai import model

        self.assertEqual(model._anthropic_options(True, think=False), {"output_config": {"effort": "low"}})
        self.assertEqual(model._anthropic_options(True, think=True), {"thinking": {"type": "adaptive"}})

    def test_a_rate_limit_does_not_turn_thinking_on_for_good(self) -> None:
        """A passing error such as a 429 must not mark the model as unable to turn
        thinking off."""
        from helpers.ai import model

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
        from helpers.ai import model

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
        from helpers.ai import model

        self.assertEqual(model.get_text_from_response(_message("refusal")), "I can't help with that one.")


class TestOnlyARejectedSettingIsRetried(unittest.TestCase):
    class Refused(Exception):
        def __init__(self, status: int, message: str) -> None:
            super().__init__(message)
            self.status_code = status

    def _calls(self, error: Exception) -> int:
        from helpers.ai import model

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


class TestOllamaThinking(unittest.TestCase):
    def _client(self, **chat: object) -> mock.Mock:
        import ollama

        client = mock.Mock(spec=ollama.Client)
        client.chat = mock.Mock(**chat)
        return client

    def test_an_agent_turn_says_not_to_think(self) -> None:
        from helpers.ai import model

        def tool() -> None:
            """Do it."""

        chunk = mock.Mock(message=mock.Mock(content="ok", tool_calls=None))
        with mock.patch.object(model, "_require_ollama_model", return_value="qwen3.5:4b"), \
                mock.patch.object(model, "_note_usage"):
            for send, reply in ((model.send_agent_messages, chunk), (model.stream_agent_step, [chunk])):
                client = self._client(return_value=reply)
                send(client, [{"role": "user", "content": "hi"}], available_tools=[tool])
                self.assertIs(client.chat.call_args.kwargs["think"], False)

    def test_a_streaming_model_that_cannot_think_is_asked_without_it(self) -> None:
        from helpers.ai import model

        def refused() -> object:
            raise RuntimeError('"llama3.1" does not support thinking')
            yield

        client = self._client(side_effect=[refused(), iter(["ok"])])
        reply = model._ollama_chat(client, think=True, model="llama3.1", messages=[], stream=True)
        self.assertEqual(list(reply), ["ok"])
        self.assertNotIn("think", client.chat.call_args.kwargs)


class TestOllamaContext(unittest.TestCase):
    def test_the_window_fits_the_prompt_and_never_shrinks(self) -> None:
        from helpers.ai import model

        with mock.patch.object(model, "_ollama_context", model._OLLAMA_CONTEXT_STEPS[0]):
            small = [{"role": "user", "content": "hi"}]
            long = [{"role": "system", "content": "x" * 30000}]
            self.assertEqual(model._ollama_options(small), {"num_ctx": 8192})
            self.assertEqual(model._ollama_options(long), {"num_ctx": 16384})
            self.assertEqual(model._ollama_options(small), {"num_ctx": 16384})
