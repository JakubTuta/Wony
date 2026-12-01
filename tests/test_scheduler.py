"""Timer/reminder behaviour, without waiting on real clock time.

Reminders are the only timer Wony has, so this covers both plain countdowns and
the "run job X later" path. Run directly: python tests/test_scheduler.py
"""

import os
import sys
import time
import unittest
from datetime import datetime, timedelta
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from helpers.decorators import capture_response, set_agent_active  # noqa: E402
from helpers.registry import register_job  # noqa: E402

# Same switch the agent loop uses: stops capture_response echoing every job's
# return value into the test output.
set_agent_active(True)

_fired: list = []


@register_job(module_name="basics", summary="test target")
@capture_response
def _fake_device(target: str = "", action: str = "") -> str:
    """
    [TEST JOB] Stand-in for a real controllable device.

    Args:
        target (str): what to act on
        action (str): what to do

    Returns:
        str: confirmation
    """
    _fired.append((target, action))
    return f"Turned {action} {target}."


def _bare_scheduler():
    """A Scheduler with a live APScheduler but no DB — persistence has its own path."""
    from apscheduler.schedulers.background import BackgroundScheduler

    from modules.scheduler import Scheduler

    sched = Scheduler.__new__(Scheduler)
    sched._sched = BackgroundScheduler(daemon=True)
    sched._reminders = {}
    sched._missed = []
    sched._sched.start()
    return sched


class TestParseTrigger(unittest.TestCase):
    def test_seconds_are_a_valid_delay(self) -> None:
        from modules.scheduler import _parse_trigger

        for phrase in ("in 10 seconds", "after 10 seconds", "in 45 seconds"):
            kind, kwargs, error = _parse_trigger(phrase)
            self.assertIsNone(error, phrase)
            self.assertEqual(kind, "date", phrase)
            self.assertGreater(kwargs["run_date"], datetime.now(), phrase)

    def test_clock_times_and_recurrence(self) -> None:
        from modules.scheduler import _parse_trigger

        self.assertEqual(_parse_trigger("tomorrow at 9am")[0], "date")
        self.assertEqual(_parse_trigger("8am", "daily")[:2], ("cron", {"hour": 8, "minute": 0}))
        self.assertEqual(_parse_trigger("", "hours", every=2)[:2], ("interval", {"hours": 2}))

    def test_repetition_is_structured_not_read_out_of_the_words(self) -> None:
        """'Every Monday and Wednesday' kept only Monday, and monthly, yearly
        and 'every 3 days' could not be said at all."""
        from modules.scheduler import _parse_trigger

        weekdays = _parse_trigger("8am", "weekdays")[1]
        self.assertEqual(weekdays["day_of_week"], "mon-fri")
        self.assertEqual(_parse_trigger("8am", "weekends")[1]["day_of_week"], "sat,sun")
        self.assertEqual(_parse_trigger("10am", "weekly", "Wednesday and monday")[1]["day_of_week"], "mon,wed")
        self.assertEqual(_parse_trigger("Friday at 10am", "weekly")[1]["day_of_week"], "fri")
        self.assertEqual(_parse_trigger("March 3rd at 9am", "yearly")[1], {"hour": 9, "minute": 0, "month": 3, "day": 3})
        self.assertEqual(_parse_trigger("the 15th at 9am", "monthly")[1]["day"], 15)

    def test_a_repeat_that_cannot_be_built_says_what_is_missing(self) -> None:
        from modules.scheduler import _parse_trigger

        self.assertIn("Which day", _parse_trigger("10am", "weekly")[2])
        self.assertIn("What time", _parse_trigger("", "daily")[2])
        self.assertIn("set repeat", _parse_trigger("every day at 8am")[2])
        self.assertIn("How often", _parse_trigger("", "hours", every=0)[2])

    def test_a_typed_phrase_becomes_the_same_structure(self) -> None:
        """The Routines page has one text box for the schedule."""
        from modules.scheduler import _read_repeat_phrase

        for phrase, expected in (
            ("every day at 8am", ("8am", "daily", "", 1)),
            ("every weekday at 7:30am", ("7:30am", "weekdays", "", 1)),
            ("every weekend at 10am", ("10am", "weekends", "", 1)),
            ("every Monday at 10am", ("10am", "weekly", "every monday at 10am", 1)),
            ("every 2 hours", ("", "hours", "", 2)),
            ("every 15 minutes", ("", "minutes", "", 15)),
            ("every month on the 15th at 9am", ("15th at 9am", "monthly", "", 1)),
            ("every year on March 3rd at 9am", ("march 3rd at 9am", "yearly", "", 1)),
            ("tomorrow at 9am", ("tomorrow at 9am", "", "", 1)),
        ):
            with self.subTest(phrase=phrase):
                self.assertEqual(_read_repeat_phrase(phrase), expected)
        # Structure given on purpose is left alone.
        self.assertEqual(_read_repeat_phrase("8am", "daily"), ("8am", "daily", "", 1))

    def test_a_repeat_is_read_back_the_way_it_was_asked_for(self) -> None:
        from modules.scheduler import _parse_trigger, _repeat_text

        for repeat, when, days, expected in (
            ("daily", "8am", "", "every day at 08:00"),
            ("weekly", "10am", "monday, thursday", "every Mon, Thu at 10:00"),
            ("monthly", "the 15th at 9am", "", "on day 15 of every month at 09:00"),
            ("yearly", "March 3rd at 9am", "", "every year on 3 Mar at 09:00"),
        ):
            with self.subTest(repeat=repeat):
                kw = _parse_trigger(when, repeat, days)[1]
                self.assertEqual(_repeat_text(repeat, kw, 1), expected)
        self.assertEqual(_repeat_text("hours", {}, 2), "every 2 hours")

    def test_past_time_is_refused(self) -> None:
        from modules.scheduler import _parse_trigger

        _, _, error = _parse_trigger("yesterday at 9am")
        self.assertIsNotNone(error)


