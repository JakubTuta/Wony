"""The jobs the web page and the panel call by name."""
import os
import pathlib
import re
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestFrontendJobNames(unittest.TestCase):
    def test_no_front_end_calls_a_job_that_is_gone(self) -> None:
        """/api/invoke answers an unknown name with a message the button drops
        on the floor, so a renamed job fails silently in the web UI or on the
        panel."""
        defined = set()
        for entry in pathlib.Path(_REPO_ROOT, "modules").glob("*.py"):
            defined.update(re.findall(r"^\s*def (\w+)\(", entry.read_text(encoding="utf-8"), re.MULTILINE))

        front_ends = {
            os.path.join("web", "src"): (r"invokeJob\(\s*'(\w+)'", (".ts", ".tsx")),
            # signature("name", ...) names a job on the confirm sheet, which
            # must not promise one that is gone.
            "kiosk": (r"(?:invokeJob|signature)\(\s*[\"'](\w+)[\"']", (".qml", ".mjs")),
        }
        for folder, (call, suffixes) in front_ends.items():
            with self.subTest(front_end=folder):
                called = set()
                for path in pathlib.Path(_REPO_ROOT, folder).rglob("*"):
                    if path.suffix in suffixes and "tests" not in path.parts:
                        called.update(re.findall(call, path.read_text(encoding="utf-8")))
                self.assertTrue(called, "no job calls found; did the pattern change?")
                self.assertFalse(called - defined, f"calls jobs that do not exist: {sorted(called - defined)}")
