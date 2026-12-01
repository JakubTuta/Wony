"""Calendar: free time in the user's own hours, events on the calendar they named,
repeating events, and answers to invitations. No network: the Google service is
a mock, and the shared logic runs against it through the real Google backend.

Run directly: python tests/test_calendar_write.py
"""
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_NOW = datetime(2026, 9, 30, 10, 0).astimezone()


def _at(hour: int) -> str:
    """That hour on the test day, in the clock the code under test reads (a
    fixed offset taken today, which differs from _NOW's across a clock change)."""
    from helpers.timeutil import local_tz

    return datetime(2026, 9, 30, hour, tzinfo=local_tz()).isoformat()


def _calendar(service=None, write=True):
    from helpers.calendar_core import CalendarCore
    from helpers.calendar_google import GoogleCalendar

    backend = GoogleCalendar()
    backend._svc = lambda account: service
    core = CalendarCore(backend, "calendar")
    core._write_allowed = lambda: write
    return core


def _patches():
    return (
        mock.patch("helpers.calendar_core.now_local", return_value=_NOW),
        mock.patch("helpers.timeutil.now_local", return_value=_NOW),
        mock.patch("helpers.calendar_core.Accounts.resolve", return_value="main"),
    )


class TestBusyTime(unittest.TestCase):
    def test_free_and_cancelled_events_and_declined_invitations_do_not_block_time(self) -> None:
        from helpers.calendar_google import _event

        def busy(raw):
            return _event(raw, "main", "primary").busy

        self.assertTrue(busy({"summary": "Standup"}))
        self.assertFalse(busy({"transparency": "transparent"}))
        self.assertFalse(busy({"status": "cancelled"}))
        self.assertFalse(busy({"attendees": [{"self": True, "responseStatus": "declined"}]}))
        self.assertTrue(busy({"attendees": [{"self": True, "responseStatus": "accepted"}]}))

    def test_an_all_day_birthday_does_not_take_the_whole_working_day(self) -> None:
        """Every all-day event filled the day, so 'when am I free' answered
        'never' on anyone's birthday."""
        from helpers import calendar_core
        from helpers.calendar_google import _event

        birthday = _event({"summary": "Anna's birthday", "transparency": "transparent",
                           "start": {"date": "2026-09-30"}, "end": {"date": "2026-10-01"}}, "main", "primary")
        service = mock.MagicMock()
        core = _calendar(service)
        with mock.patch.object(core.backend, "events", return_value=[birthday]), \
                mock.patch("helpers.calendar_core.Config.module_settings",
                           return_value={"work_start_hour": 9, "work_end_hour": 18}):
            out = calendar_core._free_slots(_NOW, 30, [(core, "main")])
        self.assertIn("09:00 – 18:00", out)

    def test_a_meeting_blocks_its_own_time_only(self) -> None:
        from helpers import calendar_core
        from helpers.calendar_core import Event

        core = _calendar()
        meeting = Event(id="1", start=_at(12), end=_at(13))
        with mock.patch.object(core.backend, "events", return_value=[meeting]), \
                mock.patch("helpers.calendar_core.Config.module_settings",
                           return_value={"work_start_hour": 9, "work_end_hour": 18}):
            out = calendar_core._free_slots(_NOW, 30, [(core, "main")])
        self.assertIn("09:00 – 12:00 (180 min)", out)
        self.assertIn("13:00 – 18:00 (300 min)", out)

    def test_busy_times_are_in_the_users_clock_not_utc(self) -> None:
        from helpers.calendar_core import _clock

        warsaw = timezone(timedelta(hours=2))
        with mock.patch("helpers.calendar_core.local_tz", return_value=warsaw):
            self.assertEqual(_clock(datetime(2026, 9, 30, 13, tzinfo=timezone.utc)), "15:00")

    def test_free_time_covers_every_providers_account(self) -> None:
        """Microsoft cannot answer free/busy for a personal account, so both
        providers are read the same way: from their events."""
        from helpers import calendar_core
        from helpers.calendar_core import Event

        google, microsoft = _calendar(), _calendar()
        busy = Event(id="1", start=_at(15), end=_at(16))
        with mock.patch.object(google.backend, "events", return_value=[]), \
                mock.patch.object(microsoft.backend, "events", return_value=[busy]), \
                mock.patch.object(calendar_core, "_accounts_on", return_value=[(google, "work"), (microsoft, "home")]), \
                _patches()[0], _patches()[1]:
            out = calendar_core.free_time("today", "14:30", "15:30")
        self.assertIn("BUSY", out)
        self.assertIn("work: free", out)
        self.assertIn("home: busy — 15:00–16:00", out)


class TestWhichCalendar(unittest.TestCase):
    def test_a_calendar_that_does_not_exist_is_said_not_swapped_for_the_primary(self) -> None:
        core = _calendar()
        with mock.patch.object(core, "_calendar_id", return_value=None), _patches()[2]:
            out = core.manage("create", title="Lunch", date="tomorrow", calendar_name="Work")
        self.assertEqual(out, "I couldn't find a calendar called 'Work'.")

    def test_edit_and_delete_search_the_named_calendar_and_past_events(self) -> None:
        core = _calendar()
        with mock.patch.object(core, "_calendar_id", return_value="work@x.com"), \
                mock.patch.object(core, "_range", return_value=[]) as fetch, \
                _patches()[0], _patches()[2]:
            core.manage("delete", query="standup", calendar_name="work")
        start, calendar_id = fetch.call_args.args[1], fetch.call_args.args[4]
        self.assertEqual(calendar_id, "work@x.com")
        self.assertLess(start, _NOW - timedelta(days=7))


