#!/usr/bin/env python3
"""Wony setup, the installer of both editions.

python setup.py            install features, then ask for their keys and sign-ins
                           (the PC runs this via install.bat, the panel via
                           ./wony.sh setup)
python setup.py configure  only the keys, sign-ins and preferences
python setup.py update     after new code: packages, web page; asks nothing
python setup.py wakeword   train a custom wake word (see training/)

Re-running is safe: it keeps the venv, .env and config.yaml and installs only
what is missing. Standard library only; the steps after the install may use
what it installed.

In installer/: pc.py and panel.py hold what only one edition has; questions.py,
services.py and signins.py the questions both ask; console.py and checklist.py
how they are put on screen.
"""

import io
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from helpers.core import edition  # noqa: E402  (standard library only)

# How setup is run here, for every sentence that says to run it.
SETUP = edition.pick("python setup.py", "./wony.sh setup")

if sys.version_info < (3, 10):
    print(
        "\nWony requires Python 3.10 or newer — you are running %s.\n"
        "Install a newer Python from https://www.python.org/downloads/ and re-run:\n\n"
        "    %s\n" % (sys.version.split()[0], SETUP)
    )
    sys.exit(1)

if edition.is_pc() and sys.version_info >= (3, 14):
    print(
        "\nNote: Wony's voice packages need Python 3.12 or 3.13 and may not install "
        "on %s.\n" % sys.version.split()[0]
    )

# After the version check: an old Python must get that message, not an error from these.
from installer import checklist, console, questions, services, signins  # noqa: E402

# Some of these are only used through `core`, by the modules under installer/.
from installer.console import ask, c, choose, confirm, interactive, mask, note, ok, section, warn  # noqa: E402, F401

console.prepare()

REQ = os.path.join(ROOT, "requirements")
CONFIG = os.path.join(ROOT, "config.yaml")
CONFIG_EXAMPLE = os.path.join(ROOT, edition.EXAMPLE_CONFIG)
ENV_FILE = os.path.join(ROOT, ".env")
MARKER = os.path.join(ROOT, ".wony_setup")
VENV_DIR = os.path.join(ROOT, "venv")
CREDENTIALS = os.path.join(ROOT, "credentials")
GOOGLE_CREDENTIALS = os.path.join(CREDENTIALS, "google_credentials.json")

# What the feature list shows as part of every install. The app keeps these on by
# itself (helpers/core/config.ALWAYS_ON), so they are not written into enabled_modules.
ALWAYS_ON = ["weather and everyday basics", "background errands"]


# The functions in installer/ are handed this file as `core`


class _Core:
    """This file's names, for the modules under installer/. Looked up when used, so
    what a test replaces here is replaced there too."""

    def __getattr__(self, name):
        try:
            return globals()[name]
        except KeyError:
            raise AttributeError(name) from None


_CORE = _Core()


def _own(function):
    """A function from installer/, callable like one of this file's."""
    def step(*args, **kwargs):
        return function(_CORE, *args, **kwargs)

    step.__doc__ = function.__doc__
    return step


# This edition's own features and steps

if edition.is_panel():
    from installer import panel as _steps

    step_device = _own(_steps.step_device)
    step_autostart = _own(_steps.step_autostart)
    install_screen = _own(_steps.install_screen)
else:
    from installer import pc as _steps

    _check_windows_location = _own(_steps._check_windows_location)
    step_phone = _own(_steps.step_phone)
    step_desktop = _own(_steps.step_desktop)
    step_vault = _own(_steps.step_vault)
    step_meetings = _own(_steps.step_meetings)
    step_mcp = _own(_steps.step_mcp)
    step_voice = _own(_steps.step_voice)
    _fine_tune_voice = _own(_steps._fine_tune_voice)
    _ask_push_to_talk = _own(_steps._ask_push_to_talk)
    step_startup = _own(_steps.step_startup)
    set_wake_word_config = _own(_steps.set_wake_word_config)
    _wsl_path = _own(_steps._wsl_path)
    cmd_wakeword = _own(_steps.cmd_wakeword)
    _npm = _own(_steps._npm)
    _node_too_old = _own(_steps._node_too_old)
    _web_built = _own(_steps._web_built)
    build_web = _own(_steps.build_web)
    _ensure_browser = _own(_steps._ensure_browser)
    _dist_installed = _own(_steps._dist_installed)
    _has_nvidia_gpu = _own(_steps._has_nvidia_gpu)
    _ensure_wony_exe = _own(_steps._ensure_wony_exe)
    _ensure_gpu_onnxruntime = _own(_steps._ensure_gpu_onnxruntime)
    _finish_pc_packages = _own(_steps._finish_pc_packages)
    cmd_update = _own(_steps.cmd_update)

