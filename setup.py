#!/usr/bin/env python3
"""
Wony setup — the required, single-file installer.

    ./wony.sh setup

Sets the whole app up and leaves it working: picks/creates the Python
environment, installs only the dependencies for the features you choose,
writes .env / config.yaml and the required folders, installs the touch panel's
system packages with apt, then asks for every API key, credentials file, permission and
preference those features need — checking each key against the service and
running the Spotify, Google and Microsoft sign-ins right here. The preferences are the
same ones the Settings screen offers, asked in the screen's own words.

Re-run any time to add/remove modules: it reuses an existing venv, keeps your
.env and config.yaml, pre-marks what you already have, and SKIPS reinstalling
modules that are already set up — only the newly checked ones get installed.

    ./wony.sh setup configure

Just the keys, sign-ins and preferences, for finishing a service you skipped
or signing in again later. Nothing is installed.

The installer itself is stdlib only; the configure step runs after the install
and may use what it put there (the app's own config reader, the Spotify, Google
and Microsoft sign-in paths). The feature menu is a scrollable arrow-key
checklist (space to toggle, enter to confirm); on a non-interactive terminal it
falls back to a numeric toggle prompt.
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
        "    ./wony.sh setup\n" % sys.version.split()[0]
    )
    sys.exit(1)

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
KIOSK = os.path.join(ROOT, "kiosk")

# The modules setup always installs. "ai", "status" and "employer" are always-on
# in the app itself (helpers/config.ALWAYS_ON) and are not written into
# enabled_modules; "basics" is a real choice that everyone gets by default.
ALWAYS_ON = ["basics"]


# key, label, requirement files, config module (None = run-mode/enhancement),
# default, description, external setup still needed.
FEATURES = [
    {
        "key": "kiosk",
        "label": "Kiosk — the touch panel and its API (recommended run mode)",
        "reqs": ["server.txt"],
        "module": None,
        "default": True,
        "desc": "Run Wony as a wall panel: tap tiles, devices and routines — touch only, no keyboard.",
        "needs": "Raspberry Pi OS Trixie — setup installs the screen's system packages with apt. "
        "Start with: ./wony.sh, then ./wony.sh panel in a second terminal.",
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
        "key": "notes",
        # Stored in wony.db next to everything else — nothing to install.
        "reqs": [],
        "label": "Shopping & todo lists",
        "module": "notes",
        "default": True,
        "desc": "Keep written lists by asking: add an item, read one back, tick it off.",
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
        "key": "drive",
        "label": "Google Drive, Docs & Sheets",
        "reqs": ["google.txt"],
        "module": "drive",
        "default": False,
        "desc": "Find and read your Drive files; create and edit Docs and Sheets.",
        "needs": "The same Google OAuth client file as Gmail. Read only until you allow changes.",
    },
    {
        "key": "tasks",
        "label": "Google Tasks",
        "reqs": ["google.txt"],
        "module": "tasks",
        "default": False,
        "desc": "Your to-do list with due dates, in your Google account.",
        "needs": "The same Google OAuth client file as Gmail. Changing tasks stays off until you allow it.",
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
        "key": "maps",
        "label": "Maps & places",
        "reqs": [],
        "module": "maps",
        "default": True,
        "desc": "Places near you and travel times. Free through OpenStreetMap.",
        "needs": "Nothing for the basics. A Google Maps key (needs a billing account) adds "
        "ratings, open-now, live traffic and public transport — setup explains.",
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
        "needs": "A bot token from @BotFather in Telegram — setup asks for it. Settings → "
        "Telegram on the screen then shows a code to send your bot. Telegram can see "
        "the conversation.",
    },
    {
        "key": "semantic",
        "label": "Better memory (find things by meaning)",
        "reqs": ["semantic.txt"],
        "module": None,
        "default": False,
        "desc": "Finds past conversations by what they mean, not only by exact words.",
        "needs": "Downloads a small model the first time it is used.",
    },
]

# Representative import per feature — used to detect what's already installed.
PROBE = {
    "kiosk": "uvicorn",
    "scheduler": "apscheduler",
    "gmail": "googleapiclient",
    "calendar": "googleapiclient",
    "drive": "googleapiclient",
    "tasks": "googleapiclient",
    "outlook": "msal",
    "outlook_calendar": "msal",
    "todo": "msal",
    "onedrive": "msal",
    "semantic": "fastembed",
    "system": "psutil",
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
    for d in ("credentials", "logs"):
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
    settings screen; it is stdlib-only so it works here too, before any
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
    """Every KEY=value pair currently in .env."""
    values = {}
    if not os.path.exists(ENV_FILE):
        return values
    with open(ENV_FILE, "r", encoding="utf-8-sig") as fh:
        for line in fh:
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                continue
            key, _, raw = stripped.partition("=")
            values[key.strip()] = raw.strip().strip("\"'")
    return values


def env_set(updates):
    """Write keys into .env, keeping the rest of the file as the user left it.

    A key that is only there as a commented placeholder is replaced in place,
    so the file stays in the order its comments describe.
    """
    lines = []
    if os.path.exists(ENV_FILE):
        with open(ENV_FILE, "r", encoding="utf-8-sig") as fh:
            lines = fh.readlines()

    for key, value in updates.items():
        rendered = f'{key}="{value}"\n'
        pattern = re.compile(r"^\s*#?\s*" + re.escape(key) + r"\s*=")
        for index, line in enumerate(lines):
            if pattern.match(line):
                lines[index] = rendered
                break
        else:
            lines.append(rendered)
        # The sign-in steps below read the keys back out of the environment.
        os.environ[key] = value

    with open(ENV_FILE, "w", encoding="utf-8", newline="\n") as fh:
        fh.writelines(lines)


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


def gate(question, key):
    """Ask about one safety gate. It ships off; the answer is written either
    way, so answering "no" on a re-run turns a gate back off."""
    write_config({key: confirm(question, default=bool(config_value(key, False)))})


def _show_help(field):
    print()
    print(c(textwrap.fill(field["help"], 76, initial_indent="  . ", subsequent_indent="    "), "90"))


def _ask_value(field):
    label, value = field["label"], field["value"]
    if field["kind"] == "choice":
        names = field["choices"]
        current = names.index(str(value)) + 1 if str(value) in names else 1
        return choose(label, [(name, name) for name in names], default=current)
    if field["kind"] == "number":
        low, high = field["min"], field["max"]
        if low is not None and high is not None:
            label += f" ({low:g} to {high:g})"
        return ask(label, f"{value:g}")
    return ask(label, "" if value is None else str(value))


def ask_setting(key):
    """Ask about one setting the Settings screen also has, in that screen's own
    words, and save the answer through the same validation. Enter keeps the
    current value.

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
        gate(f"{field['label']}?", key)
        return
    while True:
        try:
            settings.apply({key: _ask_value(field)})
            return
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
        return ["Keys and sign-ins: run './wony.sh setup configure' in a terminal."]

    note("Press Enter to skip a question or keep the answer in [brackets].")
    note("Run './wony.sh setup configure' to come back to this at any time.")
    note("Everything asked here is also on the Settings screen.")

    env = env_values()
    step_assistant()
    step_ai(env, pending)
    if "weather" in keys:
        step_weather(env, pending)
    if "maps" in keys:
        step_maps(env)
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
    if "telegram" in keys:
        step_telegram(env, pending)
    step_device(keys)
    if "kiosk" in keys:
        step_autostart()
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

