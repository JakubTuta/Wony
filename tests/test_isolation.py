"""The test run must not touch the database or logs of the checkout it runs in."""
import os
import unittest

from helpers.core.paths import repo_path


class TestIsolation(unittest.TestCase):
    def test_the_database_is_not_the_checkouts(self) -> None:
        from helpers.memory import memory_db

        self.assertNotEqual(os.path.abspath(memory_db._DB_FILE), repo_path("wony.db"))

    def test_the_log_folder_is_not_the_checkouts(self) -> None:
        from helpers.core.logger import logger

        self.assertNotEqual(os.path.abspath(logger.get_logs_directory()), repo_path("logs"))

    def test_the_cache_is_not_the_checkouts(self) -> None:
        from helpers.core.cache import Cache

        self.assertNotEqual(os.path.abspath(Cache._filename), repo_path("cache.json"))
