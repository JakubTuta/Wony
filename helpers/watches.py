"""Conditions the user asked about: "tell me when the washer is done".

Each watch is one row. A watch that only tells is run by helpers/triggers.py, so
it shares that thread, its manners (nothing interrupts a running turn) and its
delivery; one that also *does* something ("do") is run by
helpers/automations.py. A watch speaks when its condition *becomes* true, and
remembers that it did only once that has gone out. Nothing here calls a model.
"""
import hashlib
import importlib
import typing
import uuid
from datetime import date, datetime, timedelta

from helpers import edition

# A panel runs on mains power, so it has no battery to watch.
KINDS = tuple(
    kind for kind in (
        "home_device", "battery", "disk_space", "temperature", "rain", "web_page",
        "person", "new_mail", "event_soon",
    )
    if kind != "battery" or edition.is_pc()
)

# The conditions each kind understands; the first is used when none is given.
_CONDITIONS: typing.Dict[str, typing.Tuple[str, ...]] = {
    "home_device": ("is", "is_not", "above", "below", "changes"),
    "battery": ("below", "above"),
    "disk_space": ("below", "above"),
    "temperature": ("below", "above"),
    "rain": ("above",),
    "web_page": ("changes", "contains", "missing"),
    "person": ("arrives", "leaves"),
    "new_mail": ("arrives",),
    "event_soon": ("starts",),
}

# Seconds between looks. Web pages and forecasts are other people's servers.
_INTERVALS: typing.Dict[str, float] = {
    "home_device": 60.0,
    "battery": 120.0,
    "disk_space": 900.0,
    "temperature": 900.0,
    "rain": 3600.0,
    "web_page": 1800.0,
    "person": 60.0,
    "new_mail": 180.0,
    "event_soon": 60.0,
}

# Things that happen once each, rather than a state that holds: every new one is
# news, so what has been dealt with is kept by id.
_HAPPENINGS = ("new_mail", "event_soon")
# What other people wrote is in the fact: said fenced, and kept from the AI with
# the rest of the mail and calendar when the user asks for that.
_OTHERS_WORDS = {"new_mail": ("gmail", "outlook"), "event_soon": ("calendar", "outlook_calendar")}
_KEPT_IDS = 500
_MAX_NAMED = 5

_DEFAULT_VALUES = {"battery": "20", "disk_space": "10", "rain": "50", "event_soon": "10"}
# A page with less text than this is built by scripts, which a plain request
# does not run, so a change to it would never be seen.
_MIN_PAGE_CHARS = 200
# How a binary sensor reports what people call open, closed and so on.
_BINARY_WORDS = {"open": "on", "closed": "off", "detected": "on", "clear": "off", "wet": "on", "dry": "off"}
_MAX_WATCHES = 30

# State to save once a fact has actually been said, by watch id.
_pending: typing.Dict[str, typing.Dict] = {}


class Problem(Exception):
    """Why a watch cannot be set up; the message is fit to say."""


class _Over(Exception):
    """The day a one-off watch was about has passed."""


class Reading(typing.NamedTuple):
    met: bool
    fact: str  # what to say when it is
    now: str  # how things stand, for the answer to "add"
    period: str = ""  # a new one (tomorrow's forecast) is news again
    seen: str = ""  # for "changes": what it looks like now


# ------------------------------------------------------------------ store


def all_watches() -> typing.List[typing.Dict]:
    from helpers.memory_db import all_watch_rows

    return all_watch_rows()


def _save(watch: typing.Dict) -> None:
    from helpers.memory_db import save_watch

    save_watch(watch["id"], watch)


def update(watch: typing.Dict) -> None:
    """Save a watch that is still there."""
    from helpers.memory_db import update_watch

    update_watch(watch["id"], watch)


def delete(watch_id: str) -> None:
    from helpers.memory_db import delete_watch

    delete_watch(watch_id)
    _pending.pop(watch_id, None)