_OLLAMA_PORT = "11434"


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
    """Only when it can be done: it needs a saved key to ask."""
    repo_on_path()
    from helpers.model import smarter_services

    if smarter_services():
        ask_setting("ai.smarter_answers")


def _choose_provider(env, pending):
    provider = choose(
        "Which service should answer?",
        [
            ("Anthropic (Claude) — paid, best answers, not used to train their models", "anthropic"),
            ("Google Gemini — free tier reviewed and used to train Google's models; a paid key isn't", "gemini"),
            ("Ollama — runs on this Pi or another machine of yours, no key, nothing goes to a cloud", "ollama"),
            ("Decide later", ""),
        ],
        default=_ai_default(env),
    )
    if not provider:
        pending.append("AI provider: none chosen — Wony cannot answer until one is set.")
        return
    if provider == "ollama":
        _setup_ollama(env, pending)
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


def _ollama_url(address):
    """The server's address as the Ollama client will call it: "" is this device,
    a bare "192.168.1.20" gets Ollama's port, and an address with a scheme is
    taken as typed (https://host means port 443)."""
    address = address.strip().rstrip("/")
    if not address:
        return f"http://127.0.0.1:{_OLLAMA_PORT}"
    if "://" in address:
        return address
    return f"http://{address}" if ":" in address.rsplit("]", 1)[-1] else f"http://{address}:{_OLLAMA_PORT}"


