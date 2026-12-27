"""The test run must not touch the database, cache or logs of the checkout it runs in."""
import os
import unittest

from helpers.paths import repo_path


class TestIsolation(unittest.TestCase):
    def test_the_database_is_not_the_checkouts(self) -> None:
        from helpers import memory_db

        self.assertNotEqual(os.path.abspath(memory_db._DB_FILE), repo_path("wony.db"))

    def test_the_cache_is_not_the_checkouts(self) -> None:
        from helpers.cache import Cache

        self.assertNotEqual(os.path.abspath(Cache._filename), repo_path("cache.json"))

    def test_the_log_folder_is_not_the_checkouts(self) -> None:
        from helpers.logger import logger

        self.assertNotEqual(os.path.abspath(logger.get_logs_directory()), repo_path("logs"))
