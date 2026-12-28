"""Timer/reminder behaviour, without waiting on real clock time.

Reminders are the only timer Wony has, so this covers both plain countdowns and
the "run job X later" path.
"""

import time
import unittest
from datetime import datetime, timedelta
from unittest import mock

from helpers.core.decorators import capture_response, set_agent_active
from helpers.core.registry import register_job
from tests import fresh_database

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

    def test_past_time_is_refused(self) -> None:
        from modules.scheduler import _parse_trigger

        _, _, error = _parse_trigger("yesterday at 9am")
        self.assertIsNotNone(error)


class TestReminders(unittest.TestCase):
    def setUp(self) -> None:
        _fired.clear()
        # Reminders persist to wony.db — a test run must not leave rows in the
        # user's real database.
        for name in ("save_reminder", "delete_reminder"):
            patcher = mock.patch(f"helpers.memory.memory_db.{name}")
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

    def test_unknown_action_job_is_refused_up_front(self) -> None:
        result = self._add(when="in 1 hour", action_job="definitely_not_a_job")
        self.assertIn("Unknown action job", result)
        self.assertEqual(self.sched._sched.get_jobs(), [])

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

    def test_action_waits_for_the_agent_lock(self) -> None:
        from helpers.core.decorators import agent_lock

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

    def test_a_scheduled_routine_runs_as_a_turn(self) -> None:
        """A routine timer runs the steps rather than reading the instructions aloud."""
        from helpers.ai.turn import TurnResult
        from helpers.core.registry import ServiceRegistry

        job = mock.Mock(return_value="The user's saved 'briefing' routine says: weather")
        done = TurnResult(text="Morning! 14 degrees, two meetings.", calls=[], timed_out=False, error=None)
        with mock.patch.object(ServiceRegistry, "get_all_jobs", return_value={"routine": job}), \
             mock.patch("modules.routines.instructions", return_value="The user's saved 'briefing' routine says: weather"), \
             mock.patch("helpers.ai.turn.run_turn", return_value=done) as turn:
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
        patcher = mock.patch("helpers.memory.memory_db.save_reminder", side_effect=lambda meta: self.saved.update({meta["id"]: dict(meta)}))
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch("helpers.memory.memory_db.delete_reminder")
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

    def test_an_edit_that_cannot_be_applied_leaves_the_timer_as_it_was(self) -> None:
        from modules.scheduler import Scheduler

        self._add(when="in 5 minutes", text="tea")
        out = Scheduler.manage_reminders(self.sched, "edit", "tea", new_when="yesterday")
        self.assertIn("past", out)
        self.assertEqual(len(self.sched._sched.get_jobs()), 1)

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
        with mock.patch("helpers.memory.memory_db.all_reminders", return_value=[stored]):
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

        import helpers.memory.memory_db as db

        fresh_database(self.addCleanup)
        db.save_reminder({
            "id": "r1", "text": "pills", "when_str": "every day at 08:00", "trigger_type": "cron",
            "trigger_kwargs": {"hour": 8, "minute": 0}, "repeat": "daily", "every": 1,
            "due": "2026-12-02T08:00:00",
        })
        (row,) = db.all_reminders()
        self.assertEqual((row["repeat"], row["due"]), ("daily", "2026-12-02T08:00:00"))


class TestAddReminderConfirms(unittest.TestCase):
    def test_scheduling_an_action_needs_confirm_but_a_plain_timer_does_not(self) -> None:
        """_run_action fires straight from the scheduler thread with no agent
        turn and no model in the loop to ask — consent has to be given when
        the timer is set, or never at all."""
        import modules.scheduler  # noqa: F401  (registers add_reminder)
        from helpers.core.registry import ServiceRegistry

        declared = ServiceRegistry.get_job_confirms()["add_reminder"]
        self.assertTrue(declared({"when": "in 1 hour", "action_job": "power", "action_args": {"action": "shutdown"}}))
        self.assertFalse(declared({"when": "in 5 minutes", "text": "tea is ready"}))