def _ollama_models(url):
    """Model names the server at `url` holds, or None when it does not answer."""
    import json

    status, body = http_request(url + "/api/tags", timeout=5)
    if status != 200:
        return None
    try:
        return [model.get("name", "") for model in json.loads(body).get("models", [])]
    except ValueError:
        return []


def _setup_ollama(env, pending):
    note("Ollama can run on this Pi (small models only: a 3 billion parameter model such as")
    note("llama3.2:3b is the realistic size) or on another machine on your network.")
    note("Pick a model that supports tools — Wony needs them to run its jobs.")
    address = ask(
        "Where does Ollama run? Enter for this Pi, or an address like 192.168.1.20",
        env.get("OLLAMA_HOST", ""),
    )
    url = _ollama_url(address)
    models = _ollama_models(url)
    if models is None and not address:
        warn("Ollama is not answering on this Pi.")
        note("Install it with:  curl -fsSL https://ollama.com/install.sh | sh")
        pending.append("Ollama: not running — install it, then: ollama pull llama3.2:3b")
    elif models is None:
        warn(f"Nothing answers at {url}.")
        note("On that machine Ollama must listen on the network: OLLAMA_HOST=0.0.0.0 ollama serve")
        pending.append(f"Ollama: {url} is not answering — start it there, then run setup configure again.")
    elif not models:
        warn("Ollama is running but has no models downloaded.")
        pending.append("Ollama: no model downloaded — run: ollama pull llama3.2:3b")
    env_set({"OLLAMA_HOST": address})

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
    note("Units follow the device's region. Say \"remember I prefer Fahrenheit\" to change them.")
    write_config({"assistant.home_address": ask(
        "Where is this device, for local weather? (Enter to let Wony guess)",
        config_value("assistant.home_address", ""),
    )})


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
        pending.append("Spotify: not signed in — run './wony.sh setup configure'.")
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
        pending.append("Spotify: sign-in unfinished — run './wony.sh setup configure'.")


# ── Google (Gmail, Calendar, Drive and Tasks) ─────────────────────────────────

# The Google APIs each module talks to, as named in the Cloud Console library.
_GOOGLE_APIS = {
    "gmail": ["Gmail API"],
    "calendar": ["Google Calendar API"],
    "drive": ["Google Drive API", "Google Docs API", "Google Sheets API"],
    "tasks": ["Google Tasks API"],
}
GOOGLE_FEATURES = set(_GOOGLE_APIS)

_GOOGLE_SIGN_IN_NOTES = (
    "Google will say it 'hasn't verified this app'. It is your own app: click",
    "Advanced, then continue. Once the app is published (step 3) you sign in once",
    "per account; the browser opens on the panel with a keyboard and closes itself.",
)

