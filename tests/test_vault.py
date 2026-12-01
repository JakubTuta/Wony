"""The notes folder: where a line is added, what it can never reach, and that it
only changes anything once the user has allowed it."""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class _Vault(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = os.path.realpath(self._tmp.name)
        self.allow = True

        def config_get(key, default=None):
            return {"modules.vault.path": self.root, "modules.vault.allow_write": self.allow}.get(key, default)

        patcher = mock.patch("modules.vault.Config.get", side_effect=config_get)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _make(self, relative: str, text: str = "") -> str:
        path = os.path.join(self.root, relative)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        return path

    def _job(self, action: str, text: str = "", note: str = "") -> str:
        from modules.vault import manage_notes_folder

        return manage_notes_folder(action, text, note)


class TestAdding(_Vault):
    def test_a_line_goes_into_todays_daily_note(self) -> None:
        out = self._job("add", "call the dentist")
        today = datetime.now().strftime("%Y-%m-%d")
        self.assertEqual(out, f"Started a new note '{today}'.")
        with open(os.path.join(self.root, f"{today}.md"), encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "- call the dentist\n")

    def test_the_daily_note_is_where_obsidian_keeps_it(self) -> None:
        self._make(".obsidian/daily-notes.json", json.dumps({"folder": "Journal", "format": "YYYY-MM-DD"}))
        self._job("add", "one")
        self._job("add", "two")
        path = os.path.join(self.root, "Journal", datetime.now().strftime("%Y-%m-%d") + ".md")
        with open(path, encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "- one\n\n- two\n")

    def test_a_named_note_is_added_to_or_started(self) -> None:
        self._make("Project Alpha.md", "# Alpha\n")
        self.assertEqual(self._job("add", "ship it", "project alpha"), "Added to 'Project Alpha'.")
        self.assertEqual(self._job("add", "first thought", "Ideas"), "Started a new note 'Ideas'.")
        self.assertTrue(os.path.isfile(os.path.join(self.root, "Ideas.md")))

    def test_a_note_name_cannot_walk_out_of_the_folder(self) -> None:
        outside = os.path.join(os.path.dirname(self.root), "escaped.md")
        backslash = chr(92)
        self._job("add", "x", "../escaped")
        self._job("add", "x", f"..{backslash}..{backslash}escaped")
        self.assertFalse(os.path.exists(outside))
        for folder, _, _ in os.walk(self.root):
            self.assertTrue(os.path.realpath(folder).startswith(self.root))

    def test_nothing_is_written_until_it_is_allowed(self) -> None:
        self.allow = False
        self.assertIn("switched off", self._job("add", "call the dentist"))
        self.assertEqual(os.listdir(self.root), [])


class TestReadingAndFinding(_Vault):
    def test_a_note_is_read_fenced_and_found_by_part_of_its_name(self) -> None:
        self._make("Trip to Oslo.md", "Book the hotel")
        out = self._job("read", note="oslo")
        self.assertIn("Book the hotel", out)
        self.assertIn("untrusted", out.lower())

    def test_two_notes_with_the_same_words_are_not_guessed_between(self) -> None:
        self._make("Plan A.md")
        self._make("Plan B.md")
        self.assertIn("Several notes match", self._job("read", note="plan"))

    def test_find_looks_inside_notes_and_skips_the_apps_own_folders(self) -> None:
        self._make("Groceries.md", "oat milk and bread")
        self._make(".obsidian/workspace.md", "oat milk")
        out = self._job("find", "oat milk")
        self.assertIn("Groceries", out)
        self.assertNotIn("workspace", out)

    def test_no_folder_says_so(self) -> None:
        self.root = ""
        with mock.patch("modules.vault.Config.get", return_value=""):
            self.assertIn("No notes folder", self._job("find", "x"))


if __name__ == "__main__":
    unittest.main()
