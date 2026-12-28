"""Talking to the person running setup. Standard library only."""

import os
import sys


def prepare():
    """Legacy Windows consoles crash on ✓/❯ glyphs — force UTF-8 and enable ANSI."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    if os.name != "nt":
        return
    try:
        import ctypes

        k = ctypes.windll.kernel32
        h = k.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        k.GetConsoleMode(h, ctypes.byref(mode))
        k.SetConsoleMode(h, mode.value | 0x0004)  # ENABLE_VIRTUAL_TERMINAL_PROCESSING
    except Exception:
        pass


def c(text, code):
    if os.environ.get("NO_COLOR") or not sys.stdout.isatty():
        return text
    return f"\033[{code}m{text}\033[0m"


def interactive():
    return sys.stdin.isatty() and sys.stdout.isatty()


def section(title):
    print(c(f"\n  {title}", "1;36"))
    print("  " + "-" * 50)


def ok(message):
    print(c(f"  ✓ {message}", "32"))


def warn(message):
    print(c(f"  ! {message}", "33"))


def note(message):
    print(c(f"  . {message}", "90"))


def ask(question, default=""):
    answer = input(f"  {question}{f' [{default}]' if default else ''}: ").strip()
    return answer or default


def confirm(question, default=True):
    answer = input(f"  {question} {'[Y/n]' if default else '[y/N]'} ").strip().lower()
    return default if not answer else answer in ("y", "yes")


def choose(question, options, default=1):
    """One-of-N menu. `options` are (label, value) pairs; returns the value."""
    print(c("\n  " + question, "1"))
    for number, (label, _) in enumerate(options, 1):
        print(f"    {number}) {label}")
    raw = input(f"  Choose [1-{len(options)}] (default {default}): ").strip()
    picked = int(raw) if raw.isdigit() and 1 <= int(raw) <= len(options) else default
    return options[picked - 1][1]


def mask(secret):
    """Enough of a saved secret to recognise, not enough to read out."""
    return "•" * len(secret) if len(secret) <= 8 else secret[:4] + "…" + secret[-4:]
