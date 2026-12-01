"""The AI use meter: counted per model per month, priced only where the price is
public, and never in the way of an answer."""
import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class _Kv(unittest.TestCase):
    def setUp(self) -> None:
        self.store: dict = {}
        for name, fake in (
            ("get_kv", lambda key, default="": self.store.get(key, default)),
            ("set_kv", lambda key, value: self.store.__setitem__(key, value)),
        ):
            patcher = mock.patch(f"helpers.memory_db.{name}", side_effect=fake)
            patcher.start()
            self.addCleanup(patcher.stop)


class TestMeter(_Kv):
    def test_calls_add_up_per_model(self) -> None:
        from helpers import usage

        usage.record("claude-haiku-5-5", 1000, 200)
        usage.record("claude-haiku-5-5", 3000, 800)
        usage.record("gemini-3.5-flash", 500, 50)
        rows = {m["model"]: m for m in usage.summary()["models"]}
        self.assertEqual((rows["claude-haiku-5-5"]["calls"], rows["claude-haiku-5-5"]["tokens"]), (2, 5000))
        self.assertEqual(rows["gemini-3.5-flash"]["tokens"], 550)

    def test_haiku_and_sonnet_are_priced_and_cache_reads_cost_a_tenth(self) -> None:
        from helpers import usage

        usage.record("claude-haiku-5-5", 1_000_000, 1_000_000)
        usage.record("claude-sonnet-5-5", 0, 100_000, cache_read=1_000_000)
        rows = {m["model"]: m["cost"] for m in usage.summary()["models"]}
        self.assertAlmostEqual(rows["claude-haiku-5-5"], 0.60)
        self.assertAlmostEqual(rows["claude-sonnet-5-5"], 0.2 + 1.0)

    def test_what_has_no_public_price_is_counted_not_priced(self) -> None:
        from helpers import usage

        usage.record("llama3.1", 10_000, 2_000)
        data = usage.summary()
        self.assertEqual(data["cost"], 0)
        self.assertIsNone(data["models"][0]["cost"])
        self.assertIn("no price counted", usage.describe())

    def test_it_reads_as_a_sentence(self) -> None:
        from helpers import usage

        self.assertEqual(usage.describe(), "No AI use counted yet this month.")
        usage.record("claude-haiku-5-5", 1_000_000, 0)
        usage.record("gemini-3.5-flash", 10, 10)
        self.assertEqual(
            usage.describe(),
            "AI use this month: 2 requests, about $0.10, plus gemini-3.5-flash (no price counted).",
        )

    def test_each_month_is_its_own_count(self) -> None:
        from helpers import usage

        self.store["usage.2026-01"] = json.dumps(
            {"claude-haiku-5-5": {"calls": 1, "in": 100, "out": 0, "cache_read": 0, "cache_write": 0}}
        )
        self.assertEqual(usage.summary("2026-01")["models"][0]["tokens"], 100)
        self.assertEqual(usage.summary("2026-02")["models"], [])

    def test_a_broken_database_never_breaks_a_reply(self) -> None:
        from helpers import usage

        with mock.patch("helpers.memory_db.set_kv", side_effect=OSError("disk full")):
            usage.record("claude-haiku-5-5", 1, 1)  # must not raise


class TestWhatTheProvidersReport(_Kv):
    def test_each_providers_token_names_are_read(self) -> None:
        from helpers import model, usage

        anthropic = mock.Mock(input_tokens=100, output_tokens=20, cache_read_input_tokens=5, cache_creation_input_tokens=2)
        gemini = mock.Mock(spec=["prompt_token_count", "candidates_token_count"], prompt_token_count=7, candidates_token_count=3)
        ollama = mock.Mock(spec=["prompt_eval_count", "eval_count"], prompt_eval_count=9, eval_count=4)
        model._note_usage("claude-haiku-5-5", anthropic)
        model._note_usage("gemini-x", gemini)
        model._note_usage("llama3.1", ollama)
        self.assertEqual({m["model"]: m["tokens"] for m in usage.summary()["models"]},
                         {"claude-haiku-5-5": 127, "gemini-x": 10, "llama3.1": 13})

    def test_a_reply_with_no_counts_is_still_one_request(self) -> None:
        from helpers import model, usage

        model._note_usage("llama3.1", None)
        self.assertEqual(usage.summary()["models"][0]["calls"], 1)


if __name__ == "__main__":
    unittest.main()
