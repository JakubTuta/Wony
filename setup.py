#!/usr/bin/env python3
"""
Wony setup — the required, single-file installer.

    python setup.py

Sets the whole app up and leaves it working: picks/creates the Python
environment, installs only the dependencies for the features you choose,
writes .env / config.yaml and the required folders, fetches the ready-made web
chat UI (or builds it with npm), then asks for every API key, credentials file,
permission and preference
those features need — checking each key against the service and running the
Spotify and Google sign-ins right here. The preferences are the same ones the
web app's Settings page offers, asked in the page's own words.

Re-run any time to add/remove modules: it reuses an existing venv, keeps your
.env and config.yaml, pre-marks what you already have, and SKIPS reinstalling
modules that are already set up — only the newly checked ones get installed.

    python setup.py configure

Just the keys, sign-ins and preferences, for finishing a service you skipped
or signing in again later. Nothing is installed.

The installer itself is stdlib only; the configure step runs after the install
and may use what it put there (the app's own config reader, the Spotify and
Google sign-in paths). The feature menu is a scrollable arrow-key checklist
(space to toggle, enter to confirm); on a non-interactive terminal it falls
back to a numeric toggle prompt.

    python setup.py update

After new code is in place (the tray's Update now runs it): reinstalls the
packages of the features already on, refreshes the web UI and drops settings
the new version no longer reads. Asks nothing.

    python setup.py wakeword

Separate guided flow for training a custom wake word (see training/). Picks
a phrase, optionally records real samples of you saying it, and wires
config.yaml — the actual (multi-hour, WSL/Colab) training step still runs on
its own.
"""

import io
import os
import re
import subprocess
import sys
import textwrap

if sys.version_info < (3, 10):
    print(
        "\nWony requires Python 3.10 or newer — you are running %s.\n"
        "Install a newer Python from https://www.python.org/downloads/ and re-run:\n\n"
        "    python setup.py\n" % sys.version.split()[0]
    )
    sys.exit(1)

if sys.version_info >= (3, 14):
    print(
        "\nNote: Wony's voice packages need Python 3.12 or 3.13 and may not install "
        "on %s.\n" % sys.version.split()[0]
    )

# Legacy Windows consoles crash on ✓/❯ glyphs — force UTF-8 + enable ANSI.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def _enable_ansi():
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


_enable_ansi()

ROOT = os.path.dirname(os.path.abspath(__file__))
REQ = os.path.join(ROOT, "requirements")
CONFIG = os.path.join(ROOT, "config.yaml")
CONFIG_EXAMPLE = os.path.join(ROOT, "config.example.yaml")
ENV_FILE = os.path.join(ROOT, ".env")
MARKER = os.path.join(ROOT, ".wony_setup")
VENV_DIR = os.path.join(ROOT, "venv")
CREDENTIALS = os.path.join(ROOT, "credentials")
GOOGLE_CREDENTIALS = os.path.join(CREDENTIALS, "google_credentials.json")
WEB = os.path.join(ROOT, "web")
WEB_INDEX = os.path.join(WEB, "dist", "index.html")

# The modules setup always installs. "ai", "status" and "employer" are always-on
# in the app itself (helpers/config.ALWAYS_ON) and are not written into
# enabled_modules; "basics" is a real choice that everyone gets by default.
ALWAYS_ON = ["basics"]


# key, label, requirement files, config module (None = run-mode/enhancement),
# default, description, external setup still needed.
FEATURES = [
    {
        "key": "voice",
        "label": "Voice — talk to Wony and hear it answer",
        "reqs": ["voice.txt"],
        "module": None,
        "default": False,
        "desc": "Speech in and out, done on this PC: nothing you say is sent anywhere.",
        "needs": "Downloads speech models now (0.5 to 1.5 GB, a few minutes). Uses an NVIDIA graphics card if you have one, otherwise the processor.",
    },
    {
        "key": "wakeword",
        "label": "Wake word — hands-free 'hey jarvis'",
        "reqs": ["wakeword.txt"],
        "module": None,
        "default": False,
        "desc": "Start a conversation by voice with no key press.",
        "needs": "Needs Voice. The built-in phrases work straight away; training your own is for developers (docs/developers.md).",
    },
    {
        "key": "tray",
        "label": "Tray icon and chat page (recommended)",
        "reqs": ["tray.txt", "server.txt"],
        "module": None,
        "default": True,
        "desc": "Wony runs in the background with an icon near the clock, and you chat with it in your browser.",
        "needs": "Nothing — setup downloads the chat page for you. Start Wony by double-clicking Wony.bat.",
    },
    {
        "key": "weather",
        "label": "Weather",
        "reqs": ["weather.txt"],
        "module": "weather",
        "default": True,
        "desc": "Current weather and forecasts.",
        "needs": "A free API key from openweathermap.org/api — setup asks for it.",
    },
    {
        "key": "maps",
        "label": "Maps & places",
        "reqs": ["maps.txt"],
        "module": "maps",
        "default": True,
        "desc": "Places near you and travel times. Free through OpenStreetMap.",
        "needs": "Nothing for the basics. A Google Maps key (needs a billing account) adds "
        "ratings, open-now, live traffic and public transport — setup explains.",
    },
    {
        "key": "web",
        "label": "Web search and page reading",
        "reqs": ["web.txt"],
        "module": "web",
        "default": True,
        "desc": "Search the web and read pages.",
        "needs": "Works out of the box (DuckDuckGo). Setup can add a Tavily key for better results.",
    },
    {
        "key": "browser",
        "label": "Web browsing (opens pages and clicks for you)",
        "reqs": ["browser.txt"],
        "module": None,
        "default": False,
        "desc": "\"Go to this page, open the Specs tab, find the battery size.\" Needs Web search.",
        "needs": "Uses Edge or Chrome if installed, otherwise downloads a small browser "
        "(~100 MB). Logged out only: no sign-ins, purchases or downloads.",
    },
    {
        "key": "scheduler",
        "label": "Timers, alarms & reminders",
        # Its deps ship in core.txt — every install needs a working timer.
        "reqs": ["core.txt"],
        "module": "scheduler",
        "default": True,
        "desc": "Timers and alarms that survive restarts, and can run another job when they fire.",
        "needs": "",
    },
    {
        "key": "system",
        "label": "Computer health (battery, disk, memory)",
        "reqs": ["system.txt"],
        "module": "system",
        "default": False,
        "desc": "Report battery level, free disk space, memory and network status.",
        "needs": "",
    },
    {
        "key": "pc",
        "label": "PC controls (volume, brightness, Wi-Fi, Bluetooth, the player)",
        "reqs": ["pc.txt"],
        "module": "pc",
        "default": True,
        "desc": "Say 'turn it down', 'brightness to 40', 'pause the music' or 'Wi-Fi off'.",
        "needs": "Windows only. Wi-Fi and Bluetooth only switch when you ask at this computer.",
    },
    {
        "key": "tasks",
        "label": "Google Tasks",
        "reqs": [],
        "module": "tasks",
        "default": False,
        "desc": "Your to-do list with due dates, in your Google account.",
        "needs": "A Google account (sign in under Settings). Changing tasks stays off until you allow it.",
    },
    {
        "key": "outlook",
        "label": "Outlook mail",
        "reqs": ["microsoft.txt"],
        "module": "outlook",
        "default": False,
        "desc": "Read, search and watch your Outlook or Hotmail inbox.",
        "needs": "A Microsoft account — setup signs you in. Sending stays off until you allow it.",
    },
    {
        "key": "outlook_calendar",
        "label": "Outlook Calendar",
        "reqs": ["microsoft.txt"],
        "module": "outlook_calendar",
        "default": False,
        "desc": "Read events, check availability, find free slots on your Microsoft calendar.",
        "needs": "A Microsoft account — setup signs you in. Writing stays off until you allow it.",
    },
    {
        "key": "todo",
        "label": "Microsoft To Do",
        "reqs": ["microsoft.txt"],
        "module": "todo",
        "default": False,
        "desc": "Your to-do list with due dates, in your Microsoft account.",
        "needs": "A Microsoft account. Changing tasks stays off until you allow it.",
    },
    {
        "key": "onedrive",
        "label": "OneDrive",
        "reqs": ["microsoft.txt"],
        "module": "onedrive",
        "default": False,
        "desc": "Find and read your OneDrive files; create documents and edit Excel sheets.",
        "needs": "A Microsoft account. Read only until you allow changes.",
    },
    {
        "key": "vault",
        "label": "Notes folder (Obsidian / Markdown)",
        "reqs": [],
        "module": "vault",
        "default": False,
        "desc": "Read, search and add to a folder of Markdown notes. Stays on this computer.",
        "needs": "The folder's path, which setup asks for. Adding to notes stays off until you allow it.",
    },
    {
        "key": "notes",
        # Stored in wony.db next to everything else — nothing to install.
        "reqs": [],
        "label": "Shopping & todo lists",
        "module": "notes",
        "default": True,
        "desc": "Keep written lists by voice: add an item, read one back, tick it off.",
        "needs": "",
    },
    {
        "key": "routines",
        # Stored in wony.db, and made of other modules' jobs — nothing to install.
        "reqs": [],
        "label": "Routines & morning briefing",
        "module": "routines",
        "default": True,
        "desc": "Named sets of steps you run by name. Ships with a briefing you can rewrite.",
        "needs": "",
    },
    {
        "key": "spotify",
        "label": "Spotify playback control",
        "reqs": [],
        "module": "spotify",
        "default": False,
        "desc": "Play, pause, skip, search, set volume.",
        "needs": "An app at developer.spotify.com/dashboard — setup asks for its ID and "
        "secret, then signs you in.",
    },
    {
        "key": "gmail",
        "label": "Gmail (read / search / monitor)",
        "reqs": ["google.txt"],
        "module": "gmail",
        "default": False,
        "desc": "Read, search and watch your inbox.",
        "needs": "A Google OAuth client file (Google Cloud Console) — setup asks for it and "
        "signs you in. Sending stays off until you allow it.",
    },
    {
        "key": "calendar",
        "label": "Google Calendar",
        "reqs": ["google.txt"],
        "module": "calendar",
        "default": False,
        "desc": "Read events, check availability, find free slots.",
        "needs": "The same Google OAuth client file as Gmail — setup asks for it and signs "
        "you in. Writing stays off until you allow it.",
    },
    {
        "key": "drive",
        "label": "Google Drive, Docs & Sheets",
        "reqs": ["google.txt"],
        "module": "drive",
        "default": False,
        "desc": "Find and read your Drive files; create and edit Docs and Sheets.",
        "needs": "The same Google OAuth client file as Gmail. Read only until you allow changes.",
    },
    {
        "key": "contacts",
        "label": "Google Contacts",
        "reqs": ["google.txt"],
        "module": "contacts",
        "default": False,
        "desc": "Look people up, and email or invite them by name.",
        "needs": "The same Google OAuth client file as Gmail. Read only until you allow changes.",
    },
    {
        "key": "phone",
        "label": "Phone calls",
        "reqs": [],
        "module": "phone",
        "default": False,
        "desc": "Say 'call Tom': Phone Link opens with his number, you press Call.",
        "needs": "A Google account with Contacts (where the numbers come from), and "
        "Windows' Phone Link app with your phone connected. Numbers never go to the AI.",
    },
    {
        "key": "screen",
        "label": "Screen reading",
        "reqs": ["screen.txt"],
        "module": "screen",
        "default": False,
        "desc": "Answer questions about the front window. Its screenshot goes to your AI provider.",
        "needs": "Downloads a text-reading model (tens of MB) the first time it is used.",
    },
    {
        "key": "desktop",
        "label": "Desktop control (apps, windows, clipboard)",
        "reqs": ["desktop.txt"],
        "module": "desktop",
        "default": False,
        "desc": "Open apps and games, manage windows, read/write clipboard, read and write files.",
        "needs": "Typing, clicking and writing files stay off until you allow them in Settings.",
    },
    {
        "key": "home_assistant",
        "label": "Home Assistant (whole-house control)",
        "reqs": [],
        "module": "home_assistant",
        "default": False,
        "desc": "Control lights, blinds, thermostats, locks, scenes and scripts.",
        "needs": "A long-lived access token from your Home Assistant profile → Security — "
        "setup asks for it and for the address. Locks and the garage stay off "
        "until you allow them.",
    },
    {
        "key": "telegram",
        "label": "Telegram (message Wony from your phone)",
        "reqs": [],
        "module": "telegram",
        "default": False,
        "desc": "Chat with Wony from Telegram, and get timers and reminders there too.",
        "needs": "A bot token from @BotFather in Telegram. Settings → Telegram then "
        "shows a pairing code to send your bot. Works only while Wony is running "
        "on this computer, and Telegram can see the conversation.",
    },
    {
        "key": "mcp",
        "label": "Extra tools from other programs (MCP servers)",
        "reqs": ["mcp.txt"],
        "module": "mcp",
        "default": False,
        "desc": "Plug in tools made by others, such as Notion or GitHub. For people who already know what an MCP server is.",
        "needs": "Add servers by asking Wony, e.g. \"add an MCP server called filesystem\".",
    },
    {
        "key": "semantic",
        "label": "Better memory (find things by meaning)",
        "reqs": ["semantic.txt"],
        "module": None,
        "default": False,
        "desc": "Finds past conversations, your documents and notes by what they mean, not only by exact words. Needed to search documents.",
        "needs": "Downloads a small model the first time it is used.",
    },
    {
        "key": "shazam",
        "label": "Song recognition (Shazam)",
        "reqs": ["shazam.txt"],
        "module": "shazam",
        "default": False,
        "desc": "Identify the song currently playing.",
        "needs": "",
    },
]

