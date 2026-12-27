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

    def test_haiku_and_sonnet_are_priced_and_each_has_its_cache_rate(self) -> None:
        from helpers import usage

        usage.record("claude-haiku-5-5", 1_000_000, 1_000_000)
        usage.record("claude-sonnet-5-5", 0, 100_000, cache_read=1_000_000)
        rows = {m["model"]: m["cost"] for m in usage.summary()["models"]}
        self.assertAlmostEqual(rows["claude-haiku-5-5"], 0.60)
        self.assertAlmostEqual(rows["claude-sonnet-5-5"], 0.1 + 1.0)

    def test_a_tally_counts_only_the_calls_made_inside_it_on_its_thread(self) -> None:
        import threading

        from helpers import usage

        usage.record("claude-haiku-5-5", 1_000_000, 0)
        with usage.tally() as mine:
            usage.record("claude-sonnet-5-6", 1_000_000, 0)
            other = threading.Thread(target=usage.record, args=("claude-sonnet-5-6", 9_000_000, 0))
            other.start()
            other.join()
        usage.record("claude-haiku-5-5", 1_000_000, 0)
        self.assertAlmostEqual(usage.cost_of(mine), 2.0)
        self.assertIsNone(usage.cost_of({}))

    def test_the_model_a_hard_question_goes_to_is_priced(self) -> None:
        from helpers import model, usage

        usage.record(model._FALLBACK_SONNET, 1_000_000, 0)
        self.assertAlmostEqual(usage.summary()["cost"], 2.0)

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


if __name__ == "__main__":
    unittest.main()
