"""
Wony unified entry point, for both editions (helpers/edition.py).

On the Raspberry Pi panel (run through ./wony.sh):
  ./wony.sh              # default: kiosk (the assistant and its API, no screen)
  ./wony.sh panel        # the touch panel; needs the assistant running
  ./wony.sh text         # console text REPL — the way to debug over SSH
  ./wony.sh doctor       # validate setup and exit
  ./wony.sh autostart install    # make this device a Wony panel at boot (systemd)
  ./wony.sh autostart uninstall  # undo it and bring the desktop back
  ./wony.sh autostart status     # show unit status

On the PC:
  python wony.py              # default: tray (always-on background mode)
  python wony.py tray         # always-on tray with system tray icon
  python wony.py text         # console text REPL
  python wony.py voice        # console voice mode (push-to-talk hotkey + optional wake word)
  python wony.py web          # web server only (FastAPI on 127.0.0.1)
  python wony.py doctor       # validate setup and exit
  python wony.py autostart install    # add Windows logon task
  python wony.py autostart uninstall  # remove Windows logon task
  python wony.py autostart status     # show task status

All subcommands that start the assistant brain load Config before importing
modules, preserving the invariant that Config.load() precedes Employer import.
"""

import argparse
import sys

from helpers import edition

# Force UTF-8 stdout/stderr: a Windows console and a service systemd starts with
# no locale both default to something a ✓ cannot be printed in.
if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
if sys.stderr and hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# ── Setup gate ────────────────────────────────────────────────────────────────


# What to tell someone whose second copy was refused (helpers/instance.py).
_STOP_HINT = edition.pick(
    "Exit the running one first — from its tray icon near the clock, or by closing "
    "its window — then try again.",
    "Stop it first — `systemctl --user stop wony` if it starts at boot, otherwise "
    "close the terminal it runs in — then try again.",
)


def _require_setup() -> None:
    """Block the app until setup.py has run.

    setup.py writes .wony_setup on success, recording the interpreter it set up.
    We refuse to start if that marker is missing, or if the app is being launched
    with a different interpreter than the one set up (e.g. global python when the
    packages live in the project venv) — which would otherwise fail with cryptic
    ImportErrors.
    """
    import json
    import os

    root = os.path.dirname(os.path.abspath(__file__))
    marker = os.path.join(root, ".wony_setup")
    setup_cmd = edition.pick("python setup.py", "./wony.sh setup")

    if not os.path.exists(marker):
        print(
            "\nWony is not set up yet.\n"
            f"Run the setup script first:\n\n    {setup_cmd}\n\n"
            "It installs dependencies, creates .env / config.yaml, and unlocks the app.\n"
        )
        sys.exit(1)

    try:
        # utf-8-sig: tolerate a BOM (PowerShell may write one).
        with open(marker, "r", encoding="utf-8-sig") as fh:
            data = json.load(fh)
    except Exception:
        data = {}

    want_dir = data.get("python_dir")
    have_dir = os.path.dirname(os.path.abspath(sys.executable))
    if want_dir and os.path.normcase(os.path.abspath(want_dir)) != os.path.normcase(
        have_dir
    ):
        want_py = data.get("python", os.path.join(want_dir, edition.pick("python.exe", "python")))
        if os.path.exists(want_py):
            # Every documented `python wony.py ...` command only works from the
            # system Python if this re-launches itself under the one setup.py
            # actually installed everything for — refusing just moves the same
            # cryptic ImportError one step later. execv never returns.
            os.execv(want_py, [want_py, os.path.abspath(__file__)] + sys.argv[1:])
            return
        print(
            "\nWrong Python interpreter for Wony.\n"
            f"Setup installed everything for:\n    {want_py}\n"
            f"but you launched with:\n    {sys.executable}\n\n"
            f"That interpreter no longer exists. Re-run setup.py to target this one.\n"
        )
        sys.exit(1)


# ── Subcommand handlers ───────────────────────────────────────────────────────


