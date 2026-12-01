"""Calendar: free time in the user's own hours, events on the calendar they named,
repeating events, and answers to invitations. No network: the service is a mock.

Run directly: python tests/test_calendar_write.py
"""
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_NOW = datetime(2026, 9, 30, 10, 0).astimezone()


def _calendar(service=None, write=True):
    from modules.calendar import Calendar

    cal = Calendar.__new__(Calendar)
    cal._service_for = lambda account: service
    cal._write_allowed = lambda: write
    return cal


def _patches():
    return (
        mock.patch("modules.calendar.now_local", return_value=_NOW),
        mock.patch("helpers.timeutil.now_local", return_value=_NOW),
        mock.patch("modules.calendar.GoogleAccounts.resolve", return_value="main"),
    )


class TestBusyTime(unittest.TestCase):
    def test_free_and_cancelled_events_and_declined_invitations_do_not_block_time(self) -> None:
        from modules.calendar import _blocks_time

        self.assertTrue(_blocks_time({"summary": "Standup"}))
        self.assertFalse(_blocks_time({"transparency": "transparent"}))
        self.assertFalse(_blocks_time({"status": "cancelled"}))
        self.assertFalse(_blocks_time({"attendees": [{"self": True, "responseStatus": "declined"}]}))
        self.assertTrue(_blocks_time({"attendees": [{"self": True, "responseStatus": "accepted"}]}))

    def test_an_all_day_birthday_does_not_take_the_whole_working_day(self) -> None:
        """Every all-day event filled the day, so 'when am I free' answered
        'never' on anyone's birthday."""
        cal = _calendar()
        cal._cfg = lambda: {"work_start_hour": 9, "work_end_hour": 18}
        birthday = {"summary": "Anna's birthday", "transparency": "transparent",
                    "start": {"date": "2026-09-30"}, "end": {"date": "2026-10-01"}}
        with mock.patch.object(cal, "_fetch_events_for_day", return_value=[birthday]):
            out = cal._free_slots(_NOW, 30, ["main"])
        self.assertIn("09:00 – 18:00", out)

    def test_busy_times_are_in_the_users_clock_not_utc(self) -> None:
        from modules.calendar import _clock

        warsaw = timezone(timedelta(hours=2))
        with mock.patch("modules.calendar.local_tz", return_value=warsaw):
            self.assertEqual(_clock("2026-09-30T13:00:00Z"), "15:00")
            self.assertEqual(_clock("2026-09-30T13:00:00+00:00"), "15:00")


class TestWhichCalendar(unittest.TestCase):
    def test_a_calendar_that_does_not_exist_is_said_not_swapped_for_the_primary(self) -> None:
        cal = _calendar()
        with mock.patch.object(cal, "_resolve_calendar_id", return_value=None), _patches()[2]:
            out = cal.manage_event("create", title="Lunch", date="tomorrow", calendar_name="Work")
        self.assertEqual(out, "I couldn't find a calendar called 'Work'.")

    def test_edit_and_delete_search_the_named_calendar_and_past_events(self) -> None:
        cal = _calendar()
        with mock.patch.object(cal, "_resolve_calendar_id", return_value="work@x.com"), \
                mock.patch.object(cal, "_fetch_events_range", return_value=[]) as fetch, \
                _patches()[0], _patches()[2]:
            cal.manage_event("delete", query="standup", calendar_name="work")
        kwargs = fetch.call_args.kwargs
        self.assertEqual(kwargs["calendar_id"], "work@x.com")
        self.assertLess(datetime.fromisoformat(kwargs["time_min"]), _NOW - timedelta(days=7))


class TestRepeating(unittest.TestCase):
    def test_a_weekday_event_is_created_with_a_rule_and_a_named_time_zone(self) -> None:
        service = mock.MagicMock()
        service.calendars().get().execute.return_value = {"timeZone": "Europe/Warsaw"}
        service.events().insert().execute.return_value = {"start": {"dateTime": _NOW.isoformat()}}
        cal = _calendar(service)
        with _patches()[0], _patches()[1], _patches()[2]:
            cal.manage_event(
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
        cal = _calendar(service)
        with _patches()[0], _patches()[1], _patches()[2]:
            cal.manage_event("create", title="Dentist", date="tomorrow", start_time="9am")
        body = service.events().insert.call_args.kwargs["body"]
        self.assertNotIn("recurrence", body)

    def test_an_instance_of_a_series_says_so(self) -> None:
        cal = _calendar()
        out = cal._format_event({"summary": "Standup", "start": {"dateTime": _NOW.isoformat()},
                                 "recurringEventId": "series1"}, verbose=True)
        self.assertIn("recurring series", out)


class TestAnsweringInvitations(unittest.TestCase):
    def _invitation(self):
        return {"id": "e1", "summary": "Review", "_calendar_id": "primary", "attendees": [
            {"email": "boss@x.com", "responseStatus": "accepted"},
            {"email": "me@x.com", "self": True, "responseStatus": "needsAction"},
        ]}

    def test_accepting_changes_only_the_users_own_answer(self) -> None:
        service = mock.MagicMock()
        cal = _calendar(service)
        with mock.patch.object(cal, "_resolve_one_event", return_value=(self._invitation(), "")), _patches()[2]:
            out = cal.manage_event("respond", query="review", response="accept")
        self.assertEqual(out, "Answered 'Review': accepted.")
        patch = service.events().patch.call_args.kwargs
        self.assertEqual(patch["sendUpdates"], "all")
        answers = {a["email"]: a["responseStatus"] for a in patch["body"]["attendees"]}
        self.assertEqual(answers, {"boss@x.com": "accepted", "me@x.com": "accepted"})

    def test_an_event_with_no_invitation_is_said_so(self) -> None:
        own = {"id": "e2", "summary": "Gym", "attendees": []}
        cal = _calendar(mock.MagicMock())
        with mock.patch.object(cal, "_resolve_one_event", return_value=(own, "")), _patches()[2]:
            out = cal.manage_event("respond", query="gym", response="decline")
        self.assertIn("no invitation", out)

    def test_nothing_is_sent_while_calendar_writing_is_off(self) -> None:
        service = mock.MagicMock()
        cal = _calendar(service, write=False)
        cal._write_disabled_note = lambda: "Changing the calendar is switched off."
        with mock.patch.object(cal, "_resolve_one_event", return_value=(self._invitation(), "")), _patches()[2]:
            out = cal.manage_event("respond", query="review", response="maybe")
        self.assertIn("switched off", out)
        service.events().patch.assert_not_called()


if __name__ == "__main__":
    sys.exit(0 if unittest.main(exit=False).result.wasSuccessful() else 1)
