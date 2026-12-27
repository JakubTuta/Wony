"""The Raspberry Pi panel's side of setup.py: what can be installed there, and the
steps only the panel has. Standard library only, like setup.py, which hands
itself in as `core`.
"""

import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


KIOSK = os.path.join(ROOT, "kiosk")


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
        "key": "web",
        "label": "Web search and page reading",
        "reqs": ["web.txt"],
        "module": "web",
        "default": True,
        "desc": "Search the web and read pages.",
        "needs": "Works out of the box (DuckDuckGo). Setup can add a Tavily key for better results.",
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
    "web": "ddgs",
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


def step_location(core):
    core.section("Where this device is")
    core.note("Weather comes from Open-Meteo, free and without a key. Units follow the")
    core.note("device's region. Say \"remember I prefer Fahrenheit\" to change them.")
    core.write_config({"assistant.home_address": core.ask(
        "Where is this device, for local weather? (Enter to let Wony guess)",
        core.config_value("assistant.home_address", ""),
    )})


def setup_ollama(core, env, pending):
    core.note("Ollama can run on this Pi (small models only: a 3 billion parameter model such as")
    core.note("llama3.2:3b is the realistic size) or on another machine on your network.")
    core.note("Pick a model that supports tools — Wony needs them to run its jobs.")
    address = core.ask(
        "Where does Ollama run? Enter for this Pi, or an address like 192.168.1.20",
        env.get("OLLAMA_HOST", ""),
    )
    url = core._ollama_url(address)
    models = core._ollama_models(url)
    if models is None and not address:
        core.warn("Ollama is not answering on this Pi.")
        core.note("Install it with:  curl -fsSL https://ollama.com/install.sh | sh")
        pending.append("Ollama: not running — install it, then: ollama pull llama3.2:3b")
    elif models is None:
        core.warn(f"Nothing answers at {url}.")
        core.note("On that machine Ollama must listen on the network: OLLAMA_HOST=0.0.0.0 ollama serve")
        pending.append(f"Ollama: {url} is not answering — start it there, then run setup configure again.")
    elif not models:
        core.warn("Ollama is running but has no models downloaded.")
        pending.append("Ollama: no model downloaded — run: ollama pull llama3.2:3b")
    core.env_set({"OLLAMA_HOST": address})

    if models:
        model = core.choose(
            "Which model should Wony use?", [(name, name) for name in models]
        )
    else:
        model = core.ask(
            "Model to use once you have pulled it",
            core.config_value("ai.ollama_model", "llama3.1"),
        )
    core.write_config({"ai.provider": "ollama", "ai.ollama_model": model})
    core.ok(f"Ollama will answer with {model}.")


def step_device(core, keys):
    core.section("This device")
    core.ask_setting("modules.basics.allow_power_off")
    if "kiosk" in keys:
        core.ask_setting("kiosk.idle_minutes")
        core.ask_setting("kiosk.home_columns")
        core.ask_setting("kiosk.confirm_all_devices")


def step_autostart(core):
    """A screen on a wall has nobody to start it — offer the systemd units that
    bring Wony and its touch panel up at boot."""
    core.section("Starting at boot")
    core.note("This turns the Pi into a dedicated Wony panel: the desktop stops starting,")
    core.note("and './wony.sh autostart uninstall' brings it back.")
    if not core.confirm("Make this device a Wony panel at boot?", default=False):
        return
    command = [sys.executable, os.path.join(core.ROOT, "wony.py"), "autostart", "install"]
    if subprocess.call(command) != 0:
        core.warn("The boot units were not installed — './wony.sh' still starts Wony.")


def _remove_old_build(core):
    """The panel used to be a web page built with npm. Those folders are dead
    weight now (the build alone was over 100 MB), so clear them out."""
    import shutil

    for name in ("node_modules", "dist"):
        path = os.path.join(KIOSK, name)
        if os.path.isdir(path):
            shutil.rmtree(path, ignore_errors=True)
            core.note(f"Removed the old web build (kiosk/{name}) — the panel is a native app now.")


def install_screen(core, chosen):
    """Install the touch panel's apt packages, and return what is still missing.

    The panel is a Qt Quick app run by the `qml6` tool inside a bare labwc
    session; both come from Raspberry Pi OS Trixie's own repositories, so there
    is nothing to build. This is the one gap the app cannot report itself: with
    no QML runtime the assistant still answers every request, but the screen
    has nothing to show it on.
    """
    if not any(f["key"] == "kiosk" for f in chosen):
        return []

    core.section("The touch panel")
    core._remove_old_build()

    core.repo_on_path()
    from helpers import screen

    version = screen.debian_version()
    if version is None:
        core.note("The panel runs from system packages on Raspberry Pi OS — nothing to install here.")
        core.note("To try it on this machine: pip install -r requirements/dev-screen.txt, then ./wony.sh panel --windowed.")
        return []
    if version < screen.MIN_DEBIAN_VERSION:
        core.warn(f"This is Debian {version}; the panel needs Raspberry Pi OS Trixie (Debian 13), which ships Qt 6.8.")
        core.note("Flash Raspberry Pi OS (64-bit) Trixie to the card, then run ./wony.sh setup again.")
        return ["Touch panel: needs Raspberry Pi OS Trixie (Debian 13) — reflash, then re-run setup."]

    missing = screen.missing_packages()
    if not missing:
        core.ok("The panel's system packages are installed.")
        return []

    command = screen.install_command(missing)
    core.note("The panel needs these system packages (about 60 MB): " + ", ".join(missing))
    if core.interactive() and core.confirm("Install them now with apt? It asks for your sudo password.", default=True):
        print(core.c("    $ " + command, "90"))
        if subprocess.call(["sudo", "apt-get", "install", "-y", *missing]) == 0:
            core.ok("installed the panel's system packages.")
            return []
        core.warn("apt could not install them — the panel will not start.")
    return [f"Touch panel: system packages missing — {command}"]


def next_steps(core, chosen, use_venv, pending):
    core.section("Done")
    core.show_pending(pending)
    kiosk = any(f["key"] == "kiosk" for f in chosen)

    py = os.path.relpath(sys.executable, core.ROOT) if use_venv else "python"
    print(core.c("\n  Start Wony:  ", "1") + (f"{py} wony.py" if kiosk else f"{py} wony.py text"))
    if kiosk:
        print(core.c("  Show the panel: ", "1") + f"{py} wony.py panel   (in a second terminal)")
    print(core.c("  Check setup: ", "1") + f"{py} wony.py doctor")
    print()
