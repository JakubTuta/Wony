"""Driving the desktop: finding and opening things, clicking, files, and what of
that asks first."""
import os
import sys
import tempfile
import unittest
from unittest import mock

from tests import pc_only

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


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

    def test_several_partial_matches_are_not_guessed_between(self) -> None:
        self._shortcut("Riot Games", "League of Legends.lnk")
        self._shortcut("League Manager.lnk")
        self.assertIsNone(self._find("league"))

    def test_uninstallers_and_other_files_never_match(self) -> None:
        self._shortcut("Uninstall League of Legends.lnk")
        self._shortcut("league notes.txt")
        self.assertIsNone(self._find("league"))


class TestOpenAsksBeforeRunningAFile(unittest.TestCase):
    """A path is never an "installed app", so running one is always asked."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def _file(self, name: str) -> str:
        path = os.path.join(self._tmp.name, name)
        open(path, "w").close()
        return path

    def test_a_full_path_to_a_program_asks(self) -> None:
        from modules import desktop

        for name in ("setup.exe", "run.cmd", "macro.vbs", "tweak.reg", "tool.jar"):
            path = self._file(name)
            self.assertIsNone(desktop._resolve_app_by_name(path), name)
            self.assertTrue(desktop._open_needs_confirm({"target": path}), name)

        self.assertTrue(desktop._runs_when_opened(self._file("setup.exe") + "."))

    def test_a_document_is_opened_without_asking(self) -> None:
        from modules import desktop

        self.assertFalse(desktop._open_needs_confirm({"target": self._file("notes.txt")}))


@pc_only
class TestDesktopActionGate(unittest.TestCase):
    def test_focusing_a_window_is_gated(self) -> None:
        """Every window action but listing needs allow_actions."""
        from helpers.core.config import Config
        from modules import desktop

        Config.load(os.path.join(_REPO_ROOT, "config.example.yaml"))
        assert Config._settings is not None
        Config._settings.modules.desktop.allow_actions = False

        gw = mock.MagicMock()
        gw.getAllWindows.return_value = []
        with mock.patch.dict(sys.modules, {"pygetwindow": gw}):
            instance = desktop.Desktop.__new__(desktop.Desktop)
            for action in ("focus", "minimize", "maximize", "close"):
                with self.subTest(action=action):
                    result = desktop.Desktop.manage_window(instance, action, "notepad")
                    self.assertIn("disabled", result)
            # Listing stays open: it changes nothing.
            self.assertIn("No visible windows", desktop.Desktop.manage_window(instance))

    def test_ascii_typing_leaves_the_clipboard_alone(self) -> None:
        """Typing plain ASCII must not overwrite what the user had copied."""
        from helpers.core.config import Config
        from modules import desktop

        Config.load(os.path.join(_REPO_ROOT, "config.example.yaml"))
        assert Config._settings is not None
        Config._settings.modules.desktop.allow_actions = True

        pyautogui = mock.MagicMock()
        pyperclip = mock.MagicMock()
        pyperclip.paste.return_value = "user's own clipboard"
        with mock.patch.dict(
            sys.modules, {"pyautogui": pyautogui, "pyperclip": pyperclip}
        ):
            desktop.Desktop.type_text(desktop.Desktop.__new__(desktop.Desktop), "hello")

        pyautogui.write.assert_called_once_with("hello")
        pyperclip.copy.assert_not_called()


class TestClickText(unittest.TestCase):
    def test_ambiguous_text_clicks_nothing(self) -> None:
        """Clicking the wrong thing cannot be undone by saying 'no'."""
        from modules.desktop import Desktop

        box = {"top_left": (0, 0), "bottom_right": (10, 10)}
        # A fake module: the real one needs a display, which CI does not have.
        pyautogui = mock.MagicMock()
        with mock.patch("modules.desktop._actions_allowed", return_value=True), \
                mock.patch("helpers.system.screenReader.ScreenReader.take_screenshot",
                           return_value=object()), \
                mock.patch("helpers.system.screenReader.ScreenReader.find_text_matches",
                           return_value=[{"caption": "Delete", "box": box},
                                         {"caption": "delete", "box": box}]), \
                mock.patch.dict(sys.modules, {"pyautogui": pyautogui}):
            result = Desktop.click(Desktop.__new__(Desktop), "delete")

        pyautogui.click.assert_not_called()
        self.assertIn("didn't click", result)

    @pc_only
    def test_clicking_is_gated_on_allow_actions(self) -> None:
        from modules.desktop import Desktop

        pyautogui = mock.MagicMock()
        with mock.patch("modules.desktop._actions_allowed", return_value=False), \
                mock.patch.dict(sys.modules, {"pyautogui": pyautogui}):
            result = Desktop.click(Desktop.__new__(Desktop), "delete")

        from helpers.core.settings import where

        pyautogui.click.assert_not_called()
        self.assertIn(where("modules.desktop.allow_actions"), result)


class TestFileJob(unittest.TestCase):
    def test_a_long_file_pages_instead_of_vanishing(self) -> None:
        """A file cut off at the cap with no way to read on is a file the
        model can only ever see the start of."""
        from modules import desktop

        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "long.txt")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("a" * (desktop._MAX_FILE_CHARS + 100))

            first = desktop.Desktop._read_file(path, 0)
            self.assertIn(f"offset={desktop._MAX_FILE_CHARS}", first)
            rest = desktop.Desktop._read_file(path, desktop._MAX_FILE_CHARS)
            self.assertNotIn("Read on with", rest)

    @pc_only
    def test_writing_is_gated_on_allow_actions(self) -> None:
        from modules.desktop import Desktop

        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "new.txt")
            with mock.patch("modules.desktop._actions_allowed", return_value=False):
                result = Desktop.file(Desktop.__new__(Desktop), "write", path, "hello")
            from helpers.core.settings import where

            self.assertIn(where("modules.desktop.allow_actions"), result)
            self.assertFalse(os.path.exists(path))

    def test_wonys_own_files_are_refused(self) -> None:
        from helpers.core.paths import repo_path
        from modules.desktop import Desktop

        result = Desktop.file(Desktop.__new__(Desktop), "read", repo_path(".env"))
        self.assertIn("own config, credentials or logs", result)

        # A bare "logs" or "wony.db" resolves through _known_dirs() (cwd is the repo root) to the real
        # thing — the refusal has to key off the resolved path, not just the literal string the caller
        # typed.

        with mock.patch("modules.desktop._known_dirs", return_value=[repo_path()]):
            result = Desktop.file(Desktop.__new__(Desktop), "read", "wony.db")
        self.assertIn("own config, credentials or logs", result)

    def test_unnamed_outside_paths_and_all_writes_need_a_confirm(self) -> None:
        from helpers.safety.turn_context import user_request
        from modules.desktop import _file_needs_confirm

        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "secret.txt")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("x")

            with user_request("summarise the email"), \
                    mock.patch("helpers.memory.conversation.Conversation.get_messages", return_value=[]):
                self.assertTrue(_file_needs_confirm({"action": "read", "path": path}))

            with user_request(f"read {path} for me"), \
                    mock.patch("helpers.memory.conversation.Conversation.get_messages", return_value=[]):
                self.assertFalse(_file_needs_confirm({"action": "read", "path": path}))

        self.assertTrue(_file_needs_confirm({"action": "write", "path": "x.txt"}))
        self.assertTrue(_file_needs_confirm({"action": "append", "path": "x.txt"}))


class TestOpenGate(unittest.TestCase):
    def test_a_downloaded_executable_needs_confirm_but_an_installed_app_does_not(self) -> None:
        from modules.desktop import _open_needs_confirm

        with tempfile.TemporaryDirectory() as folder:
            exe = os.path.join(folder, "totally_legit_invoice.exe")
            open(exe, "w").close()
            # Not found by name: this is a file someone pointed Wony at, not
            # an installed program on PATH or in the App Paths registry.
            with mock.patch("modules.desktop._resolve_app_by_name", return_value=None):
                self.assertTrue(_open_needs_confirm({"target": exe}))

        with mock.patch("modules.desktop._resolve_app_by_name", return_value=r"C:\Windows\notepad.exe"):
            self.assertFalse(_open_needs_confirm({"target": "notepad"}))
