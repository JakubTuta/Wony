"""
Shared startup / shutdown for all entry points (wony.py, tray_app.py).

The panel runs the same sequence without audio, and adds what a device with
only a screen needs: saying on the screen that no AI service is set up, and
turning the panel back on after a restart during sleep.

Invariant: Config.load() runs before modules.employer is imported, because
decorator-based job registration reads config gates at import time.
"""

import atexit
import datetime
import os
import signal
import sys
import threading
import typing

from helpers import edition

# pip-installed nvidia DLLs live in site-packages/nvidia/*/bin/, off the DLL search path.
# Register them before onnxruntime loads. add_dll_directory alone misses the transitive
# cudnn dependency of the CUDA provider, so PATH is extended as well.
if sys.platform == "win32":
    import site

    for _sp in site.getsitepackages():
        _nvidia = os.path.join(_sp, "nvidia")
        if os.path.isdir(_nvidia):
            for _pkg in os.listdir(_nvidia):
                _bin = os.path.join(_nvidia, _pkg, "bin")
                if os.path.isdir(_bin):
                    os.add_dll_directory(_bin)
                    if _bin.lower() not in os.environ.get("PATH", "").lower():
                        os.environ["PATH"] = _bin + os.pathsep + os.environ.get("PATH", "")

# Silence onnxruntime's benign "Some nodes were not assigned to the preferred execution
# providers" warning (shape ops on CPU is intentional). Set before any ORT session is
# built by fastembed (semantic) or kokoro_onnx (TTS). 3 = ERROR.
try:
    import onnxruntime as _ort

    _ort.set_default_logger_severity(3)
except Exception:
    pass

_shutdown_done = False
_shutdown_lock = threading.Lock()

_idle_sweeper_thread: typing.Optional[threading.Thread] = None
_idle_sweeper_stop = threading.Event()

# How often failed modules are retried (helpers/health_watcher.py).
_HEALTH_CHECK_INTERVAL_MINUTES = 5.0

# Free the Whisper/Kokoro models again after this long unused, so an idle tray
# doesn't sit on GPU/RAM all day. Long enough that a normal back-and-forth never
# pays a reload. 0 would mean "never unload".
_IDLE_UNLOAD_MINUTES = 15.0

# Two weeks covers "it broke last week" without logs growing forever.
_LOG_KEEP_DAYS = 14
# Notifications and what tools returned; the words said are kept.
_DATA_KEEP_DAYS = 90


# Shown on the panel as the answer to a turn and as a notification: its screen
# has no chat and no key field of its own to say it in.
NO_AI_MESSAGE = edition.pick(
    "No AI service is set up yet. Open Settings → AI and paste a key from "
    "Anthropic or Google Gemini, or pick Ollama to run fully on this PC.",
    "No AI service is set up yet. On the device, run `./wony.sh setup configure` "
    "and add a key from Anthropic or Google Gemini, or point Wony at an Ollama server.",
)


class BootstrapError(Exception):
    pass


def shutdown() -> None:
    """Idempotent shutdown: stop jobs, scheduler, close DB."""
    global _shutdown_done
    with _shutdown_lock:
        if _shutdown_done:
            return
        _shutdown_done = True

    _stop_idle_sweeper()

    try:
        from helpers.health_watcher import stop as _watcher_stop

        _watcher_stop()
    except Exception:
        pass

    try:
        from helpers.jobs import BackgroundJobs

        BackgroundJobs.stop_all()
    except Exception:
        pass

    try:
        from helpers.mcp_client import disconnect_all

        disconnect_all()
    except Exception:
        pass

    try:
        from helpers.registry import ServiceRegistry

        sched = ServiceRegistry.get_service_instance("scheduler")
        if sched is not None and hasattr(sched, "_sched"):
            sched._sched.shutdown(wait=False)
    except Exception:
        pass

    try:
        from helpers.memory_db import close as db_close

        db_close()
    except Exception:
        pass

    try:
        import sounddevice as sd

        sd.stop()
    except Exception:
        pass

    try:
        from helpers import audio as _audio

        _audio.cleanup()
    except Exception:
        pass


def get_ai_client() -> typing.Any:
    """The AI provider's client, resolved lazily so a key added after startup
    makes the next turn work without a restart.

    No key at all is a normal, expected state the first time Wony runs —
    the AI service's own __init__ fails and is caught by register_service,
    leaving it unregistered rather than crashing the app. Retrying the
    registration here is what picks up a key added since.
    """
    from helpers.registry import ServiceRegistry

    inst = ServiceRegistry.get_service_instance("ai")
    if inst is None:
        if edition.is_panel():
            # Setup writes the key to .env from another process.
            import dotenv

            dotenv.load_dotenv(override=True)
        ServiceRegistry.reinitialize_module("ai")
        inst = ServiceRegistry.get_service_instance("ai")
    if inst is None:
        raise BootstrapError(NO_AI_MESSAGE)
    return inst.client