def _find(watch_id: str) -> typing.Optional[typing.Dict]:
    return next((w for w in all_watches() if w["id"] == watch_id), None)


# ------------------------------------------------------------------ changes by the user


def telling() -> typing.List[typing.Dict]:
    """The watches that only tell; the others are automations."""
    return [w for w in all_watches() if not w.get("do")]


def default_condition(kind: str) -> str:
    return _CONDITIONS.get(kind, ("",))[0]


def default_value(kind: str) -> str:
    return _DEFAULT_VALUES.get(kind, "")


def clock_time(text: str) -> str:
    """"22", "7:30" or "22:00" as "HH:MM", "" for nothing. Raises Problem."""
    said = str(text or "").strip()
    if not said:
        return ""
    hours, _, minutes = said.replace(".", ":").partition(":")
    try:
        hour, minute = int(hours), int(minutes or 0)
    except ValueError:
        hour, minute = -1, -1
    if not (0 <= hour < 24 and 0 <= minute < 60):
        raise Problem(f"'{text}' is not a time of day I understand; say it like 22:00.")
    return f"{hour:02d}:{minute:02d}"


_DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def week_days(text: str) -> typing.List[int]:
    """"mon,tue", "weekdays" or "weekends" as day numbers, [] for every day."""
    said = str(text or "").strip().lower()
    if not said or said in ("every day", "daily", "all"):
        return []
    if said == "weekdays":
        return [0, 1, 2, 3, 4]
    if said in ("weekends", "weekend"):
        return [5, 6]
    found = []
    for word in said.replace(" and ", ",").replace(" ", ",").split(","):
        if not word:
            continue
        if word[:3] not in _DAYS:
            raise Problem(f"'{word}' is not a day of the week.")
        found.append(_DAYS.index(word[:3]))
    return sorted(set(found))


def in_window(watch: typing.Dict, now: datetime) -> bool:
    """Whether `now` is a time and day this watch acts on. A window may run past
    midnight: after 22:00 and before 06:00 is the night."""
    if watch.get("days") and now.weekday() not in watch["days"]:
        return False
    after, before, at = watch.get("after", ""), watch.get("before", ""), f"{now:%H:%M}"
    if after and before and after > before:
        return at >= after or at < before
    return (not after or at >= after) and (not before or at < before)


def add(
    kind: str, target: str = "", condition: str = "", value: str = "",
    for_minutes: int = 0, repeat: bool = False, after: str = "", before: str = "",
    days: str = "", do: typing.Optional[typing.Dict] = None,
) -> typing.Tuple[typing.Dict, str]:
    """Set up a watch. Returns it, and how things stand right now if the
    condition already holds (else ""). do: what it also does, which makes it an
    automation (helpers/automations.py). Raises Problem."""
    if kind not in KINDS:
        raise Problem(f"I can watch these: {', '.join(KINDS)}.")
    condition = condition or _CONDITIONS[kind][0]
    if condition not in _CONDITIONS[kind]:
        raise Problem(f"For {kind.replace('_', ' ')} use {', '.join(_CONDITIONS[kind])}.")
    if len(all_watches()) >= _MAX_WATCHES:
        raise Problem("That is as many watches as I keep. Remove one first.")

    watch: typing.Dict = {
        "id": str(uuid.uuid4())[:8],
        "kind": kind,
        "target": (target or "").strip(),
        "name": (target or "").strip(),
        "condition": condition,
        "value": str(value or "").strip().rstrip("%") or _DEFAULT_VALUES.get(kind, ""),
        "for_minutes": max(int(for_minutes or 0), 0),
        "repeat": bool(repeat),
        "created": datetime.now().isoformat(timespec="seconds"),
        "state": {},
    }
    if after or before or days:
        watch.update(after=clock_time(after), before=clock_time(before), days=week_days(days))
    if do:
        watch.update(do=do, enabled=True)
    _prepare(watch)
    already = start_from_now(watch)
    _save(watch)
    return watch, already


