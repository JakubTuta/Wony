"""Calendar, whichever provider holds it.

Finding events, rendering and fencing what other people wrote in an invite,
reading dates the way people say them, picking exactly one event to change,
the write gate and its preview, and working out free time live here once. A
backend (helpers/calendar_google.py, helpers/calendar_microsoft.py) only
speaks its provider's API: it turns its events into Event objects and takes
NewEvent / EventChange to write, so the two cannot drift apart in what they
do, only in how they talk.
"""
import dataclasses
import functools
import typing
from datetime import date as date_type
from datetime import datetime, timedelta

from helpers import edition, private_data
from helpers.accounts import Accounts
from helpers.cache import Cache
from helpers.config import Config
from helpers.provider_core import ProviderCore, addresses_only, as_int, running_cores
from helpers.timeutil import local_tz, now_local, parse_when
from helpers.untrusted import wrap

# The calendar modules, one per provider. Anything that reads "the user's
# calendar" loops over the enabled ones through services().
MODULES = ("calendar", "outlook_calendar")

# Tuning knobs, not settings — nobody asking "what's on today" should have to
# pick a result cap or a search window, and the right values don't vary by user.
# Events returned when the caller doesn't cap it.
_DEFAULT_MAX_RESULTS = 10
# How far ahead "what's coming up" looks by default.
_DEFAULT_LOOKAHEAD_HOURS = 24
# Window a keyword search covers when no dates are given.
_SEARCH_DAYS_BACK = 30
_SEARCH_DAYS_AHEAD = 90
# A single day, or the pool an edit picks its one event from.
_DAY_LIMIT = 50
# How far ahead the new_event watcher looks for things added to the calendar,
# and how many events that window may hold.
_NEW_EVENT_DAYS_AHEAD = 90
_NEW_EVENT_LIMIT = 500

# What the user says to repeat an event; each backend turns it into its own rule.
REPEATS = ("daily", "weekdays", "weekly", "monthly", "yearly")
_RSVP = {"accept": "accepted", "decline": "declined", "maybe": "tentative"}


@dataclasses.dataclass
class Attendee:
    name: str = ""
    email: str = ""
    # accepted, declined, tentative or needsAction — whatever the provider says
    # is mapped onto these.
    response: str = ""
    is_self: bool = False
    resource: bool = False


@dataclasses.dataclass
class Event:
    id: str = ""
    title: str = "Untitled event"
    # Local, timezone-aware ISO for a timed event; a plain date for an all-day one.
    start: str = ""
    end: str = ""
    all_day: bool = False
    location: str = ""
    description: str = ""
    organizer: str = ""
    status: str = "confirmed"
    attendees: typing.List[Attendee] = dataclasses.field(default_factory=list)
    # Whether it takes up the user's time. Events marked free (all-day
    # birthdays and holidays by default), cancelled ones and invitations the
    # user declined do not, though they are on the calendar.
    busy: bool = True
    meeting_link: str = ""
    recurring: bool = False
    web_link: str = ""
    account: str = ""
    calendar_id: str = ""
    # When it was put on the calendar, as aware ISO; "" when the provider
    # did not say. `series` ties the occurrences of a repeating event together.
    created: str = ""
    series: str = ""


class CalendarInfo(typing.NamedTuple):
    id: str
    name: str
    primary: bool
    access: str


@dataclasses.dataclass
class NewEvent:
    title: str
    start: datetime
    end: datetime
    description: str = ""
    location: str = ""
    guests: typing.List[str] = dataclasses.field(default_factory=list)
    meeting: bool = False
    repeat: str = ""
    repeat_until: typing.Optional[date_type] = None
    calendar_id: str = ""


@dataclasses.dataclass
class EventChange:
    title: str = ""
    start: typing.Optional[datetime] = None
    end: typing.Optional[datetime] = None
    description: str = ""
    location: str = ""
    add_guests: typing.List[str] = dataclasses.field(default_factory=list)
    remove_guests: typing.List[str] = dataclasses.field(default_factory=list)
    add_meeting: bool = False

    def is_empty(self) -> bool:
        return not (
            self.title or self.start or self.end or self.description or self.location
            or self.add_guests or self.remove_guests or self.add_meeting
        )


