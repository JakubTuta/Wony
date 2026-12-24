"""The watchers: what counts as new, what is worth a warning, and when a warning
that had to wait is tried again."""
import os
import sys
import unittest
from datetime import timedelta
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _core_with(events):
    from helpers import calendar_core

    core = calendar_core.CalendarCore.__new__(calendar_core.CalendarCore)
    core._range = mock.Mock(return_value=events)
    return core


class TestNewOnTheCalendar(unittest.TestCase):
    def test_only_what_was_made_since_the_last_check(self) -> None:
        from helpers.calendar_core import Event
        from helpers.timeutil import now_local

        since = now_local() - timedelta(hours=1)
        made = lambda hours: (now_local() - timedelta(hours=hours)).isoformat()
        core = _core_with([
            Event(id="old", created=made(24 * 30)),
            Event(id="new", created=made(0)),
            Event(id="weekly_1", series="weekly", created=made(0)),
            Event(id="weekly_2", series="weekly", created=made(0)),
            Event(id="told", created=made(0)),
        ])
        self.assertEqual([e.id for e in core.new_events({"told"}, since)], ["new", "weekly_1"])

    def test_outlook_dates_are_read(self) -> None:
        from helpers import calendar_microsoft
        from helpers.calendar_core import as_datetime

        event = calendar_microsoft._event(
            {"id": "1", "createdDateTime": "2026-03-02T13:00:00.1234567Z"}, "a", "", "")
        self.assertEqual(as_datetime(event.created).utcoffset() is not None, True)


class TestEventSoon(unittest.TestCase):
    def _soon(self, **extra):
        from helpers import triggers
        from helpers.timeutil import now_local

        event = {"id": "1", "title": "Standup", "start": (now_local() + timedelta(minutes=5)).isoformat()}
        event.update(extra)
        with mock.patch("helpers.calendar_core.services", return_value=[mock.Mock()]), \
                mock.patch("helpers.calendar_core.agenda_all", return_value={"events": [event]}) as agenda, \
                mock.patch.object(triggers, "_prep_for", return_value=""), \
                mock.patch.object(triggers._soon_seen, "seen", return_value=set()):
            fact = triggers._event_soon()
        self.assertEqual(agenda.call_args.kwargs["days"], 2)
        return fact

    def test_a_declined_meeting_is_not_announced(self) -> None:
        self.assertIn("Standup", self._soon())
        self.assertIsNone(self._soon(declined=True))


class TestABlockedWarningIsNotPutOff(unittest.TestCase):
    def test_it_is_asked_again_on_the_next_tick(self) -> None:
        from helpers import triggers

        poll = mock.Mock(return_value="Standup in 5 minutes.")
        watcher = triggers.Trigger("test", "", poll, interval=300.0, cooldown=0.0)
        with mock.patch.object(triggers, "all_triggers", return_value=[watcher]), \
                mock.patch.object(triggers, "is_on", return_value=True), \
                mock.patch.object(triggers, "_fire") as fire, \
                mock.patch.dict(triggers._last_polled, clear=True), \
                mock.patch.dict(triggers._last_fact, clear=True), \
                mock.patch.object(triggers, "_last_any_fire", triggers.time.time()):
            triggers._tick()
            fire.assert_not_called()
            triggers._last_any_fire = 0.0
            triggers._tick()
        self.assertEqual(poll.call_count, 2)
        fire.assert_called_once()


if __name__ == "__main__":
    unittest.main()
