"""Quiet hours: when Wony keeps what it has to say instead of saying it aloud.

A proactive message is still saved to the bell and copied to the phone; it just
makes no sound. Reminders and timers the user set are not affected
(helpers/automation/notify.py).
"""
import re
import typing
from datetime import datetime, time

from helpers.core import edition

_HOURS = re.compile(r"^\s*(\d{1,2})(?::(\d{2}))?\s*(?:-|–|to)\s*(\d{1,2})(?::(\d{2}))?\s*$")


def parse(text: str) -> typing.Optional[typing.Tuple[time, time]]:
    """"22:00-07:00" (or "22-7") as two times; None when empty.
    Raises ValueError for anything else."""
    if not str(text or "").strip():
        return None
    found = _HOURS.match(str(text))
    if not found:
        raise ValueError(f"'{text}' is not a time range like 22:00-07:00.")
    hour, minute, end_hour, end_minute = (int(part or 0) for part in found.groups())
    return time(hour, minute), time(end_hour, end_minute)


def within(hours: str, moment: time) -> bool:
    """Whether `moment` falls in the range, which may run past midnight."""
    try:
        span = parse(hours)
    except ValueError:
        return False
    if span is None:
        return False
    start, end = span
    if start <= end:
        return start <= moment < end
    return moment >= start or moment < end


def now(moment: typing.Optional[datetime] = None) -> bool:
    """Whether Wony should be quiet right now."""
    from helpers.core.config import Config
    from helpers.core.timeutil import now_local

    if within(Config.get("assistant.quiet.hours", ""), (moment or now_local()).time()):
        return True
    return bool(Config.get("assistant.quiet.during_focus", False)) and _focus_on()


def _focus_on() -> bool:
    if edition.is_panel():
        return False
    try:
        from modules.pc import _focus_on as windows_focus

        return windows_focus()
    except Exception:
        return False