FEATURES = _steps.FEATURES
PROBE = _steps.PROBE
step_location = _own(_steps.step_location)
_setup_ollama = _own(_steps.setup_ollama)
next_steps = _own(_steps.next_steps)

# What both editions ask
select_features = _own(checklist.select_features)
ask_setting = _own(questions.ask_setting)
gate = _own(questions.gate)
_show_help = _own(questions._show_help)
step_assistant = _own(questions.step_assistant)
step_working_day = _own(questions.step_working_day)
step_ai = _own(services.step_ai)
step_maps = _own(services.step_maps)
step_web = _own(services.step_web)
step_spotify = _own(services.step_spotify)
step_home_assistant = _own(services.step_home_assistant)
step_telegram = _own(services.step_telegram)
_choose_ollama_model = _own(services._choose_ollama_model)
_ollama_models = services._ollama_models
_ollama_url = services._ollama_url
step_google = _own(signins.step_google)
step_microsoft = _own(signins.step_microsoft)
GOOGLE_FEATURES = signins.GOOGLE_FEATURES
MICROSOFT_FEATURES = signins.MICROSOFT_FEATURES


def run_pip(args):
    cmd = [sys.executable, "-m", "pip", "install"] + args
    print(c("    $ " + " ".join(cmd[2:]), "90"))
    return subprocess.call(cmd)


# Detection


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


def _has_packages(feature):
    """Whether what the feature's requirement files install is here. Being
    switched on does not say so: the Features page installs nothing."""
    import importlib.util

    probe = PROBE.get(feature["key"])
    if not probe:
        return not feature["reqs"]  # nothing to look for: let pip decide
    try:
        return importlib.util.find_spec(probe) is not None
    except Exception:  # a dotted name whose parent package is missing
        return False


def detect():
    """Return (selected, detected). detected = what this install has: a module
    switched on in config.yaml, or for voice and the like their packages.
    Packages alone don't switch a module on: Gmail's also serve Calendar and
    Drive. selected = detected OR recommended default."""
    enabled = read_enabled_modules()
    selected, detected = {}, set()
    for f in FEATURES:
        present = f["module"] in enabled if f["module"] else _has_packages(f)
        if present:
            detected.add(f["key"])
        selected[f["key"]] = present or f["default"]
    return selected, detected


def core_installed():
    import importlib.util

    return all(importlib.util.find_spec(m) for m in ("anthropic", "yaml", "dotenv"))


# Environment (venv or global)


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


# File scaffolding


def ensure_dirs():
    for d in edition.pick(("credentials", "models", "logs"), ("credentials", "logs")):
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
    """Set dotted keys in config.yaml, keeping its comments."""
    repo_on_path()
    from helpers.core.config_writer import update as _update

    return _update(CONFIG, updates)


def config_value(dotted_key, default=None):
    """What config.yaml says now, read through the app's own config loader.
    Falls back to `default` before the install has put PyYAML there."""
    try:
        repo_on_path()
        from helpers.core.config import Config

        Config.load()
        return Config.get(dotted_key, default)
    except Exception:
        return default


def env_values():
    """Every KEY=value pair in .env."""
    repo_on_path()
    from helpers.core.env_writer import read as _read

    return _read(ENV_FILE)


def env_set(updates):
    """Write keys into .env, keeping the rest of the file as the user left it."""
    repo_on_path()
    from helpers.core.env_writer import update as _update

    _update(ENV_FILE, updates)
    for key, value in updates.items():
        # The sign-in steps below read the keys back out of the environment.
        os.environ[key] = value


