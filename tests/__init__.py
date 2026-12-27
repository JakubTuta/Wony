"""Every test run gets its own database and log folder, never the user's.

Set before anything from Wony is imported, and as environment variables so the
processes some tests start get them too.
"""
import atexit
import os
import shutil
import tempfile

_scratch = tempfile.mkdtemp(prefix="wony-tests-")
os.environ["WONY_DB_FILE"] = os.path.join(_scratch, "wony.db")
os.environ["WONY_LOG_DIR"] = os.path.join(_scratch, "logs")
# Registered first, so it runs after the database and log files are closed.
atexit.register(shutil.rmtree, _scratch, ignore_errors=True)
