"""Outlook Calendar through a fake Microsoft Graph: times converted from UTC
to the user's clock, what blocks time, repeating events, and answers.

Run directly: python tests/test_calendar_microsoft.py
"""
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.graph_fake import GraphCase  # noqa: E402

_WARSAW = timezone(timedelta(hours=2))


def _raw(id="e1", start="2026-10-09T08:00:00.0000000", end="2026-10-09T09:00:00.0000000", **fields):
    base = {
        "id": id, "subject": "Review", "bodyPreview": "agenda", "isAllDay": False, "isCancelled": False,
        "start": {"dateTime": start, "timeZone": "UTC"}, "end": {"dateTime": end, "timeZone": "UTC"},
        "location": {"displayName": "Room 4"}, "showAs": "busy", "type": "singleInstance",
        "organizer": {"emailAddress": {"name": "Boss", "address": "boss@x.com"}},
        "attendees": [], "responseStatus": {"response": "organizer"}, "isOrganizer": True,
        "onlineMeeting": None, "webLink": "https://outlook/e1",
    }
    base.update(fields)
    return base


class CalendarCase(GraphCase):
    def setUp(self) -> None:
        super().setUp()
        from modules.outlook_calendar import OutlookCalendar

        self.calendar = OutlookCalendar()
        # The clock the code reads, fixed so the test does not depend on where it runs.
        for target in ("helpers.calendar_microsoft.local_tz", "helpers.timeutil.local_tz"):
            patcher = mock.patch(target, return_value=_WARSAW)
            patcher.start()
            self.addCleanup(patcher.stop)


class TestReading(CalendarCase):
    def test_utc_times_are_shown_on_the_users_clock_not_as_if_they_were_local(self) -> None:
        self.graph.on("GET", "/calendarView", {"value": [_raw()]})
        out = self.calendar.find_outlook_events()
        self.assertIn("Start: 2026-10-09 10:00", out)
        self.assertIn("End: 2026-10-09 11:00", out)

    def test_the_window_is_sent_as_utc_and_the_answer_is_asked_for_in_utc(self) -> None:
        self.graph.on("GET", "/calendarView", {"value": []})
        self.calendar.find_outlook_events(date="2026-10-09")
        call = self.graph.calls[0]
        self.assertTrue(call.params["startDateTime"].endswith("Z"))
        self.assertIn('outlook.timezone="UTC"', call.headers["Prefer"])
        self.assertTrue(call.url.endswith("/me/calendar/calendarView"))

    def test_an_all_day_event_is_a_date_not_a_time(self) -> None:
        # Midnight in Warsaw is 22:00 UTC the evening before.
        self.graph.on("GET", "/calendarView", {"value": [_raw(
            isAllDay=True, start="2026-10-08T22:00:00.0000000", end="2026-10-09T22:00:00.0000000", showAs="free")]})
        out = self.calendar.find_outlook_events()
        self.assertIn("Start: 2026-10-09\n", out + "\n")

    def test_only_what_blocks_time_is_busy(self) -> None:
        from helpers.calendar_microsoft import _event

        def busy(**fields):
            return _event(_raw(**fields), "me", "", "me@outlook.com").busy

        self.assertTrue(busy())
        self.assertFalse(busy(showAs="free"))
        self.assertFalse(busy(isCancelled=True))
        self.assertFalse(busy(responseStatus={"response": "declined"}))
        self.assertTrue(busy(showAs="tentative"))

    def test_the_user_is_found_among_the_guests_and_an_invitation_has_one(self) -> None:
        from helpers.calendar_microsoft import _event

        raw = _raw(isOrganizer=False, responseStatus={"response": "notResponded"}, attendees=[
            {"emailAddress": {"name": "Boss", "address": "boss@x.com"}, "status": {"response": "accepted"}},
            {"emailAddress": {"name": "Me", "address": "ME@outlook.com"}, "status": {"response": "none"}},
        ])
        event = _event(raw, "me", "", "me@outlook.com")
        self.assertEqual([a.is_self for a in event.attendees], [False, True])
        self.assertEqual(event.attendees[1].response, "needsAction")
        # An invitation under an address Graph did not list as the user's still counts.
        other = _event(dict(raw, attendees=raw["attendees"][:1]), "me", "", "me@outlook.com")
        self.assertTrue(any(a.is_self for a in other.attendees))

    def test_a_teams_link_and_a_series_are_shown(self) -> None:
        self.graph.on("GET", "/calendarView", {"value": [_raw(
            onlineMeeting={"joinUrl": "https://teams/join"}, type="occurrence")]})
        out = self.calendar.find_outlook_events()
        self.assertIn("Meeting link: https://teams/join", out)
        self.assertIn("recurring series", out)

    def test_a_keyword_is_matched_here_because_calendarview_cannot_search(self) -> None:
        self.graph.on("GET", "/calendarView", {"value": [_raw("a"), _raw("b", subject="Lunch", bodyPreview="")]})
        out = self.calendar.find_outlook_events(query="lunch")
        self.assertIn("Lunch", out)
        self.assertNotIn("Review", out)
        self.assertNotIn("search", self.graph.calls[0].params)


