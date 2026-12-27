import subprocess
import sys
import threading
import typing
from datetime import datetime

from helpers.decorators import capture_response
from helpers.logger import logger
from helpers.registry import register_job

# Seconds before a shutdown or restart, so the spoken reply finishes and there is
# time to say "cancel". Wony does the waiting itself: any delay handed to
# `shutdown /t` implies /f, which closes apps without letting them save.
_SHUTDOWN_DELAY_SECONDS = 10
# Sleep cuts the reply off mid-word without a short pause first.
_SLEEP_DELAY_SECONDS = 3

# The shutdown or restart being waited on, so it can be called off.
_pending_power: typing.Optional[threading.Timer] = None
_pending_lock = threading.Lock()


# --- clock ---


@register_job(module_name="basics", summary="Tell the current time and date")
@capture_response
def get_datetime(part: typing.Literal["time", "date", "both"] = "both") -> str:
    """
    [CLOCK JOB] Tells the current local time, today's date, or both.

    Args:
        part (str): "time" for the clock, "date" for the day, "both" (the default)
            for one sentence carrying each.

    Returns:
        str: The current time and/or date.
    """
    now = datetime.now()
    wanted = (part or "both").strip().lower()
    if wanted == "time":
        return f"It's {now.strftime('%H:%M')}."
    if wanted == "date":
        return f"Today is {now.strftime('%A, %B %d, %Y')}."
    return f"It's {now.strftime('%H:%M')} on {now.strftime('%A, %B %d, %Y')}."


# --- weather ---


@register_job(module_name="basics", summary="Weather now and the next few days")
@capture_response
def weather(city: str = "", when: typing.Literal["now", "today", "tomorrow", "week"] = "now") -> str:
    """
    [WEATHER JOB] Reports the weather for any city, or for wherever this computer is:
    conditions right now, or the forecast for today, tomorrow or the next few days,
    with the chance of rain.

    Args:
        city (str): The city to report on. Leave empty for wherever this computer is.
        when (str): "now" (the default) for current conditions, or "today",
            "tomorrow" or "week" for the forecast.

    Returns:
        str: The weather report.
    """
    from helpers import weather as service

    return service.report(city, when)


# --- maths ---


@register_job(module_name="basics", summary="Exact sums and unit conversions")
@capture_response
def calculate(expression: str) -> str:
    """
    [CALCULATOR JOB] Works out sums exactly and converts units. Use it for any
    arithmetic, percentage or conversion instead of estimating: "15% of 240",
    "(12.5 * 3) + 8", "5 miles to km", "72 F to C", "2 cups in ml". Not for money.

    Args:
        expression (str): The sum or conversion, as it was said. (required)

    Returns:
        str: The answer, or why it could not be worked out.
    """
    from helpers import calculator

    try:
        return calculator.answer(expression)
    except ValueError as e:
        return str(e)


# --- system ---


@register_job(module_name="basics", confirms={"shutdown", "restart"})
@capture_response
def power(action: typing.Literal["shutdown", "restart", "sleep", "lock", "cancel"]) -> str:
    """
    [SYSTEM CONTROL JOB] Shuts down, restarts, puts to sleep or locks this computer,
    or calls off a shutdown or restart that is counting down.

    Args:
        action (str): "shutdown", "restart", "sleep", "lock" or "cancel". (required)

    Returns:
        str: What is about to happen.
    """
    if sys.platform != "win32":
        return "Power control only works on Windows."

    wanted = (action or "").strip().lower()
    logger.log_system_event("power", wanted)

    if wanted == "shutdown":
        _schedule_shutdown("/s")
        return f"Shutting down in {_SHUTDOWN_DELAY_SECONDS} seconds."
    if wanted == "restart":
        _schedule_shutdown("/r")
        return f"Restarting in {_SHUTDOWN_DELAY_SECONDS} seconds."
    if wanted == "cancel":
        if _cancel_shutdown():
            return "Cancelled."
        return "Nothing is waiting to shut down or restart."
    if wanted == "lock":
        import ctypes

        ctypes.windll.user32.LockWorkStation()  # type: ignore[attr-defined]
        return "Locked."
    if wanted == "sleep":
        threading.Timer(_SLEEP_DELAY_SECONDS, _sleep_now).start()
        return "Going to sleep."
    return f"Unknown action '{action}'. Use shutdown, restart, sleep, lock or cancel."


def _schedule_shutdown(flag: str) -> None:
    global _pending_power
    _cancel_shutdown()
    with _pending_lock:
        _pending_power = threading.Timer(_SHUTDOWN_DELAY_SECONDS, _shutdown_now, args=(flag,))
        # Quitting Wony in the meantime must not quietly drop what was asked.
        _pending_power.daemon = False
        _pending_power.start()


def _cancel_shutdown() -> bool:
    global _pending_power
    with _pending_lock:
        pending, _pending_power = _pending_power, None
    if pending is None or not pending.is_alive():
        return False
    pending.cancel()
    return True


def _shutdown_now(flag: str) -> None:
    # /t 0 and no /f: apps with unsaved work may hold the shutdown and ask.
    result = subprocess.run(["shutdown", flag, "/t", "0"], check=False, capture_output=True)
    if result.returncode != 0:
        logger.log_error(f"shutdown {flag} failed with code {result.returncode}", "power")


def _sleep_now() -> None:
    import ctypes

    # (hibernate=False, force=False, disable_wake_events=False)
    ctypes.windll.PowrProf.SetSuspendState(0, 0, 0)  # type: ignore[attr-defined]