def start_from_now(watch: typing.Dict) -> str:
    """Note how things stand, so that only what happens from here on counts.
    Returns how they stand if the condition already holds, else "". Raises
    Problem."""
    if watch["kind"] in _HAPPENINGS:
        # Mail already there is not news; a meeting already close still is.
        try:
            watch["ids"] = [i for i, _fact in _happened(watch)] if watch["kind"] == "new_mail" else []
        except Problem:
            raise
        except Exception as e:
            raise Problem(f"I couldn't read it just now: {e}") from e
        return ""
    watch["state"] = {}
    try:
        reading = _read(watch)
    except Problem:
        raise
    except Exception as e:
        raise Problem(f"I couldn't read it just now: {e}") from e
    if reading is None:
        raise Problem("I couldn't read it just now, so I haven't set the watch.")

    state = {"period": reading.period, "seen": reading.seen}
    already = ""
    if reading.met:
        state["since"] = datetime.now().isoformat(timespec="seconds")
        # With a duration ("open for 10 minutes") the count starts now. Without,
        # the user is told here, and again only when it next becomes true.
        if not watch["for_minutes"]:
            state["told"], already = True, reading.now
    watch["state"] = state
    if watch["kind"] == "rain" and not watch["repeat"]:
        watch["date"] = reading.period  # "tomorrow" means that day, not every next one
    return already


def remove(id_or_text: str) -> typing.List[typing.Dict]:
    """Stop the watches matching an id, some of their wording, or "all"."""
    needle = (id_or_text or "").strip().lower()
    if not needle:
        return []
    watches = telling()
    if needle not in ("all", "everything"):
        exact = [w for w in watches if w["id"] == needle]
        watches = exact or [w for w in watches if needle in describe(w).lower()]
    for watch in watches:
        delete(watch["id"])
    return watches


def put_back(watches: typing.Iterable[typing.Dict]) -> None:
    for watch in watches:
        _save(watch)


def describe(watch: typing.Dict) -> str:
    kind, condition, value = watch["kind"], watch["condition"], watch["value"]
    name = watch.get("name") or watch.get("target") or ""
    words = {"is": "is", "is_not": "is not", "above": "goes above", "below": "drops below"}
    if kind == "home_device":
        text = f"{name} changes" if condition == "changes" else f"{name} {words[condition]} {value}"
    elif kind == "person":
        text = f"{name} {'gets home' if condition == 'arrives' else 'leaves home'}"
    elif kind == "new_mail":
        text = "new mail arrives"
        if watch.get("target"):
            text += f" from {watch['target']}"
        if value:
            text += f" about '{value}'"
    elif kind == "event_soon":
        what = f"'{watch['target']}'" if watch.get("target") else "an event"
        text = f"{what} starts in {value} minutes"
    elif kind == "battery":
        text = f"the battery {words[condition]} {value}%"
    elif kind == "disk_space":
        text = f"free space {words[condition]} {value} GB"
    elif kind == "temperature":
        text = f"it {words[condition]} {value}° {'in ' + name if name else 'outside'}"
    elif kind == "rain":
        day = _day_name(watch["date"]) if watch.get("date") else watch["target"]
        text = f"rain is likely {day} ({value}% or more)"
    elif condition == "changes":
        text = f"the page {watch['target']} changes"
    else:
        verb = "appears on" if condition == "contains" else "is gone from"
        text = f"'{value}' {verb} {watch['target']}"
    if watch.get("for_minutes"):
        text += f" for {watch['for_minutes']} minutes"
    if watch.get("after") and watch.get("before"):
        text += f", between {watch['after']} and {watch['before']}"
    elif watch.get("after"):
        text += f", after {watch['after']}"
    elif watch.get("before"):
        text += f", before {watch['before']}"
    if watch.get("days"):
        text += f", on {', '.join(_DAYS[d].title() for d in watch['days'])}"
    return text


