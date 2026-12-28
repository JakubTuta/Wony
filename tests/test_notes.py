"""Shopping and todo lists."""
import os
import unittest


class TestNotes(unittest.TestCase):
    def setUp(self) -> None:
        from helpers.memory import memory_db

        self._list = f"test_{os.getpid()}"
        memory_db.clear_notes(self._list)
        self.addCleanup(memory_db.clear_notes, self._list)

    def test_items_go_by_part_of_their_wording_and_lists_stay_apart(self) -> None:
        # The item was dictated ('two pints of milk') and is ticked off by whatever it is called now
        # ('milk').
        from modules import notes

        notes.note("add", "two pints of milk", self._list)
        self.assertIn("two pints of milk", notes.note("remove", "milk", self._list))
        self.assertIn("empty", notes.note("list", "", self._list))

        from helpers.memory import memory_db

        other = self._list + "_other"
        self.addCleanup(memory_db.clear_notes, other)
        notes.note("add", "milk", self._list)
        self.assertIn("empty", notes.note("list", "", other))


class TestListItems(unittest.TestCase):

    def test_a_comma_in_a_sentence_is_not_a_second_item(self) -> None:
        from modules.notes import _items

        self.assertEqual(_items("call Anna, ask about dinner"), ["call Anna, ask about dinner"])
        self.assertEqual(_items("buy two pints of milk, eggs"), ["buy two pints of milk, eggs"])