# Representative import per feature — used to detect what's already installed.
PROBE = {
    "voice": "kokoro_onnx",
    "wakeword": "openwakeword",
    "tray": "pystray",
    "web": "ddgs",
    "browser": "playwright",
    "scheduler": "apscheduler",
    "gmail": "googleapiclient",
    "calendar": "googleapiclient",
    "drive": "googleapiclient",
    "contacts": "googleapiclient",
    "outlook": "msal",
    "outlook_calendar": "msal",
    "todo": "msal",
    "onedrive": "msal",
    "screen": "mss",
    "desktop": "pyautogui",
    "mcp": "mcp",
    "semantic": "fastembed",
    "shazam": "shazamio",
    "system": "psutil",
    "pc": "pycaw",
}


def c(text, code):
    if os.environ.get("NO_COLOR") or not sys.stdout.isatty():
        return text
    return f"\033[{code}m{text}\033[0m"


def run_pip(args):
    cmd = [sys.executable, "-m", "pip", "install"] + args
    print(c("    $ " + " ".join(cmd[2:]), "90"))
    return subprocess.call(cmd)


# ── Talking to the person running this ────────────────────────────────────────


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


# ── Detection ─────────────────────────────────────────────────────────────────


def read_enabled_modules():
    if not os.path.exists(CONFIG):
        return set()
    names, in_block = set(), False
    with open(CONFIG, "r", encoding="utf-8") as fh:
        for line in fh:
            if line.rstrip("\n").startswith("enabled_modules:"):
                in_block = True
                continue
            if in_block:
                s = line.rstrip("\n")
                if s.strip().startswith("- "):
                    names.add(s.strip()[2:].split("#")[0].strip())
                elif s.strip() == "" or s.startswith(("#", "  ", "\t")):
                    continue
                else:
                    break
    return names


def detect():
    """Return (selected, detected). detected = genuinely present (module enabled
    in config OR package importable). selected = detected OR recommended default."""
    import importlib.util

    enabled = read_enabled_modules()
    selected, detected = {}, set()
    for f in FEATURES:
        present = bool(f["module"] and f["module"] in enabled)
        probe = PROBE.get(f["key"])
        if probe and not present:
            try:
                present = importlib.util.find_spec(probe) is not None
            except Exception:
                present = False
        if present:
            detected.add(f["key"])
        selected[f["key"]] = present or f["default"]
    return selected, detected


def core_installed():
    import importlib.util

    return all(importlib.util.find_spec(m) for m in ("anthropic", "yaml", "dotenv"))


# ── Interactive checklist (arrow keys) ──────────────────────────────────────────


def _read_key():
    if os.name == "nt":
        import msvcrt

        ch = msvcrt.getwch()
        if ch in ("\x00", "\xe0"):
            return {"H": "up", "P": "down"}.get(msvcrt.getwch(), "")
        if ch == "\r":
            return "enter"
        if ch == " ":
            return "space"
        if ch == "\x03":
            raise KeyboardInterrupt
        if ch == "\x1b":
            return "esc"
        return ch.lower()
    import termios
    import tty

    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        ch = sys.stdin.read(1)
        if ch == "\x1b":
            seq = sys.stdin.read(2)
            return {"[A": "up", "[B": "down"}.get(seq, "esc")
        if ch in ("\r", "\n"):
            return "enter"
        if ch == " ":
            return "space"
        if ch == "\x03":
            raise KeyboardInterrupt
        return ch.lower()
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)


def select_features(selected, detected):
    """nuxt-style checklist. Returns the chosen feature dicts."""
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return _select_numeric(selected, detected)

    keys = [f["key"] for f in FEATURES]
    cur = 0
    lines_drawn = 0

    def render():
        nonlocal lines_drawn
        if lines_drawn:
            sys.stdout.write(f"\033[{lines_drawn}A\033[0J")  # up + clear down
        buf = []
        buf.append(
            c("  Select features  ", "1;36")
            + c("(↑/↓ move · space toggle · a/n all/none · enter confirm)", "90")
        )
        buf.append(c(f"  Always installed: {', '.join(ALWAYS_ON)}", "90"))
        for i, f in enumerate(FEATURES):
            cursor = c("❯", "36") if i == cur else " "
            box = c("[x]", "32") if selected[f["key"]] else "[ ]"
            tick = c(" ✓", "32") if f["key"] in detected else ""
            label = c(f["label"], "1") if i == cur else f["label"]
            buf.append(f"  {cursor} {box} {label}{tick}")
        f = FEATURES[cur]
        buf.append("")
        buf.append(c("  " + f["desc"], "90"))
        buf.append(
            c("  needs: " + f["needs"], "90") if f["needs"] else c("  needs: —", "90")
        )
        out = "\n".join(buf)
        sys.stdout.write(out + "\n")
        sys.stdout.flush()
        lines_drawn = out.count("\n") + 1

    sys.stdout.write("\033[?25l")  # hide cursor
    try:
        while True:
            render()
            k = _read_key()
            if k == "up":
                cur = (cur - 1) % len(keys)
            elif k == "down":
                cur = (cur + 1) % len(keys)
            elif k == "space":
                selected[keys[cur]] = not selected[keys[cur]]
            elif k == "a":
                selected = {kk: True for kk in selected}
            elif k == "n":
                selected = {kk: False for kk in selected}
            elif k == "enter":
                break
            elif k == "esc":
                raise KeyboardInterrupt
    finally:
        sys.stdout.write("\033[?25h")  # show cursor
        sys.stdout.flush()

    return _finalize(selected)