def _day_name(iso: str, today: typing.Optional[date] = None) -> str:
    day = date.fromisoformat(iso)
    ahead = (day - (today or date.today())).days
    return {0: "today", 1: "tomorrow"}.get(ahead, f"on {day:%A}")


# ------------------------------------------------------------------ looking


def poll(watch_id: str, now: typing.Optional[datetime] = None) -> typing.Optional[str]:
    """One look at one watch: the sentence to say, or None."""
    watch = _find(watch_id)
    if watch is None or not _switched_on(watch["kind"]):
        return None
    now = now or datetime.now()
    if watch["kind"] in _HAPPENINGS:
        return _poll_happenings(watch, now)
    try:
        reading = _read(watch)
    except _Over:
        delete(watch_id)
        return None
    if reading is None:
        return None
    before = watch.get("state") or {}
    state = dict(before)
    if reading.period != state.get("period", ""):
        state = {"period": reading.period, "seen": state.get("seen", "")}

    if not reading.met:
        state.pop("since", None)
        state.pop("told", None)
        _pending.pop(watch_id, None)
    else:
        state.setdefault("since", now.isoformat(timespec="seconds"))
        held = now - datetime.fromisoformat(state["since"])
        if not state.get("told") and held >= timedelta(minutes=watch.get("for_minutes", 0)):
            # Not marked as told until it has been: a busy moment must not lose it.
            done = {**state, "told": True}
            if watch["condition"] == "changes":
                done = {"period": reading.period, "seen": reading.seen}
            if not in_window(watch, now):
                # It happened outside the hours asked for: not to be done later.
                watch["state"] = done
                update(watch)
                return None
            _pending[watch_id] = done
            if state != before:
                watch["state"] = state
                update(watch)
            return reading.fact

    if state != before:
        watch["state"] = state
        update(watch)
    return None


def _poll_happenings(watch: typing.Dict, now: datetime) -> typing.Optional[str]:
    found = _happened(watch)
    if not found:
        return None
    ids = [i for i, _fact in found]
    facts = [fact for _i, fact in found if fact]
    if not facts or not in_window(watch, now):
        _remember(watch, ids)
        return None
    if len(facts) > _MAX_NAMED:
        facts[_MAX_NAMED:] = [f"And {len(facts) - _MAX_NAMED} more."]
    _pending[watch["id"]] = {"ids": ids}
    return " ".join(facts)


def _remember(watch: typing.Dict, ids: typing.List[str]) -> None:
    watch["ids"] = (watch.get("ids", []) + ids)[-_KEPT_IDS:]
    update(watch)


def delivered(watch_id: str) -> None:
    """The sentence from poll() was said, or acted on."""
    done = _pending.pop(watch_id, None)
    watch = _find(watch_id)
    if done is None or watch is None:
        return
    if not watch.get("repeat"):
        delete(watch_id)
    elif watch["kind"] in _HAPPENINGS:
        _remember(watch, done["ids"])
    else:
        watch["state"] = done
        update(watch)


class _Delivery:
    """What helpers/triggers.py commits once a fact has been announced."""

    def __init__(self, watch_id: str) -> None:
        self._id = watch_id

    def commit(self) -> None:
        delivered(self._id)


def triggers() -> typing.List[typing.Any]:
    from helpers.triggers import Trigger

    return [
        Trigger(
            f"watch:{watch['id']}",
            describe(watch),
            lambda watch_id=watch["id"]: poll(watch_id),
            interval=_INTERVALS.get(watch["kind"], 900.0),
            cooldown=0.0,
            watermark=_Delivery(watch["id"]),  # type: ignore[arg-type]
            trusted=watch["kind"] not in _OTHERS_WORDS,
            reads=_OTHERS_WORDS.get(watch["kind"], ()),
            asked=True,
        )
        for watch in telling()
    ]


