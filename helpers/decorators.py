import functools
import threading
import traceback
import typing

from helpers.turn_context import turn_vars

T = typing.TypeVar("T")

# Process-wide lock: serializes agent runs so wake-word and web /api/chat
# calls don't interleave on shared Conversation state.
agent_lock = threading.Lock()


def set_agent_active(value: bool) -> None:
    """Set by whatever runs an agent loop, on its thread, so capture_response
    suppresses per-tool print/TTS output: the final answer is output once."""
    turn_vars()["agent_active"] = value


def is_agent_active() -> bool:
    return turn_vars().get("agent_active", False)


# capture_response turns a raised exception into an ordinary string so the
# agent gets a tool result rather than a traceback. That means callers cannot
# tell success from failure by return type — this prefix is the only signal,
# so it is written once here and read through is_error_response().
_ERROR_PREFIX = "Error ("


def is_error_response(text: typing.Optional[str]) -> bool:
    """True when a job's string came from capture_response's failure path.

    Anything that stores or repeats a job's output needs this: an error cached
    for ten minutes on the panel's idle screen is worse than an empty card.
    """
    return bool(text) and str(text).startswith(_ERROR_PREFIX)


# ── Per-turn tool outcome ledger ────────────────────────────────────────────
# Whether the final narration is spoken: skipped when every call this turn was a
# quiet-on-success job that worked. One list a turn; list.append is atomic.


def _outcomes() -> typing.List[typing.Tuple[str, bool, bool, bool]]:  # (name, quiet, one_message, ok)
    return turn_vars().setdefault("outcomes", [])


def begin_tool_outcomes() -> None:
    turn_vars()["outcomes"] = []


def record_tool_outcome(name: str, quiet: bool, ok: bool, one_message: bool = False) -> None:
    _outcomes().append((name, quiet, one_message, ok))


def turn_outcomes_ok() -> bool:
    """False when a tool recorded since begin_tool_outcomes() failed."""
    return all(ok for _name, _quiet, _one_message, ok in _outcomes())


def turn_is_quiet_success() -> bool:
    """True if at least one tool ran this turn and every one was quiet-on-
    success and actually succeeded. False (speak) for zero tool calls, any
    non-quiet job, any failure, or any untracked/unwrapped call — the gate
    must never silence a call it didn't fully account for."""
    outcomes = _outcomes()
    if not outcomes:
        return False
    return all(quiet and ok for _, quiet, _one_message, ok in outcomes)


# Set from inside a job when this particular call reports a value instead of
# performing the action the job is normally muted for. Consumed (and cleared)
# by capture_response. Per thread: independent calls of one step run side by
# side (helpers/agent.py), and one call's answer is not another's.
_answering = threading.local()


def treat_as_answer() -> None:
    """From inside a job: this call reports a value rather than doing something.

    A spoken answer has no audible equivalent, so the result is vocalized and
    the voice session stays open even when the job is declared mute /
    one_message for its normal action.
    """
    _answering.value = True


def turn_wants_one_message() -> bool:
    """True if any tool called this turn is flagged one_message=True and
    succeeded — the voice conversation loop ends the session after this turn
    instead of listening for a follow-up (e.g. "play song X" shouldn't leave
    the mic open waiting for more)."""
    return any(one_message and ok for _, _quiet, one_message, ok in _outcomes())


def capture_response(
    func: typing.Callable[..., typing.Any] = None,
    *,
    mute: bool = False,
    one_message: bool = False,
    unrecorded: bool = False,
) -> typing.Callable[..., typing.Optional[str]]:
    """
    Decorator that captures the response, prints it to console, and handles audio output.
    Always returns a string response.

    Args:
        mute: When True, suppresses TTS on success but still vocalizes errors.
              Use for actions with immediate audible feedback (play, pause, volume).
        one_message: When True and the call succeeds, the voice conversation loop
                     ends the session after this turn instead of listening for a
                     follow-up. Use for one-shot actions (play a song, change volume)
                     where continuing to listen would just be dead air.
        unrecorded: For a job that only serves the agent loop (use_feature): it
                     has no say in whether the turn is spoken or ends the session.
    """

    def decorator(f: typing.Callable[..., typing.Any]) -> typing.Callable[..., typing.Optional[str]]:
        @functools.wraps(f)
        def wrapper(*args, **kwargs) -> typing.Optional[str]:
            # Lazy imports to avoid circular dependencies
            try:
                from helpers.cache import Cache
                from helpers.logger import logger
            except ImportError:
                logger = None
                Cache = None
            # Apart, as the panel has no audio packages and must still log.
            try:
                from helpers.audio import Audio
            except ImportError:
                Audio = None

            function_name = f.__name__ if hasattr(f, "__name__") else "Unknown"
            class_name = (
                args[0].__class__.__name__
                if args and hasattr(args[0], "__class__")
                else "Unknown"
            )

            _answering.value = False
            try:
                response = f(*args, **kwargs)
            except Exception as e:
                _answering.value = False
                error_msg = f"{_ERROR_PREFIX}{class_name}.{function_name}): {e}"
                print(error_msg)

                if logger:
                    logger.log_error(traceback.format_exc(), f"{class_name}.{function_name}")

                if is_agent_active():
                    record_tool_outcome(function_name, mute, False, one_message)
                # Always vocalize errors so user knows the action failed.
                elif Cache and Audio and Cache.get_audio():
                    Audio.text_to_speech(error_msg)

                return error_msg

            str_response = str(response) if response is not None else ""

            answered = getattr(_answering, "value", False)
            _answering.value = False
            quiet = mute and not answered
            ends_session = one_message and not answered

            # Suppress per-tool output while the agent loop is running;
            # the agent will narrate the final answer once.
            if is_agent_active():
                if not unrecorded:
                    record_tool_outcome(function_name, quiet, True, ends_session)
            else:
                if not quiet and Cache and Audio and Cache.get_audio():
                    Audio.text_to_speech(str_response)
                print(str_response)

            return str_response

        wrapper._quiet_success = bool(mute)
        return wrapper

    if func is not None:
        # Used as @capture_response (no parentheses)
        return decorator(func)
    # Used as @capture_response(...) (with parentheses)
    return decorator


def retry_on_unauthorized(refresh_method_name: str):
    """
    Decorator that retries the function if a 401 or 403 error occurs.
    Calls the refresh token method before retrying.
    """

    def decorator(func):
        @functools.wraps(func)
        def wrapper(self, *args, **kwargs):
            import requests

            try:
                return func(self, *args, **kwargs)
            except requests.exceptions.RequestException as e:
                if hasattr(e, "response") and getattr(
                    e.response, "status_code", None
                ) in [401, 403]:
                    # Try to refresh token
                    refresh_method = getattr(self, refresh_method_name, None)
                    if refresh_method:
                        refresh_method(getattr(self, "refresh_token", None))
                        return func(self, *args, **kwargs)

                # Re-raise if not authorization error or refresh failed
                raise

        return wrapper

    return decorator