def _google_steps(keys):
    apis = [api for module in sorted(keys & GOOGLE_FEATURES) for api in _GOOGLE_APIS[module]]
    return (
        "1. Open console.cloud.google.com and pick (or create) a project.",
        f"2. APIs & Services → Library: enable {', '.join(repr(a) for a in apis)}.",
        "3. OAuth consent screen: choose 'External', then press 'Publish app' so it is",
        "   In production. It stays unverified, which is fine for your own account —",
        "   in Testing, Google would sign Wony out every 7 days.",
        "4. Credentials → Create credentials → OAuth client ID → Desktop app → Download JSON.",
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
    if "tasks" in wants:
        gate(
            "May Wony add, tick off and delete tasks in your Google Tasks? (off: read only)",
            "modules.tasks.allow_write",
        )

    for line in _GOOGLE_SIGN_IN_NOTES:
        note(line)
    if confirm("Sign in to your Google account now? This opens a browser.", default=True):
        _google_sign_in(pending)
    else:
        pending.append("Google: not signed in — run './wony.sh setup configure'.")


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


def _google_sign_in(pending):
    """One consent for Gmail and Calendar, through the same call the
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


# ── Microsoft (Outlook, To Do and OneDrive) ───────────────────────────────────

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
    if confirm("Sign in to your Microsoft account now? This opens a browser.", default=True):
        _microsoft_sign_in(pending)
    else:
        pending.append("Microsoft: not signed in — run './wony.sh setup configure'.")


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


# ── Home Assistant and starting at boot ───────────────────────────────────────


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
        note("Once Wony is running, Settings → Telegram on the screen shows a code. "
             "Send it to your bot to connect.")
        ask_setting("modules.telegram.forward_notifications")
    else:
        pending.append("Telegram: no bot token yet.")


def step_working_day():
    section("Your working day")
    ask_setting("modules.calendar.work_start_hour")
    ask_setting("modules.calendar.work_end_hour")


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


def step_device(keys):
    section("This device")
    ask_setting("modules.basics.allow_power_off")
    if "kiosk" in keys:
        ask_setting("kiosk.idle_minutes")
        ask_setting("kiosk.home_columns")
        ask_setting("kiosk.confirm_all_devices")


def step_autostart():
    """A screen on a wall has nobody to start it — offer the systemd units that
    bring Wony and its touch panel up at boot."""
    section("Starting at boot")
    note("This turns the Pi into a dedicated Wony panel: the desktop stops starting,")
    note("and './wony.sh autostart uninstall' brings it back.")
    if not confirm("Make this device a Wony panel at boot?", default=False):
        return
    command = [sys.executable, os.path.join(ROOT, "wony.py"), "autostart", "install"]
    if subprocess.call(command) != 0:
        warn("The boot units were not installed — './wony.sh' still starts Wony.")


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
    with open(CONFIG, "r", encoding="utf-8") as fh:
        backup = fh.read()
    with open(CONFIG + ".bak", "w", encoding="utf-8") as bk:
        bk.write(backup)
    write_config({"enabled_modules": wanted})
    ok(f"enabled_modules = {', '.join(wanted)}")


# ── The touch panel (system packages, not Python ones) ────────────────────────


def _remove_old_build():
    """The panel used to be a web page built with npm. Those folders are dead
    weight now (the build alone was over 100 MB), so clear them out."""
    import shutil

    for name in ("node_modules", "dist"):
        path = os.path.join(KIOSK, name)
        if os.path.isdir(path):
            shutil.rmtree(path, ignore_errors=True)
            note(f"Removed the old web build (kiosk/{name}) — the panel is a native app now.")


def install_screen(chosen):
    """Install the touch panel's apt packages, and return what is still missing.

    The panel is a Qt Quick app run by the `qml6` tool inside a bare labwc
    session; both come from Raspberry Pi OS Trixie's own repositories, so there
    is nothing to build. This is the one gap the app cannot report itself: with
    no QML runtime the assistant still answers every request, but the screen
    has nothing to show it on.
    """
    if not any(f["key"] == "kiosk" for f in chosen):
        return []

    section("The touch panel")
    _remove_old_build()

    repo_on_path()
    from helpers import screen

    version = screen.debian_version()
    if version is None:
        note("The panel runs from system packages on Raspberry Pi OS — nothing to install here.")
        note("To try it on this machine: pip install -r requirements/dev-screen.txt, then ./wony.sh panel --windowed.")
        return []
    if version < screen.MIN_DEBIAN_VERSION:
        warn(f"This is Debian {version}; the panel needs Raspberry Pi OS Trixie (Debian 13), which ships Qt 6.8.")
        note("Flash Raspberry Pi OS (64-bit) Trixie to the card, then run ./wony.sh setup again.")
        return ["Touch panel: needs Raspberry Pi OS Trixie (Debian 13) — reflash, then re-run setup."]

    missing = screen.missing_packages()
    if not missing:
        ok("The panel's system packages are installed.")
        return []

    command = screen.install_command(missing)
    note("The panel needs these system packages (about 60 MB): " + ", ".join(missing))
    if interactive() and confirm("Install them now with apt? It asks for your sudo password.", default=True):
        print(c("    $ " + command, "90"))
        if subprocess.call(["sudo", "apt-get", "install", "-y", *missing]) == 0:
            ok("installed the panel's system packages.")
            return []
        warn("apt could not install them — the panel will not start.")
    return [f"Touch panel: system packages missing — {command}"]


# ── Install ─────────────────────────────────────────────────────────────────────


def install(chosen, detected):
    if core_installed():
        print(c("  . core already installed — skipped.", "90"))
    else:
        print(c("\n  Installing core...", "1;36"))
        if run_pip(["-r", os.path.join(REQ, "core.txt")]) != 0:
            print(c("  ✗ core install failed — aborting.", "31"))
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
    for f in new:
        for rf in f["reqs"]:
            if rf in seen or not os.path.exists(os.path.join(REQ, rf)):
                continue
            seen.add(rf)
            print(c(f"\n  Installing {f['label']} ({rf})...", "1;36"))
            if run_pip(["-r", os.path.join(REQ, rf)]) != 0:
                print(c(f"  ✗ {rf} failed — continuing.", "31"))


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
                        else f"      fix: re-run ./wony.sh setup ({reqs})"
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
    note("Come back to these with:  ./wony.sh setup configure")


def run_doctor():
    """The app's own checklist — one report covering every module, so setup
    never grows a second opinion about what is working."""
    subprocess.call([sys.executable, os.path.join(ROOT, "wony.py"), "doctor"])


def next_steps(chosen, use_venv, pending):
    section("Done")
    show_pending(pending)
    kiosk = any(f["key"] == "kiosk" for f in chosen)

    py = os.path.relpath(sys.executable, ROOT) if use_venv else "python"
    print(c("\n  Start Wony:  ", "1") + (f"{py} wony.py" if kiosk else f"{py} wony.py text"))
    if kiosk:
        print(c("  Show the panel: ", "1") + f"{py} wony.py panel   (in a second terminal)")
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
        warn("Nothing is installed yet — run './wony.sh setup' first.")
        return
    ensure_env()
    prune_config()
    _, detected = detect()
    pending = configure([f for f in FEATURES if f["key"] in detected])
    # Nothing is installed here, so the panel's packages are not either — but
    # they are still the reason a finished-looking install shows nothing.
    if "kiosk" in detected:
        repo_on_path()
        from helpers import screen

        missing = screen.missing_packages()
        if missing:
            pending.append(f"Touch panel: system packages missing — {screen.install_command(missing)}")
    section("Done")
    show_pending(pending)
    print()


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "configure":
        cmd_configure()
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

    install(chosen, detected)
    prune_config()
    apply_enabled_modules(chosen)
    verify_install(chosen)
    pending = install_screen(chosen)
    # Before the questions: the marker unlocks wony.py, which the boot-units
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