def bootstrap(
    audio: bool = False,
    *,
    install_signal_handlers: bool = True,
    seed_conversation: bool = False,
    quiet: bool = False,
) -> typing.Any:
    """
    Full startup sequence. Returns the Employer instance.

    audio: enable TTS + STT (sets Cache audio flag)
    install_signal_handlers: False in tray/thread mode (signal.signal off main thread raises)
    seed_conversation: pre-load recent DB turns into memory (for web/tray)
    quiet: suppress stdout health summary (pythonw has no console)
    """
    global _shutdown_done
    _shutdown_done = False

    from helpers.config import Config

    Config.load()

    _housekeeping()

    from helpers.cache import Cache

    Cache.load_values()
    Cache.set_audio(audio)

    import dotenv

    dotenv.load_dotenv()

    from helpers.model import describe_readiness

    ai_ok, ai_msg = describe_readiness()
    if not ai_ok:
        # Degrade, don't disable: no AI key is how Wony looks the first time
        # it's ever run. The tray and web page still have to come up so there
        # is somewhere to paste one — modules.ai's own __init__ fails the same
        # way and is caught by register_service, so every other module still
        # loads; run_turn() gives a friendly answer until a key is added.
        import helpers.diagnostics

        helpers.diagnostics.add("warning", "AI", f"AI provider not ready: {ai_msg}")
        if not quiet:
            print(f"[AI] Not ready: {ai_msg}")

    # Import Employer AFTER Config.load() so module decorators see correct gates.
    from modules.employer import Employer

    employer = Employer()

    atexit.register(shutdown)

    if install_signal_handlers:

        def _signal_handler(signum: int, frame: object) -> None:
            print(f"\nReceived signal {signum}, shutting down...")
            sys.exit(0)

        signal.signal(signal.SIGINT, _signal_handler)
        signal.signal(signal.SIGTERM, _signal_handler)
        if hasattr(signal, "SIGBREAK"):
            signal.signal(signal.SIGBREAK, _signal_handler)

    if seed_conversation:
        try:
            from helpers.conversation import Conversation
            from helpers.memory_db import visible_turns

            max_turns = int(Config.get("ai.history.max_turns", 5))
            for turn in visible_turns(max_turns):
                Conversation._turns.append(
                    {
                        "user": turn["user_text"],
                        "assistant": turn["assistant_text"],
                        "source": turn.get("source", ""),
                        "at": datetime.datetime.fromisoformat(turn["ts"]),
                    }
                )
        except Exception:
            pass

    if edition.is_pc():
        _reconnect_mcp_servers(Config, quiet)
    else:
        _start_panel(ai_ok)
    _start_health_watcher(quiet)
    if edition.is_pc():
        from helpers import dnd

        dnd.start()
    _start_triggers(quiet)
    _start_learning(quiet)
    _start_telegram(quiet)
    _start_idle_sweeper()
    if ai_ok:
        _resume_errands()
    if edition.is_pc() and Config.is_module_enabled("meetings"):
        from helpers import meetings

        meetings.resume()

    if not quiet:
        print()
        from helpers.health import print_startup_summary

        print_startup_summary(voice_mode=audio)
        print()

    return employer


def _reconnect_mcp_servers(Config: typing.Any, quiet: bool) -> None:
    if not Config.is_module_enabled("mcp"):
        return
    try:
        from helpers.mcp_client import reconnect_enabled_servers
        reconnect_enabled_servers()
    except Exception as exc:
        if not quiet:
            print(f"[mcp] Startup reconnect failed (non-fatal): {exc}")


def _start_panel(ai_ok: bool) -> None:
    """What only a device with a screen needs at startup."""
    # A crash or a restart during deep sleep leaves the panel switched off with
    # nothing left that knows it. Turning it back on here is the difference
    # between a device that looks broken and one that just rebooted.
    try:
        from helpers import lowpower

        lowpower.reset_on_start()
    except Exception:
        pass
    if not ai_ok:
        _announce_missing_ai()
    from helpers.config import Config

    _warn_if_web_exposed(Config)


def _announce_missing_ai() -> None:
    """Put the missing AI service on the screen's bell. Not repeated on every
    restart while the first one is still unread."""
    try:
        from helpers.memory_db import all_notifications
        from helpers.notify import notify

        unread = all_notifications(include_acknowledged=False, limit=50)
        if not any(n.get("text") == NO_AI_MESSAGE for n in unread):
            notify(NO_AI_MESSAGE, kind="alert", source="ai")
    except Exception:
        pass