def _select_numeric(selected, detected):
    while True:
        print(
            c(
                "\n  Select features (toggle by number, 'a' all, 'n' none, Enter to confirm)",
                "1",
            )
        )
        print(c(f"  Always installed: {', '.join(ALWAYS_ON)}", "90"))
        for i, f in enumerate(FEATURES, 1):
            box = c("[x]", "32") if selected[f["key"]] else "[ ]"
            tick = c(" ✓", "32") if f["key"] in detected else ""
            print(f"  {i:>2}. {box} {f['label']}{tick}")
        raw = input("  > ").strip().lower()
        if raw == "":
            break
        if raw == "a":
            selected = {k: True for k in selected}
            continue
        if raw == "n":
            selected = {k: False for k in selected}
            continue
        for tok in raw.replace(" ", "").split(","):
            if tok.isdigit() and 1 <= int(tok) <= len(FEATURES):
                key = FEATURES[int(tok) - 1]["key"]
                selected[key] = not selected[key]
    return _finalize(selected)


def _finalize(selected):
    keys = {k for k, v in selected.items() if v}
    if "wakeword" in keys and "voice" not in keys:
        print(c("\n  ! Wake word needs Voice — adding it too.", "33"))
        keys.add("voice")
    if "browser" in keys and "web" not in keys:
        print(c("\n  ! Web browsing needs Web search — adding it too.", "33"))
        keys.add("web")
    if "phone" in keys and "contacts" not in keys:
        print(c("\n  ! Phone calls look numbers up in Google Contacts — adding it too.", "33"))
        keys.add("contacts")
    return [f for f in FEATURES if f["key"] in keys]


# ── Environment (venv vs global) ────────────────────────────────────────────────


def choose_env():
    """Return (target_python, use_venv). Creates the venv if requested."""
    venv_py = (
        os.path.join(VENV_DIR, "Scripts", "python.exe")
        if os.name == "nt"
        else os.path.join(VENV_DIR, "bin", "python")
    )

    if os.path.exists(venv_py):
        print(c("  Found existing project venv (./venv) — using it.", "32"))
        return venv_py, True

    print(c("\n  Where should packages install?", "1"))
    print("    1) Project virtual env  ./venv   (recommended — isolated)")
    print("    2) Global Python                 (shared with your system)")
    choice = input("  Choose [1/2] (default 1): ").strip()
    if choice == "2":
        return sys.executable, False

    print("  Creating virtual env at ./venv ...")
    if subprocess.call([sys.executable, "-m", "venv", VENV_DIR]) != 0:
        print(c("  ✗ venv creation failed — falling back to global.", "31"))
        return sys.executable, False
    return venv_py, True


# ── File scaffolding ────────────────────────────────────────────────────────────


def ensure_dirs():
    for d in ("credentials", "models", "logs"):
        p = os.path.join(ROOT, d)
        if not os.path.isdir(p):
            os.makedirs(p, exist_ok=True)
            print(c(f"  ✓ created {d}/", "32"))


def ensure_env():
    """Create .env if it is missing. What goes in it is asked later, once the
    packages needed to check each key are installed."""
    if os.path.exists(ENV_FILE):
        return
    with open(ENV_FILE, "w", encoding="utf-8") as fh:
        fh.write("# Wony secrets — never commit this file.\n")
    ok("created .env")


def ensure_config():
    """Create config.yaml from the example. Returns whether one exists now."""
    if os.path.exists(CONFIG):
        return True
    if not os.path.exists(CONFIG_EXAMPLE):
        warn("config.example.yaml missing — cannot create config.yaml.")
        return False
    with open(CONFIG_EXAMPLE, "r", encoding="utf-8") as src, open(
        CONFIG, "w", encoding="utf-8"
    ) as dst:
        dst.write(src.read())
    ok("created config.yaml from config.example.yaml")
    return True


def repo_on_path():
    """Make the repo importable, so setup can call the app's own code."""
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)


def write_config(updates):
    """Set dotted keys in config.yaml, keeping its comments.

    helpers/config_writer.py is the one implementation of this, shared with the
    web UI's settings page; it is stdlib-only so it works here too, before any
    dependency has been installed.
    """
    repo_on_path()
    from helpers.config_writer import update as _update

    return _update(CONFIG, updates)


def config_value(dotted_key, default=None):
    """What config.yaml says now, read through the app's own config loader.
    Falls back to `default` before the install has put PyYAML there."""
    try:
        repo_on_path()
        from helpers.config import Config

        Config.load()
        return Config.get(dotted_key, default)
    except Exception:
        return default


def env_values():
    """Every KEY=value pair currently in .env.

    helpers/env_writer.py is the one implementation of this, shared with the
    web UI's settings page; it is stdlib-only so it works here too, before any
    dependency has been installed.
    """
    repo_on_path()
    from helpers.env_writer import read as _read

    return _read(ENV_FILE)


def env_set(updates):
    """Write keys into .env, keeping the rest of the file as the user left it."""
    repo_on_path()
    from helpers.env_writer import update as _update

    _update(ENV_FILE, updates)
    for key, value in updates.items():
        # The sign-in steps below read the keys back out of the environment.
        os.environ[key] = value


# ── Connect: keys, sign-ins and the permissions that need an answer ───────────


def http_request(url, headers=None, payload=None, form=None, timeout=15):
    """(status, body) for one HTTP call.

    A call that never got an answer is status 0. Every caller here asks "what
    did the service say about this key", and an exception is not an answer.
    """
    import urllib.error
    import urllib.parse
    import urllib.request

    data = None
    headers = dict(headers or {})
    if payload is not None:
        import json

        data = json.dumps(payload).encode("utf-8")
        headers.setdefault("Content-Type", "application/json")
    elif form is not None:
        data = urllib.parse.urlencode(form).encode("utf-8")
        headers.setdefault("Content-Type", "application/x-www-form-urlencoded")

    try:
        request = urllib.request.Request(url, data=data, headers=headers)
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except Exception:
        # A mistyped address is as much of a "no answer" as a dead server, and
        # it must not end the setup run.
        return 0, ""


def keep_existing(variable, current):
    """True when there is a saved value and the user wants to keep it."""
    if not current:
        return False
    print(f"  {variable} is already set ({mask(current)}).")
    return not confirm("Replace it?", default=False)


def ask_secret(label, variable, current):
    """Ask for a secret, offering the saved one without printing it back."""
    if keep_existing(variable, current):
        return current
    return ask(f"{label} (Enter to skip)")


def ask_key(variable, where, current, check, rejected_note=""):
    """Ask for one API key and check it against the service before saving it.

    Returns the key to use, or "" when the user skipped. A key the service
    rejects is never saved silently — the user decides what to do about it.
    """
    if keep_existing(variable, current):
        return current
    note(f"Get one at {where}")
    while True:
        key = ask(f"{variable} (Enter to skip)")
        if not key:
            return ""
        status = check(key)
        if status == 200:
            ok("Checked — the key works.")
            return key
        if status == 0:
            warn("Could not reach the service — saving the key unchecked.")
            return key
        warn(f"The service rejected this key (HTTP {status}).")
        if rejected_note:
            note(rejected_note)
        answer = choose(
            "What now?",
            [
                ("Type it again", "retry"),
                ("Save it anyway", "keep"),
                ("Skip for now", "skip"),
            ],
        )
        if answer == "keep":
            return key
        if answer == "skip":
            return ""


def gate(question, key, default=None):
    """Ask a yes/no setting. Safety gates ship off; the answer is written either
    way, so answering "no" on a re-run turns one back off. Returns the answer."""
    if default is None:
        default = bool(config_value(key, False))
    answer = confirm(question, default=default)
    write_config({key: answer})
    return answer


def _show_help(field):
    print()
    print(c(textwrap.fill(field["help"], 76, initial_indent="  . ", subsequent_indent="    "), "90"))
    if field["link"]:
        print(c(f"    {field['link']['text']}: {field['link']['url']}", "36"))


def _ask_value(field):
    label, value = field["label"], field["value"]
    if field["kind"] == "choice":
        names = field["choices"]
        options = [(field["choice_labels"].get(name, name), name) for name in names]
        current = names.index(str(value)) + 1 if str(value) in names else 1
        return choose(label, options, default=current)
    if field["kind"] == "number":
        low, high = field["min"], field["max"]
        if low is not None and high is not None:
            label += f" ({low:g} to {high:g})"
        return ask(label, f"{value:g}")
    return ask(label, "" if value is None else str(value))


def ask_setting(key, default=None):
    """Ask about one setting the Settings page also has, in that page's own
    words, and save the answer through the same validation. Enter keeps the
    current value; `default` replaces it for a yes/no. Returns the answer.

    The label, help and limits come from helpers/settings.py, so the two
    cannot describe one setting differently.
    """
    repo_on_path()
    from helpers import settings
    from helpers.config import Config

    Config.load()  # an earlier step may have written the file behind its back
    field = settings.describe_field(key)
    if field["help"]:
        _show_help(field)
    if field["kind"] == "toggle":
        return gate(f"{field['label']}?", key, default)
    while True:
        answer = _ask_value(field)
        try:
            settings.apply({key: answer})
            return answer
        except settings.SettingsError as e:
            warn(str(e))


