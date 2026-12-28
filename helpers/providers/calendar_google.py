"""Google Calendar behind the calendar core (helpers/providers/calendar_core.py):
Google's event dicts, RRULE strings and Meet requests, and nothing else."""
import typing
import uuid
from datetime import datetime

from helpers.providers.calendar_core import (
    Attendee,
    CalendarInfo,
    Created,
    Event,
    EventChange,
    NewEvent,
)

# What the user says to the RRULE that repeats an event.
_REPEAT_RULES = {
    "daily": "FREQ=DAILY",
    "weekdays": "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR",
    "weekly": "FREQ=WEEKLY",
    "monthly": "FREQ=MONTHLY",
    "yearly": "FREQ=YEARLY",
}


def _meet_request() -> typing.Dict[str, typing.Any]:
    return {"createRequest": {"requestId": uuid.uuid4().hex, "conferenceSolutionKey": {"type": "hangoutsMeet"}}}


def _blocks_time(raw: dict) -> bool:
    """Whether an event takes up the user's time. Events marked free (all-day
    birthdays and holidays by default), cancelled ones and invitations the user
    declined do not, though they are on the calendar."""
    if raw.get("transparency") == "transparent" or raw.get("status") == "cancelled":
        return False
    return not any(
        a.get("self") and a.get("responseStatus") == "declined" for a in raw.get("attendees", [])
    )


def _meeting_link(raw: dict) -> str:
    if raw.get("hangoutLink"):
        return raw["hangoutLink"]
    for entry in raw.get("conferenceData", {}).get("entryPoints", []):
        if entry.get("entryPointType") == "video":
            return entry.get("uri", "")
    return ""


def _event(raw: dict, account: str, calendar_id: str) -> Event:
    start, end = raw.get("start", {}), raw.get("end", {})
    organizer = raw.get("organizer", {})
    return Event(
        id=raw.get("id", ""),
        title=raw.get("summary", "Untitled event"),
        start=start.get("dateTime") or start.get("date") or "",
        end=end.get("dateTime") or end.get("date") or "",
        # Google marks an all-day event by sending "date" instead of "dateTime";
        # there is no other flag for it.
        all_day="date" in start and "dateTime" not in start,
        location=raw.get("location", ""),
        description=raw.get("description", ""),
        organizer=organizer.get("displayName") or organizer.get("email", ""),
        status=raw.get("status", "confirmed"),
        attendees=[
            Attendee(
                name=a.get("displayName", ""), email=a.get("email", ""),
                response=a.get("responseStatus", ""), is_self=bool(a.get("self")),
                resource=bool(a.get("resource")),
            )
            for a in raw.get("attendees", []) or []
        ],
        busy=_blocks_time(raw),
        meeting_link=_meeting_link(raw),
        recurring=bool(raw.get("recurringEventId") or raw.get("recurrence")),
        web_link=raw.get("htmlLink", ""),
        account=account,
        calendar_id=calendar_id,
        created=raw.get("created", ""),
        series=raw.get("recurringEventId", ""),
    )


