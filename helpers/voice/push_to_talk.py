"""Push-to-talk for the global hotkey and tray "Listen now"."""
import threading
import typing


def do_speak(
    employer: typing.Any,
    wakeword_listener: typing.Optional[typing.Any],
    on_exit: typing.Callable[[], None],
    log_label: str,
) -> None:
    """Take the mic, pause wake-word detection, run one spoken turn. on_exit() runs
    if an "exit" command raised SystemExit."""
    from helpers.core.events import clear_cancel
    from helpers.core.logger import logger
    from helpers.voice import capture
    from helpers.voice.audio import acknowledge_wake
    from helpers.voice.media_pause import pause_media

    if not capture.voice_session.acquire(blocking=False):
        import helpers.core.diagnostics
        helpers.core.diagnostics.add("info", "PushToTalk", f"{log_label} skipped — mic already in use.")
        return
    try:
        clear_cancel()  # new session — a cancel from a prior turn must not leak in
        logger.log_system_event("push_to_talk", log_label)
        if wakeword_listener is not None:
            wakeword_listener.pause()
        try:
            with pause_media():
                # Same ack the wake word gives. Without it this path pauses the
                # user's media and listens in silence, which reads as a bug.
                acknowledge_wake()
                employer.speak()
        except SystemExit:
            on_exit()
        finally:
            if wakeword_listener is not None:
                wakeword_listener.resume()
    finally:
        capture.voice_session.release()


def hotkey_binding() -> str:
    """The configured push-to-talk combination ("" when disabled)."""
    from helpers.core.config import Config

    return str(Config.get("voice.hotkeys.push_to_talk", "") or "").strip()


def hotkey_label() -> str:
    """The configured combination in a form worth showing a user."""
    binding = hotkey_binding()
    if not binding:
        return "disabled"
    return "+".join(part.strip("<>").capitalize() for part in binding.split("+"))


def start_hotkey(fire: typing.Callable[[], None]) -> typing.Optional[typing.Any]:
    """Register the global hotkey. `fire` runs on a new thread per press. Returns
    the listener for stop_hotkey(), or None when pynput is missing, the binding is
    disabled or it does not parse.

    The hook is system-wide and does not swallow the keystroke. pynput ignores
    extra modifiers ("<ctrl>+l" also fires on ctrl+shift+l), hence the three-key
    default.
    """
    import helpers.core.diagnostics

    binding = hotkey_binding()
    if not binding:
        helpers.core.diagnostics.add("info", "PushToTalk", "Push-to-talk hotkey disabled (voice.hotkeys.push_to_talk).")
        return None

    try:
        from pynput import keyboard as pynput_keyboard
    except ImportError:
        helpers.core.diagnostics.add(
            "info", "PushToTalk", "Push-to-talk hotkey unavailable — pynput not installed.",
            hint="Run install.bat again and tick Voice.",
        )
        return None

    # Validate before registering: GlobalHotKeys raises on a malformed
    # combination, which would otherwise take down whatever started it.
    try:
        pynput_keyboard.HotKey.parse(binding)
    except ValueError:
        helpers.core.diagnostics.add(
            "warning", "PushToTalk",
            f"Ignoring unparseable hotkey '{binding}' — push-to-talk is off.",
            hint='Use pynput syntax, e.g. "<ctrl>+<alt>+w". Set null to disable deliberately.',
        )
        return None

    def _fire() -> None:
        threading.Thread(target=fire, daemon=True, name="push-to-talk-hotkey").start()

    try:
        listener = pynput_keyboard.GlobalHotKeys({binding: _fire})
        listener.start()
    except Exception as e:
        helpers.core.diagnostics.add("warning", "PushToTalk", f"Couldn't register hotkey '{binding}': {e}")
        return None

    helpers.core.diagnostics.add("info", "PushToTalk", f"Push-to-talk hotkey: {hotkey_label()}")
    return listener


def stop_hotkey(listener: typing.Optional[typing.Any]) -> None:
    if listener is not None:
        try:
            listener.stop()
        except Exception:
            pass
