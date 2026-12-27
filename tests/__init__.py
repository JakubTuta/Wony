"""Every test run gets its own database, cache and log folder, never the user's.

Set before anything from Wony is imported, and as environment variables so the
processes some tests start get them too.
"""
import atexit
import os
import shutil
import tempfile
import unittest

_scratch = tempfile.mkdtemp(prefix="wony-tests-")
os.environ["WONY_DB_FILE"] = os.path.join(_scratch, "wony.db")
os.environ["WONY_LOG_DIR"] = os.path.join(_scratch, "logs")
os.environ["WONY_CACHE_FILE"] = os.path.join(_scratch, "cache.json")
# Registered first, so it runs after the database and log files are closed.
atexit.register(shutil.rmtree, _scratch, ignore_errors=True)

from helpers import edition  # noqa: E402

# For what only one edition has. CI runs the whole suite once as each
# (WONY_EDITION=pc and WONY_EDITION=panel).
pc_only = unittest.skipUnless(edition.is_pc(), "a PC feature")
panel_only = unittest.skipUnless(edition.is_panel(), "a panel feature")