class TestDescribe(unittest.TestCase):
    def test_short_delays_read_as_a_countdown(self) -> None:
        from modules.scheduler import _describe

        now = datetime.now()
        self.assertEqual(_describe(now + timedelta(seconds=10)), "in 10 seconds")
        self.assertEqual(_describe(now + timedelta(seconds=1)), "in 1 second")
        self.assertEqual(_describe(now + timedelta(minutes=5)), "in 5 minutes")

    def test_far_off_times_read_as_a_clock(self) -> None:
        from modules.scheduler import _describe

        tomorrow = datetime.now() + timedelta(days=1)
        self.assertIn(tomorrow.strftime("%d %b"), _describe(tomorrow))


class TestReminders(unittest.TestCase):
    def setUp(self) -> None:
        _fired.clear()
        # Reminders persist to wony.db — a test run must not leave rows in the
        # user's real database.
        for name in ("save_reminder", "delete_reminder"):
            patcher = mock.patch(f"helpers.memory_db.{name}")
            patcher.start()
            self.addCleanup(patcher.stop)
        notify_patch = mock.patch("modules.scheduler.notify")
        self.notify = notify_patch.start()
        self.addCleanup(notify_patch.stop)
        self.sched = _bare_scheduler()

    def tearDown(self) -> None:
        self.sched._sched.shutdown(wait=False)

    def _add(self, **kwargs) -> str:
        from modules.scheduler import Scheduler

        return Scheduler.add_reminder(self.sched, **kwargs)

    def test_timer_with_an_action_runs_the_job(self) -> None:
        result = self._add(
            when="in 1 second",
            action_job="_fake_device",
            action_args={"target": "kitchen light", "action": "on"},
        )
        self.assertIn("Timer set", result)
        self.assertIn("run _fake_device", result)
        time.sleep(2.5)
        self.assertEqual(_fired, [("kitchen light", "on")])

    def test_action_args_accepts_a_json_string(self) -> None:
        # Gemini sometimes emits object params as a JSON string rather than a dict.
        self._add(
            when="in 1 second",
            action_job="_fake_device",
            action_args='{"target": "lamp", "action": "off"}',
        )
        time.sleep(2.5)
        self.assertEqual(_fired, [("lamp", "off")])

    def test_unknown_action_job_is_refused_up_front(self) -> None:
        result = self._add(when="in 1 hour", action_job="definitely_not_a_job")
        self.assertIn("Unknown action job", result)
        self.assertEqual(self.sched._sched.get_jobs(), [])

    def test_plain_timer_needs_no_action(self) -> None:
        result = self._add(when="in 5 minutes", text="tea is ready")
        self.assertIn("Timer set", result)
        self.assertIn("in 5 minutes", result)

    def test_empty_timer_is_refused(self) -> None:
        self.assertIn("Error", self._add(when="in 5 minutes"))

    def test_list_and_cancel_all(self) -> None:
        from modules.scheduler import Scheduler

        self._add(when="in 5 minutes", text="one")
        self._add(when="in 10 minutes", text="two")
        listing = Scheduler.manage_reminders(self.sched)
        self.assertIn("2 active", listing)
        self.assertIn("in 5 minutes", listing)

        self.assertIn("Cancelled", Scheduler.manage_reminders(self.sched, "cancel", "all"))
        self.assertEqual(Scheduler.manage_reminders(self.sched), "Nothing scheduled.")

    def test_cancel_finds_an_action_only_timer_by_job_name(self) -> None:
        from modules.scheduler import Scheduler

        # An action-only timer has no text, so job name is the only handle on it.
        self._add(when="in 5 minutes", action_job="_fake_device", action_args={})
        self.assertIn("Cancelled", Scheduler.manage_reminders(self.sched, "cancel", "_fake_device"))

    def test_snapshot_carries_action_args(self) -> None:
        """The Macros view matches a routine to its schedule by action_args.name —
        without it, a scheduled routine cannot show when it will next run."""
        from modules.scheduler import Scheduler

        self._add(
            when="in 5 minutes",
            action_job="_fake_device",
            action_args={"target": "lamp", "action": "on"},
        )
        rows = Scheduler.reminders_snapshot(self.sched)["reminders"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["action_args"], {"target": "lamp", "action": "on"})

    def test_action_waits_for_the_agent_lock(self) -> None:
        from helpers.decorators import agent_lock

        # A timer firing mid-turn must not run its job inside another agent's run.
        with agent_lock:
            self._add(
                when="in 1 second",
                action_job="_fake_device",
                action_args={"target": "lamp", "action": "on"},
            )
            time.sleep(2.5)
            self.assertEqual(_fired, [], "action ran while the agent held the lock")

        deadline = time.time() + 5
        while not _fired and time.time() < deadline:
            time.sleep(0.1)
        self.assertEqual(_fired, [("lamp", "on")])

    def test_an_actions_result_reaches_the_bell(self) -> None:
        """A timer that turns the lights off at night has to say so somewhere
        other than a speaker nobody may be listening to."""
        self.sched._run_action({"job": "_fake_device", "args": {"target": "lamp", "action": "off"}})
        self.notify.assert_called_once()
        self.assertIn("Turned off lamp", self.notify.call_args.args[0])

    def test_a_scheduled_routine_runs_as_a_turn(self) -> None:
        """Calling the routine job directly only returns its steps — the timer
        used to read those instructions aloud instead of doing them."""
        from helpers.registry import ServiceRegistry
        from helpers.turn import TurnResult

        job = mock.Mock(return_value="The user's saved 'briefing' routine says: weather")
        done = TurnResult(text="Morning! 14 degrees, two meetings.", calls=[], timed_out=False, error=None)
        with mock.patch.object(ServiceRegistry, "get_all_jobs", return_value={"routine": job}), \
             mock.patch("modules.routines.instructions", return_value="The user's saved 'briefing' routine says: weather"), \
             mock.patch("helpers.turn.run_turn", return_value=done) as turn:
            self.sched._run_action({"job": "routine", "args": {"name": "briefing"}})

        job.assert_not_called()
        prompt = turn.call_args.args[0]
        self.assertIn("weather", prompt)
        self.assertFalse(turn.call_args.kwargs["from_user"])
        self.notify.assert_called_once()
        self.assertEqual(self.notify.call_args.args[0], done.text)


