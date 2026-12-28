"""The watchers: what counts as new, what is worth a warning, and when a warning
that had to wait is tried again."""
import unittest
from datetime import timedelta
from unittest import mock

from tests import fresh_database


def _core_with(events):
    from helpers.providers import calendar_core

    core = calendar_core.CalendarCore.__new__(calendar_core.CalendarCore)
    core._range = mock.Mock(return_value=events)
    return core


class TestNewOnTheCalendar(unittest.TestCase):
    def test_only_what_was_made_since_the_last_check(self) -> None:
        from helpers.core.timeutil import now_local
        from helpers.providers.calendar_core import Event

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
        from helpers.providers import calendar_microsoft
        from helpers.providers.calendar_core import as_datetime

        event = calendar_microsoft._event(
            {"id": "1", "createdDateTime": "2026-03-02T13:00:00.1234567Z"}, "a", "", "")
        self.assertEqual(as_datetime(event.created).utcoffset() is not None, True)


class TestEventSoon(unittest.TestCase):
    def _soon(self, **extra):
        from helpers.automation import triggers
        from helpers.core.timeutil import now_local

        event = {"id": "1", "title": "Standup", "start": (now_local() + timedelta(minutes=5)).isoformat()}
        event.update(extra)
        with mock.patch("helpers.providers.calendar_core.services", return_value=[mock.Mock()]), \
                mock.patch("helpers.providers.calendar_core.agenda_all", return_value={"events": [event]}) as agenda, \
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
        from helpers.automation import triggers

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