class GoogleCalendar:
    """Google Calendar through the Google API client, for every Google account."""

    provider = "google"
    app_name = "Google Calendar"
    meeting_word = "Google Meet"
    default_calendar = "primary"

    def _svc(self, account: str):
        """googleapiclient Calendar resource (helpers/providers/google_auth.py)."""
        from helpers.providers import google_auth

        return google_auth.service("calendar", "v3", account)

    def events(
        self, account: str, calendar_id: str, start: datetime, end: datetime, text: str, limit: int,
    ) -> typing.List[Event]:
        kwargs: dict = dict(
            calendarId=calendar_id, timeMin=start.isoformat(), timeMax=end.isoformat(),
            maxResults=limit, singleEvents=True, orderBy="startTime",
        )
        if text:
            kwargs["q"] = text
        response = self._svc(account).events().list(**kwargs).execute()
        return [_event(raw, account, calendar_id) for raw in response.get("items", [])]

    def calendars(self, account: str) -> typing.List[CalendarInfo]:
        items = self._svc(account).calendarList().list().execute().get("items", [])
        return [
            CalendarInfo(c.get("id", ""), c.get("summary", ""), bool(c.get("primary")), c.get("accessRole", ""))
            for c in items
        ]

    def create(self, account: str, new: NewEvent) -> Created:
        svc = self._svc(account)
        calendar_id = new.calendar_id or self.default_calendar
        # isoformat() carries the UTC offset, which is all Google Calendar needs
        # for a single event.
        start_entry: typing.Dict[str, str] = {"dateTime": new.start.isoformat()}
        end_entry: typing.Dict[str, str] = {"dateTime": new.end.isoformat()}
        body: typing.Dict[str, typing.Any] = {"summary": new.title, "start": start_entry, "end": end_entry}
        if new.repeat:
            rule = _REPEAT_RULES[new.repeat]
            if new.repeat_until:
                # An end date is a date; for a timed event Google wants it as a
                # UTC instant, so the whole last day is included.
                rule += f";UNTIL={new.repeat_until.strftime('%Y%m%d')}T235959Z"
            try:
                zone = svc.calendars().get(calendarId=calendar_id).execute()["timeZone"]
            except Exception as e:
                raise RuntimeError(f"Couldn't read the calendar's time zone to repeat the event: {e}") from e
            # A repeating event needs a named time zone: an offset alone would
            # put every later occurrence an hour off across a clock change.
            start_entry["timeZone"] = end_entry["timeZone"] = zone
            body["recurrence"] = [f"RRULE:{rule}"]
        if new.description:
            body["description"] = new.description
        if new.location:
            body["location"] = new.location
        if new.guests:
            body["attendees"] = [{"email": email} for email in new.guests]
        if new.meeting:
            body["conferenceData"] = _meet_request()

        created = svc.events().insert(
            calendarId=calendar_id, body=body, conferenceDataVersion=1,
            sendUpdates="all" if new.guests else "none",
        ).execute()
        return Created(created["start"].get("dateTime", created["start"].get("date", "")), created.get("hangoutLink", ""))

    def _raw_attendees(self, account: str, event: Event) -> typing.List[dict]:
        """The event as Google holds it, so a change keeps what Wony does not
        model (optional guests, their comments)."""
        raw = self._svc(account).events().get(
            calendarId=event.calendar_id or self.default_calendar, eventId=event.id,
        ).execute()
        return list(raw.get("attendees", []))

    def update(self, account: str, event: Event, change: EventChange) -> str:
        patch: typing.Dict[str, typing.Any] = {}
        if change.title:
            patch["summary"] = change.title
        if change.description:
            patch["description"] = change.description
        if change.location:
            patch["location"] = change.location
        if change.add_guests or change.remove_guests:
            dropped = {d.lower() for d in change.remove_guests}
            current = [a for a in self._raw_attendees(account, event) if a.get("email", "").lower() not in dropped]
            known = {a.get("email", "").lower() for a in current}
            patch["attendees"] = current + [{"email": e} for e in change.add_guests if e.lower() not in known]
        if change.add_meeting:
            patch["conferenceData"] = _meet_request()
        if change.start and change.end:
            patch["start"] = {"dateTime": change.start.isoformat()}
            patch["end"] = {"dateTime": change.end.isoformat()}

        updated = self._svc(account).events().patch(
            calendarId=event.calendar_id or self.default_calendar,
            eventId=event.id,
            body=patch,
            conferenceDataVersion=1,
            # Guests hear about changes to an event they are invited to.
            sendUpdates="all" if event.attendees or "attendees" in patch else "none",
        ).execute()
        return updated.get("summary", event.title)

    def respond(self, account: str, event: Event, status: str) -> None:
        guests = self._raw_attendees(account, event)
        for guest in guests:
            if guest.get("self"):
                guest["responseStatus"] = status
        self._svc(account).events().patch(
            calendarId=event.calendar_id or self.default_calendar, eventId=event.id,
            body={"attendees": guests}, sendUpdates="all",
        ).execute()

    def delete(self, account: str, event: Event) -> None:
        self._svc(account).events().delete(
            calendarId=event.calendar_id or self.default_calendar, eventId=event.id,
        ).execute()
