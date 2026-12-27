import subprocess
import sys
import threading
import typing
from datetime import datetime

from helpers import edition
from helpers.config import Config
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


if edition.is_pc():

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

else:

    # Sleep is reversible, but it blanks the display: worth confirming, because if
    # the touchscreen does not wake it the way back is an SSH session.
    @register_job(module_name="basics", summary="Shut down, restart, sleep or wake this device",
                  confirms={"shutdown", "restart", "sleep"})
    @capture_response
    def power(
        action: typing.Literal["shutdown", "restart", "sleep", "wake"] = "sleep",
        wake_at: str = "",
    ) -> str:
        """
        [SYSTEM CONTROL JOB] Shuts down or restarts this device, puts the screen to sleep,
        or wakes it. Sleep is not a shutdown: timers still fire and waking is instant.

        Args:
            action (str): "shutdown", "restart", "sleep" (the default) or "wake".
            wake_at (str): With sleep, when to wake by itself — a clock time like
                "07:00", or a duration like "8h" or "90m". Empty means until someone
                touches the screen.

        Returns:
            str: What happened, or why it did not.
        """
        from helpers import lowpower

        # Only the four declared words reach here from the agent (validate_args
        # rejects the rest), which is what keeps the confirm gate's list complete.
        wanted = (action or "sleep").strip().lower()
        if wanted == "restart":
            return _run_power_command("restart", "reboot")
        if wanted == "shutdown":
            return _run_power_command("shut down", "poweroff")
        if wanted == "wake":
            if not lowpower.is_asleep():
                return "The screen is already awake."
            lowpower.wake(reason="asked")
            return "Awake. 🤍"
        if wanted != "sleep":
            return f"Unknown action '{action}'. Use shutdown, restart, sleep or wake."

        # A Raspberry Pi cannot suspend to RAM: the screen goes dark and the
        # pollers stop, every process keeps running.
        try:
            state = lowpower.enter(wake_at=wake_at, reason="asked")
        except lowpower.WakeTimeError as e:
            return str(e)

        when = state.get("wake_at")
        if when:
            return f"Going to sleep. I'll wake at {when[11:16]} — or when you touch the screen."
        return "Going to sleep. Touch the screen when you want me back."


def _run_power_command(verb: str, systemctl_action: str) -> str:
    """The gate is a config key rather than a typed confirmation: there is no
    console on this device, and a touch screen cannot answer input(). The UI
    confirms before it ever gets here."""
    if not bool(Config.get("modules.basics.allow_power_off", False)):
        from helpers.settings import where

        logger.log_system_event(f"{systemctl_action}_refused", "Power control is disabled.")
        return (
            f"Power control is off. Turn on {where('modules.basics.allow_power_off')} "
            f"to let me {verb} this device."
        )

    logger.log_system_event(systemctl_action, f"Running systemctl {systemctl_action}.")
    try:
        result = subprocess.run(
            ["systemctl", systemctl_action],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except FileNotFoundError:
        return "Can't find systemctl — this job only works on a systemd Linux system."
    except subprocess.TimeoutExpired:
        # systemctl normally returns immediately and the machine goes down
        # afterwards, so a timeout means the request is stuck, not succeeding.
        return f"The {verb} request timed out."

    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        return f"Couldn't {verb}: {detail or f'systemctl exited {result.returncode}'}"

    return f"{verb.capitalize()}ing now. o7"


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
