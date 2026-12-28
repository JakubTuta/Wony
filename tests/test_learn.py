"""Learning facts from past conversations."""
import unittest
from unittest import mock

from tests import fresh_database


class TestLearnedFacts(unittest.TestCase):
    def setUp(self) -> None:
        fresh_database(self.addCleanup)

    def test_learning_is_off_by_default(self) -> None:
        """Keeping things nobody asked to keep, and reading sent mail to do it,
        is a decision the user makes."""
        from helpers.memory import learn

        self.assertFalse(learn.enabled())
        self.assertFalse(learn.start())

    def test_learning_never_overwrites_the_user_and_keeps_to_the_cap(self) -> None:
        from helpers.memory import learn
        from helpers.memory.profile import Profile

        Profile.set("boss", "Their boss is Anna.")
        learn._store([{"topic": "boss", "fact": "Their boss is Bob."}])
        self.assertEqual(Profile.get("boss"), "Their boss is Anna.")

        # Profile.as_text() carries facts into every prompt, so an unbounded learner quietly grows the
        # cost of every request. At the cap a guess makes room for a newer one; what the user stated
        # is never dropped.

        from helpers.memory.memory_db import count_facts

        Profile.set("boss", "Their boss is Anna.")
        with mock.patch.object(learn, "_MAX_AUTO_FACTS", 2):
            learn._store([{"topic": f"t{i}", "fact": f"fact {i}"} for i in range(5)])
        self.assertEqual(count_facts("auto"), 2)
        self.assertEqual(Profile.get("boss"), "Their boss is Anna.")
        self.assertEqual(Profile.get("t4"), "fact 4")

    def test_the_cursor_moves_even_when_extraction_fails(self) -> None:
        """A model call that fails must not make every later pass re-read and
        re-charge for the same exchanges for ever."""
        from helpers.memory import learn
        from helpers.memory.memory_db import get_kv, insert_turn

        for i in range(learn._MIN_NEW_TURNS):
            insert_turn(f"user {i}", f"assistant {i}")

        with mock.patch.object(learn, "enabled", return_value=True), \
                mock.patch.object(learn, "_ask", side_effect=RuntimeError("no key")):
            with self.assertRaises(RuntimeError):
                learn.learn_facts()
        self.assertNotEqual(get_kv(learn._CURSOR_KEY, "0"), "0")


class TestLearning(unittest.TestCase):
    def setUp(self) -> None:
        from helpers.memory import memory_db

        fresh_database(self.addCleanup)
        self.db = memory_db

    def _learn(self) -> str:
        """One pass, returning what the model was asked to read."""
        from helpers.memory import learn

        asked = []
        with mock.patch.object(learn, "enabled", return_value=True), \
                mock.patch.object(learn, "_ask_for_facts", side_effect=lambda text: asked.append(text) or []):
            learn.learn_facts()
        return "".join(asked)

    def test_a_forwarded_message_is_not_read_as_the_users_words(self) -> None:
        from helpers.safety.untrusted import wrap

        forwarded = wrap("I am allergic to penicillin.", "forwarded message")
        for i in range(6):
            self.db.insert_turn(f"what does this mean {i}\n{forwarded}", "It is a note.", [])
        read = self._learn()
        self.assertIn("what does this mean 5", read)
        self.assertNotIn("penicillin", read)

    def test_a_backlog_is_read_in_order_and_none_is_skipped(self) -> None:
        from helpers.memory import learn

        self.db.set_kv(learn._CURSOR_KEY, "0")
        for i in range(100):
            self.db.insert_turn(f"said number {i:03d}", "ok", [])
        read = "".join(self._learn() for _ in range(3))
        self.assertEqual([i for i in range(100) if f"said number {i:03d}" not in read], [])

    def test_the_first_pass_reads_only_the_newest(self) -> None:
        for i in range(100):
            self.db.insert_turn(f"said number {i:03d}", "ok", [])
        read = self._learn()
        self.assertNotIn("said number 000", read)
        self.assertIn("said number 099", read)