class TestRepeatingReminders(unittest.TestCase):
    def setUp(self) -> None:
        _fired.clear()
        self.saved: dict = {}
        patcher = mock.patch("helpers.memory_db.save_reminder", side_effect=lambda meta: self.saved.update({meta["id"]: dict(meta)}))
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch("helpers.memory_db.delete_reminder")
        patcher.start()
        self.addCleanup(patcher.stop)
        notify_patch = mock.patch("modules.scheduler.notify")
        self.notify = notify_patch.start()
        self.addCleanup(notify_patch.stop)
        self.sched = _bare_scheduler()
        self.addCleanup(lambda: self.sched._sched.shutdown(wait=False))

    def _add(self, **kwargs) -> str:
        from modules.scheduler import Scheduler

        return Scheduler.add_reminder(self.sched, **kwargs)

    def test_a_weekly_reminder_on_two_days(self) -> None:
        out = self._add(when="10am", text="gym", repeat="weekly", days="Monday and Thursday")
        self.assertIn("every Mon, Thu at 10:00", out)
        (meta,) = self.saved.values()
        self.assertEqual(meta["repeat"], "weekly")
        self.assertEqual(meta["trigger_kwargs"]["day_of_week"], "mon,thu")

    def test_a_typed_phrase_still_sets_a_repeating_reminder(self) -> None:
        out = self._add(when="every Monday and Thursday at 10am", text="gym")
        self.assertIn("every Mon, Thu at 10:00", out)

    def test_changing_the_time_keeps_it_repeating(self) -> None:
        from modules.scheduler import Scheduler

        self._add(when="10am", text="gym", repeat="weekly", days="Monday")
        out = Scheduler.manage_reminders(self.sched, "edit", "gym", new_when="11:30")
        self.assertIn("every Mon at 11:30", out)

    def test_changing_the_days_keeps_the_time(self) -> None:
        from modules.scheduler import Scheduler

        self._add(when="10am", text="gym", repeat="weekly", days="Monday")
        out = Scheduler.manage_reminders(self.sched, "edit", "gym", new_days="Tuesday and Friday")
        self.assertIn("every Tue, Fri at 10:00", out)

    def test_an_edit_that_cannot_be_applied_leaves_the_timer_as_it_was(self) -> None:
        from modules.scheduler import Scheduler

        self._add(when="in 5 minutes", text="tea")
        out = Scheduler.manage_reminders(self.sched, "edit", "tea", new_when="yesterday")
        self.assertIn("past", out)
        self.assertEqual(len(self.sched._sched.get_jobs()), 1)

    def test_the_next_due_time_is_remembered_after_every_run(self) -> None:
        self._add(when="3am", text="pills", repeat="daily")
        (rid,) = self.sched._reminders
        due = datetime.fromisoformat(self.sched._reminders[rid]["due"])
        self.assertGreater(due, datetime.now())
        self.assertEqual((due.hour, due.minute), (3, 0))
        self.assertEqual(self.saved[rid]["due"], self.sched._reminders[rid]["due"])

    def test_a_repeating_reminder_missed_while_off_is_reported_and_kept(self) -> None:
        """The PC was off at 8:00. Nothing was said, and the next anyone knew of
        the reminder was tomorrow's."""
        self._add(when="8am", text="pills", repeat="daily")
        (rid,) = self.sched._reminders
        meta = self.sched._reminders[rid]
        due = datetime.now() - timedelta(hours=5)
        self.sched._fire_missed_reminder(meta, due)
        self.assertIn("missed", self.notify.call_args.args[0])
        self.assertIn(rid, self.sched._reminders)  # still on its schedule

    def test_a_start_up_finds_what_came_due_while_it_was_off(self) -> None:
        from modules.scheduler import Scheduler

        stored = {
            "id": "r1", "text": "pills", "when_str": "every day at 08:00", "trigger_type": "cron",
            "trigger_kwargs": {"hour": 8, "minute": 0}, "action": None,
            "repeat": "daily", "days": "", "every": 1,
            "due": (datetime.now() - timedelta(hours=3)).isoformat(timespec="seconds"),
        }
        self.sched._missed = []
        with mock.patch("helpers.memory_db.all_reminders", return_value=[stored]):
            Scheduler._load_and_restore(self.sched)
        self.assertEqual([m["id"] for m, _ in self.sched._missed], ["r1"])
        self.assertIn("r1", self.sched._reminders)

    def test_a_reminder_saved_before_repeats_were_kept_is_understood(self) -> None:
        from modules.scheduler import _infer_repetition

        for kind, kw, expected in (
            ("cron", {"hour": 8, "minute": 0}, "daily"),
            ("cron", {"hour": 8, "minute": 0, "day_of_week": "mon-fri"}, "weekdays"),
            ("cron", {"hour": 8, "minute": 0, "day_of_week": "mon"}, "weekly"),
            ("interval", {"hours": 2}, "hours"),
        ):
            with self.subTest(expected=expected):
                meta = {"trigger_type": kind, "trigger_kwargs": kw}
                _infer_repetition(meta)
                self.assertEqual(meta["repeat"], expected)


