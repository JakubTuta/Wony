"""Round-trips through the SQLite store, against a throwaway database file."""
import os
import unittest
from unittest import mock

from tests import fresh_database


class TestMemoryDb(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        import helpers.memory.memory_db as db

        cls.db = db
        fresh_database(cls.addClassCleanup)

    def setUp(self) -> None:
        self.db.wipe_all()

    def test_search_survives_fts_metacharacters(self) -> None:
        """A raw user phrase reaches MATCH; FTS5 syntax must not blow up the
        query — it falls back to LIKE instead of raising."""
        self.db.insert_turn("cost is 50% \"all in\"", "ok")
        for needle in ('"', "AND", "*", "col:", "NEAR(", "^x"):
            with self.subTest(needle=needle):
                self.assertIsInstance(self.db.search_turns(needle), list)

    def test_recent_turns_ordered_within_one_second(self) -> None:
        """Timestamps are second-resolution, so ordering must key on the
        autoincrement id or a fast burst comes back shuffled."""
        for i in range(5):
            self.db.insert_turn(f"turn {i}", "ok")
        recent = self.db.recent_turns(10)
        self.assertEqual([t["user_text"] for t in recent], [f"turn {i}" for i in range(5)])

    def test_alerts_do_not_use_up_the_limit_for_what_you_said(self) -> None:
        self.db.insert_turn("I moved to Oslo", "Noted.")
        for i in range(5):
            self.db.insert_turn("", f"reminder {i}", source="scheduler")
        self.assertEqual(
            [t["user_text"] for t in self.db.recent_turns(3, asked_only=True)], ["I moved to Oslo"])

    def test_embedding_upsert_replaces_in_place(self) -> None:
        """The unique indexes are partial, so ON CONFLICT must repeat their WHERE
        clause."""
        self.db.upsert_embedding("fact", None, "boss", "boss: Anna", b"\x01" * 4)
        self.db.upsert_embedding("fact", None, "boss", "boss: Bea", b"\x02" * 4)
        self.db.upsert_embedding("turn", 7, None, "a turn", b"\x03" * 4)
        self.db.upsert_embedding("turn", 7, None, "same turn again", b"\x04" * 4)

        rows = {r["ref_key"] or r["ref_id"]: r["text"] for r in self.db.all_embeddings()}
        self.assertEqual(rows, {"boss": "boss: Bea", 7: "same turn again"})

    def test_facts_roundtrip_and_overwrite(self) -> None:
        self.db.set_fact("preferred_units", "metric")
        self.assertEqual(self.db.get_fact("preferred_units"), "metric")

        # Same key must update, not duplicate — this is what the `topic`
        # argument on the remember job exists to make possible.
        self.db.set_fact("preferred_units", "imperial")
        self.assertEqual(self.db.get_fact("preferred_units"), "imperial")
        self.assertEqual(len(self.db.all_facts()), 1)

        self.assertTrue(self.db.remove_fact("preferred_units"))
        self.assertFalse(self.db.remove_fact("preferred_units"))

    def test_prompt_keeps_stated_and_newest_facts_not_the_first_letters(self) -> None:
        """The prompt's limit on facts must not cut by name, which would drop whatever
        sorts late, like 'writing_style'."""
        from helpers.memory import profile

        conn = self.db._get_conn()
        for i in range(45):
            self.db.set_fact(f"a_{i:02d}", "old guess", source="auto")
        self.db.set_fact("writing_style", "short and friendly", source="auto")
        self.db.set_fact("zoo_pass", "the user has a zoo pass")
        conn.execute("UPDATE facts SET ts = '2026-01-01T00:00:00' WHERE key LIKE 'a_%'")
        conn.execute("UPDATE facts SET ts = '2026-10-01T00:00:00' WHERE key = 'writing_style'")
        conn.execute("UPDATE facts SET ts = '2025-01-01T00:00:00' WHERE key = 'zoo_pass'")
        conn.commit()

        text = profile.Profile.as_text()
        self.assertIn("zoo pass", text)
        self.assertIn("writing style", text)
        self.assertEqual(text.count("old guess"), profile._MAX_PROMPT_FACTS - 2)

    def test_a_fact_left_out_of_the_prompt_comes_back_when_asked_about(self) -> None:
        from helpers.memory import profile

        for i in range(profile._MAX_PROMPT_FACTS):
            self.db.set_fact(f"pref_{i:02d}", "likes tea")
        self.db.set_fact("dentist", "the dentist is Dr Nowak on Main Street", source="auto")
        conn = self.db._get_conn()
        conn.execute("UPDATE facts SET ts = '2020-01-01T00:00:00' WHERE key = 'dentist'")
        conn.commit()

        with mock.patch("helpers.memory.semantic.ready", return_value=False), \
                mock.patch("helpers.memory.semantic.warm"):
            self.assertNotIn("Nowak", profile.Profile.as_text())
            self.assertIn("Nowak", profile.Profile.relevant("when is my dentist appointment"))
            self.assertEqual(profile.Profile.relevant("play some jazz"), "")

    def test_wipe_clears_everything(self) -> None:
        self.db.insert_turn("a", "b")
        self.db.set_fact("k", "v")
        self.db.wipe_all()
        self.assertEqual(self.db.recent_turns(10), [])
        self.assertEqual(self.db.all_facts(), {})


class TestOldDataAndLogs(unittest.TestCase):
    def setUp(self) -> None:
        from helpers.memory import memory_db

        fresh_database(self.addCleanup)
        self.db = memory_db

    def test_old_notices_and_tool_results_go_and_the_words_stay(self) -> None:
        conn = self.db._get_conn()
        old = self.db.insert_turn("what is in my inbox", "Two emails.", calls=[{"name": "find_emails"}])
        new = self.db.insert_turn("and today", "One.", calls=[{"name": "find_emails"}])
        conn.execute("UPDATE turns SET ts = '2020-01-01T00:00:00' WHERE id = ?", (old,))
        conn.execute("INSERT INTO notifications (ts, text) VALUES ('2020-01-01T00:00:00', 'old')")
        self.db.insert_notification("new")

        self.db.prune_old(90)

        rows = {r["id"]: r for r in conn.execute("SELECT * FROM turns")}
        self.assertEqual((rows[old]["user_text"], rows[old]["calls"]), ("what is in my inbox", None))
        self.assertIsNotNone(rows[new]["calls"])
        self.assertEqual([n["text"] for n in self.db.all_notifications()], ["new"])
        self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0], "wal")

    def test_what_is_wiped_does_not_linger_in_the_side_log(self) -> None:
        self.db.insert_turn("my secret is zanzibar", "Noted.")
        self.db.wipe_all()

        left = b""
        for name in (self.db._DB_FILE, self.db._DB_FILE + "-wal"):
            if os.path.exists(name):
                with open(name, "rb") as handle:
                    left += handle.read()
        self.assertNotIn(b"zanzibar", left)

    def test_a_search_still_says_what_it_found(self) -> None:
        import numpy as np

        from helpers.memory import semantic

        for key, vector in (("near", [1.0, 0.0]), ("far", [0.0, 1.0])):
            self.db.upsert_embedding("fact", None, key, f"about {key}", semantic._pack(vector))
        with mock.patch.object(semantic, "embed", return_value=list(np.float32([1.0, 0.1]))):
            found = semantic.retrieve("x", k=1)
        self.assertEqual([(h["ref_key"], h["text"]) for h in found], [("near", "about near")])

    def test_the_side_files_are_as_private_as_the_database(self) -> None:
        from helpers.core.paths import repo_path
        from modules.desktop import _is_wony_secret

        for name in ("wony.db", "wony.db-wal", "wony.db-shm"):
            self.assertTrue(_is_wony_secret(repo_path(name)), name)

    def test_logs_start_afresh_on_a_new_day(self) -> None:
        import datetime
        import pathlib
        import tempfile

        from helpers.core.logger import logger

        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(logger, "get_logs_directory", return_value=pathlib.Path(folder)):
            today = logger._day
            logger.roll_over()
            self.assertEqual(os.listdir(folder), [])
            logger._day = today - datetime.timedelta(days=1)
            logger.roll_over()
            self.assertEqual(len(os.listdir(folder)), 2)
            self.assertEqual(logger._day, today)
            for log in (logger.logger, logger.csv_logger):
                for handler in list(log.handlers):
                    log.removeHandler(handler)
                    handler.close()
        logger._setup_logging()