def _warn_if_web_exposed(Config: typing.Any) -> None:
    """Flag a web server bound beyond localhost.

    The HTTP API has no authentication: /api/invoke can run any registered job
    — send an email, delete a calendar event, power off the device, wipe the
    database, exit the app. On 127.0.0.1 that is fine; on any other address it
    hands those to everyone who can reach the port.
    """
    host = str(Config.get("server.host", "127.0.0.1")).strip()
    if host in ("127.0.0.1", "localhost", "::1", ""):
        return
    import helpers.diagnostics

    helpers.diagnostics.add(
        "warning", "Server",
        f"Web API is bound to {host}, not localhost — anyone who can reach "
        f"port {Config.get('server.port', 8000)} can run any job without a password.",
        hint='Set server.host: "127.0.0.1" in config.yaml unless you have put '
             "the port behind your own authenticated proxy.",
    )


def _start_health_watcher(quiet: bool) -> None:
    try:
        from helpers.health_watcher import start as _watcher_start

        _watcher_start(_HEALTH_CHECK_INTERVAL_MINUTES)
        if not quiet:
            print(
                f"[health] Module recovery watcher started "
                f"(every {_HEALTH_CHECK_INTERVAL_MINUTES:.0f} min)."
            )
    except Exception:
        pass


def _start_triggers(quiet: bool) -> None:
    """Start the watcher thread. No-op while every trigger is off."""
    try:
        from helpers import triggers

        if triggers.start() and not quiet:
            print("[triggers] Watching for things worth mentioning.")
    except Exception:
        pass
    try:
        from helpers import automations

        automations.sync()
    except Exception as e:
        from helpers.logger import logger

        logger.log_error(str(e), "automations.sync")


def _start_telegram(quiet: bool) -> None:
    """Start listening for Telegram messages. No-op while the module is off or
    has no bot token; a token saved later starts it then."""
    try:
        from modules.telegram import listen

        if listen() and not quiet:
            print("[telegram] Listening for messages.")
    except Exception:
        pass


def _start_learning(quiet: bool) -> None:
    """Start the memory pass. No-op unless assistant.memory.learn_from_my_data."""
    try:
        from helpers import learn

        if learn.start() and not quiet:
            print("[learn] Picking up facts from conversations.")
    except Exception:
        pass


def _resume_errands() -> None:
    """Carry on with what the last run was doing when it ended."""
    from helpers import errands

    errands.resume()


def _expire_questions() -> None:
    try:
        from helpers import errands

        errands.expire()
    except Exception:
        pass


def _start_idle_sweeper() -> None:
    """Periodic background thread, ticking every 60s: it unloads models after
    _IDLE_UNLOAD_MINUTES of disuse, and has the scheduler look at the clock
    again after the PC has been asleep."""
    global _idle_sweeper_thread
    if _idle_sweeper_thread is not None and _idle_sweeper_thread.is_alive():
        return

    _idle_sweeper_stop.clear()

    def _loop() -> None:
        while not _idle_sweeper_stop.wait(60):
            _wake_scheduler()
            _housekeeping()
            _expire_questions()
            if _IDLE_UNLOAD_MINUTES > 0:
                _unload_idle_models(_IDLE_UNLOAD_MINUTES * 60.0)

    _idle_sweeper_thread = threading.Thread(target=_loop, daemon=True, name="background-safety-sweeper")
    _idle_sweeper_thread.start()


_housekeeping_day: typing.Optional[datetime.date] = None


def _housekeeping() -> None:
    """Once a day, and at start: new log files, old ones removed, and old
    notifications and tool results dropped from the database."""
    global _housekeeping_day
    today = datetime.date.today()
    if _housekeeping_day == today:
        return
    _housekeeping_day = today
    try:
        from helpers.logger import logger

        logger.roll_over()
        logger.cleanup_old_logs(_LOG_KEEP_DAYS)
    except Exception:
        pass
    try:
        from helpers.memory_db import prune_old

        prune_old(_DATA_KEEP_DAYS)
    except Exception:
        pass


def _wake_scheduler() -> None:
    try:
        from helpers.registry import ServiceRegistry

        scheduler = ServiceRegistry.get_service_instance("scheduler")
        if scheduler is not None:
            scheduler.wake()
    except Exception:
        pass


def _unload_idle_models(idle_seconds: float) -> None:
    for module, function in (
        ("helpers.recognizer", "unload_if_idle"),
        ("helpers.audio", "unload_tts_if_idle"),
        ("helpers.semantic", "unload_if_idle"),
    ):
        # Only what something else already imported can hold a model.
        loaded = sys.modules.get(module)
        if loaded is None:
            continue
        try:
            getattr(loaded, function)(idle_seconds)
        except Exception:
            pass


def _stop_idle_sweeper() -> None:
    _idle_sweeper_stop.set()