class Created(typing.NamedTuple):
    start: str
    meeting_link: str = ""


class CalendarBackend(typing.Protocol):
    """One provider's calendar API. Every method takes an account name that is
    already resolved, and raises on failure; the core words the failure."""

    provider: str
    app_name: str  # "Google Calendar"
    meeting_word: str  # "Google Meet"
    # The id of the calendar used when none is named; "" when the provider has
    # no id for it.
    default_calendar: str

    def events(
        self, account: str, calendar_id: str, start: datetime, end: datetime, text: str, limit: int,
    ) -> typing.List[Event]:
        """Events overlapping [start, end), each one a single occurrence."""

    def calendars(self, account: str) -> typing.List[CalendarInfo]: ...

    def create(self, account: str, new: NewEvent) -> Created: ...

    def update(self, account: str, event: Event, change: EventChange) -> str:
        """Apply the change. Returns the event's title afterwards."""

    def respond(self, account: str, event: Event, status: str) -> None:
        """status is accepted, declined or tentative."""

    def delete(self, account: str, event: Event) -> None: ...


# ---------------------------------------------------------------- small helpers


def reports_bad_dates(func: typing.Callable) -> typing.Callable:
    """Turn an unreadable date or time into the sentence that says so."""

    @functools.wraps(func)
    def wrapper(*args: typing.Any, **kwargs: typing.Any) -> str:
        try:
            return func(*args, **kwargs)
        except ValueError as e:
            return f"{e} Try a weekday, 'tomorrow', or a date like 2025-03-15."

    return wrapper


def parse_date(date_str: str) -> datetime:
    """Midnight of the day `date_str` names ("friday", "next monday",
    "2025-03-15"); empty means today.

    Raises ValueError on anything unreadable. This used to fall back to
    today, so "create it on Fryday" silently booked the event today.
    """
    if not date_str.strip():
        return now_local().replace(hour=0, minute=0, second=0, microsecond=0)
    parsed = parse_when(date_str)
    if parsed is None:
        raise ValueError(f"I couldn't understand the date '{date_str}'.")
    return parsed.replace(hour=0, minute=0, second=0, microsecond=0)


def parse_time(time_str: str, base_date: datetime) -> datetime:
    """'2pm', '14:00', '14.30', '9:30am' on base_date. Raises ValueError."""
    if time_str.strip().isdigit():
        time_str = f"{time_str.strip()}:00"  # a bare "9" reads as a day of the month
    parsed = parse_when(time_str, base=base_date)
    if parsed is None:
        raise ValueError(f"I couldn't understand the time '{time_str}'.")
    dt = base_date.replace(hour=parsed.hour, minute=parsed.minute, second=0, microsecond=0)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=local_tz())
    return dt


def as_datetime(value: str) -> typing.Optional[datetime]:
    """An event's start or end as an aware datetime; a plain date is local midnight."""
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=local_tz())


def format_time(value: str) -> str:
    """An event's start or end as shown to the user."""
    if not value:
        return "unknown time"
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return value
    return dt.strftime("%Y-%m-%d") if "T" not in value else dt.strftime("%Y-%m-%d %H:%M")


def other_people(event: Event) -> typing.List[str]:
    """Everyone on the invite except the user, by name where there is one. The
    user themselves and a room booked as a resource are not people to be
    briefed about."""
    return [
        a.name or a.email for a in event.attendees
        if not a.is_self and not a.resource and (a.name or a.email)
    ]


def is_meeting(event: Event) -> bool:
    """Whether it is with other people, not time set aside on one's own ("Work",
    "Gym"): it has a guest list or a call to join. An invitation counts even when
    the list holds only the user (Outlook leaves the organizer out)."""
    return bool(event.meeting_link) or any(not a.resource for a in event.attendees)


def _clock(value: datetime) -> str:
    return value.astimezone(local_tz()).strftime("%H:%M")


def _start_key(event: Event) -> datetime:
    return as_datetime(event.start) or datetime.max.replace(tzinfo=local_tz())


