import subprocess
import typing
from datetime import datetime

from helpers.config import Config
from helpers.decorators import capture_response
from helpers.logger import logger
from helpers.registry import register_job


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


# --- system ---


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