def configure(chosen):
    """Ask for every key, file and permission the chosen features need, and
    finish what can be finished here. Returns what is still missing."""
    keys = {f["key"] for f in chosen}
    pending = []

    section("Connecting your services")
    if not interactive():
        note("This terminal cannot ask questions — no keys or sign-ins were set up.")
        return ["Keys and sign-ins: run 'python setup.py configure' in a terminal."]

    note("Press Enter to skip a question or keep the answer in [brackets].")
    note("Run 'python setup.py configure' to come back to this at any time.")
    note("Everything asked here is also on the Settings page.")

    env = env_values()
    step_assistant()
    step_ai(env, pending)
    if "weather" in keys:
        step_weather(env, pending)
    if "maps" in keys:
        step_maps(env)
    if keys & {"weather", "maps"}:
        step_location()
    if "web" in keys:
        step_web(env)
    if "spotify" in keys:
        step_spotify(env, pending)
    if keys & {"calendar", "outlook_calendar"}:
        step_working_day()
    if keys & GOOGLE_FEATURES:
        step_google(keys, pending)
    if keys & MICROSOFT_FEATURES:
        step_microsoft(keys, pending)
    if "home_assistant" in keys:
        step_home_assistant(env, pending)
    if "phone" in keys:
        step_phone()
    if "desktop" in keys:
        step_desktop()
    if "vault" in keys:
        step_vault()
    if "telegram" in keys:
        step_telegram(env, pending)
    if "mcp" in keys:
        step_mcp()
    if "voice" in keys:
        step_voice(keys)
    if "tray" in keys:
        step_startup()
    return pending


def step_assistant():
    section("About you")
    write_config(
        {
            "assistant.name": ask(
                "What should the assistant be called?",
                config_value("assistant.name", "Wony"),
            ),
            "assistant.owner_name": ask(
                "What should it call you?", config_value("assistant.owner_name", "User")
            ),
        }
    )
    ask_setting("assistant.personality")
    ask_setting("assistant.proactive.enabled")
    ask_setting("assistant.memory.learn_from_my_data")


# ── AI provider ───────────────────────────────────────────────────────────────

_OLLAMA_TAGS = "http://127.0.0.1:11434/api/tags"


def check_anthropic(key):
    return http_request(
        "https://api.anthropic.com/v1/models",
        {"x-api-key": key, "anthropic-version": "2023-06-01"},
    )[0]


def check_gemini(key):
    return http_request(
        "https://generativelanguage.googleapis.com/v1beta/models",
        {"x-goog-api-key": key},
    )[0]


_AI_PROVIDERS = {
    "anthropic": ("ANTHROPIC_API_KEY", "console.anthropic.com/settings/keys", check_anthropic),
    "gemini": ("GEMINI_API_KEY", "aistudio.google.com/apikey", check_gemini),
}


def step_ai(env, pending):
    section("AI provider — Wony cannot answer anything without one")
    _choose_provider(env, pending)
    ask_setting("ai.history.max_turns")
    _offer_smarter_answers()


def _offer_smarter_answers():
    """Only when it can be done: with a cloud key saved there is a smarter AI to
    ask; without one, a line saying how to get there and nothing to answer."""
    repo_on_path()
    from helpers.model import smarter_services

    if smarter_services():
        ask_setting("ai.smarter_answers")
    elif config_value("ai.provider") == "ollama":
        note(
            "Tip: a small model on this PC can hand a hard question to Claude or Gemini — "
            "only after you say yes each time. Add a key under Settings → AI to switch that on."
        )


def _choose_provider(env, pending):
    provider = choose(
        "Which service should answer?",
        [
            ("Anthropic (Claude) — paid, best answers, not used to train their models", "anthropic"),
            ("Google Gemini — free tier reviewed and used to train Google's models; a paid key isn't", "gemini"),
            ("Ollama — runs on this computer, no key, nothing leaves this PC, slower", "ollama"),
            ("Decide later", ""),
        ],
        default=_ai_default(env),
    )
    if not provider:
        pending.append("AI provider: none chosen — Wony cannot answer until one is set.")
        return
    if provider == "ollama":
        _setup_ollama(pending)
        return

    variable, where, check = _AI_PROVIDERS[provider]
    key = ask_key(variable, where, env.get(variable, ""), check)
    if not key:
        pending.append(f"AI provider: no {variable} yet ({where}).")
        return
    env_set({variable: key})
    write_config({"ai.provider": provider})
    ok(f"{provider} will answer for Wony.")


def _ai_default(env):
    """Pre-select what this machine already looks set up for."""
    provider = config_value("ai.provider") or (
        "gemini" if env.get("GEMINI_API_KEY") else ""
    )
    return {"anthropic": 1, "gemini": 2, "ollama": 3}.get(provider, 1)


def _ollama_models():
    """Model names Ollama holds locally, or None when it is not running."""
    import json

    status, body = http_request(_OLLAMA_TAGS, timeout=5)
    if status != 200:
        return None
    try:
        return [model.get("name", "") for model in json.loads(body).get("models", [])]
    except ValueError:
        return []


def _setup_ollama(pending):
    models = _ollama_models()
    if models is None:
        warn("Ollama is not running on this computer.")
        note("Install it from ollama.com, then run:  ollama pull llama3.1")
        pending.append("Ollama: not running — install it, then: ollama pull llama3.1")
    elif not models:
        warn("Ollama is running but has no models downloaded.")
        pending.append("Ollama: no model downloaded — run: ollama pull llama3.1")

    if models:
        model = choose(
            "Which model should Wony use?", [(name, name) for name in models]
        )
    else:
        model = ask(
            "Model to use once you have pulled it",
            config_value("ai.ollama_model", "llama3.1"),
        )
    write_config({"ai.provider": "ollama", "ai.ollama_model": model})
    ok(f"Ollama will answer with {model}.")


# ── Weather and web search ────────────────────────────────────────────────────


def check_weather(key):
    return http_request(
        f"https://api.openweathermap.org/data/2.5/weather?q=London&appid={key}"
    )[0]


def check_tavily(key):
    return http_request(
        "https://api.tavily.com/search",
        {"Authorization": f"Bearer {key}"},
        payload={"query": "wony setup check", "max_results": 1},
    )[0]


def step_weather(env, pending):
    section("Weather")
    key = ask_key(
        "WEATHER_API_KEY",
        "openweathermap.org/api — free, on the 'API keys' tab",
        env.get("WEATHER_API_KEY", ""),
        check_weather,
        rejected_note="A brand-new OpenWeather key can take up to two hours to start working.",
    )
    if key:
        env_set({"WEATHER_API_KEY": key})
    else:
        pending.append("Weather: no WEATHER_API_KEY yet (openweathermap.org/api).")
    note("Units follow your Windows region. Say \"remember I prefer Fahrenheit\" to change them.")


def check_google_maps(key):
    """The "IDs only" Text Search field mask is free, so checking costs nothing."""
    return http_request(
        "https://places.googleapis.com/v1/places:searchText",
        {"X-Goog-Api-Key": key, "X-Goog-FieldMask": "places.id"},
        payload={"textQuery": "pharmacy", "pageSize": 1},
    )[0]


_MAPS_KEY_STEPS = (
    "1. console.cloud.google.com -> Billing: add a billing account (a card is required).",
    "   Google gives a free monthly allowance; Wony counts its requests and goes back",
    "   to OpenStreetMap before the allowance runs out.",
    "2. APIs & Services -> Library: enable 'Places API (New)' and 'Routes API'.",
    "3. Credentials -> Create credentials -> API key. Restrict it to those two APIs.",
    "4. Optional: Quotas -> set a daily cap, so nothing can ever cost money.",
)

def step_maps(env):
    section("Maps & places")
    note("Works now, free, through OpenStreetMap: places near you, addresses, travel")
    note("time by car, bike or on foot, and map links. OpenStreetMap has no ratings,")
    note("no live traffic and no public transport, and opening hours are often missing.")
    print("\n  A Google Maps key adds ratings, open-now, live traffic and public transport:")
    for line in _MAPS_KEY_STEPS:
        print("  " + line)
    key = ask_key(
        "GOOGLE_MAPS_API_KEY",
        "console.cloud.google.com (optional — Enter keeps OpenStreetMap)",
        env.get("GOOGLE_MAPS_API_KEY", ""),
        check_google_maps,
        rejected_note="A new key can take a few minutes to start working. Check both APIs are enabled.",
    )
    if key:
        env_set({"GOOGLE_MAPS_API_KEY": key})
    ask_setting("modules.maps.travel_mode")


def step_location():
    """Weather and "near me" both start from where this computer is."""
    section("Where you are")
    _check_windows_location()
    ask_setting("assistant.home_address")


def _check_windows_location():
    """Wi-Fi-level location needs a Windows privacy switch most people never flip."""
    if os.name != "nt":
        return
    repo_on_path()
    try:
        from helpers.location import windows_status

        status = windows_status()
    except Exception as e:
        status = f"unavailable ({e})"
    if status.startswith("on"):
        ok(f"Windows location is {status}.")
        return
    warn(f"Windows location is {status}.")
    note("Settings -> Privacy & security -> Location: turn on 'Location services' and")
    note("'Let desktop apps access your location'. Without it Wony uses your home")
    note("address, or guesses from your internet connection (roughly the city).")
    if confirm("Open that Settings page now?", default=True):
        os.startfile("ms-settings:privacy-location")  # type: ignore[attr-defined]


def step_web(env):
    section("Web search")
    note("Search already works through DuckDuckGo. A Tavily key gives better results.")
    key = ask_key(
        "TAVILY_API_KEY",
        "tavily.com — free tier",
        env.get("TAVILY_API_KEY", ""),
        check_tavily,
    )
    if key:
        env_set({"TAVILY_API_KEY": key})