class TestReminderStorage(unittest.TestCase):
    def test_how_a_reminder_repeats_survives_a_restart(self) -> None:
        import tempfile

        import helpers.memory_db as db

        with tempfile.TemporaryDirectory() as tmp:
            real = db._DB_FILE
            db.close()
            db._DB_FILE = os.path.join(tmp, "test.db")
            try:
                db.save_reminder({
                    "id": "r1", "text": "pills", "when_str": "every day at 08:00", "trigger_type": "cron",
                    "trigger_kwargs": {"hour": 8, "minute": 0}, "repeat": "daily", "every": 1,
                    "due": "2026-12-02T08:00:00",
                })
                (row,) = db.all_reminders()
            finally:
                db.close()
                db._DB_FILE = real
        self.assertEqual((row["repeat"], row["due"]), ("daily", "2026-12-02T08:00:00"))


class TestAddReminderConfirms(unittest.TestCase):
    def test_scheduling_an_action_needs_confirm_but_a_plain_timer_does_not(self) -> None:
        """_run_action fires straight from the scheduler thread with no agent
        turn and no model in the loop to ask — consent has to be given when
        the timer is set, or never at all."""
        from helpers.registry import ServiceRegistry
        import modules.scheduler  # noqa: F401  (registers add_reminder)

        declared = ServiceRegistry.get_job_confirms()["add_reminder"]
        self.assertTrue(declared({"when": "in 1 hour", "action_job": "power", "action_args": {"action": "shutdown"}}))
        self.assertFalse(declared({"when": "in 5 minutes", "text": "tea is ready"}))


if __name__ == "__main__":
    sys.exit(0 if unittest.main(exit=False).result.wasSuccessful() else 1)