class CalendarCore(ProviderCore):
    """All the calendar logic, for one backend. `module` is the switch name
    (calendar, outlook_calendar): it picks the write gate and the privacy setting."""

    def format_time(self, value: str) -> str:
        return format_time(value)

    # -------------------------------------------------------------- fetching

    def _range(
        self, account: str, start: datetime, end: datetime, text: str = "",
        calendar_id: str = "", limit: typing.Optional[int] = None,
    ) -> typing.List[Event]:
        """Events between two moments across the target account(s), tagged with
        their account, earliest first."""
        limit = _DEFAULT_MAX_RESULTS if limit is None else limit
        calendar_id = calendar_id or self.backend.default_calendar
        found: typing.List[Event] = []
        for name in self._names(account):
            for event in self.backend.events(name, calendar_id, start, end, text, limit):
                event.account, event.calendar_id = name, event.calendar_id or calendar_id
                found.append(event)
        return sorted(found, key=_start_key)

    def _day(self, day: datetime, account: str = "", calendar_id: str = "") -> typing.List[Event]:
        start = day.replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=local_tz())
        return self._range(account, start, start + timedelta(days=1), calendar_id=calendar_id, limit=_DAY_LIMIT)

    def new_events(self, seen: typing.Set[str], since: datetime) -> typing.List[Event]:
        """Events put on the calendar after `since` whose ids are not in `seen`,
        for the new_event trigger. One for a whole repeating series."""
        now = now_local()
        events = self._range(
            "", now, now + timedelta(days=_NEW_EVENT_DAYS_AHEAD), limit=_NEW_EVENT_LIMIT,
        )
        found: typing.List[Event] = []
        series: typing.Set[str] = set()
        for event in events:
            # Looking far ahead, "not seen before" is no sign of being new: an
            # old event moves into the window every day. When it was made is.
            created = as_datetime(event.created) if event.created else None
            if not event.id or event.id in seen or created is None or created <= since:
                continue
            if event.series:
                if event.series in series:
                    continue
                series.add(event.series)
            found.append(event)
        return found

    def events_with(self, who: str, days: int = 30, limit: int = 5) -> typing.List[Event]:
        """Events within `days` either side of today that mention `who` — a name
        or an address, matched against the guests. For helpers/people.py."""
        now = now_local()
        return self._range("", now - timedelta(days=days), now + timedelta(days=days), who, limit=limit)

    def agenda_snapshot(self, days: int = 2) -> typing.Dict[str, typing.Any]:
        """Upcoming events as data, for the agenda panel.

        Not a job: find_events writes prose, and a list with a time column and
        per-day headings cannot be recovered from prose. Two days by default —
        an agenda that empties out at 6pm is useless in the evening.
        """
        start = now_local().replace(hour=0, minute=0, second=0, microsecond=0)
        days = max(1, days)
        events = self._range("", start, start + timedelta(days=days), limit=_DAY_LIMIT)
        return {
            "events": [
                {
                    "id": e.id,
                    "title": e.title,
                    "start": e.start,
                    "end": e.end,
                    "all_day": e.all_day,
                    "location": e.location,
                    "account": e.account,
                    "attendees": other_people(e),
                    "declined": any(a.is_self and a.response == "declined" for a in e.attendees),
                    "busy": e.busy,
                    "meeting": is_meeting(e),
                }
                for e in events
            ],
            "today": start.date().isoformat(),
            # The panel groups by day and needs to know which days were asked
            # about, so an empty day reads as "nothing on", not "not loaded".
            "days": [(start + timedelta(days=i)).date().isoformat() for i in range(days)],
            "timezone": str(local_tz()),
        }

    def busy_blocks(self, account: str, start: datetime, end: datetime) -> typing.List[typing.Tuple[datetime, datetime]]:
        """When this account's main calendar says the user is taken, in [start, end)."""
        blocks = []
        for event in self.backend.events(account, self.backend.default_calendar, start, end, "", _DAY_LIMIT):
            starts, ends = as_datetime(event.start), as_datetime(event.end)
            if event.busy and starts and ends:
                blocks.append((starts, ends))
        return blocks

    # ------------------------------------------------------------ formatting

    def _format_event(self, event: Event, verbose: bool = False) -> str:
        parts = [event.title, f"Start: {format_time(event.start)}"]
        if event.end:
            parts.append(f"End: {format_time(event.end)}")
        if event.status and event.status != "confirmed":
            parts.append(f"Status: {event.status}")
        if event.location:
            parts.append(f"Location: {event.location}")

        if verbose:
            if event.account and len(Accounts.names(self.backend.provider)) > 1:
                parts.append(f"Account: {event.account}")
            if event.description.strip():
                parts.append(f"Description: {event.description.strip()}")
            if event.organizer:
                parts.append(f"Organizer: {event.organizer}")
            if event.attendees:
                parts.append("Attendees: " + ", ".join(
                    f"{a.name or a.email} ({a.response})" if a.response else (a.name or a.email)
                    for a in event.attendees
                ))
            if event.meeting_link:
                parts.append(f"Meeting link: {event.meeting_link}")
            # Events are fetched as single instances, so a series shows as an
            # instance of it, never as a rule.
            if event.recurring:
                parts.append("Repeats: part of a recurring series")
            if event.web_link:
                parts.append(f"Link: {event.web_link}")

        return "\n  ".join(parts)

    def _render(self, events: typing.List[Event], header: str, audio: bool, count_line: str) -> str:
        lines = [header, count_line.format(count=len(events))]
        # Descriptions and guest lists are for the model to pick from. A list
        # the user reads as it is (helpers/private_data.py) is times and titles.
        verbose = not audio and not private_data.covers(self.module)
        for event in events:
            lines.append("")
            lines.append(self._format_event(event, verbose=verbose))
        if not events:
            return "\n".join(lines)
        # Invites carry titles, descriptions and names other people wrote.
        return lines[0] + "\n" + wrap("\n".join(lines[1:]), "calendar")

    # ------------------------------------------------------------- calendars

    def _calendar_id(self, account: str, name: str) -> typing.Optional[str]:
        for cal in self.backend.calendars(account):
            if name.lower() in cal.name.lower():
                return cal.id
        return None

    def _calendar_for(self, calendar_name: str, account: str) -> typing.Tuple[str, str]:
        """(calendar id, problem) for a calendar the user named; no name is the
        default one. A name that matches nothing is said, not quietly replaced
        by the default calendar — that is where an event would land wrongly."""
        if not calendar_name:
            return self.backend.default_calendar, ""
        found = self._calendar_id(Accounts.resolve(account or None, self.backend.provider), calendar_name)
        if found is None:
            return "", f"I couldn't find a calendar called '{calendar_name}'."
        return found, ""

    def list_calendars(self, account: str = "") -> str:
        audio = Cache.get_audio()
        calendars = self.backend.calendars(Accounts.resolve(account or None, self.backend.provider))
        if not calendars:
            return "No calendars found."

        # A shared calendar's name is chosen by whoever shared it.
        if audio:
            names = ", ".join(c.name or "Unnamed" for c in calendars)
            return f"You have {len(calendars)} calendar(s): " + wrap(names, "calendar")
        lines = [f"Calendars ({len(calendars)}):"]
        for cal in calendars:
            primary = " [primary]" if cal.primary else ""
            lines.append(f"  {wrap(cal.name or 'Unnamed', 'calendar')}{primary}  ({cal.access})  id: {cal.id}")
        return "\n".join(lines)

    # ------------------------------------------------------------------ find

    @reports_bad_dates
    def find(
        self, query: str = "", date: str = "", start_date: str = "", end_date: str = "",
        days_back: int = 0, hours_ahead: int = 0, calendar_name: str = "", limit: int = 0,
        account: str = "",
    ) -> str:
        audio = Cache.get_audio()
        max_results = as_int(limit) or None

        calendar_id = self.backend.default_calendar
        if calendar_name:
            # Named calendars are account-specific; pin to one account.
            account = Accounts.resolve(account or None, self.backend.provider)
            resolved = self._calendar_id(account, calendar_name)
            if not resolved:
                return f"Calendar '{calendar_name}' not found."
            calendar_id = resolved

        # A single named day is the one case that needs day-boundary fetching.
        if date:
            target = parse_date(date)
            label = target.strftime("%Y-%m-%d")
            events = self._day(target, account, calendar_id)
            if max_results:
                events = events[:max_results]
            return self._render(events, f"Events on {label}:", audio, f"You have {{count}} event(s) on {label}.")

        window = _DEFAULT_MAX_RESULTS * 3
        back = as_int(days_back)
        now = now_local()

        if start_date or end_date:
            start = parse_date(start_date) if start_date else now
            end = parse_date(end_date) if end_date else start + timedelta(days=7)
            header = f"Events from {start.strftime('%Y-%m-%d')} to {end.strftime('%Y-%m-%d')}:"
            events = self._range(
                account, start.replace(hour=0, minute=0, second=0, microsecond=0),
                end.replace(hour=23, minute=59, second=59, microsecond=0),
                query, calendar_id, max_results or window,
            )
        elif query:
            header = f"Events matching '{query}':"
            events = self._range(
                account, now - timedelta(days=back or _SEARCH_DAYS_BACK), now + timedelta(days=_SEARCH_DAYS_AHEAD),
                query, calendar_id, max_results or window,
            )
        elif back > 0:
            header = f"Events from the past {back} day(s):"
            events = self._range(account, now - timedelta(days=back), now, "", calendar_id, max_results)
        else:
            hours = as_int(hours_ahead) or None
            # "What's next" asks for one event but shouldn't miss one next week.
            if max_results == 1 and hours is None:
                hours = _DEFAULT_LOOKAHEAD_HOURS * 7
            header = "Upcoming events:"
            events = self._range(
                account, now, now + timedelta(hours=hours or _DEFAULT_LOOKAHEAD_HOURS), "", calendar_id, max_results,
            )

        where = f" in '{calendar_name}'" if calendar_name else ""
        return self._render(events, header, audio, f"Found {{count}} event(s){where}.")

    # ----------------------------------------------------------------- write

    @staticmethod
    def _guests(names: str, account: str, provider: str) -> typing.Tuple[typing.List[str], str]:
        if not names.strip():
            return [], ""
        if edition.is_panel():
            return addresses_only(names)
        from modules.contacts import resolve_addresses

        # Contacts are Google's; another provider's account name is never
        # passed on as a Google one.
        return resolve_addresses(names, account if provider == "google" else "")

    @reports_bad_dates
    def manage(
        self, action: str = "create", title: str = "", query: str = "", date: str = "",
        start_time: str = "", end_time: str = "", description: str = "", location: str = "",
        attendees: str = "", remove_attendees: str = "", add_meet_link: bool = False,
        calendar_name: str = "", account: str = "", repeat: str = "", repeat_until: str = "",
        response: str = "",
    ) -> str:
        wanted = (action or "create").strip().lower()
        calendar_id, problem = self._calendar_for(calendar_name, account)
        if problem:
            return problem
        if wanted in ("edit", "update", "change", "move"):
            # With a query to find it by, `date` is where the event is moving to.
            # Without one, `date` is the only handle on which event is meant, so
            # it locates instead — "move the standup to Friday" and "change the
            # thing on Tuesday" are both sayable.
            return self._edit(
                query, "" if query else date, title, date if query else "", start_time, end_time,
                description, location, account, attendees, remove_attendees, add_meet_link, calendar_id,
            )
        if wanted in ("delete", "remove", "cancel"):
            return self._delete(query, date, account, calendar_id)
        if wanted in ("respond", "rsvp", "answer"):
            return self._respond(query, date, response, account, calendar_id)
        if wanted not in ("create", "add", "new"):
            return f"Unknown action '{action}'. Use create, edit, delete or respond."
        return self._create(
            title, date, start_time, end_time, description, location, attendees, add_meet_link,
            calendar_name, calendar_id, account, repeat, repeat_until,
        )

    def _create(
        self, title: str, date: str, start_time: str, end_time: str, description: str, location: str,
        attendees: str, add_meet_link: bool, calendar_name: str, calendar_id: str, account: str,
        repeat: str, repeat_until: str,
    ) -> str:
        if not title:
            return "Error: Event title is required."
        if not date and not start_time:
            return "Error: At least a date or start time is required."

        base = parse_date(date) if date else now_local().replace(hour=0, minute=0, second=0, microsecond=0)
        if start_time:
            start_dt = parse_time(start_time, base)
        else:
            start_dt = base.replace(hour=9, minute=0, second=0, microsecond=0)
            if start_dt.tzinfo is None:
                start_dt = start_dt.replace(tzinfo=local_tz())
        end_dt = parse_time(end_time, base) if end_time else start_dt + timedelta(hours=1)

        guests, problem = self._guests(attendees, account, self.backend.provider)
        if problem:
            return problem
        until = None
        if repeat:
            if repeat not in REPEATS:
                return f"I can't repeat an event '{repeat}'. Use {', '.join(REPEATS[:-1])} or {REPEATS[-1]}."
            if repeat_until:
                last = parse_when(repeat_until)
                if last is None:
                    return f"I couldn't understand the end date '{repeat_until}'."
                until = last.date()

        backend = self.backend
        if not self._write_allowed():
            lines = [
                self._write_disabled_note("Changing the calendar"),
                "",
                f"Event details to create manually in {backend.app_name}:",
                f"  Title:       {title}",
                f"  Date:        {start_dt.strftime('%Y-%m-%d')}",
                f"  Start time:  {start_dt.strftime('%H:%M')}",
                f"  End time:    {end_dt.strftime('%H:%M')}",
            ]
            if description:
                lines.append(f"  Description: {description}")
            if location:
                lines.append(f"  Location:    {location}")
            if guests:
                lines.append(f"  Invite:      {', '.join(guests)}")
            if add_meet_link:
                lines.append(f"  Video call:  add a {backend.meeting_word} link")
            if calendar_name:
                lines.append(f"  Calendar:    {calendar_name}")
            if repeat:
                lines.append(f"  Repeats:     {repeat}")
            return "\n".join(lines)

        new = NewEvent(
            title, start_dt, end_dt, description, location, guests, add_meet_link, repeat, until, calendar_id,
        )
        try:
            created = backend.create(Accounts.resolve(account or None, backend.provider), new)
        except Exception as e:
            return f"Failed to create event: {e}"

        extras = []
        if guests:
            extras.append(f"invitations sent to {', '.join(guests)}")
        if created.meeting_link:
            extras.append(f"{backend.meeting_word.split()[-1]} link: {created.meeting_link}")
        elif add_meet_link:
            extras.append(f"this calendar can't add a {backend.meeting_word} link")
        return (
            f"Event created: '{title}' on {format_time(created.start)}"
            + (f" — {'; '.join(extras)}." if extras else ".")
        )

    def _resolve_one(
        self, query: str, date: str, account: str, calendar_id: str = "",
    ) -> typing.Tuple[typing.Optional[Event], str]:
        """Find exactly one event to change. Returns (event, problem message).

        Edits once silently took the first result, so "move the standup" quietly
        rewrote whichever standup the API happened to return first.
        """
        if date:
            events = self._day(parse_date(date), account, calendar_id)
        else:
            # The same window find searches, so an event it shows can be
            # changed — including one that already happened.
            now = now_local()
            events = self._range(
                account, now - timedelta(days=_SEARCH_DAYS_BACK), now + timedelta(days=_SEARCH_DAYS_AHEAD),
                query, calendar_id, _DAY_LIMIT,
            )
        if query:
            events = [e for e in events if query.lower() in e.title.lower()]
        if not events:
            return None, "No matching event found."
        if len(events) > 1:
            # An event's title is whatever its organizer called it.
            titles = wrap(", ".join(e.title or "(untitled)" for e in events[:5]), "calendar")
            return None, f"Found {len(events)} matching events. Be more specific. First matches: {titles}"
        return events[0], ""

    def _edit(
        self, query: str, date: str, new_title: str, new_date: str, new_start_time: str,
        new_end_time: str, new_description: str, new_location: str, account: str,
        add_attendees: str, remove_attendees: str, add_meet_link: bool, calendar_id: str,
    ) -> str:
        if not query and not date:
            return "Error: Provide a query or date to find the event to edit."

        # Edits change a specific calendar; pin to one account for search + change.
        account = Accounts.resolve(account or None, self.backend.provider)
        event, problem = self._resolve_one(query, date, account, calendar_id)
        if problem or event is None:
            return problem
        change = EventChange(
            title=new_title, description=new_description, location=new_location,
            add_meeting=add_meet_link and not event.meeting_link,
        )
        if add_attendees or remove_attendees:
            adding, problem = self._guests(add_attendees, account, self.backend.provider)
            if problem:
                return problem
            dropping, problem = self._guests(remove_attendees, account, self.backend.provider)
            if problem:
                return problem
            change.add_guests, change.remove_guests = adding, dropping

        if new_date or new_start_time or new_end_time:
            old_start = as_datetime(event.start) or now_local()
            base = parse_date(new_date) if new_date else old_start.replace(hour=0, minute=0, second=0, microsecond=0)
            change.start = parse_time(new_start_time, base) if new_start_time else old_start
            if new_end_time:
                change.end = parse_time(new_end_time, base)
            else:
                old_end = as_datetime(event.end)
                change.end = change.start + (old_end - old_start if old_end else timedelta(hours=1))

        if change.is_empty():
            return "Nothing to update — provide at least one new value."

        if not self._write_allowed():
            lines = [
                self._write_disabled_note("Changing the calendar"),
                "",
                f"Changes to apply manually to '{event.title}' in {self.backend.app_name}:",
            ]
            if change.title:
                lines.append(f"  New title:       {change.title}")
            if change.start and change.end:
                lines.append(f"  New start time:  {change.start.isoformat()}")
                lines.append(f"  New end time:    {change.end.isoformat()}")
            if change.description:
                lines.append(f"  New description: {change.description}")
            if change.location:
                lines.append(f"  New location:    {change.location}")
            if change.add_guests or change.remove_guests:
                lines.append(f"  Guests:          {self._guest_summary(event, change)}")
            if change.add_meeting:
                lines.append(f"  Add a {self.backend.meeting_word} link")
            return "\n".join(lines)

        try:
            title = self.backend.update(account, event, change)
        except Exception as e:
            return f"Failed to update event: {e}"
        return f"Event updated: '{title or event.title}'."

    @staticmethod
    def _guest_summary(event: Event, change: EventChange) -> str:
        dropped = {d.lower() for d in change.remove_guests}
        kept = [a.email for a in event.attendees if a.email and a.email.lower() not in dropped]
        known = {k.lower() for k in kept}
        return ", ".join(kept + [g for g in change.add_guests if g.lower() not in known])

    def _respond(self, query: str, date: str, response: str, account: str, calendar_id: str) -> str:
        """Answer an invitation: accept, decline or maybe."""
        status = _RSVP.get((response or "").strip().lower())
        if status is None:
            return "Error: Should I accept, decline or say maybe?"
        if not query and not date:
            return "Error: Provide a query or date to find the invitation."

        account = Accounts.resolve(account or None, self.backend.provider)
        event, problem = self._resolve_one(query, date, account, calendar_id)
        if problem or event is None:
            return problem
        if not any(a.is_self for a in event.attendees):
            return f"'{event.title}' has no invitation for you to answer."

        if not self._write_allowed():
            return (
                f"{self._write_disabled_note("Changing the calendar")}\n\n"
                f"Answer to give manually in {self.backend.app_name}:\n  '{event.title}': {status}"
            )
        try:
            self.backend.respond(account, event, status)
        except Exception as e:
            return f"Failed to answer the invitation: {e}"
        return f"Answered '{event.title}': {status}."

    def _delete(self, query: str, date: str, account: str, calendar_id: str) -> str:
        if not query and not date:
            return "Error: Provide a query or date to find the event to delete."

        account = Accounts.resolve(account or None, self.backend.provider)
        event, problem = self._resolve_one(query, date, account, calendar_id)
        if problem or event is None:
            return problem

        if not self._write_allowed():
            return (
                f"{self._write_disabled_note("Changing the calendar")}\n\n"
                f"Event to delete manually in {self.backend.app_name}:\n"
                f"  Title: {event.title}\n"
                f"  Start: {format_time(event.start)}"
            )
        try:
            self.backend.delete(account, event)
        except Exception as e:
            return f"Failed to delete event: {e}"
        return f"Event deleted: '{event.title}'."