# ── Spotify ───────────────────────────────────────────────────────────────────

# Must match modules/spotify.py — Spotify only redirects to an address the app
# was registered with, and this is the one the code listens on.
_SPOTIFY_REDIRECT = "http://127.0.0.1:8888/callback"


def check_spotify(client_id, secret):
    """Ask Spotify whether these two values are a real app, before the browser
    step turns a typo into an error page nobody can read."""
    import base64

    basic = base64.b64encode(f"{client_id}:{secret}".encode()).decode()
    return http_request(
        "https://accounts.spotify.com/api/token",
        {"Authorization": f"Basic {basic}"},
        form={"grant_type": "client_credentials"},
    )[0]


def step_spotify(env, pending):
    section("Spotify")
    print("  1. Open developer.spotify.com/dashboard and create an app.")
    print(f"  2. Set its Redirect URI to exactly:  {_SPOTIFY_REDIRECT}")
    print("  3. Tick 'Web API', save, then copy both values from the app's settings.")

    client_id = ask_secret("Client ID", "SPOTIFY_CLIENT_ID", env.get("SPOTIFY_CLIENT_ID", ""))
    secret = ask_secret(
        "Client secret", "SPOTIFY_CLIENT_SECRET", env.get("SPOTIFY_CLIENT_SECRET", "")
    )
    if not (client_id and secret):
        pending.append("Spotify: no client ID and secret yet (developer.spotify.com/dashboard).")
        return

    status = check_spotify(client_id, secret)
    if status not in (200, 0):
        warn(f"Spotify rejected those values (HTTP {status}).")
        if not confirm("Save them anyway?", default=False):
            pending.append("Spotify: the client ID and secret were rejected.")
            return
    env_set({"SPOTIFY_CLIENT_ID": client_id, "SPOTIFY_CLIENT_SECRET": secret})

    if not confirm("Sign in to Spotify now? This opens your browser.", default=True):
        pending.append("Spotify: not signed in — run 'python setup.py configure'.")
        return
    _spotify_sign_in(pending)


def _spotify_sign_in(pending):
    """Run the app's own OAuth flow: building the service is what opens the
    browser and caches the tokens Wony uses later."""
    repo_on_path()
    try:
        from modules.spotify import Spotify

        Spotify()
        ok("Spotify signed in.")
    except Exception as e:
        warn(f"Spotify sign-in did not finish: {e}")
        pending.append("Spotify: sign-in unfinished — run 'python setup.py configure'.")


# ── Google (Gmail and Calendar) ───────────────────────────────────────────────

# The Google APIs each module talks to, as named in the Cloud Console library.
_GOOGLE_APIS = {
    "gmail": ["Gmail API"],
    "calendar": ["Google Calendar API"],
    "drive": ["Google Drive API", "Google Docs API", "Google Sheets API"],
    "contacts": ["People API"],
    "tasks": ["Google Tasks API"],
}
GOOGLE_FEATURES = set(_GOOGLE_APIS)


def _google_steps(keys):
    apis = [api for module in sorted(keys & GOOGLE_FEATURES) for api in _GOOGLE_APIS[module]]
    return (
        "1. Open console.cloud.google.com and pick (or create) a project.",
        f"2. APIs & Services -> Library: enable {', '.join(repr(a) for a in apis)}.",
        "3. OAuth consent screen: choose 'External', then press 'Publish app' so it is",
        "   In production. It stays unverified, which is fine for your own account —",
        "   in Testing, Google would sign Wony out every 7 days.",
        "4. Credentials -> Create credentials -> OAuth client ID -> Desktop app -> Download JSON.",
    )


_GOOGLE_SIGN_IN_NOTES = (
    "Google will say it 'hasn't verified this app'. It is your own app: click",
    "Advanced, then continue. Once the app is published (step 3) you sign in once",
    "per account.",
)


def step_google(keys, pending):
    wants = keys & GOOGLE_FEATURES
    section("Google — " + ", ".join(sorted(w.capitalize() for w in wants)))
    if wants & {"gmail", "calendar"}:
        ask_setting("ai.hide_mail_and_calendar")
    if not os.path.exists(GOOGLE_CREDENTIALS) and not _install_google_credentials(keys):
        pending.append("Google: credentials/google_credentials.json is still missing.")
        return

    # Before signing in: the switches decide what Google is asked for, and
    # switching one on afterwards would mean a second consent screen.
    if "gmail" in wants:
        gate(
            "May Wony send and delete email? (off: it saves drafts for you)",
            "modules.gmail.allow_write",
        )
    if "calendar" in wants:
        gate(
            "May Wony create, change and delete calendar events, and send invitations?",
            "modules.calendar.allow_write",
        )
    if "drive" in wants:
        gate(
            "May Wony create and change files in your Google Drive? (off: read only)",
            "modules.drive.allow_write",
        )
    if "contacts" in wants:
        gate(
            "May Wony add and change phone numbers in your Google Contacts? (off: read only)",
            "modules.contacts.allow_write",
        )
    if "tasks" in wants:
        gate(
            "May Wony add, tick off and delete tasks in your Google Tasks? (off: read only)",
            "modules.tasks.allow_write",
        )

    for line in _GOOGLE_SIGN_IN_NOTES:
        note(line)
    if confirm("Sign in to your Google account now? This opens your browser.", default=True):
        _google_sign_in(pending)
    else:
        pending.append("Google: not signed in — run 'python setup.py configure'.")


def _install_google_credentials(keys):
    """Put the downloaded OAuth client file where the app looks for it."""
    import shutil

    for line in _google_steps(keys):
        print("  " + line)

    found = _downloaded_google_json()
    source = found if found and confirm(f"Use {found}?", default=True) else ""
    while not source:
        source = ask("Path to the downloaded JSON (Enter to skip)").strip("\"'")
        if not source:
            return False
        if not os.path.isfile(source):
            warn(f"There is no file at {source}.")
            source = ""

    problem = _google_json_problem(source)
    if problem:
        warn(problem)
        return False

    os.makedirs(CREDENTIALS, exist_ok=True)
    shutil.copyfile(source, GOOGLE_CREDENTIALS)
    ok("saved credentials/google_credentials.json")
    return True


def _downloaded_google_json():
    """Newest OAuth client file sitting where a browser would have put it."""
    import glob

    folders = (os.path.join(os.path.expanduser("~"), "Downloads"), os.getcwd(), ROOT)
    found = []
    for folder in folders:
        for pattern in ("client_secret*.json", "*credentials*.json"):
            found += glob.glob(os.path.join(folder, pattern))
    found = [p for p in found if os.path.abspath(p) != GOOGLE_CREDENTIALS]
    return max(found, key=os.path.getmtime) if found else ""


def _google_json_problem(path):
    """Why this file cannot serve as the OAuth client, or "" when it can."""
    import json

    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            data = json.load(fh)
    except Exception as e:
        return f"That file is not readable JSON: {e}"
    if "installed" in data:
        return ""
    if "web" in data:
        return "That is a Web application client. Create it again as a 'Desktop app'."
    return "That JSON is not a Google OAuth client file."


# ── Microsoft (Outlook, Calendar, To Do, OneDrive) ────────────────────────────

MICROSOFT_FEATURES = {"outlook", "outlook_calendar", "todo", "onedrive"}


def step_microsoft(keys, pending):
    wants = keys & MICROSOFT_FEATURES
    section("Microsoft — " + ", ".join(sorted(w.replace("_", " ").title() for w in wants)))
    if wants & {"outlook", "outlook_calendar"} and not keys & {"gmail", "calendar"}:
        ask_setting("ai.hide_mail_and_calendar")

    # Before signing in: the switches decide what Microsoft is asked for, and
    # switching one on afterwards would mean a second consent screen.
    if "outlook" in wants:
        gate(
            "May Wony send and delete Outlook email? (off: it saves drafts for you)",
            "modules.outlook.allow_write",
        )
    if "outlook_calendar" in wants:
        gate(
            "May Wony create, change and delete Outlook events, and send invitations?",
            "modules.outlook_calendar.allow_write",
        )
    if "todo" in wants:
        gate(
            "May Wony add, tick off and delete tasks in Microsoft To Do? (off: read only)",
            "modules.todo.allow_write",
        )
    if "onedrive" in wants:
        gate(
            "May Wony create and change files in your OneDrive? (off: read only)",
            "modules.onedrive.allow_write",
        )

    note("Microsoft cannot take a permission back once you give it, so these answers are")
    note("what keeps Wony from changing things. Remove Wony later at account.microsoft.com.")
    if confirm("Sign in to your Microsoft account now? This opens your browser.", default=True):
        _microsoft_sign_in(pending)
    else:
        pending.append("Microsoft: not signed in — run 'python setup.py configure'.")


def _microsoft_sign_in(pending):
    """One consent for every Microsoft feature, through the same call the
    'authorize' job and the Sign in again button make."""
    repo_on_path()
    try:
        from helpers import microsoft_auth
        from helpers.accounts import Accounts
        from helpers.config import Config

        Config.load()  # the switches just answered decide what is asked for
        problem = microsoft_auth.unavailable()
        if problem:
            raise RuntimeError(problem)
        name = Accounts.primary("microsoft") or Accounts.add_account("microsoft", "microsoft")
        email = microsoft_auth.sign_in(name)
    except Exception as e:
        warn(f"Microsoft sign-in did not finish: {e}")
        pending.append(f"Microsoft: sign-in failed — {e}")
        return
    ok(f"Signed in as {email}." if email else "Signed in to Microsoft.")


