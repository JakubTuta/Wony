"""Packages that core code imports must be in requirements/core.txt: a fresh
install only has what setup put there, and an import at the top of a module that
every start loads fails the whole start, not just the feature.

Run directly: python tests/test_core_requirements.py
"""
import ast
import os
import re
import sys
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _REPO_ROOT)

# Import name -> the line in core.txt that provides it, for what core code imports.
_PROVIDED_BY = {"PIL": "Pillow", "yaml": "PyYAML", "dotenv": "python-dotenv", "numpy": "numpy"}


def _core_requirements() -> set:
    with open(os.path.join(_REPO_ROOT, "requirements", "core.txt"), encoding="utf-8") as handle:
        lines = [line.split("#")[0].strip() for line in handle]
    # The name alone: "Pillow<14" provides Pillow.
    return {re.split(r"[<>=!~;\[ ]", line)[0].lower() for line in lines if line}


def _top_level_imports(path: str) -> set:
    with open(path, encoding="utf-8") as handle:
        tree = ast.parse(handle.read())
    found = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            found |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            found.add(node.module.split(".")[0])
    return found


class TestCoreRequirements(unittest.TestCase):
    def test_what_helpers_import_at_the_top_is_in_core_requirements(self) -> None:
        listed = _core_requirements()
        helpers = os.path.join(_REPO_ROOT, "helpers")
        for name in sorted(os.listdir(helpers)):
            if not name.endswith(".py"):
                continue
            for module in _top_level_imports(os.path.join(helpers, name)):
                package = _PROVIDED_BY.get(module)
                if package is None:
                    continue
                with self.subTest(file=name, imports=module):
                    self.assertIn(package.lower(), listed)


if __name__ == "__main__":
    sys.exit(0 if unittest.main(exit=False).result.wasSuccessful() else 1)
