"""Outlook Calendar behind the calendar core (helpers/providers/calendar_core.py), through
Microsoft Graph.

Graph answers event times in UTC with no offset ("2026-03-02T13:00:00.0000000"),
so they are marked as UTC here and converted to the user's clock. Read as local,
every event would be off by the UTC offset, with no error anywhere.
"""
import typing
from datetime import datetime, timezone

from helpers.core.timeutil import local_tz
from helpers.providers import graph
from helpers.providers.accounts import Accounts
from helpers.providers.calendar_core import (
    Attendee,
    CalendarInfo,
    Created,
    Event,
    EventChange,
    NewEvent,
)

_SELECT = (
    "id,subject,bodyPreview,start,end,isAllDay,location,organizer,attendees,isCancelled,"
    "showAs,responseStatus,onlineMeeting,type,seriesMasterId,webLink,isOrganizer"
)
# Ask for UTC and plain-text bodies, so the times can be read one way.
_PREFER = ('outlook.timezone="UTC"', 'outlook.body-content-type="text"')
_SEARCH_OVERFETCH = 5
_MAX_FETCH = 250

_RESPONSES = {
    "accepted": "accepted", "organizer": "accepted", "declined": "declined",
    "tentativelyAccepted": "tentative", "notResponded": "needsAction", "none": "needsAction",
}
_ANSWERS = {"accepted": "accept", "declined": "decline", "tentative": "tentativelyAccept"}
_WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def _utc(value: dict) -> datetime:
    """A Graph dateTimeTimeZone (asked for in UTC) as an aware local datetime."""
    text = (value.get("dateTime") or "").split(".")[0]
    moment = datetime.fromisoformat(text) if text else datetime.now(timezone.utc)
    return moment.replace(tzinfo=timezone.utc).astimezone(local_tz())


def _person(entry: dict, account_email: str) -> Attendee:
    address = entry.get("emailAddress", {})
    mail = address.get("address", "")
    return Attendee(
        name=address.get("name", "") if address.get("name") != mail else "",
        email=mail,
        response=_RESPONSES.get((entry.get("status") or {}).get("response", "none"), "needsAction"),
        is_self=bool(account_email) and mail.lower() == account_email.lower(),
        resource=entry.get("type") == "resource",
    )


def _event(raw: dict, account: str, calendar_id: str, account_email: str) -> Event:
    start, end = _utc(raw.get("start", {})), _utc(raw.get("end", {}))
    all_day = bool(raw.get("isAllDay"))
    organizer = (raw.get("organizer") or {}).get("emailAddress", {})
    attendees = [_person(a, account_email) for a in raw.get("attendees", [])]
    mine = (raw.get("responseStatus") or {}).get("response", "none")
    if attendees and not raw.get("isOrganizer") and not any(a.is_self for a in attendees):
        # The user was invited, but under an address Graph did not list as theirs.
        attendees.append(Attendee(
            email=account_email, response=_RESPONSES.get(mine, "needsAction"), is_self=True,
        ))
    meeting = raw.get("onlineMeeting") or {}
    declined = mine == "declined"
    return Event(
        id=raw.get("id", ""),
        title=raw.get("subject") or "Untitled event",
        start=start.date().isoformat() if all_day else start.isoformat(),
        end=end.date().isoformat() if all_day else end.isoformat(),
        all_day=all_day,
        location=(raw.get("location") or {}).get("displayName", ""),
        description=raw.get("bodyPreview", ""),
        organizer=organizer.get("name") or organizer.get("address", ""),
        status="cancelled" if raw.get("isCancelled") else "confirmed",
        attendees=attendees,
        busy=not raw.get("isCancelled") and not declined and raw.get("showAs", "busy") not in ("free", "workingElsewhere"),
        meeting_link=meeting.get("joinUrl") or "",
        recurring=raw.get("type") in ("occurrence", "exception") or bool(raw.get("seriesMasterId")),
        web_link=raw.get("webLink", ""),
        account=account,
        calendar_id=calendar_id,
        # "2026-03-02T13:00:00.1234567Z": to the second, which is all that is asked.
        created=raw["createdDateTime"][:19] + "+00:00" if raw.get("createdDateTime") else "",
        series=raw.get("seriesMasterId") or "",
    )


