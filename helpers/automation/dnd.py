"""Do not disturb: what Wony has to say waits, and is said when it is over.

On by the switch on the web page, or by itself during meetings
(`assistant.dnd.during_meetings`): while a calendar event with guests or a call
link is on, or meeting notes are being recorded. Working hours are not one. Quiet hours (helpers/automation/quiet.py) only take the
sound away; this holds back the whole notice — the bell, the voice, the toast and
the phone — reminders and timers included (helpers/automation/notify.py).
"""
import json
import threading
import time
import typing
from datetime import datetime

from helpers.core import edition
from helpers.core.jobs import BackgroundJobs
from helpers.core.logger import logger
from helpers.memory import memory_db

_JOB = "do-not-disturb"
_TICK_SECONDS = 30.0
# The calendar is read this often, not on every notice.
_CALENDAR_SECONDS = 300.0
_SPOKEN_AT_MOST = 5
_LEAD = "While you were busy:"

_ON_KV = "dnd.on"
# Meetings that were on when the user switched Do not disturb off by hand.
_SKIPPED_KV = "dnd.skipped"
_HELD_KV = "dnd.held"

_held_lock = threading.Lock()
# One telling at a time, so the page and the watching thread never say it twice.
_telling = threading.Lock()
# Reentrant: reading the calendar can itself raise a notice (a sign-in gone).
_reading = threading.RLock()
_events: typing.List[typing.Dict] = []
_read_at = float("-inf")


class Meeting(typing.NamedTuple):
    key: str
    title: str
    until: typing.Optional[datetime]  # None: a recording, over when stopped


def during_meetings() -> bool:
    from helpers.core.config import Config

    return edition.is_pc() and bool(Config.get("assistant.dnd.during_meetings", False))


def meeting() -> typing.Optional[Meeting]:
    """The meeting Wony is being quiet for, or None."""
    if not during_meetings():
        return None
    skipped = set(_read_list(_SKIPPED_KV))
    on = [m for m in _meetings_on() if m.key not in skipped]
    # A recording has no end to name; else the one that lasts longest.
    return max(on, key=lambda m: (m.until is None, m.until or datetime.min), default=None)


def active() -> bool:
    return memory_db.get_kv(_ON_KV, "") == "1" or meeting() is not None


def switch(on: bool) -> None:
    """The switch on the web page. Off means off, also in the middle of a
    meeting; the next meeting turns it on again."""
    skipped = [] if on else [m.key for m in _meetings_on()] if during_meetings() else []
    memory_db.set_kv(_ON_KV, "1" if on else "")
    memory_db.set_kv(_SKIPPED_KV, json.dumps(skipped))
    sync()


def keep(text: str, kind: str, source: str, private: bool, untrusted: bool, context: str) -> bool:
    """Hold a notice back. False when Do not disturb is off."""
    if not active():
        return False
    with _held_lock:
        held = _read_list(_HELD_KV)
        held.append({
            "text": text, "kind": kind, "source": source, "private": private, "untrusted": untrusted,
            "context": context, "ts": datetime.now().isoformat(timespec="seconds"),
        })
        memory_db.set_kv(_HELD_KV, json.dumps(held))
    return True


def waiting() -> int:
    return len(_read_list(_HELD_KV))


def sync() -> None:
    """Tell what was held, once Do not disturb is over."""
    with _telling:
        held = _read_list(_HELD_KV)
        if not held or active():
            return
        _tell(held)
        # Only now: a crash halfway repeats a notice rather than losing it.
        with _held_lock:
            memory_db.set_kv(_HELD_KV, json.dumps(_read_list(_HELD_KV)[len(held):]))


def start() -> None:
    """Watch for the end of a meeting, and for what a restart left waiting."""
    BackgroundJobs.start(_JOB, sync, interval=_TICK_SECONDS)


def snapshot() -> typing.Dict[str, typing.Any]:
    """For the web page."""
    on = meeting()
    return {
        "active": memory_db.get_kv(_ON_KV, "") == "1" or on is not None,
        "during_meetings": during_meetings(),
        "meeting": None if on is None else {
            "title": on.title, "until": on.until.strftime("%H:%M") if on.until else "",
        },
        "waiting": waiting(),
    }


def _read_list(key: str) -> list:
    try:
        return json.loads(memory_db.get_kv(key, "") or "[]")
    except ValueError:
        return []


def _meetings_on() -> typing.List[Meeting]:
    from helpers.core.timeutil import now_local
    from helpers.providers import calendar_core
    from helpers.voice import meetings

    on = []
    recording = meetings.recording()
    if recording:
        on.append(Meeting(f"notes:{recording['id']}", "your meeting notes", None))
    now = now_local()
    for event in _calendar():
        # Time set aside on one's own ("Work 9-17") is not a meeting.
        if not event.get("meeting") or event.get("all_day") or event.get("declined"):
            continue
        if not event.get("busy", True):  # marked free
            continue
        start = calendar_core.as_datetime(event.get("start"))
        end = calendar_core.as_datetime(event.get("end"))
        if start and end and start <= now < end:
            key = f"{event.get('id') or event.get('title')}@{event.get('start')}"
            on.append(Meeting(key, str(event.get("title") or "a meeting"), end.astimezone(now.tzinfo)))
    return on


def _calendar() -> typing.List[typing.Dict]:
    """Today's events, read now and then; the last ones read when it can't be."""
    global _events, _read_at
    from helpers.providers import calendar_core

    with _reading:
        if time.monotonic() - _read_at >= _CALENDAR_SECONDS:
            _read_at = time.monotonic()
            try:
                _events = calendar_core.agenda_all(days=1)["events"] if calendar_core.services() else []
            except Exception as e:
                logger.log_error(str(e), "dnd.calendar")
        return _events


def _tell(held: typing.List[typing.Dict]) -> None:
    from helpers.automation import errands, quiet
    from helpers.automation.notify import deliver
    from helpers.core import events
    from helpers.voice.audio import Audio

    # A question answered on the web page meanwhile is not asked again, and one
    # still open goes last: a plain "yes" only answers the last thing said.
    held = [h for h in held if errands.question_state(h["source"]) != "closed"]
    held.sort(key=lambda h: errands.question_state(h["source"]) == "open")

    hushed = quiet.now()
    spoken, lines, loud = [], [], False
    for item in held:
        silent = hushed and item["kind"] != "reminder"
        raised = datetime.fromisoformat(item["ts"]).strftime("%H:%M")
        deliver(
            item["text"], item["kind"], item["source"], item["private"], item["untrusted"],
            "\n".join(part for part in (f"Held by Do not disturb since {raised}.", item["context"]) if part),
            silent=silent, ts=item["ts"], held=True,
        )
        if not silent:
            spoken.append(item["text"])
            loud = True
        if item["source"] != "telegram":
            lines.append(f"{raised} — {item['text']}")

    if lines:
        # One message for the phone and the desktop toast, not one each.
        events.emit({
            "type": "digest", "text": "\n".join([_LEAD, *lines]), **({} if loud else {"silent": True}),
        })
    if len(spoken) > _SPOKEN_AT_MOST:
        more = len(spoken) - _SPOKEN_AT_MOST
        spoken = spoken[:_SPOKEN_AT_MOST] + [f"And {more} more, in your notifications."]
    if spoken:
        Audio.notify([_LEAD, *spoken])