class TestSleptThrough(unittest.TestCase):
    """The PC sleeps; the timer must still be told, and a yes must still work."""

    def setUp(self) -> None:
        _fired.clear()
        for name in ("save_reminder", "delete_reminder"):
            patcher = mock.patch(f"helpers.memory.memory_db.{name}")
            patcher.start()
            self.addCleanup(patcher.stop)
        notify = mock.patch("modules.scheduler.notify")
        self.notify = notify.start()
        self.addCleanup(notify.stop)
        self.sched = _bare_scheduler()
        self.addCleanup(self.sched._sched.shutdown, False)

    def _meta(self, late: timedelta, action: bool = False) -> dict:
        due = (datetime.now() - late).isoformat(timespec="seconds")
        job = {"job": "_fake_device", "args": {"target": "fan", "action": "on"}}
        meta = {
            "id": "abc", "text": "tea", "trigger_type": "date", "due": due,
            "trigger_kwargs": {"run_date": due}, "action": job if action else None,
        }
        self.sched._reminders["abc"] = meta
        return meta

    def test_nothing_is_thrown_away_for_being_late(self) -> None:
        from modules.scheduler import Scheduler

        with mock.patch.object(Scheduler, "_load_and_restore"):
            scheduler = Scheduler()
        self.addCleanup(scheduler._sched.shutdown, False)
        ran = []
        scheduler._sched.add_job(
            lambda: ran.append(1), "date", run_date=datetime.now() - timedelta(minutes=10))
        for _ in range(50):
            if ran:
                break
            time.sleep(0.05)
        self.assertEqual(ran, [1])

    def test_a_late_one_says_it_was_missed(self) -> None:
        self._meta(timedelta(minutes=10))
        self.sched._fire_reminder("abc", "tea")
        self.assertIn("missed", self.notify.call_args.args[0])
        self.assertNotIn("abc", self.sched._reminders)

    def test_a_stale_action_waits_for_a_yes_and_then_runs(self) -> None:
        from modules.scheduler import Scheduler

        self._meta(timedelta(hours=3), action=True)
        self.sched._fire_reminder("abc", "tea")
        self.assertEqual(_fired, [])
        self.assertIn("'abc'", self.notify.call_args.kwargs["context"])
        self.assertIn("waiting for your yes", Scheduler.manage_reminders(self.sched))

        out = Scheduler.manage_reminders(self.sched, "run", "abc")
        self.assertEqual((out, _fired), ("Turned on fan.", [("fan", "on")]))
        self.assertNotIn("abc", self.sched._reminders)

    def test_it_is_not_waited_on_for_ever(self) -> None:
        from modules.scheduler import Scheduler

        meta = self._meta(timedelta(hours=3), action=True)
        meta["missed"] = (datetime.now() - timedelta(hours=25)).isoformat()
        self.assertEqual(Scheduler.manage_reminders(self.sched), "Nothing scheduled.")
        self.assertEqual(self.sched._reminders, {})


class TestUndoingReminderChanges(unittest.TestCase):
    tearDown = TestReminders.tearDown
    _add = TestReminders._add

    def setUp(self) -> None:
        TestReminders.setUp(self)
        from helpers.safety import undo

        undo.reset()
        self.addCleanup(undo.reset)

    def _listing(self) -> str:
        from modules.scheduler import Scheduler

        return Scheduler.manage_reminders(self.sched)

    def test_cancel_all_and_an_edit_are_taken_back(self) -> None:
        from helpers.safety import undo
        from helpers.safety.turn_context import user_request
        from modules.scheduler import Scheduler

        self._add(when="in 5 minutes", text="tea")
        self._add(when="08:00", repeat="daily", text="pills")
        before = self._listing()

        with user_request("forget everything"):
            Scheduler.manage_reminders(self.sched, "cancel", "all")
            self.assertEqual(self._listing(), "Nothing scheduled.")
            self.assertIn("Undid", undo.undo())
        self.assertEqual(self._listing(), before)

        with user_request("make the tea later"):
            Scheduler.manage_reminders(self.sched, "edit", "tea", new_when="in 2 hours", new_text="coffee")
            self.assertIn("coffee", self._listing())
            undo.undo()
        self.assertEqual(self._listing(), before)

    def test_it_asks_only_where_undo_is_no_answer(self) -> None:
        from helpers.safety import turn_context
        from modules.scheduler import _reminder_needs_confirm as asks

        with turn_context.user_request("x"):
            self.assertFalse(asks({"action": "cancel", "id_or_text": "all"}))
            self.assertFalse(asks({"action": "edit", "new_when": "9am"}))
            self.assertTrue(asks({"action": "edit", "new_action_job": "power"}))
            turn_context.mark_untrusted_read()
            self.assertTrue(asks({"action": "cancel", "id_or_text": "all"}))
        with turn_context.unattended():
            self.assertTrue(asks({"action": "cancel", "id_or_text": "all"}))