# Connect: keys, sign-ins and permissions


def configure(chosen):
    """Ask for every key, file and permission the chosen features need, and
    finish what can be finished here. Returns what is still missing."""
    keys = {f["key"] for f in chosen}
    pending = []

    section("Connecting your services")
    if not interactive():
        note("This terminal cannot ask questions — no keys or sign-ins were set up.")
        return [f"Keys and sign-ins: run '{SETUP} configure' in a terminal."]

    note("Press Enter to skip a question or keep the answer in [brackets].")
    note(f"Run '{SETUP} configure' to come back to this at any time.")
    note(f"Everything asked here is also on the Settings {edition.pick('page', 'screen')}.")

    env = env_values()
    step_assistant()
    step_ai(env, pending)
    if "maps" in keys:
        step_maps(env)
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
    if "meetings" in keys:
        step_meetings()
    if "telegram" in keys:
        step_telegram(env, pending)
    if "mcp" in keys:
        step_mcp()
    if "voice" in keys:
        step_voice(keys)
    if "tray" in keys:
        step_startup()
    if edition.is_panel():
        step_device(keys)
        if "kiosk" in keys:
            step_autostart()
    return pending


def apply_enabled_modules(chosen):
    if not ensure_config():
        return
    wanted = [f["module"] for f in chosen if f["module"]]
    with io.open(CONFIG, "r", encoding="utf-8") as fh:
        backup = fh.read()
    with io.open(CONFIG + ".bak", "w", encoding="utf-8") as bk:
        bk.write(backup)
    write_config({"enabled_modules": wanted})
    ok(f"enabled_modules = {', '.join(wanted)}")


# Install


def install(chosen):
    """Install what was chosen. Returns what did not work, one sentence each."""
    if core_installed():
        print(c("  . core already installed — skipped.", "90"))
    else:
        print(c("\n  Installing core...", "1;36"))
        if run_pip(["-r", os.path.join(REQ, "core.txt")]) != 0:
            print(c("  ✗ The basic install failed. Check your internet connection, then "
                    f"{edition.pick('double-click install.bat', 'run ./wony.sh setup')} again.", "31"))
            print(c("    If it keeps failing, the lines above say why.", "90"))
            sys.exit(1)

    new = [f for f in chosen if not _has_packages(f)]
    skipped = [f for f in chosen if f["reqs"] and f not in new]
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
                problems.append(
                    f"{f['label']}: installing {rf} failed — run "
                    f"{edition.pick('install.bat', './wony.sh setup')} again."
                )

    if edition.is_pc():
        _finish_pc_packages(chosen, new, problems)
    return problems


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
        "edition": edition.NAME,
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
    note(f"Come back to these with:  {SETUP} configure")


def run_doctor():
    """The app's own checklist — one report covering every module, so setup
    never grows a second opinion about what is working."""
    subprocess.call([sys.executable, os.path.join(ROOT, "wony.py"), "doctor"])


# Main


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
        warn(f"Nothing is installed yet — run '{SETUP}' first.")
        return
    ensure_env()
    _, detected = detect()
    pending = configure([f for f in FEATURES if f["key"] in detected])
    # Nothing is installed here, so the screen is not set up either — but it is
    # still the reason a finished-looking install shows nothing.
    if "tray" in detected and not _web_built():
        pending.append("Web UI: not in place — run install.bat again once you are online.")
    if edition.is_panel() and "kiosk" in detected:
        repo_on_path()
        from helpers.panel import screen

        missing = screen.missing_packages()
        if missing:
            pending.append(f"Touch panel: system packages missing — {screen.install_command(missing)}")
    section("Done")
    show_pending(pending)
    print()


def main():
    if edition.is_pc() and len(sys.argv) > 1 and sys.argv[1] == "wakeword":
        cmd_wakeword()
        return
    if len(sys.argv) > 1 and sys.argv[1] == "configure":
        cmd_configure()
        return
    if edition.is_pc() and len(sys.argv) > 1 and sys.argv[1] == "update":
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

    pending = install(chosen)
    apply_enabled_modules(chosen)
    verify_install(chosen)
    pending += edition.pick(build_web, install_screen)(chosen)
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