def _google_sign_in(pending):
    """One consent for every Google feature, through the same call the
    'authorize' job and the Sign in again button make."""
    repo_on_path()
    try:
        from helpers import google_auth
        from helpers.accounts import Accounts
        from helpers.config import Config

        Config.load()  # the switches just answered decide what is asked for
        name = Accounts.primary("google") or Accounts.add_account("primary", "google")
        email = google_auth.sign_in(name)
    except Exception as e:
        warn(f"Google sign-in did not finish: {e}")
        pending.append(f"Google: sign-in failed — {e}")
        return
    ok(f"Signed in as {email}." if email else "Signed in to Google.")


# ── Home Assistant, desktop, voice, autostart ─────────────────────────────────


def check_home_assistant(base_url, token):
    return http_request(
        base_url.rstrip("/") + "/api/", {"Authorization": f"Bearer {token}"}
    )[0]


def step_home_assistant(env, pending):
    section("Home Assistant")
    base_url = ask(
        "Address you open Home Assistant at",
        config_value("modules.home_assistant.base_url", "http://homeassistant.local:8123"),
    )
    # People type what they see in the address bar, which drops the scheme.
    if base_url and "://" not in base_url:
        base_url = "http://" + base_url
    write_config({"modules.home_assistant.base_url": base_url})

    token = ask_key(
        "HOME_ASSISTANT_TOKEN",
        "your Home Assistant profile → Security → Long-lived access tokens",
        env.get("HOME_ASSISTANT_TOKEN", ""),
        lambda key: check_home_assistant(base_url, key),
    )
    if token:
        env_set({"HOME_ASSISTANT_TOKEN": token})
    else:
        pending.append("Home Assistant: no access token yet.")
    gate(
        "May Wony unlock doors, open the garage and disarm alarms?",
        "modules.home_assistant.allow_locks",
    )


def check_telegram(token):
    return http_request(f"https://api.telegram.org/bot{token}/getMe")[0]


def step_telegram(env, pending):
    section("Telegram")
    token = ask_key(
        "TELEGRAM_BOT_TOKEN",
        "the Telegram chat with @BotFather: send /newbot",
        env.get("TELEGRAM_BOT_TOKEN", ""),
        check_telegram,
    )
    if token:
        env_set({"TELEGRAM_BOT_TOKEN": token})
        note("Once Wony is running, Settings → Telegram shows a code. Send it to your bot to connect.")
        ask_setting("modules.telegram.forward_notifications")
    else:
        pending.append("Telegram: no bot token yet.")


def step_phone():
    section("Phone calls")
    note("Calls need two things besides this feature:")
    note("  1. Google Contacts (ticked above) — that is where the numbers come from.")
    note("     An Android phone already keeps its contacts there.")
    note("  2. Phone Link — open it from the Start menu and connect your phone, then")
    note("     Windows Settings → Apps → Default apps → Phone Link → set TEL to Phone Link.")
    note("Wony opens Phone Link with the number filled in; you press Call.")


def step_working_day():
    section("Your working day")
    ask_setting("modules.calendar.work_start_hour")
    ask_setting("modules.calendar.work_end_hour")


def step_desktop():
    section("Desktop control")
    gate(
        "May Wony type, click and write to the clipboard? (off: it can only look)",
        "modules.desktop.allow_actions",
    )
    ask_setting("modules.desktop.share_window_title")


def step_vault():
    section("Notes folder")
    ask_setting("modules.vault.path")
    gate(
        "May Wony add to your notes? (off: it can read and search them)",
        "modules.vault.allow_write",
    )


def step_mcp():
    section("MCP tool servers")
    gate(
        "May Wony start MCP servers itself? These are programs that run on this "
        "computer (off: it tells you the command instead)",
        "modules.mcp.allow_install",
    )


def step_voice(keys):
    section("Voice")
    ask_setting("voice.tts_voice")
    ask_setting("voice.speed")
    ask_setting("voice.volume")
    # Ticking the wake word in the checklist is asking for it, so Enter means yes.
    wake = "wakeword" in keys and ask_setting("voice.wake_word.enabled", default=True)
    if wake:
        ask_setting("voice.wake_word.phrase")
    # Pausing other apps' media uses System Media Transport Controls, which
    # only Windows has — elsewhere the setting is a no-op, so don't ask.
    if os.name == "nt":
        gate(
            "Pause your music and videos while Wony talks or listens?",
            "voice.media_pause.enabled",
        )
    if confirm("Fine-tune the microphone, hotkey and timing?", default=False):
        _fine_tune_voice(wake)


def _fine_tune_voice(wake):
    ask_setting("voice.input_device")
    ask_setting("voice.output_device")
    _ask_push_to_talk()
    ask_setting("voice.stt.silence_ms")
    if ask_setting("voice.conversation.enabled"):
        ask_setting("voice.conversation.follow_up_timeout")
    ask_setting("voice.barge_in.enabled")
    if wake:
        ask_setting("voice.wake_word.threshold")
    ask_setting("models.preload")


def _ask_push_to_talk():
    """Enter keeps the saved key, so switching it off takes a word."""
    repo_on_path()
    from helpers import settings

    key = "voice.hotkeys.push_to_talk"
    field = settings.describe_field(key)
    _show_help(field)
    answer = ask(f"{field['label']} (type off to switch it off)", field["value"] or "")
    settings.apply({key: "" if answer.lower() == "off" else answer})


def step_startup():
    section("When Wony starts")
    ask_setting("tray.notify_on_ready")
    ask_setting("tray.open_browser_on_start")
    if os.name != "nt":
        return
    if not confirm("Start Wony automatically when you log in?", default=False):
        return
    command = [sys.executable, os.path.join(ROOT, "wony.py"), "autostart", "install"]
    if subprocess.call(command) != 0:
        warn("Autostart was not installed — start Wony from Wony.bat instead.")


def set_wake_word_config(phrase, threshold=0.5):
    """Switch the wake word on for `phrase`. Wony finds models/<phrase>.onnx
    from the phrase itself (helpers/wakeword.custom_model_path)."""
    write_config({
        "voice.wake_word.enabled": True,
        "voice.wake_word.phrase": phrase,
        "voice.wake_word.threshold": threshold,
    })
    print(c(f'  ✓ voice.wake_word.phrase = "{phrase}" in config.yaml', "32"))


def _wsl_path(windows_path):
    """D:\\Projekty\\Wony\\x → /mnt/d/Projekty/Wony/x, so the training command
    printed below is this machine's, not the one it was written on."""
    drive, rest = os.path.splitdrive(os.path.abspath(windows_path))
    if not drive:
        return windows_path.replace("\\", "/")
    return f"/mnt/{drive[0].lower()}{rest.replace(os.sep, '/')}"


def cmd_wakeword():
    """Guided flow for a custom wake word: pick a phrase, optionally record
    real samples of it, wire config.yaml, print the training command. The
    multi-hour training itself always runs separately (WSL/Colab) — this
    only handles the parts that are quick and local."""
    import importlib.util

    print(c("\n  Custom wake word", "1;36"))
    print("  " + "-" * 50)
    if (
        importlib.util.find_spec("sounddevice") is None
        or importlib.util.find_spec("openwakeword") is None
    ):
        print(c("  Voice + Wake word aren't installed yet.", "33"))
        print("  Run 'python setup.py', select them, then come back to this command.")
        return

    phrase = input("  Phrase to train [hey wony]: ").strip() or "hey wony"
    stem = re.sub(r"[^a-z0-9]+", "_", phrase.lower()).strip("_") or "wake_word"

    print(
        c("\n  Recording yourself saying it (optional, but the single best thing", "1")
    )
    print("  you can do for accuracy — training also works with none at all).")
    count = input("  How many clips to record now? [15, 0 to skip]: ").strip()
    count = int(count) if count.isdigit() else 15
    if count > 0:
        subprocess.call(
            [
                sys.executable,
                os.path.join(ROOT, "training", "record_wake_word.py"),
                phrase,
                "--count",
                str(count),
            ]
        )

    set_wake_word_config(phrase, threshold=0.5)

    print(
        c(
            "\n  Next: train the model (see training/train_hey_wony.sh header comment,",
            "1",
        )
    )
    print(c("  or the notebook, for the full walkthrough):", "1"))
    print(
        f'    1. Set WAKE_PHRASE = "{phrase}" at the top of the training script/notebook.'
    )
    print(f"    2. WSL:   bash {_wsl_path(os.path.join(ROOT, 'training', 'train_hey_wony.sh'))}")
    print(
        "       Colab: open training/train_hey_wony.ipynb, Runtime -> GPU, run all cells."
    )
    print(
        f"  Recorded clips and config.yaml are already in place. Model lands at models/{stem}.onnx."
    )
    print("  When it's done: python wony.py doctor")


def prune_config():
    """Remove keys this version of Wony no longer reads from config.yaml.

    Left in place they look like working settings and do nothing. The old file
    is kept as config.yaml.bak.
    """
    if not os.path.exists(CONFIG):
        return
    try:
        repo_on_path()
        import yaml

        from helpers.config import dead_keys
        from helpers.config_writer import remove

        with io.open(CONFIG, "r", encoding="utf-8-sig") as fh:
            text = fh.read()
        raw = yaml.safe_load(text) or {}
    except Exception as e:
        warn(f"Could not check config.yaml for old settings: {e}")
        return
    dead = dead_keys(raw)
    if not dead:
        return
    _carry_over_port(raw)
    with io.open(CONFIG + ".bak", "w", encoding="utf-8") as bk:
        bk.write(text)
    removed = remove(CONFIG, dead)
    ok(f"removed old settings from config.yaml: {', '.join(removed)} (backup: config.yaml.bak)")