def interval(watch: typing.Dict) -> float:
    return _INTERVALS.get(watch["kind"], 900.0)


def others_words(watch: typing.Dict) -> typing.Tuple[str, ...]:
    """The modules whose text this watch's facts quote, () when it is only Wony's."""
    return _OTHERS_WORDS.get(watch["kind"], ("web",) if watch["kind"] == "web_page" else ())


# ------------------------------------------------------------------ readers


# The panel reads a page without the web feature (helpers/pages.py).
_NEEDS = edition.pick(
    {"home_device": "home_assistant", "person": "home_assistant", "web_page": "web"},
    {"home_device": "home_assistant", "person": "home_assistant"},
)


def _switched_on(kind: str) -> bool:
    from helpers.config import Config

    return kind not in _NEEDS or Config.is_module_enabled(_NEEDS[kind])


def _need(module: str, what: str) -> None:
    from helpers.config import Config

    if not Config.is_module_enabled(module):
        from helpers.settings import MODULES

        label = next((name for key, name, _, _ in MODULES if key == module), module)
        where = edition.pick("under Features", "in Settings")
        raise Problem(f"Watching {what} needs '{label}', which is switched off. Turn it on {where}.")


def _number(text: str) -> float:
    try:
        return float(str(text).replace(",", ".").strip().rstrip("%°"))
    except ValueError:
        raise Problem(f"'{text}' is not a number I can compare with.") from None


def _prepare(watch: typing.Dict) -> None:
    """Check what was asked for and settle which thing it is about."""
    kind, condition = watch["kind"], watch["condition"]
    if condition in ("above", "below"):
        _number(watch["value"])
    if condition in ("is", "is_not", "contains", "missing") and not watch["value"]:
        raise Problem("What value or text should I look for?")

    if kind in ("home_device", "person"):
        _need("home_assistant", "a device" if kind == "home_device" else "who is home")
        home = importlib.import_module("modules.home_assistant")
        entities = home._fetch_index()
        if kind == "person":
            entities = [e for e in entities if e.domain in ("person", "device_tracker")]
            # A person stands for their phone's tracker: ask about one, not both.
            people = [e for e in home._matches(entities, watch["target"]) if e.domain == "person"]
            entities = people or entities
        found = home._matches(entities, watch["target"]) if watch["target"] else []
        if not found:
            raise Problem(f"I found no device called '{watch['target']}'.")
        if len(found) > 1:
            names = ", ".join(f"{e.name} ({e.entity_id})" for e in found[:8])
            raise Problem(f"Several match '{watch['target']}': {names}. Which one?")
        watch["target"], watch["name"] = found[0].entity_id, found[0].name
    elif kind == "new_mail":
        from helpers import mail_core

        if not mail_core.services():
            raise Problem("Watching for mail needs Gmail or Outlook switched on and signed in.")
    elif kind == "event_soon":
        from helpers import calendar_core

        if not calendar_core.services():
            raise Problem("Watching for events needs a calendar switched on and signed in.")
        _number(watch["value"])
    elif kind == "rain":
        watch["target"] = "today" if "today" in watch["target"].lower() else "tomorrow"
        watch["name"] = watch["target"]
    elif kind == "web_page":
        if edition.is_pc():
            _need("web", "a page")
        from helpers.net import is_public_url

        if "://" not in watch["target"]:
            watch["target"] = f"https://{watch['target']}"
            watch["name"] = watch["target"]
        if not is_public_url(watch["target"]):
            raise Problem("I only watch pages on the public internet.")


def _compare(condition: str, actual: float, wanted: float) -> bool:
    return actual > wanted if condition == "above" else actual < wanted


def _read(watch: typing.Dict) -> typing.Optional[Reading]:
    reader = {
        "person": _read_person,
        "home_device": _read_device, "battery": _read_battery, "disk_space": _read_disk,
        "temperature": _read_temperature, "rain": _read_rain, "web_page": _read_page,
    }[watch["kind"]]
    return reader(watch)