class TestMissedReminders(unittest.TestCase):
    def test_a_missed_timer_still_runs_its_action(self) -> None:
        """A timer's action survives a restore, so one that came due while the PC slept
        still runs."""
        from modules.scheduler import Scheduler

        sched = Scheduler.__new__(Scheduler)
        sched._reminders = {}
        due = datetime.now() - timedelta(minutes=5)
        meta = {
            "id": "abc",
            "text": "lights off",
            "trigger_type": "date",
            "action": {"job": "control_home_device", "args": {"target": "lamp"}},
        }

        # modules.scheduler holds its own reference: patching helpers.automation.notify
        # let every test run write "lights off" into the real bell and history.
        with mock.patch.object(Scheduler, "_run_action") as run_action, \
                mock.patch("modules.scheduler.notify"), \
                mock.patch("helpers.memory.memory_db.delete_reminder"):
            sched._fire_missed_reminder(meta, due)

        run_action.assert_called_once_with(meta["action"])

    def test_a_long_stale_action_asks_instead_of_acting(self) -> None:
        """Running "lights off" ten hours late is a surprise, not a service."""
        from modules.scheduler import Scheduler

        sched = Scheduler.__new__(Scheduler)
        sched._reminders = {}
        due = datetime.now() - timedelta(hours=10)
        meta = {
            "id": "abc",
            "text": "lights off",
            "trigger_type": "date",
            "action": {"job": "control_home_device", "args": {}},
        }

        with mock.patch.object(Scheduler, "_run_action") as run_action, \
                mock.patch("modules.scheduler.notify") as notify, \
                mock.patch("helpers.memory.memory_db.save_reminder"), \
                mock.patch("helpers.memory.memory_db.delete_reminder"):
            sched._fire_missed_reminder(meta, due)

        run_action.assert_not_called()
        self.assertIn("Want me to do it now?", notify.call_args.args[0])


class TestShortMonths(unittest.TestCase):
    def _dates(self, kw: dict, count: int) -> list:
        from modules.scheduler import _cron_trigger

        trigger = _cron_trigger(kw)
        now = datetime(2027, 1, 1).astimezone()
        previous, found = None, []
        for _ in range(count):
            previous = trigger.get_next_fire_time(previous, previous + timedelta(seconds=1) if previous else now)
            found.append((previous.month, previous.day))
        return found

    def test_a_day_a_month_lacks_falls_on_its_last_day(self) -> None:
        self.assertEqual(self._dates({"day": 31, "hour": 9, "minute": 0}, 4), [(1, 31), (2, 28), (3, 31), (4, 30)])

        self.assertEqual(self._dates({"day": 30, "hour": 9, "minute": 0}, 4), [(1, 30), (2, 28), (3, 30), (4, 30)])

        self.assertEqual(self._dates({"month": 2, "day": 29, "hour": 9, "minute": 0}, 2), [(2, 28), (2, 29)])


class TestRestartingAndEditing(unittest.TestCase):
    def setUp(self) -> None:
        fresh_database(self.addCleanup)
        from modules.scheduler import Scheduler

        patched = mock.patch("modules.scheduler.notify")
        patched.start()
        self.addCleanup(patched.stop)
        self.Scheduler = Scheduler

    def _start(self):
        scheduler = self.Scheduler()
        self.addCleanup(lambda: scheduler._sched.running and scheduler._sched.shutdown(False))
        return scheduler

    def test_an_interval_keeps_its_count_over_a_restart(self) -> None:
        first = self._start()
        first._schedule("aaaa", "", "hours", "", 5, "stretch", None)
        due = first._sched.get_job("aaaa").next_run_time
        first._sched.shutdown(False)
        self.assertEqual(self._start()._sched.get_job("aaaa").next_run_time, due)

    def test_a_monthly_one_can_be_set_and_restored(self) -> None:
        first = self._start()
        meta, shown = first._schedule("bbbb", "the 30th at 9am", "monthly", "", 1, "rent", None)
        self.assertIsNotNone(meta, shown)
        self.assertIn("due", meta)
        first._sched.shutdown(False)
        self.assertIsNotNone(self._start()._sched.get_job("bbbb"))

    def test_an_edit_that_matches_two_asks_which(self) -> None:
        scheduler = self._start()
        for reminder_id, text in (("cccc", "pasta for Ann"), ("dddd", "pasta for Bob")):
            scheduler._schedule(reminder_id, "in 2 hours", "", "", 1, text, None)
        out = scheduler._edit_reminder("pasta", new_text="rice")
        self.assertIn("Which one?", out)
        self.assertIn("cccc", out)
        self.assertEqual({m["text"] for m in scheduler._reminders.values()}, {"pasta for Ann", "pasta for Bob"})