# --------------------------------------------------- across every calendar module


def services() -> typing.List[CalendarCore]:
    """The cores of the calendar modules that are switched on and running."""
    return running_cores(MODULES)


def agenda_all(days: int = 2) -> typing.Dict[str, typing.Any]:
    """The agenda panel's data, from every calendar module together."""
    snapshots = [core.agenda_snapshot(days) for core in services()]
    if not snapshots:
        raise RuntimeError("No calendar is switched on.")
    events = sorted(
        (e for snap in snapshots for e in snap["events"]),
        key=lambda e: as_datetime(e["start"]) or datetime.max.replace(tzinfo=local_tz()),
    )
    return {**snapshots[0], "events": events}


def _accounts_on() -> typing.List[typing.Tuple[CalendarCore, str]]:
    return [(core, name) for core in services() for name in Accounts.names(core.backend.provider)]


@reports_bad_dates
def free_time(date_str: str = "", start_time: str = "", end_time: str = "", min_minutes: int = 30) -> str:
    """Whether a window is free, or the open gaps in the working day, across
    every calendar account of every provider. Worked out from the events
    themselves: Microsoft cannot answer free/busy for a personal account."""
    accounts = _accounts_on()
    if not accounts:
        return "No calendar accounts configured."

    target = parse_date(date_str)
    if start_time or end_time:
        return _window_status(target, start_time, end_time, accounts)
    return _free_slots(target, as_int(min_minutes, 30) or 30, accounts)


