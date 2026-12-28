"""Data files resolve against the repo, not the working directory: the tray is started
by Task Scheduler, and a relative path would create a second wony.db or cache.json
wherever that is.
"""
import os
import subprocess
import sys
import tempfile
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestPaths(unittest.TestCase):
    def _assert_in_repo(self, path: str, label: str) -> None:
        self.assertTrue(os.path.isabs(path), f"{label} is not absolute: {path}")
        self.assertEqual(
            os.path.normcase(os.path.dirname(os.path.abspath(path))).rstrip("\\/"),
            os.path.normcase(os.path.abspath(_REPO_ROOT)).rstrip("\\/"),
            f"{label} does not live in the repo root: {path}",
        )

    def test_database_is_repo_anchored(self) -> None:
        # What Wony uses when the tests' own WONY_DB_FILE is not set, asked of a
        # fresh process: this one imported the module with it set.
        environment = {k: v for k, v in os.environ.items() if k != "WONY_DB_FILE"}
        done = subprocess.run(
            [sys.executable, "-c", "import helpers.memory.memory_db as db; print(db._DB_FILE)"],
            cwd=_REPO_ROOT, env=environment, capture_output=True, text=True, check=True,
        )
        self._assert_in_repo(done.stdout.strip(), "wony.db")

    def test_credentials_are_repo_anchored(self) -> None:
        import helpers.providers.accounts as accounts

        self.assertTrue(os.path.isabs(accounts._ACCOUNTS_FILE))
        self.assertTrue(
            os.path.abspath(accounts._ACCOUNTS_FILE).startswith(
                os.path.abspath(_REPO_ROOT)
            ),
            f"accounts.json escapes the repo: {accounts._ACCOUNTS_FILE}",
        )

    def test_audio_flag_is_process_state(self) -> None:
        """Muting is not written to disk, where it would silence a running tray through
        the shared cache file."""
        from helpers.core.cache import Cache

        before = Cache.get_audio()
        persisted = dict(Cache._values)
        try:
            Cache.set_audio(True)
            self.assertTrue(Cache.get_audio())
            Cache.set_audio(False)
            self.assertFalse(Cache.get_audio())
            # Toggling must not touch the persisted store at all.
            self.assertEqual(Cache._values, persisted)
        finally:
            Cache.set_audio(before)


class TestConfigIsRepoAnchored(unittest.TestCase):
    def test_config_found_from_any_working_directory(self) -> None:
        """config.yaml is found from any working directory."""
        from helpers.core.config import _resolve_yaml_path

        original = os.getcwd()
        with tempfile.TemporaryDirectory() as elsewhere:
            try:
                os.chdir(elsewhere)
                resolved = _resolve_yaml_path("config.example.yaml")
            finally:
                os.chdir(original)

        self.assertIsNotNone(resolved)
        self.assertEqual(
            os.path.normcase(os.path.dirname(os.path.abspath(resolved))),
            os.path.normcase(_REPO_ROOT),
        )
