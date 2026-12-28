"""Claude and Gemini always run their fastest model, never merely the newest or the
alphabetically last, which could be slow, a preview or TTS-only.
"""
import os
import types
import unittest
from unittest import mock


def _gemini(name: str, chat: bool = True):
    return types.SimpleNamespace(
        name=f"models/{name}", supported_actions=["generateContent"] if chat else ["embedContent"]
    )


def _claude(model_id: str, created: str):
    return types.SimpleNamespace(id=model_id, created_at=created)


class TestPickFlash(unittest.TestCase):
    def test_newest_stable_flash_wins_by_version_not_alphabet(self) -> None:
        from helpers.ai.model import pick_flash

        models = [
            _gemini("gemini-3.8-flash"),
            _gemini("gemini-3.10-flash"),
            _gemini("gemini-3.9-pro"),
            _gemini("gemini-3.9-flash-lite"),
            _gemini("gemini-3.9-flash-tts"),
            _gemini("gemini-3.9-flash-image"),
            _gemini("gemini-4-flash-preview"),
            _gemini("gemini-embedding-001", chat=False),
        ]
        self.assertEqual(pick_flash(models), "gemini-3.10-flash")


class TestPickHaiku(unittest.TestCase):
    def test_newest_haiku_not_newest_model(self) -> None:
        from helpers.ai.model import pick_haiku

        models = [
            _claude("claude-opus-5-5", "2026-08-01"),
            _claude("claude-haiku-4-5-20251001", "2025-10-01"),
            _claude("claude-haiku-3-5", "2024-10-01"),
        ]
        self.assertEqual(pick_haiku(models), "claude-haiku-4-5-20251001")
        self.assertIsNone(pick_haiku([_claude("claude-opus-5-5", "2026-08-01")]))


class TestGetModelAutoDetect(unittest.TestCase):
    def test_anthropic_wins_when_both_keys_are_set_and_no_provider_chosen(self) -> None:
        """With both keys and no choice made, Anthropic wins: it does not train on API
        data, and Gemini's free tier does."""
        from helpers.ai.model import get_model

        with mock.patch("helpers.core.config.Config.get", return_value=None), \
                mock.patch.dict(os.environ, {"GEMINI_API_KEY": "g-key", "ANTHROPIC_API_KEY": "a-key"}):
            self.assertEqual(get_model(), ["anthropic", "a-key"])


class TestProviderDetails(unittest.TestCase):
    def test_readiness_names_the_provider_that_is_used(self) -> None:
        from helpers.ai import model
        from helpers.core.config import Config

        keys = {"ANTHROPIC_API_KEY": "a", "GEMINI_API_KEY": "g"}
        with mock.patch.dict(os.environ, keys), \
                mock.patch.object(Config, "get", side_effect=lambda key, default=None: default):
            self.assertEqual(model.get_model()[0], "anthropic")
            self.assertIn("Anthropic", model.describe_readiness()[1])

    def test_a_failed_model_list_is_not_asked_again_at_once(self) -> None:
        from helpers.ai import model

        client = mock.Mock()
        client.models.list.side_effect = OSError("offline")
        with mock.patch.dict(model._resolved_model_cache, clear=True), \
                mock.patch.dict(model._list_again_at, clear=True):
            for _ in range(3):
                self.assertEqual(model._get_anthropic_model(client), model._FALLBACK_ANTHROPIC_MODEL)
        client.models.list.assert_called_once()

    def test_a_failed_tool_call_is_marked_for_claude(self) -> None:
        from helpers.ai import model

        sent = model._to_anthropic_messages([
            {"role": "tool_call", "id": "1", "name": "x", "args": {}},
            {"role": "tool_result", "id": "1", "name": "x", "content": "Error: no.", "is_error": True},
        ])
        self.assertTrue(sent[-1]["content"][0]["is_error"])
