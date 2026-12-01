"""Opening a game or app by name finds the shortcut its installer made."""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class TestFindShortcut(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.start_menu = os.path.join(self._tmp.name, "Programs")
        os.makedirs(os.path.join(self.start_menu, "Riot Games"))

    def _shortcut(self, *parts: str) -> str:
        path = os.path.join(self.start_menu, *parts)
        open(path, "w").close()
        return path

    def _find(self, name: str):
        from modules import desktop

        with mock.patch.object(desktop, "_shortcut_dirs", return_value=[self.start_menu]):
            return desktop._find_shortcut(name)

    def test_the_exact_name_wins_in_any_case_and_any_folder(self) -> None:
        wanted = self._shortcut("Riot Games", "League of Legends.lnk")
        self._shortcut("League of Legends (PBE).lnk")
        self.assertEqual(self._find("league of legends"), wanted)

    def test_one_partial_match_is_enough(self) -> None:
        wanted = self._shortcut("Riot Games", "League of Legends.lnk")
        self.assertEqual(self._find("league"), wanted)

    def test_several_partial_matches_are_not_guessed_between(self) -> None:
        self._shortcut("Riot Games", "League of Legends.lnk")
        self._shortcut("League Manager.lnk")
        self.assertIsNone(self._find("league"))

    def test_uninstallers_and_other_files_never_match(self) -> None:
        self._shortcut("Uninstall League of Legends.lnk")
        self._shortcut("league notes.txt")
        self.assertIsNone(self._find("league"))

    def test_a_very_short_name_matches_nothing(self) -> None:
        self._shortcut("Go.lnk")
        self.assertIsNone(self._find("go"))


if __name__ == "__main__":
    unittest.main()