class TestWriting(CalendarCase):
    def test_a_single_event_is_sent_in_utc_with_guests_and_no_teams_link_when_not_allowed(self) -> None:
        self.graph.on("GET", "/me/calendar", {"defaultOnlineMeetingProvider": "unknown"})
        self.graph.on("POST", "/me/calendar/events", {
            "start": {"dateTime": "2026-10-09T08:00:00.0000000", "timeZone": "UTC"}, "onlineMeeting": None})
        with mock.patch("helpers.calendar_core.now_local", return_value=datetime(2026, 10, 8, 10, tzinfo=_WARSAW)), \
                mock.patch("helpers.timeutil.now_local", return_value=datetime(2026, 10, 8, 10, tzinfo=_WARSAW)), \
                mock.patch("helpers.calendar_core.local_tz", return_value=_WARSAW), \
                mock.patch("modules.contacts.resolve_addresses", return_value=(["tom@x.com"], "")):
            out = self.calendar.manage_outlook_event(
                title="Sync", date="2026-10-09", start_time="10am", attendees="tom@x.com", add_teams_link=True,
            )
        sent = self.graph.to("POST", "/me/calendar/events")[0].json
        self.assertEqual(sent["start"], {"dateTime": "2026-10-09T08:00:00", "timeZone": "UTC"})
        self.assertEqual(sent["attendees"][0]["emailAddress"]["address"], "tom@x.com")
        self.assertNotIn("isOnlineMeeting", sent)
        self.assertIn("this calendar can't add a Microsoft Teams link", out)

    def test_a_repeating_event_uses_the_mailboxs_time_zone_and_a_recurrence(self) -> None:
        self.graph.on("GET", "/me/mailboxSettings", {"timeZone": "Central European Standard Time"})
        self.graph.on("POST", "/me/calendar/events", {"start": {"dateTime": "2026-10-09T08:00:00.0000000"}})
        with mock.patch("helpers.calendar_core.now_local", return_value=datetime(2026, 10, 8, 10, tzinfo=_WARSAW)), \
                mock.patch("helpers.timeutil.now_local", return_value=datetime(2026, 10, 8, 10, tzinfo=_WARSAW)), \
                mock.patch("helpers.calendar_core.local_tz", return_value=_WARSAW):
            self.calendar.manage_outlook_event(
                title="Standup", date="2026-10-09", start_time="9am", repeat="weekdays", repeat_until="2026-12-31",
            )
        sent = self.graph.to("POST", "/me/calendar/events")[0].json
        self.assertEqual(sent["start"]["timeZone"], "Central European Standard Time")
        self.assertEqual(sent["recurrence"]["pattern"]["daysOfWeek"], ["monday", "tuesday", "wednesday", "thursday", "friday"])
        self.assertEqual(sent["recurrence"]["range"], {"startDate": "2026-10-09", "type": "endDate", "endDate": "2026-12-31"})

    def test_nothing_is_written_while_the_switch_is_off(self) -> None:
        self.write = False
        out = self.calendar.manage_outlook_event(title="Sync", date="2026-10-09", start_time="10am")
        self.assertIn("switched off", out)
        self.assertIn("Outlook Calendar", out)
        self.assertEqual(self.graph.to("POST", "/events"), [])

    def test_an_invitation_is_answered_with_graphs_own_verbs(self) -> None:
        invited = _raw(isOrganizer=False, responseStatus={"response": "notResponded"}, attendees=[
            {"emailAddress": {"address": "me@outlook.com"}, "status": {"response": "none"}}])
        self.graph.on("GET", "/calendarView", {"value": [invited]})
        self.graph.on("POST", "/accept", None, 202)
        self.graph.on("POST", "/tentativelyAccept", None, 202)
        self.assertEqual(self.calendar.manage_outlook_event("respond", query="review", response="accept"),
                         "Answered 'Review': accepted.")
        self.calendar.manage_outlook_event("respond", query="review", response="maybe")
        self.assertEqual(len(self.graph.to("POST", "/tentativelyAccept")), 1)

    def test_an_event_with_no_invitation_cannot_be_answered(self) -> None:
        self.graph.on("GET", "/calendarView", {"value": [_raw()]})
        self.assertIn("no invitation", self.calendar.manage_outlook_event("respond", query="review", response="accept"))

    def test_deleting_an_event_with_guests_you_organize_cancels_it_so_they_hear(self) -> None:
        self.graph.on("GET", "/calendarView", {"value": [_raw()]})
        self.graph.on("GET", "/me/events/e1", {"isOrganizer": True, "attendees": [{"emailAddress": {"address": "tom@x.com"}}]})
        self.graph.on("POST", "/cancel", None, 202)
        self.assertEqual(self.calendar.manage_outlook_event("delete", query="review"), "Event deleted: 'Review'.")
        self.assertEqual(len(self.graph.to("POST", "/cancel")), 1)
        self.assertEqual(self.graph.to("DELETE", "/me/events/e1"), [])

    def test_deleting_a_plain_event_is_a_delete(self) -> None:
        self.graph.on("GET", "/calendarView", {"value": [_raw()]})
        self.graph.on("GET", "/me/events/e1", {"isOrganizer": True, "attendees": []})
        self.graph.on("DELETE", "/me/events/e1", None, 204)
        self.calendar.manage_outlook_event("delete", query="review")
        self.assertEqual(len(self.graph.to("DELETE", "/me/events/e1")), 1)

    def test_changing_guests_keeps_the_ones_on_it_already(self) -> None:
        from helpers.calendar_core import Event, EventChange

        self.graph.on("GET", "/me/events/e1", {"attendees": [
            {"emailAddress": {"address": "boss@x.com"}, "type": "required"},
            {"emailAddress": {"address": "gone@x.com"}, "type": "required"}]})
        self.graph.on("PATCH", "/me/events/e1", {"subject": "Review"})
        self.calendar.core.backend.update(
            "me", Event(id="e1", title="Review"), EventChange(add_guests=["tom@x.com"], remove_guests=["gone@x.com"]),
        )
        patched = self.graph.to("PATCH", "/me/events/e1")[0].json["attendees"]
        self.assertEqual([a["emailAddress"]["address"] for a in patched], ["boss@x.com", "tom@x.com"])


class TestFreeTimeAcrossProviders(CalendarCase):
    def test_a_microsoft_calendar_is_read_from_its_events_not_from_getschedule(self) -> None:
        from helpers import calendar_core

        self.graph.on("GET", "/calendarView", {"value": [_raw(start="2026-10-09T13:00:00.0000000", end="2026-10-09T14:00:00.0000000")]})
        with mock.patch.object(calendar_core, "_accounts_on", return_value=[(self.calendar.core, "me")]), \
                mock.patch("helpers.calendar_core.local_tz", return_value=_WARSAW), \
                mock.patch("helpers.calendar_core.now_local", return_value=datetime(2026, 10, 9, 8, tzinfo=_WARSAW)), \
                mock.patch("helpers.timeutil.now_local", return_value=datetime(2026, 10, 9, 8, tzinfo=_WARSAW)):
            out = calendar_core.free_time("2026-10-09", "14:30", "15:30")
        self.assertIn("BUSY", out)
        self.assertIn("me: busy — 15:00–16:00", out)
        self.assertEqual(self.graph.to("POST", "getSchedule"), [])


if __name__ == "__main__":
    sys.exit(0 if unittest.main(exit=False).result.wasSuccessful() else 1)