def _carry_over_port(raw):
    """server.port is now picked automatically — keep the one the user had, so
    their bookmark still works."""
    port = (raw.get("server") or {}).get("port")
    if not isinstance(port, int):
        return
    try:
        from helpers.memory_db import get_kv, set_kv

        if not get_kv("web.port", ""):
            set_kv("web.port", str(port))
    except Exception:
        pass


def apply_enabled_modules(chosen):
    if not ensure_config():
        return
    wanted = list(ALWAYS_ON) + [f["module"] for f in chosen if f["module"]]
    with io.open(CONFIG, "r", encoding="utf-8") as fh:
        backup = fh.read()
    with io.open(CONFIG + ".bak", "w", encoding="utf-8") as bk:
        bk.write(backup)
    write_config({"enabled_modules": wanted})
    ok(f"enabled_modules = {', '.join(wanted)}")


# ── The web UI (a built artifact, not a Python package) ───────────────────────

# Vite refuses to run below this, and the Node that ships with a distro is
# often older.
NODE_MIN = "Node 20.19+ (or 22.12+)"
NODE_INSTALL = "nodejs.org, or your package manager"
BUILD_BY_HAND = "cd web && npm install && npm run build"


def _npm():
    """Path to npm, or "" when Node is not installed."""
    import shutil

    return shutil.which("npm") or ""


def _node_too_old():
    """The version string when node is present but too old to build with,
    otherwise "" (which also covers "cannot tell")."""
    try:
        version = subprocess.check_output(
            ["node", "--version"], text=True, stderr=subprocess.DEVNULL
        ).strip()
    except Exception:
        return ""
    match = re.match(r"v(\d+)\.(\d+)", version)
    if not match:
        return ""
    major, minor = int(match.group(1)), int(match.group(2))
    # Vite's own range: ^20.19 || >=22.12.
    supported = major > 22 or (major == 22 and minor >= 12) or (major == 20 and minor >= 19)
    return "" if supported else version


def _web_built() -> bool:
    """True when web/dist/index.html exists *and* has content.

    Existence alone is not enough: a build killed partway through (running out
    of memory is the usual way) leaves a zero-byte index.html behind. That file
    passes an isfile() check, so setup calls the build done and skips it forever
    after, while the server happily serves `200 OK` with an empty body — a blank
    page, with no error anywhere to explain it.
    """
    try:
        return os.path.getsize(WEB_INDEX) > 0
    except OSError:
        return False


def build_web(chosen, refresh=False):
    """Put the web chat UI in place, and return what is still missing.

    This is the one gap the app cannot report itself: without web/dist the API
    still answers every request, so the browser gets a working server that has
    decided the page does not exist ({"detail":"Not found"}). web/dist is not
    in the repo, so a fresh clone never has one.

    The ready-made page from GitHub comes first, so nobody needs Node.js; a
    local build is for changes to the page itself, or when there is none.
    refresh: replace an existing page without asking (setup.py update).
    """
    if not any(f["key"] == "tray" for f in chosen):
        return []

    section("The web chat UI")
    built = _web_built()
    if built and not refresh:
        note("Already in place (web/dist).")
        if not (interactive() and confirm("Fetch it again?", default=False)):
            return []

    repo_on_path()
    from helpers.updates import download_web_ui

    problem = download_web_ui(os.path.join(WEB, "dist"))
    if not problem and _web_built():
        ok("downloaded the web chat page.")
        return []
    note(f"Building it here instead: {problem}.")

    npm = _npm()
    if not npm:
        if built:
            note("Keeping the page that was already there.")
            return []
        warn("No ready-made page could be fetched, and Node.js is not installed to build one.")
        note("Check the internet connection and run install.bat again.")
        return ["Web UI: not in place — run install.bat again once you are online."]

    outdated = _node_too_old()
    if outdated:
        warn(f"Node {outdated} is older than the build needs ({NODE_MIN}).")
        note(f"Upgrade from {NODE_INSTALL}.")

    note("This downloads the UI's packages — it takes a few minutes.")
    for step in (["install"], ["run", "build"]):
        print(c("    $ npm " + " ".join(step), "90"))
        if subprocess.call([npm] + step, cwd=WEB) != 0:
            warn(f"'npm {' '.join(step)}' failed — the web UI will not load.")
            note(
                "A machine with little RAM usually runs out of memory here: add swap, "
                "or build elsewhere and copy web/dist across."
            )
            return [f"Web UI: build failed — {BUILD_BY_HAND}"]

    if _web_built():
        ok("built web/dist — the chat UI has something to show.")
        return []
    if os.path.isfile(WEB_INDEX):
        warn("The build left web/dist/index.html empty — the page will be blank.")
        note(
            "That is what a build killed partway through looks like: add swap, or "
            "build elsewhere and copy web/dist across."
        )
        return [f"Web UI: web/dist/index.html is empty — {BUILD_BY_HAND}"]
    warn("The build finished but web/dist/index.html is not there.")
    return [f"Web UI: build produced no web/dist/index.html — {BUILD_BY_HAND}"]


# ── Install ─────────────────────────────────────────────────────────────────────


def install(chosen, detected):
    """Install what was chosen. Returns what did not work, one sentence each."""
    if core_installed():
        print(c("  . core already installed — skipped.", "90"))
    else:
        print(c("\n  Installing core...", "1;36"))
        if run_pip(["-r", os.path.join(REQ, "core.txt")]) != 0:
            print(c("  ✗ The basic install failed. Check your internet connection, then double-click install.bat again.", "31"))
            print(c("    If it keeps failing, the lines above say why.", "90"))
            sys.exit(1)

    new = [f for f in chosen if f["key"] not in detected]
    skipped = [f for f in chosen if f["key"] in detected]
    if skipped:
        print(
            c(
                f"  . skipping already-installed: {', '.join(f['key'] for f in skipped)}",
                "90",
            )
        )

    seen = set()
    problems = []
    for f in new:
        for rf in f["reqs"]:
            if rf in seen or not os.path.exists(os.path.join(REQ, rf)):
                continue
            seen.add(rf)
            print(c(f"\n  Installing {f['label']} ({rf})...", "1;36"))
            if run_pip(["-r", os.path.join(REQ, rf)]) != 0:
                print(c(f"  ✗ {rf} failed — continuing.", "31"))
                problems.append(f"{f['label']}: installing {rf} failed — run install.bat again.")

    _ensure_gpu_onnxruntime(chosen, new)
    _ensure_wony_exe()
    if any(f["key"] == "browser" for f in chosen):
        _ensure_browser()

    # Download Kokoro (TTS) + faster-whisper (STT) model files once here, then
    # pre-render cached voice clips. Downloading now (interactive terminal,
    # visible progress) means the runtime path loads with local_files_only=True
    # and never touches the network again — see helpers/recognizer.py.
    if any(f["key"] == "voice" for f in new):
        for script in (
            "download_kokoro.py",
            "download_whisper.py",
            "render_voice_clips.py",
        ):
            path = os.path.join(ROOT, "scripts", script)
            if os.path.exists(path):
                print(c(f"\n  Running {script}...", "1;36"))
                if subprocess.call([sys.executable, path]) != 0:
                    print(c(f"  ✗ {script} failed.", "31"))
                    problems.append(
                        f"Voice: {script} failed, so voice may not start — "
                        "check the internet connection and run install.bat again."
                    )
    return problems


def _ensure_browser():
    """Edge or Chrome serve as-is; without either, fetch Playwright's own
    headless Chromium so browsing works at all."""
    probe = (
        "from playwright.sync_api import sync_playwright\n"
        "with sync_playwright() as p:\n"
        "    for o in ({'channel': 'msedge'}, {'channel': 'chrome'}, {}):\n"
        "        try:\n"
        "            p.chromium.launch(headless=True, **o).close(); raise SystemExit(0)\n"
        "        except SystemExit: raise\n"
        "        except Exception: pass\n"
        "raise SystemExit(1)\n"
    )
    if subprocess.call([sys.executable, "-c", probe], stderr=subprocess.DEVNULL) == 0:
        print(c("  . a browser for web browsing is already there.", "90"))
        return
    print(c("\n  Downloading a small browser for web browsing (~100 MB)...", "1;36"))
    if subprocess.call([sys.executable, "-m", "playwright", "install", "--only-shell", "chromium"]) != 0:
        print(c("  ✗ browser download failed — run: python -m playwright install --only-shell chromium", "31"))


def _dist_installed(name):
    import importlib.metadata

    try:
        importlib.metadata.version(name)
        return True
    except importlib.metadata.PackageNotFoundError:
        return False


def _has_nvidia_gpu():
    import shutil

    return shutil.which("nvidia-smi") is not None


def _ensure_wony_exe():
    """Copy pythonw.exe → Wony.exe so Task Manager shows the process as 'Wony'."""
    scripts = os.path.join(VENV_DIR, "Scripts")
    src = os.path.join(scripts, "pythonw.exe")
    dst = os.path.join(scripts, "Wony.exe")
    if not os.path.isfile(src):
        return
    if os.path.isfile(dst):
        return  # already done
    try:
        import shutil

        shutil.copy2(src, dst)
        print(c("  ✓ created venv/Scripts/Wony.exe (process display name)", "32"))
    except Exception as e:
        print(c(f"  ! Could not create Wony.exe: {e}", "33"))


