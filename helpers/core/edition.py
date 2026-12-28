"""Which Wony this is: the Windows app, or the Raspberry Pi touch panel.

Both are built from one codebase. The panel has no microphone, speaker or
keyboard and runs no desktop or PC jobs, so a module, a setting or a message
can differ between them. Everything that does asks here.

The answer is fixed for the life of the process: modules and settings are
registered at import time.
"""
import inspect
import json
import os
import re
import sys
import typing

from helpers.core.paths import repo_path

PC = "pc"
PANEL = "panel"
EDITIONS = (PC, PANEL)

# Written by setup.py on success.
SETUP_FILE = repo_path(".wony_setup")
CONFIG_FILE = repo_path("config.yaml")

# Where Linux names the board it runs on.
_BOARD_FILE = "/proc/device-tree/model"

T = typing.TypeVar("T")


def _from_setup() -> str:
    try:
        # utf-8-sig: tolerate a BOM (PowerShell may write one).
        with open(SETUP_FILE, encoding="utf-8-sig") as fh:
            value = json.load(fh).get("edition", "")
    except (OSError, ValueError, AttributeError):
        return ""
    return value if value in EDITIONS else ""


def _has_panel_settings() -> bool:
    try:
        with open(CONFIG_FILE, encoding="utf-8-sig") as fh:
            return any(line.startswith("kiosk:") for line in fh)
    except (OSError, ValueError):
        return False


def _on_a_raspberry_pi() -> bool:
    if sys.platform != "linux":
        return False
    try:
        with open(_BOARD_FILE, encoding="utf-8", errors="replace") as fh:
            return "Raspberry Pi" in fh.read()
    except OSError:
        return False


def detect() -> str:
    """WONY_EDITION, else what setup recorded, else what the install looks
    like. A panel set up before there were editions has neither of the first
    two, so its kiosk settings or its board say what it is."""
    named = os.environ.get("WONY_EDITION", "").strip().lower()
    if named in EDITIONS:
        return named
    return _from_setup() or (PANEL if _has_panel_settings() or _on_a_raspberry_pi() else PC)


NAME = detect()

# The settings file a fresh config.yaml is copied from. Two files, so a new PC
# install never carries the panel's kiosk section, which is how a panel is told
# apart when nothing else says.
EXAMPLE_CONFIG = "config.panel.example.yaml" if NAME == PANEL else "config.example.yaml"


def is_panel() -> bool:
    return NAME == PANEL


def is_pc() -> bool:
    return NAME == PC


def add_feature(feature: str) -> str:
    """How to add something that is missing, as a sentence for the user."""
    if NAME == PANEL:
        return "Run './wony.sh setup' again."
    return f"Run install.bat again and tick {feature}."


def on_panel(
    *,
    without: typing.Tuple[str, ...] = (),
    choices: typing.Optional[typing.Dict[str, typing.Tuple[str, ...]]] = None,
    reword: typing.Tuple[typing.Tuple[str, str], ...] = (),
) -> typing.Callable[[typing.Callable], typing.Callable]:
    """For a job that does less on the panel: hide the parameters and choices
    that need the PC from the model, and reword the docstring it reads. The
    function itself is unchanged, and the PC gets it as written.

    reword: (old, new) pairs; whitespace in `old` matches any line wrapping.
    Each must be found, so a docstring edit cannot silently undo one.
    """
    def apply(func: typing.Callable) -> typing.Callable:
        if NAME != PANEL:
            return func
        signature = inspect.signature(func)
        func.__signature__ = signature.replace(
            parameters=[p for name, p in signature.parameters.items() if name not in without]
        )
        if choices:
            func.__annotations__ = {
                **func.__annotations__, **{name: typing.Literal[values] for name, values in choices.items()}
            }
        doc = inspect.getdoc(func) or ""
        for old, new in reword:
            pattern = r"\s+".join(re.escape(word) for word in old.split())
            doc, found = re.subn(pattern, lambda _: new, doc)
            if not found:
                raise ValueError(f"{func.__name__}: nothing to reword for {old!r}")
        func.__doc__ = doc
        return func

    return apply


def pick(pc: T, panel: T) -> T:
    """The one of two values that belongs to this edition, for wording and
    defaults that differ."""
    return panel if NAME == PANEL else pc