class TestRepeating(unittest.TestCase):
    def test_a_weekday_event_is_created_with_a_rule_and_a_named_time_zone(self) -> None:
        service = mock.MagicMock()
        service.calendars().get().execute.return_value = {"timeZone": "Europe/Warsaw"}
        service.events().insert().execute.return_value = {"start": {"dateTime": _NOW.isoformat()}}
        core = _calendar(service)
        with _patches()[0], _patches()[1], _patches()[2]:
            core.manage(
                "create", title="Standup", date="tomorrow", start_time="9am",
                repeat="weekdays", repeat_until="2026-12-31",
            )
        body = service.events().insert.call_args.kwargs["body"]
        self.assertEqual(
            body["recurrence"], ["RRULE:FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR;UNTIL=20261231T235959Z"]
        )
        self.assertEqual(body["start"]["timeZone"], "Europe/Warsaw")
        self.assertEqual(body["end"]["timeZone"], "Europe/Warsaw")

    def test_a_single_event_has_no_rule(self) -> None:
        service = mock.MagicMock()
        service.events().insert().execute.return_value = {"start": {"dateTime": _NOW.isoformat()}}
        core = _calendar(service)
        with _patches()[0], _patches()[1], _patches()[2]:
            core.manage("create", title="Dentist", date="tomorrow", start_time="9am")
        body = service.events().insert.call_args.kwargs["body"]
        self.assertNotIn("recurrence", body)

    def test_a_repeat_that_does_not_exist_is_said(self) -> None:
        core = _calendar(mock.MagicMock())
        with _patches()[0], _patches()[1], _patches()[2]:
            out = core.manage("create", title="Gym", date="tomorrow", start_time="9am", repeat="hourly")
        self.assertIn("I can't repeat an event 'hourly'", out)

    def test_an_instance_of_a_series_says_so(self) -> None:
        from helpers.calendar_core import Event

        core = _calendar()
        out = core._format_event(Event(title="Standup", start=_NOW.isoformat(), recurring=True), verbose=True)
        self.assertIn("recurring series", out)


class TestAnsweringInvitations(unittest.TestCase):
    def _invitation(self):
        from helpers.calendar_core import Attendee, Event

        return Event(id="e1", title="Review", calendar_id="primary", attendees=[
            Attendee(email="boss@x.com", response="accepted"),
            Attendee(email="me@x.com", response="needsAction", is_self=True),
        ])

    def test_accepting_changes_only_the_users_own_answer(self) -> None:
        service = mock.MagicMock()
        service.events().get().execute.return_value = {"attendees": [
            {"email": "boss@x.com", "responseStatus": "accepted", "optional": True},
            {"email": "me@x.com", "self": True, "responseStatus": "needsAction"},
        ]}
        core = _calendar(service)
        with mock.patch.object(core, "_resolve_one", return_value=(self._invitation(), "")), _patches()[2]:
            out = core.manage("respond", query="review", response="accept")
        self.assertEqual(out, "Answered 'Review': accepted.")
        patch = service.events().patch.call_args.kwargs
        self.assertEqual(patch["sendUpdates"], "all")
        answers = {a["email"]: a["responseStatus"] for a in patch["body"]["attendees"]}
        self.assertEqual(answers, {"boss@x.com": "accepted", "me@x.com": "accepted"})
        # What Wony does not model survives the answer.
        self.assertTrue(patch["body"]["attendees"][0]["optional"])

    def test_an_event_with_no_invitation_is_said_so(self) -> None:
        from helpers.calendar_core import Event

        core = _calendar(mock.MagicMock())
        with mock.patch.object(core, "_resolve_one", return_value=(Event(id="e2", title="Gym"), "")), _patches()[2]:
            out = core.manage("respond", query="gym", response="decline")
        self.assertIn("no invitation", out)

    def test_nothing_is_sent_while_calendar_writing_is_off(self) -> None:
        service = mock.MagicMock()
        core = _calendar(service, write=False)
        core._write_disabled_note = lambda: "Changing the calendar is switched off."
        with mock.patch.object(core, "_resolve_one", return_value=(self._invitation(), "")), _patches()[2]:
            out = core.manage("respond", query="review", response="maybe")
        self.assertIn("switched off", out)
        service.events().patch.assert_not_called()


class TestChangingGuests(unittest.TestCase):
    def test_a_guest_added_to_an_event_keeps_the_ones_already_on_it(self) -> None:
        from helpers.calendar_core import Attendee, Event, EventChange

        service = mock.MagicMock()
        service.events().get().execute.return_value = {"attendees": [
            {"email": "boss@x.com", "optional": True}, {"email": "gone@x.com"},
        ]}
        service.events().patch().execute.return_value = {"summary": "Review"}
        core = _calendar(service)
        event = Event(id="e1", title="Review", calendar_id="primary", attendees=[Attendee(email="boss@x.com")])
        core.backend.update("main", event, EventChange(add_guests=["tom@x.com"], remove_guests=["gone@x.com"]))
        body = service.events().patch.call_args.kwargs["body"]
        self.assertEqual(body["attendees"], [{"email": "boss@x.com", "optional": True}, {"email": "tom@x.com"}])


if __name__ == "__main__":
    sys.exit(0 if unittest.main(exit=False).result.wasSuccessful() else 1)