def _get_tray_launcher(pythonw: str) -> str:
    """Return path to Wony.exe — a copy of pythonw.exe placed in the same
    Python directory so the tray process shows as 'Wony' in Task Manager.
    Re-copies if pythonw.exe is newer (e.g. after a Python update).
    Falls back to pythonw.exe on any error."""
    import os
    import shutil

    launcher = os.path.join(os.path.dirname(pythonw), "Wony.exe")
    try:
        src_mtime = os.path.getmtime(pythonw)
        dst_mtime = os.path.getmtime(launcher) if os.path.isfile(launcher) else 0
        if dst_mtime < src_mtime:
            shutil.copy2(pythonw, launcher)
    except Exception:
        pass
    return launcher if os.path.isfile(launcher) else pythonw


def cmd_tray(args: argparse.Namespace) -> None:
    import os
    import subprocess

    exe = sys.executable
    # If running under python.exe (console), re-spawn under Wony.exe (a copy of
    # pythonw.exe) so the process shows as "Wony" in Task Manager and survives
    # terminal close.
    if os.path.basename(exe).lower() == "python.exe":
        pythonw = os.path.join(os.path.dirname(exe), "pythonw.exe")
        if not os.path.isfile(pythonw):
            pythonw = exe.replace("python.exe", "pythonw.exe")
        if os.path.isfile(pythonw):
            launcher = _get_tray_launcher(pythonw)
            script = os.path.abspath(__file__)
            subprocess.Popen(
                [launcher, script, "tray"],
                cwd=os.path.dirname(script),
                close_fds=True,
                creationflags=subprocess.DETACHED_PROCESS
                | subprocess.CREATE_NEW_PROCESS_GROUP,
            )
            print(
                "Wony is starting in the background (tray icon + web UI).\n"
                "This console window has no further output — check the system "
                "tray for the icon. Safe to close this window."
            )
            return

    print("Starting Wony tray app — look for the icon in the system tray...")
    from tray_app import run_tray

    run_tray()


def cmd_kiosk(args: argparse.Namespace) -> None:
    """Run the assistant and serve its API. The touch panel (`panel`) is a
    separate process that talks to it, so a crash on screen never stops timers."""
    from helpers.config import Config

    Config.load()

    from helpers import instance

    instance.claim_or_exit(_STOP_HINT)

    from helpers.bootstrap import BootstrapError, bootstrap

    try:
        bootstrap(seed_conversation=True)
    except BootstrapError as e:
        print(f"\nCannot start: {e}\n")
        sys.exit(1)

    from helpers.web_app import build_app

    app = build_app()

    import uvicorn

    host = str(Config.get("server.host", "127.0.0.1"))
    port = int(Config.get("server.port", 8000))
    print(f"\nWony → http://{host}:{port}\n")
    # Only one Wony may hold the port. On the device systemd enforces that;
    # everywhere else uvicorn's own bind failure is the check.
    # The panel holds a websocket: without a limit, shutdown waits on it.
    uvicorn.run(app, host=host, port=port, timeout_graceful_shutdown=3)


def cmd_panel(args: argparse.Namespace) -> None:
    """Show the touch panel and stay until it closes."""
    import os

    from helpers import screen
    from helpers.config import Config

    Config.load()

    host = str(Config.get("server.host", "127.0.0.1"))
    port = int(Config.get("server.port", 8000))
    # A server bound to every interface is still reachable on loopback.
    if host in ("0.0.0.0", "::"):
        host = "127.0.0.1"
    command = screen.panel_command(f"http://{host}:{port}", windowed=args.windowed)
    if command is None:
        print(
            "\nThe touch panel needs Qt's QML runtime, which is not installed.\n"
            "Run './wony.sh setup' to install it, or by hand:\n\n"
            f"    {screen.install_command(screen.APT_PACKAGES)}\n"
        )
        sys.exit(1)
    # The panel replaces this process: under labwc's session command that makes
    # the panel the session, so closing it ends the session and systemd restarts it.
    os.execv(command[0], command)