def _utc_entry(moment: datetime) -> typing.Dict[str, str]:
    return {"dateTime": moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"), "timeZone": "UTC"}


def _matches(raw: dict, text: str) -> bool:
    needle = text.lower()
    haystack = [raw.get("subject", ""), raw.get("bodyPreview", ""), (raw.get("location") or {}).get("displayName", "")]
    for a in raw.get("attendees", []):
        haystack += [a.get("emailAddress", {}).get("name", ""), a.get("emailAddress", {}).get("address", "")]
    return any(needle in (part or "").lower() for part in haystack)


def _recurrence(new: NewEvent) -> dict:
    start = new.start
    pattern = {
        "daily": {"type": "daily", "interval": 1},
        "weekdays": {"type": "weekly", "interval": 1, "daysOfWeek": _WEEKDAYS[:5], "firstDayOfWeek": "monday"},
        "weekly": {"type": "weekly", "interval": 1, "daysOfWeek": [_WEEKDAYS[start.weekday()]], "firstDayOfWeek": "monday"},
        "monthly": {"type": "absoluteMonthly", "interval": 1, "dayOfMonth": start.day},
        "yearly": {"type": "absoluteYearly", "interval": 1, "dayOfMonth": start.day, "month": start.month},
    }[new.repeat]
    span: typing.Dict[str, typing.Any] = {"startDate": start.date().isoformat()}
    if new.repeat_until:
        span.update(type="endDate", endDate=new.repeat_until.isoformat())
    else:
        span["type"] = "noEnd"
    return {"pattern": pattern, "range": span}


def _calendar_path(calendar_id: str) -> str:
    return f"/me/calendars/{calendar_id}" if calendar_id else "/me/calendar"


class GraphCalendar:
    """Outlook Calendar through Microsoft Graph, for every Microsoft account."""

    provider = "microsoft"
    app_name = "Outlook Calendar"
    meeting_word = "Microsoft Teams"
    default_calendar = ""

    @staticmethod
    def _email(account: str) -> str:
        return Accounts.record(account).get("email", "")

    def events(
        self, account: str, calendar_id: str, start: datetime, end: datetime, text: str, limit: int,
    ) -> typing.List[Event]:
        params = {
            "startDateTime": start.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "endDateTime": end.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "$select": _SELECT,
            "$orderby": "start/dateTime",
            "$top": min(limit * (_SEARCH_OVERFETCH if text else 1), 100),
        }
        # calendarView has no search, so a keyword is matched here.
        raws = graph.pages(
            account, f"{_calendar_path(calendar_id)}/calendarView", params,
            min(limit * _SEARCH_OVERFETCH, _MAX_FETCH) if text else limit, prefer=_PREFER,
        )
        if text:
            raws = [r for r in raws if _matches(r, text)]
        email = self._email(account)
        return [_event(r, account, calendar_id, email) for r in raws[:limit]]

    def calendars(self, account: str) -> typing.List[CalendarInfo]:
        raws = graph.pages(account, "/me/calendars", {"$top": 50}, limit=50)
        return [
            CalendarInfo(
                c.get("id", ""), c.get("name", ""), bool(c.get("isDefaultCalendar")),
                "owner" if c.get("isDefaultCalendar") else ("writer" if c.get("canEdit") else "reader"),
            )
            for c in raws
        ]

    def _teams_allowed(self, account: str) -> bool:
        reply = graph.call(
            account, "GET", "/me/calendar",
            params={"$select": "allowedOnlineMeetingProviders,defaultOnlineMeetingProvider"},
        )
        return reply.get("defaultOnlineMeetingProvider", "unknown") != "unknown"

    def _mailbox_zone(self, account: str) -> str:
        try:
            return graph.call(account, "GET", "/me/mailboxSettings", params={"$select": "timeZone"})["timeZone"]
        except Exception as e:
            raise RuntimeError(f"Couldn't read the mailbox's time zone to repeat the event: {e}") from e

    def create(self, account: str, new: NewEvent) -> Created:
        body: typing.Dict[str, typing.Any] = {"subject": new.title}
        if new.repeat:
            # A repeating event needs a named time zone: a UTC time alone would
            # put every later occurrence an hour off across a clock change.
            zone = self._mailbox_zone(account)
            wall = lambda moment: {"dateTime": moment.strftime("%Y-%m-%dT%H:%M:%S"), "timeZone": zone}
            body["start"], body["end"] = wall(new.start), wall(new.end)
            body["recurrence"] = _recurrence(new)
        else:
            body["start"], body["end"] = _utc_entry(new.start), _utc_entry(new.end)
        if new.description:
            body["body"] = {"contentType": "Text", "content": new.description}
        if new.location:
            body["location"] = {"displayName": new.location}
        if new.guests:
            body["attendees"] = [{"emailAddress": {"address": g}, "type": "required"} for g in new.guests]
        if new.meeting and self._teams_allowed(account):
            body["isOnlineMeeting"] = True
        created = graph.call(
            account, "POST", f"{_calendar_path(new.calendar_id)}/events", json=body, prefer=_PREFER,
        )
        return Created(
            _utc(created.get("start", {})).isoformat(),
            (created.get("onlineMeeting") or {}).get("joinUrl", ""),
        )

    def update(self, account: str, event: Event, change: EventChange) -> str:
        patch: typing.Dict[str, typing.Any] = {}
        if change.title:
            patch["subject"] = change.title
        if change.description:
            patch["body"] = {"contentType": "Text", "content": change.description}
        if change.location:
            patch["location"] = {"displayName": change.location}
        if change.start and change.end:
            patch["start"], patch["end"] = _utc_entry(change.start), _utc_entry(change.end)
        if change.add_guests or change.remove_guests:
            current = graph.call(account, "GET", f"/me/events/{event.id}", params={"$select": "attendees"})
            dropped = {d.lower() for d in change.remove_guests}
            kept = [a for a in current.get("attendees", []) if a["emailAddress"]["address"].lower() not in dropped]
            known = {a["emailAddress"]["address"].lower() for a in kept}
            patch["attendees"] = kept + [
                {"emailAddress": {"address": g}, "type": "required"} for g in change.add_guests if g.lower() not in known
            ]
        if change.add_meeting and self._teams_allowed(account):
            patch["isOnlineMeeting"] = True
        # Graph tells the guests about a change to their event by itself.
        updated = graph.call(account, "PATCH", f"/me/events/{event.id}", json=patch, prefer=_PREFER)
        return updated.get("subject", event.title)

    def respond(self, account: str, event: Event, status: str) -> None:
        graph.call(account, "POST", f"/me/events/{event.id}/{_ANSWERS[status]}", json={"sendResponse": True})

    def delete(self, account: str, event: Event) -> None:
        """A plain DELETE tells nobody: an event the user organized, with guests,
        is cancelled instead, which sends them the cancellation."""
        info = graph.call(account, "GET", f"/me/events/{event.id}", params={"$select": "isOrganizer,attendees"})
        if info.get("isOrganizer") and info.get("attendees"):
            graph.call(account, "POST", f"/me/events/{event.id}/cancel", json={"comment": ""})
        else:
            graph.call(account, "DELETE", f"/me/events/{event.id}")
