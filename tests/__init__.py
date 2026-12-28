"""Every test run gets its own database, cache and log folder, never the user's.

Set before anything from Wony is imported, and as environment variables so the
processes some tests start get them too.
"""
import atexit
import importlib.util
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

# Jobs print their answers, and a redirected Windows console cannot encode all
# of them.
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(errors="replace")

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_scratch = tempfile.mkdtemp(prefix="wony-tests-")
os.environ["WONY_DB_FILE"] = os.path.join(_scratch, "wony.db")
os.environ["WONY_LOG_DIR"] = os.path.join(_scratch, "logs")
os.environ["WONY_CACHE_FILE"] = os.path.join(_scratch, "cache.json")
# Registered first, so it runs after the database and log files are closed.
atexit.register(shutil.rmtree, _scratch, ignore_errors=True)

from helpers.core import edition  # noqa: E402

# For what only one edition has. CI runs the whole suite once as each
# (WONY_EDITION=pc and WONY_EDITION=panel).


def fresh_database(add_cleanup) -> None:
    """Point memory_db at an empty database until the cleanups run: pass
    self.addCleanup, or cls.addClassCleanup from setUpClass."""
    from helpers.memory import memory_db

    original = memory_db._DB_FILE

    def restore() -> None:
        memory_db.close()
        memory_db._DB_FILE = original

    memory_db.close()
    memory_db._DB_FILE = os.path.join(tempfile.mkdtemp(prefix="db-", dir=_scratch), "test.db")
    add_cleanup(restore)


def load_app():
    """A test client on the web server, with the example config and every module."""
    from fastapi.testclient import TestClient

    from helpers.core.config import Config

    Config.load(os.path.join(_REPO_ROOT, "config.example.yaml"))
    import modules  # noqa: F401  (import triggers discover_services)
    from helpers.web.web_app import build_app

    return TestClient(build_app(), base_url="http://127.0.0.1:8123")


def load_setup():
    """setup.py as a fresh module."""
    spec = importlib.util.spec_from_file_location("setup_under_test", os.path.join(_REPO_ROOT, "setup.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def patched_config(modules, switches=None):
    """Patches for Config so `modules` are on and `switches` (dotted key -> bool) set."""
    switches = switches or {}
    return (
        mock.patch("helpers.core.config.Config.is_module_enabled", side_effect=lambda m: m in modules),
        mock.patch("helpers.core.config.Config.get", side_effect=lambda key, default=None: switches.get(key, default)),
    )


pc_only = unittest.skipUnless(edition.is_pc(), "a PC feature")
panel_only = unittest.skipUnless(edition.is_panel(), "a panel feature")
