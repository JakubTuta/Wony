"""Every Config.get("a.b.c") key must resolve against the settings schema. One that does
not returns the caller's default forever: the setting looks supported and cannot be
changed.
"""
import glob
import os
import re
import unittest

from pydantic import BaseModel

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_KEY_CALL = re.compile(r"""Config\.get\(\s*["']([A-Za-z0-9_.]+)["']""")
_SEARCH_PATTERNS = ("helpers/**/*.py", "modules/**/*.py", "*.py")

_MISSING = object()


def _dead_keys(node: dict, model: type, prefix: str = "") -> list:
    """Dotted paths in `node` that the schema silently drops (extra='ignore')."""
    dead: list = []
    for key, value in node.items():
        field = model.model_fields.get(key)
        if field is None:
            dead.append(f"{prefix}{key}")
        elif isinstance(value, dict) and isinstance(field.annotation, type) and issubclass(field.annotation, BaseModel):
            dead += _dead_keys(value, field.annotation, f"{prefix}{key}.")
    return dead


def _all_keys() -> dict:
    keys: dict = {}
    for pattern in _SEARCH_PATTERNS:
        for path in glob.glob(os.path.join(_REPO_ROOT, pattern), recursive=True):
            with open(path, "r", encoding="utf-8") as fh:
                source = fh.read()
            for match in _KEY_CALL.finditer(source):
                lineno = source[: match.start()].count("\n") + 1
                rel = os.path.relpath(path, _REPO_ROOT)
                keys.setdefault(match.group(1), f"{rel}:{lineno}")
    return keys


def _leaves(node: dict, prefix: tuple = ()):
    for key, value in node.items():
        if isinstance(value, dict):
            yield from _leaves(value, prefix + (key,))
        else:
            yield prefix + (key,), value


class TestConfigKeys(unittest.TestCase):
    def test_every_key_resolves(self) -> None:
        from helpers.core.config import Config

        Config.load(os.path.join(_REPO_ROOT, "config.example.yaml"))

        unresolved = []
        for key, where in sorted(_all_keys().items()):
            if Config.get(key, _MISSING) is _MISSING:
                unresolved.append(f"  {key}  ({where})")

        self.assertFalse(
            unresolved,
            "Config keys that do not exist in the schema — these silently fall "
            "back to their default and can never be set:\n" + "\n".join(unresolved),
        )

    def test_example_config_matches_schema(self) -> None:
        """config.example.yaml must not document keys the schema drops."""
        self._assert_no_dead_keys("config.example.yaml")

    def test_example_values_are_the_schema_defaults(self) -> None:
        """Deleting a line from config.yaml must not change behaviour."""
        import yaml

        from helpers.core.config import AppSettings

        with open(os.path.join(_REPO_ROOT, "config.example.yaml"), encoding="utf-8") as fh:
            example = yaml.safe_load(fh) or {}
        AppSettings._yaml_file = None
        try:
            defaults = AppSettings().model_dump()
        finally:
            from helpers.core.config import Config

            Config.load()

        drift = []
        for path, value in _leaves(example):
            node = defaults
            for part in path:
                node = node[part]
            if node != value:
                drift.append(f"  {'.'.join(path)}: example={value!r} schema={node!r}")
        self.assertFalse(drift, "config.example.yaml disagrees with the schema:\n" + "\n".join(drift))

    def _assert_no_dead_keys(self, filename: str) -> None:
        import yaml

        from helpers.core.config import AppSettings

        with open(os.path.join(_REPO_ROOT, filename), encoding="utf-8") as fh:
            raw = yaml.safe_load(fh) or {}

        dead = _dead_keys(raw, AppSettings)
        self.assertFalse(
            dead,
            f"{filename} sets keys the schema ignores — they look like working "
            f"settings but do nothing:\n  " + "\n  ".join(dead),
        )