def _read_device(watch: typing.Dict) -> typing.Optional[Reading]:
    home = importlib.import_module("modules.home_assistant")
    entity = next((e for e in home._fetch_index() if e.entity_id == watch["target"]), None)
    if entity is None or entity.state in ("unavailable", "unknown", ""):
        return None
    condition, value, state = watch["condition"], watch["value"].lower(), entity.state.lower()
    if entity.domain == "binary_sensor":
        value = _BINARY_WORDS.get(value, value)
    if condition == "changes":
        before = (watch.get("state") or {}).get("seen", "")
        met = bool(before) and state != before
    elif condition in ("is", "is_not"):
        met = (state == value) == (condition == "is")
    else:
        try:
            met = _compare(condition, float(state), _number(value))
        except ValueError:
            return None
    name = watch.get("name") or entity.name
    said = watch["value"] if condition == "is" else entity.reading()
    if watch.get("for_minutes"):
        fact = f"{name} has been {said} for {watch['for_minutes']} minutes."
    else:
        fact = f"{name} is now {said}."
    return Reading(met, fact, f"{name} is {entity.reading()}", seen=state)


def _read_person(watch: typing.Dict) -> typing.Optional[Reading]:
    home = importlib.import_module("modules.home_assistant")
    entity = next((e for e in home._fetch_index() if e.entity_id == watch["target"]), None)
    if entity is None or entity.state in ("unavailable", "unknown", ""):
        return None
    at_home = entity.state.lower() == "home"
    name = watch.get("name") or entity.name
    now = f"{name} is {'at home' if at_home else 'away'}"
    if watch["condition"] == "arrives":
        return Reading(at_home, f"{name} got home.", now)
    return Reading(not at_home, f"{name} left home.", now)


def _happened(watch: typing.Dict) -> typing.List[typing.Tuple[str, str]]:
    """(id, sentence) for what it has not dealt with: new mail, "" for the mail
    this watch is not about so it is not read again, or a coming event."""
    seen = set(watch.get("ids", []))
    wanted = watch.get("target", "").lower()
    if watch["kind"] == "new_mail":
        from helpers import mail_core

        about = watch.get("value", "").lower()
        found = []
        for core in mail_core.services():
            for mail in core.new_messages(seen):
                sentence = ""
                if wanted in mail.sender.lower() and about in mail.subject.lower():
                    sender = mail.sender.split("<")[0].strip() or mail.sender.strip() or "someone"
                    sentence = f"Mail from {sender}: '{mail.subject.strip() or '(no subject)'}'."
                found.append((mail.id, sentence))
        return found

    from helpers import calendar_core
    from helpers.timeutil import now_local

    now = now_local()
    ahead = timedelta(minutes=_number(watch["value"]))
    found = []
    for event in calendar_core.agenda_all(days=2).get("events", []):
        if event.get("all_day") or event.get("declined") or wanted not in str(event.get("title", "")).lower():
            continue
        try:
            start = datetime.fromisoformat(str(event["start"]))
        except (KeyError, ValueError):
            continue
        if start.tzinfo is None:
            start = start.replace(tzinfo=now.tzinfo)
        key = f"{event.get('id') or event['title']}@{start.isoformat()}"
        if now <= start <= now + ahead and key not in seen:
            minutes = max(1, round((start - now).total_seconds() / 60))
            found.append((key, f"'{event['title']}' starts in {minutes} minutes."))
    return found


def _read_battery(watch: typing.Dict) -> Reading:
    try:
        from modules.system import battery

        state = battery()
    except ImportError:
        raise Problem("Reading the battery needs 'Computer health'. Turn it on under Features.") from None
    if state is None:
        raise Problem("This computer has no battery.")
    percent, wanted = state["percent"], _number(watch["value"])
    met = _compare(watch["condition"], percent, wanted)
    if watch["condition"] == "below":
        met = met and not state["plugged_in"]
    fact = f"The battery is at {percent}%."
    return Reading(met, fact, f"the battery is at {percent}%")