def _window_status(
    base: datetime, start_time: str, end_time: str, accounts: typing.List[typing.Tuple[CalendarCore, str]],
) -> str:
    """Free/busy for one explicit window, per account."""
    if start_time:
        t_start = parse_time(start_time, base)
    else:
        t_start = base.replace(hour=9, minute=0, second=0, microsecond=0, tzinfo=local_tz())
    t_end = parse_time(end_time, base) if end_time else t_start + timedelta(hours=1)

    any_busy = False
    per_account: typing.List[str] = []
    for core, name in accounts:
        try:
            busy = core.busy_blocks(name, t_start, t_end)
        except Exception as e:
            per_account.append(f"  {name}: error ({e})")
            continue
        any_busy = any_busy or bool(busy)
        detail = " — " + ", ".join(f"{_clock(s)}–{_clock(e)}" for s, e in busy) if busy else ""
        per_account.append(f"  {name}: {'busy' if busy else 'free'}{detail}")

    window = f"{t_start.strftime('%Y-%m-%d %H:%M')} – {t_end.strftime('%H:%M')}"
    return "\n".join([f"Availability for {window}: {'BUSY' if any_busy else 'FREE'}"] + per_account)


def _free_slots(
    target: datetime, min_minutes: int, accounts: typing.List[typing.Tuple[CalendarCore, str]],
) -> str:
    """Open gaps in the working day, merged across every account."""
    cfg = Config.module_settings("calendar")
    work_start = int(cfg.get("work_start_hour", 9))
    work_end = int(cfg.get("work_end_hour", 18))

    tz = local_tz()
    day_start = target.replace(hour=work_start, minute=0, second=0, microsecond=0, tzinfo=tz)
    day_end = target.replace(hour=work_end, minute=0, second=0, microsecond=0, tzinfo=tz)

    busy_blocks: typing.List[typing.Tuple[datetime, datetime]] = []
    for core, name in accounts:
        try:
            busy_blocks.extend(core.busy_blocks(name, target.replace(hour=0, minute=0, tzinfo=tz),
                                                target.replace(hour=0, minute=0, tzinfo=tz) + timedelta(days=1)))
        except Exception:
            continue

    merged: typing.List[typing.List[datetime]] = []
    for starts, ends in sorted(busy_blocks, key=lambda block: block[0]):
        if merged and starts <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], ends)
        else:
            merged.append([starts, ends])

    slots: typing.List[str] = []
    cursor = day_start
    for starts, ends in merged + [[day_end, day_end]]:
        if starts > cursor:
            gap = int((min(starts, day_end) - cursor).total_seconds() / 60)
            if gap >= min_minutes:
                slots.append(f"{cursor.strftime('%H:%M')} – {min(starts, day_end).strftime('%H:%M')} ({gap} min)")
        if ends > cursor:
            cursor = ends
        if cursor >= day_end:
            break

    label = target.strftime("%Y-%m-%d")
    if not slots:
        return f"No free slots of {min_minutes}+ minutes on {label}."
    return "\n".join(
        [f"Free slots on {label} (working hours {work_start}:00–{work_end}:00):"]
        + [f"  {slot}" for slot in slots]
    )