def cmd_session(args: argparse.Namespace) -> None:
    """What the boot unit runs: labwc, configured, with the panel as its one
    program. It becomes labwc, so systemd supervises labwc itself."""
    import os

    from helpers import session

    command = session.command(sys.executable, os.path.abspath(__file__))
    if not os.path.exists(command[0]):
        print("\nThe panel's session needs labwc, which is not installed.\nRun './wony.sh setup' to install it.\n")
        sys.exit(1)
    os.execv(command[0], command)


def cmd_text(args: argparse.Namespace) -> None:
    from helpers.config import Config

    Config.load()

    from helpers import instance

    instance.claim_or_exit(_STOP_HINT)

    from helpers.bootstrap import BootstrapError, bootstrap

    try:
        employer = bootstrap()
    except BootstrapError as e:
        print(f"\nCannot start: {e}\n")
        sys.exit(1)

    from helpers.logger import logger

    print("Listening for text input...")
    while True:
        try:
            user_input = input("\nEnter a command: ")
            logger.log_user_input(user_input, "text")
            employer.job_on_command(user_input)
        except (KeyboardInterrupt, EOFError):
            # EOFError: Ctrl+D, or stdin closing on piped input.
            print("\nExiting program...")
            break


def cmd_voice(args: argparse.Namespace) -> None:
    from helpers.config import Config

    Config.load()

    from helpers import instance

    instance.claim_or_exit(_STOP_HINT)

    from helpers.bootstrap import BootstrapError, bootstrap

    try:
        employer = bootstrap(audio=True)
    except BootstrapError as e:
        print(f"\nCannot start: {e}\n")
        sys.exit(1)

    if Config.get("models.preload", False):
        from helpers.audio import preload_tts
        from helpers.recognizer import preload_model

        preload_model()
        preload_tts()

    from helpers.audio import Audio

    from helpers.push_to_talk import hotkey_label

    Audio.play_cached("I'm ready!")
    print(f"\nListening for key combination ({hotkey_label()})...")

    import threading

    _stop = threading.Event()

    # Start openWakeWord wake-word listener (no-op if disabled/missing)
    from helpers.wakeword import WakeWordListener

    ww = WakeWordListener(employer, exit_event=_stop)
    ww.start()

    from helpers.push_to_talk import do_speak, start_hotkey, stop_hotkey

    def _do_speak() -> None:
        print(f"[voice] {hotkey_label()} — listening")
        do_speak(employer, ww, lambda: _stop.set(), "hotkey")

    hotkey_listener = start_hotkey(_do_speak)

    try:
        while not _stop.wait(timeout=1):
            pass
    except KeyboardInterrupt:
        print("\nExiting program...")
    finally:
        stop_hotkey(hotkey_listener)
        ww.stop()
        from helpers.media_pause import resume_all
        resume_all()


def cmd_web(args: argparse.Namespace) -> None:
    from helpers.config import Config

    Config.load()

    from helpers import instance

    instance.claim_or_exit(_STOP_HINT)

    from helpers.bootstrap import BootstrapError, bootstrap

    try:
        bootstrap(audio=False, seed_conversation=True)
    except BootstrapError as e:
        print(f"\nCannot start: {e}\n")
        sys.exit(1)

    from helpers.web_app import build_app

    app = build_app()

    import uvicorn

    from helpers import server_address

    port = server_address.pick_port()
    print(f"\nWony Web Server → {server_address.url(port)}\n")
    uvicorn.run(app, host=server_address.HOST, port=port)


def cmd_doctor(args: argparse.Namespace) -> None:
    from helpers.config import Config

    Config.load()

    from helpers.cache import Cache

    Cache.load_values()

    Cache.set_audio(False)

    import dotenv

    dotenv.load_dotenv()

    from modules.doctor import run_doctor

    print(run_doctor(voice_mode=edition.is_pc()))