class TestTriggers(unittest.TestCase):
    def setUp(self) -> None:
        from helpers.automation import triggers

        # On/off state lives in kv.
        fresh_database(self.addCleanup)
        self.addCleanup(triggers.stop)
        triggers._last_polled.clear()
        triggers._last_fired.clear()
        triggers._last_fact.clear()
        triggers._last_any_fire = 0.0
        triggers._mail_seen.forget()
        triggers._events_seen.forget()
        triggers._soon_seen.forget()

    def test_watchers_ship_off_and_every_one_can_be_switched(self) -> None:
        # A watch switched on stays on when the app restarts.
        from helpers.automation import triggers

        with mock.patch.object(triggers, "enabled", return_value=True):
            self.assertFalse(triggers.is_on("new_event"))
            self.assertTrue(triggers.is_on("event_soon"))
            with mock.patch.object(triggers, "start"):
                triggers.set_enabled("new_event", True)
            triggers._last_polled.clear()
        self.assertTrue(triggers.is_on("new_event"))  # survives the switch too

        for trigger in triggers.all_triggers():
            with self.subTest(trigger=trigger.name), mock.patch.object(triggers, "start"), mock.patch.object(triggers, "stop"):
                triggers.set_enabled(trigger.name, False)
                self.assertFalse(triggers.is_on(trigger.name))
                triggers.set_enabled(trigger.name, True)
                self.assertTrue(triggers.is_on(trigger.name))

    def test_a_meeting_is_announced_once_however_many_minutes_are_left(self) -> None:
        """The sentence says 'in about N minutes', so comparing sentences never
        caught the second and third announcement of the same meeting."""

        from helpers.automation import triggers
        from helpers.core.timeutil import now_local

        start = now_local() + timedelta(minutes=12)
        cal = mock.Mock()
        cal.agenda_snapshot.return_value = {"events": [
            {"id": "e1", "title": "Standup", "start": start.isoformat(), "all_day": False},
        ]}
        with mock.patch("helpers.providers.calendar_core.services", return_value=[cal]), \
                mock.patch.object(triggers, "_prep_for", return_value=""):
            self.assertIn("Standup", triggers._event_soon())
            # Not said yet (a turn was running): still due next poll.
            self.assertIn("Standup", triggers._event_soon())
            triggers._soon_seen.commit()
            self.assertIsNone(triggers._event_soon())

    def _inbox(self, unread: list) -> tuple:
        """A Gmail that, like the real one, keeps answering with every unread
        message — announced or not — and drops only the ids it is told `seen`."""
        from helpers.automation import triggers

        gmail = mock.Mock()
        gmail.new_messages.side_effect = lambda seen, important_only=False: [
            m for m in unread if m.id not in seen
        ]
        patches = (
            mock.patch.object(triggers, "_module_on", return_value=True),
            mock.patch("helpers.providers.mail_core.services", return_value=[gmail]),
        )
        return gmail, patches

    def test_the_inbox_watcher_takes_only_important_mail_until_asked_for_all(self) -> None:
        from helpers.automation import triggers

        gmail, (module_on, registry) = self._inbox([])
        with module_on, registry, mock.patch.object(triggers, "start"):
            triggers._new_email()
            self.assertTrue(gmail.new_messages.call_args.kwargs["important_only"])
            triggers.set_enabled("new_email", True)
            triggers._new_email()
            self.assertFalse(gmail.new_messages.call_args.kwargs["important_only"])

    def test_switching_the_inbox_watcher_on_does_not_read_out_what_is_waiting(self) -> None:
        """Widening to all mail, or coming back after hours off, starts from now."""
        from helpers.automation import triggers

        waiting = mock.Mock(id="1", subject="Newsletter", sender="Shop <a@x>")
        unread = [waiting]
        gmail, (module_on, registry) = self._inbox(unread)
        with module_on, registry, mock.patch.object(triggers, "start"):
            triggers._new_email()  # baseline of the important-only default
            triggers.set_enabled("new_email", True)
            self.assertIsNone(triggers._new_email())  # records, says nothing
            unread.append(mock.Mock(id="2", subject="Reply", sender="Anna <b@x>"))
            fact = triggers._new_email()
        self.assertIn("Reply", fact)
        self.assertNotIn("Newsletter", fact)

    def test_mail_counts_as_told_only_once_it_was_announced(self) -> None:
        from helpers.ai.turn import TurnResult
        from helpers.automation import triggers

        watcher = triggers.Trigger(
            "new_email", "", lambda: None, 0.0, 0.0, trusted=False, watermark=triggers._mail_seen
        )
        with mock.patch("helpers.ai.turn.run_turn") as run, mock.patch("helpers.automation.notify.notify"):
            triggers._mail_seen.hold(["9"])
            run.side_effect = RuntimeError("model down")
            with self.assertRaises(RuntimeError):
                triggers._fire(watcher, "New mail: 'x'.")
            self.assertIsNone(triggers._mail_seen.seen())

            run.side_effect = None
            run.return_value = TurnResult("ok", [], False, None)
            triggers._fire(watcher, "New mail: 'x'.")
        self.assertEqual(triggers._mail_seen.seen(), {"9"})

    def test_nothing_fires_while_off_or_mid_turn(self) -> None:
        # The whole feature ships off; a trigger that fired anyway would be the assistant talking
        # without being asked.
        from helpers.automation import triggers

        with mock.patch.object(triggers, "enabled", return_value=False), \
                mock.patch.object(triggers, "_fire") as fire:
            triggers._tick()
        fire.assert_not_called()

        loud = triggers.Trigger("loud", "always", lambda: "something", 0.0, 0.0)
        with mock.patch.object(triggers, "enabled", return_value=True), \
                mock.patch.object(triggers, "_TRIGGERS", [loud]), \
                mock.patch.object(triggers, "_fire") as fire:
            from helpers.core.decorators import agent_lock

            with agent_lock:
                triggers._tick()
            fire.assert_not_called()
            triggers._tick()
        fire.assert_called_once()

    def test_the_same_fact_is_not_announced_twice(self) -> None:
        """A battery sitting at 12% would otherwise re-announce itself every
        time its cooldown expired."""
        from helpers.automation import triggers

        loud = triggers.Trigger("loud", "always", lambda: "battery at 12%", 0.0, 0.0)
        with mock.patch.object(triggers, "enabled", return_value=True), \
                mock.patch.object(triggers, "_TRIGGERS", [loud]), \
                mock.patch.object(triggers, "_MIN_GAP_SECONDS", 0.0), \
                mock.patch.object(triggers, "_fire") as fire:
            triggers._tick()
            triggers._last_fact["loud"] = "battery at 12%"
            triggers._tick()
        fire.assert_called_once()

    def test_a_watcher_announces_only_mail_after_it_was_turned_on(self) -> None:
        from helpers.automation import triggers

        old = mock.Mock(id="1", subject="Old news", sender="A <a@x>")
        new = mock.Mock(id="2", subject="Fresh", sender="B <b@x>")
        unread = [old]
        gmail, (module_on, registry) = self._inbox(unread)
        with module_on, registry:
            self.assertIsNone(triggers._new_email())  # first poll only records
            unread.append(new)
            fact = triggers._new_email()
            self.assertIn("Fresh", fact)
            self.assertNotIn("Old news", fact)
            # Not announced yet (say a turn was running): still new next time.
            self.assertIn("Fresh", triggers._new_email())
            triggers._mail_seen.commit()
            self.assertIsNone(triggers._new_email())
