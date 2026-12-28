"""The Raspberry Pi panel's side of setup.py: what can be installed there, and the
steps only the panel has. Standard library only, like setup.py, which hands
itself in as `core`.
"""

import os
import subprocess
import sys

from installer.catalogue import PROBE as SHARED_PROBE, feature

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KIOSK = os.path.join(ROOT, "kiosk")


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
    feature("scheduler"),
    feature("system"),
    feature("notes"),
    feature("routines"),
    feature("spotify"),
    feature("gmail"),
    feature("calendar"),
    feature("outlook"),
    feature("outlook_calendar"),
    feature("drive"),
    feature("tasks"),
    feature("todo"),
    feature("onedrive"),
    feature("maps"),
    feature("web"),
    feature("home_assistant"),
    feature(
        "telegram",
        desc="Chat with Wony from Telegram, and get timers and reminders there too.",
        needs="A bot token from @BotFather in Telegram — setup asks for it. Settings → "
        "Telegram on the screen then shows a code to send your bot. Telegram can see "
        "the conversation.",
    ),
    feature("semantic"),
]


# What is only on this edition; the rest is in the catalogue.
PROBE = {
    **SHARED_PROBE,
    "kiosk": "uvicorn",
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

    core._choose_ollama_model(models)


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