def cmd_autostart(args: argparse.Namespace) -> None:
    if edition.is_panel():
        from helpers.config import Config

        Config.load()

        from helpers.autostart_panel import install, status, uninstall
    else:
        from helpers.autostart import install, status, uninstall

    if args.action == "install":
        if edition.is_panel():
            install(screen=not args.no_screen)
        else:
            install()
    elif args.action == "uninstall":
        uninstall()
    elif args.action == "status":
        status()


# ── Argument parser ───────────────────────────────────────────────────────────


def _pc_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="wony",
        description="Wony personal AI assistant",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Run with no subcommand to start the always-on tray mode.\n"
            "Examples:\n"
            "  python wony.py              # tray (default)\n"
            "  python wony.py text         # console text REPL\n"
            "  python wony.py voice        # voice mode (push-to-talk + wake word)\n"
            "  python wony.py web          # web server only\n"
            "  python wony.py autostart install"
        ),
    )
    subparsers = parser.add_subparsers(dest="subcommand")
    subparsers.add_parser("tray", help="Always-on tray mode (default)").set_defaults(func=cmd_tray)
    subparsers.add_parser("text", help="Console text REPL").set_defaults(func=cmd_text)
    subparsers.add_parser("voice", help="Console voice mode").set_defaults(func=cmd_voice)
    subparsers.add_parser("web", help="Web server only").set_defaults(func=cmd_web)
    subparsers.add_parser("doctor", help="Validate setup and exit").set_defaults(func=cmd_doctor)
    p_auto = subparsers.add_parser("autostart", help="Windows autostart management")
    p_auto.add_argument(
        "action",
        choices=["install", "uninstall", "status"],
        help="install: add logon task; uninstall: remove it; status: show task info",
    )
    p_auto.set_defaults(func=cmd_autostart)
    parser.set_defaults(func=cmd_tray)
    return parser


def _panel_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="wony",
        description="Wony personal AI assistant",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Run with no subcommand to start the assistant.\n"
            "Examples:\n"
            "  ./wony.sh              # the assistant (default)\n"
            "  ./wony.sh panel        # the touch panel\n"
            "  ./wony.sh text         # console text REPL\n"
            "  ./wony.sh autostart install"
        ),
    )
    subparsers = parser.add_subparsers(dest="subcommand")
    subparsers.add_parser("kiosk", help="Run the assistant and its API (default)").set_defaults(func=cmd_kiosk)
    p_panel = subparsers.add_parser("panel", help="Show the touch panel (the assistant must be running)")
    p_panel.add_argument(
        "--windowed",
        action="store_true",
        help="A 1280x800 window instead of fullscreen, for trying it on a desktop",
    )
    p_panel.set_defaults(func=cmd_panel)
    # Not for people: the boot unit's entry point (see helpers/session.py).
    subparsers.add_parser("session").set_defaults(func=cmd_session)
    subparsers.add_parser("text", help="Console text REPL").set_defaults(func=cmd_text)
    subparsers.add_parser("doctor", help="Validate setup and exit").set_defaults(func=cmd_doctor)
    p_auto = subparsers.add_parser("autostart", help="Turn this device into a Wony panel at boot")
    p_auto.add_argument(
        "action",
        choices=["install", "uninstall", "status"],
        help="install: start Wony and its screen at boot; uninstall: undo it; status: show it",
    )
    p_auto.add_argument(
        "--no-screen",
        action="store_true",
        help="Start only the assistant at boot, not the touch panel (headless device)",
    )
    p_auto.set_defaults(func=cmd_autostart)
    parser.set_defaults(func=cmd_kiosk)
    return parser


def build_parser() -> argparse.ArgumentParser:
    return _panel_parser() if edition.is_panel() else _pc_parser()


def main() -> None:
    args = build_parser().parse_args()

    # Gate everything that starts the assistant. `doctor` stays open so users can
    # still diagnose, but it is not the app itself.
    if args.subcommand != "doctor":
        _require_setup()

    args.func(args)


if __name__ == "__main__":
    main()