_ORT_GPU_SPEC = "onnxruntime-gpu<1.27"


def _ensure_gpu_onnxruntime(chosen, new):
    """Keep the GPU onnxruntime build when it makes sense; CPU everywhere else.

    Other feature requirements (wakeword, semantic, screen) pull the plain CPU
    `onnxruntime` package, which clobbers `onnxruntime-gpu`'s provider. When
    voice is selected on a CUDA machine, reinstall the GPU build whenever the
    CPU package has crept in. macOS has no CUDA build at all — never touch it.
    """
    if sys.platform == "darwin":
        return
    voice_selected = any(f["key"] == "voice" for f in chosen)
    if not voice_selected:
        return

    if not _has_nvidia_gpu():
        if any(f["key"] == "voice" for f in new):
            print(
                c(
                    "  . No NVIDIA GPU detected — voice will run on CPU "
                    "(fully supported, just slower).",
                    "90",
                )
            )
        return

    voice_new = any(f["key"] == "voice" for f in new)
    cpu_clobber = _dist_installed("onnxruntime") and _dist_installed("onnxruntime-gpu")
    if not voice_new and not cpu_clobber:
        return

    print(c("\n  Securing GPU onnxruntime build...", "1;36"))
    subprocess.call(
        [
            sys.executable,
            "-m",
            "pip",
            "uninstall",
            "-y",
            "onnxruntime",
            "onnxruntime-gpu",
        ]
    )
    # onnxruntime-gpu's CUDA provider needs the whole CUDA 12 runtime (cudart,
    # cuDNN, cuBLAS, cuFFT, cuRAND); the wheels supply it without a toolkit.
    # --no-deps: the plain build would otherwise be pulled back in. The <1.27 pin
    # is because 1.27 fails to load the CUDA provider against these wheels.
    if run_pip(["--no-deps", _ORT_GPU_SPEC]) != 0 or run_pip(
        ["-r", os.path.join(REQ, "voice-gpu.txt")]
    ) != 0:
        print(
            c("  ✗ the GPU build did not install — falling back to CPU build.", "31")
        )
        subprocess.call([sys.executable, "-m", "pip", "uninstall", "-y", "onnxruntime-gpu"])
        run_pip(["onnxruntime"])


def verify_install(chosen):
    """Probe each selected feature's key import and report what works."""
    import importlib
    import importlib.util

    importlib.invalidate_caches()
    print(c("\n  Verifying installed features", "1;36"))
    print("  " + "-" * 50)
    failures = []
    for f in chosen:
        probe = PROBE.get(f["key"])
        if not probe:
            print(f"  {c('✓', '32')} {f['label']} (no packages needed)")
            continue
        try:
            installed = importlib.util.find_spec(probe) is not None
        except Exception:
            installed = False
        if installed:
            print(f"  {c('✓', '32')} {f['label']}")
        else:
            failures.append(f)
            reqs = ", ".join(f["reqs"]) or "—"
            print(f"  {c('✗', '31')} {f['label']} — package '{probe}' missing.")
            print(
                c(
                    (
                        f"      fix: pip install -r requirements/{f['reqs'][0]}"
                        if f["reqs"]
                        else f"      fix: re-run python setup.py ({reqs})"
                    ),
                    "90",
                )
            )
    return failures


def write_marker(use_venv):
    import json

    data = {
        "completed": True,
        "python": sys.executable,
        "python_dir": os.path.dirname(os.path.abspath(sys.executable)),
        "venv": use_venv,
    }
    with open(MARKER, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
    ok("wrote .wony_setup — app unlocked.")


def show_pending(pending):
    if not pending:
        return
    print(c("  Still to finish:", "1"))
    for item in pending:
        print(f"     • {item}")
    note("Come back to these with:  python setup.py configure")


def run_doctor():
    """The app's own checklist — one report covering every module, so setup
    never grows a second opinion about what is working."""
    subprocess.call([sys.executable, os.path.join(ROOT, "wony.py"), "doctor"])


def next_steps(chosen, use_venv, pending):
    section("Done")
    show_pending(pending)
    tray = any(f["key"] == "tray" for f in chosen)
    # The web UI is a built artifact, and a missing one is silent: the API
    # answers fine and the browser is told the page does not exist.
    if tray and not _web_built():
        print(c("\n  The web page is missing: ", "1") + "run install.bat again once you are online.")

    py = os.path.relpath(sys.executable, ROOT) if use_venv else "python"
    # Matches install.bat's own closing line — one way to start Wony, not two
    # different-looking instructions depending which door the user came in.
    start = "Double-click Wony.bat" if tray else f"{py} wony.py text"
    print(c("\n  Start Wony:  ", "1") + start)
    print(c("  Check setup: ", "1") + f"{py} wony.py doctor")
    print()


# ── Main ─────────────────────────────────────────────────────────────────────────


def _relaunch_under_setup_python():
    """Switch to the interpreter .wony_setup recorded, if a different one is
    running this. The packages 'configure' needs (Google/Spotify auth, dotenv)
    live wherever the original install put them — typically ./venv — so
    running this under the system Python instead fails on import, not with
    a message that says why."""
    if not os.path.exists(MARKER):
        return
    import json

    try:
        with open(MARKER, "r", encoding="utf-8-sig") as fh:
            data = json.load(fh)
    except Exception:
        return
    want_py = data.get("python", "")
    if not want_py or not os.path.exists(want_py):
        return
    if os.path.normcase(os.path.abspath(want_py)) == os.path.normcase(
        os.path.abspath(sys.executable)
    ):
        return
    print(c(f"  → switching to {want_py}\n", "36"))
    os.execv(want_py, [want_py, os.path.abspath(__file__)] + sys.argv[1:])


def cmd_configure():
    """Re-run only the keys and sign-ins, for a service added or skipped later.
    Nothing is installed, so it works on whatever is already set up here."""
    _relaunch_under_setup_python()
    if not os.path.exists(CONFIG):
        warn("Nothing is installed yet — run 'python setup.py' first.")
        return
    ensure_env()
    prune_config()
    _, detected = detect()
    pending = configure([f for f in FEATURES if f["key"] in detected])
    # Nothing is installed here, so the UI is not built either — but it is
    # still the reason a finished-looking install shows nothing.
    if "tray" in detected and not _web_built():
        pending.append("Web UI: not in place — run install.bat again once you are online.")
    section("Done")
    show_pending(pending)
    print()


def cmd_update():
    """Bring an installed Wony up to the code now on disk. Asks nothing: the
    tray's Update now runs it with no one at a terminal."""
    _relaunch_under_setup_python()
    section("Updating Wony")
    _, detected = detect()
    chosen = [f for f in FEATURES if f["key"] in detected]
    failed = []
    # Every feature already on, not only new ones: the new code may need a
    # package its feature did not before. pip skips what is already satisfied.
    for rf in ["core.txt"] + list(dict.fromkeys(rf for f in chosen for rf in f["reqs"])):
        if os.path.exists(os.path.join(REQ, rf)) and run_pip(["-r", os.path.join(REQ, rf)]) != 0:
            failed.append(rf)
    _ensure_gpu_onnxruntime(chosen, [])
    prune_config()
    pending = build_web(chosen, refresh=True)
    show_pending(pending + [f"Packages: {rf} failed to install" for rf in failed])
    if failed:
        sys.exit(1)


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "wakeword":
        cmd_wakeword()
        return
    if len(sys.argv) > 1 and sys.argv[1] == "configure":
        cmd_configure()
        return
    if len(sys.argv) > 1 and sys.argv[1] == "update":
        cmd_update()
        return

    print(c("\n  Wony setup", "1;36"))
    print("  " + "-" * 50)
    print(f"  Python {sys.version.split()[0]}  ({sys.executable})")

    staged = "--staged" in sys.argv
    use_venv = "--venv=1" in sys.argv

    if not staged:
        target, use_venv = choose_env()
        if os.path.normcase(os.path.abspath(target)) != os.path.normcase(
            os.path.abspath(sys.executable)
        ):
            # Re-launch under the chosen interpreter and continue there.
            print(c(f"  → switching to {target}\n", "36"))
            os.execv(
                target,
                [
                    target,
                    os.path.abspath(__file__),
                    "--staged",
                    f"--venv={1 if use_venv else 0}",
                ],
            )

    print(c("\n  Upgrading pip...", "90"))
    subprocess.call(
        [sys.executable, "-m", "pip", "install", "--upgrade", "pip", "--quiet"]
    )

    ensure_dirs()
    ensure_env()
    ensure_config()

    selected, detected = detect()
    chosen = select_features(selected, detected)
    print(
        c("\n  Selected: ", "1")
        + (", ".join(f["label"] for f in chosen) or "core only")
    )
    if not confirm("Proceed?", default=True):
        print("  Aborted — no changes installed.")
        return

    pending = install(chosen, detected)
    prune_config()
    apply_enabled_modules(chosen)
    verify_install(chosen)
    pending += build_web(chosen)
    # Before the questions: the marker unlocks wony.py, which the autostart
    # step runs, and the sign-in steps import what was just installed.
    write_marker(use_venv)
    pending += configure(chosen)
    print()
    if interactive() and confirm("Run the full setup check now?", default=True):
        run_doctor()
    next_steps(chosen, use_venv, pending)


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        # EOFError: the questions below run for a while, and a terminal that
        # closes mid-answer should read as "cancelled", not as a crash.
        sys.stdout.write("\033[?25h")
        print("\n  Cancelled.")
        sys.exit(130)