def _read_disk(watch: typing.Dict) -> typing.Optional[Reading]:
    try:
        from modules.system import disks

        drives = disks()
    except ImportError:
        raise Problem("Reading the disks needs " + edition.pick(
            "'Computer health'. Turn it on under Features.", "'Device health'. Turn it on in Settings.")) from None
    if edition.is_pc():
        wanted_drive = watch["target"].rstrip(":\\/").lower()
        if wanted_drive:
            drives = [d for d in drives if d["mount"].rstrip(":\\/").lower() == wanted_drive]
    elif watch["target"]:
        wanted_drive = watch["target"].rstrip("/").lower()
        drives = [d for d in drives if d["mount"].rstrip("/").lower() == wanted_drive]
    else:
        # The card or disk the system is on. The small boot partition always has
        # little free, and would answer for it.
        drives = [d for d in drives if d["mount"] == "/"] or drives
    if not drives:
        return None
    drive = min(drives, key=lambda d: d["free_gb"])
    text = f"{drive['free_gb']} GB free on {drive['mount']}"
    met = _compare(watch["condition"], drive["free_gb"], _number(watch["value"]))
    return Reading(met, f"There is {text}.", f"there is {text}")


def _read_temperature(watch: typing.Dict) -> typing.Optional[Reading]:
    from helpers import weather

    data = weather.snapshot(watch["target"])
    if data["error"] or data["temperature"] is None:
        return None
    now = f"{round(data['temperature'])}{data['unit']} in {data['city']}"
    met = _compare(watch["condition"], data["temperature"], _number(watch["value"]))
    return Reading(met, f"It's now {now}.", f"it is {now}")


def _read_rain(watch: typing.Dict) -> typing.Optional[Reading]:
    from helpers import weather

    data = weather.forecast()
    if data["error"] or not data["days"]:
        return None
    today = datetime.fromisoformat(data["today"]).date() if data["today"] else date.today()
    if watch.get("date"):
        day = date.fromisoformat(watch["date"])
        if day < today:
            raise _Over
    else:
        day = today + timedelta(days=1 if watch["target"] == "tomorrow" else 0)
    entry = next((d for d in data["days"] if d["date"] == day.isoformat()), None)
    if entry is None:
        return None
    chance = entry.get("rain", 0)
    when = _day_name(day.isoformat(), today)
    return Reading(
        chance >= _number(watch["value"]),
        f"Rain is likely {when}: a {chance}% chance in {data['city']}.",
        f"the chance of rain {when} is {chance}%", period=day.isoformat(),
    )


def _read_page(watch: typing.Dict) -> typing.Optional[Reading]:
    if edition.is_pc():
        from modules.web import _static_text as static_text
    else:
        from helpers.pages import static_text

    url, condition = watch["target"], watch["condition"]
    text = " ".join(static_text(url).split())
    if len(text) < _MIN_PAGE_CHARS:
        if not watch.get("state"):
            raise Problem("That page builds its text with scripts, so I can't watch it.")
        return None
    if condition == "changes":
        digest = hashlib.sha256(text.encode()).hexdigest()
        before = (watch.get("state") or {}).get("seen", "")
        met = bool(before) and digest != before
        return Reading(met, f"The page you asked me to watch has changed: {url}",
                       "the page has been read", seen=digest)
    found = watch["value"].lower() in text.lower()
    if condition == "contains":
        return Reading(found, f"'{watch['value']}' is now on {url}", f"'{watch['value']}' is on the page")
    return Reading(not found, f"'{watch['value']}' is gone from {url}", f"'{watch['value']}' is not on the page")
