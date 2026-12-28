"""Deep sleep: the state machine, not the hardware.

The display backends can only be tested on the device they are for, so every
test here stubs them out. What is worth guarding is everything around them —
that a bad wake time never leaves the panel dark, that waking is idempotent
because the screen calls it on any touch, and that a scheduled wake actually
arrives.
"""
import datetime
import threading
import time
import unittest
from unittest import mock


class _FakePanel:
    """Stands in for helpers.panel.display, and records what it was asked to do."""

    def __init__(self) -> None:
        self.calls: list = []
        self.lit = True

    def off(self):
        self.calls.append(False)
        self.lit = False
        return True, "fake"

    def on(self):
        self.calls.append(True)
        self.lit = True
        return True, "fake"


class TestWakeTimeParsing(unittest.TestCase):
    def setUp(self) -> None:
        from helpers.panel import lowpower

        self.lowpower = lowpower

    def test_blank_means_touch_and_durations_count_from_now(self) -> None:
        self.assertIsNone(self.lowpower.parse_wake_time(""))
        self.assertIsNone(self.lowpower.parse_wake_time("   "))

        from helpers.core.timeutil import now_local

        now = now_local()
        eight = self.lowpower.parse_wake_time("8h")
        ninety = self.lowpower.parse_wake_time("90m")
        assert eight is not None and ninety is not None
        self.assertAlmostEqual((eight - now).total_seconds(), 8 * 3600, delta=5)
        self.assertAlmostEqual((ninety - now).total_seconds(), 90 * 60, delta=5)

    def test_clock_time_is_always_in_the_future(self) -> None:
        """'sleep at 23:00, wake at 07:00' must not resolve to this morning."""
        from helpers.core.timeutil import now_local

        now = now_local()
        for hour in range(24):
            with self.subTest(hour=hour):
                target = self.lowpower.parse_wake_time(f"{hour:02d}:30")
                assert target is not None
                self.assertGreater(target, now)
                self.assertEqual(target.hour, hour)
                self.assertEqual(target.minute, 30)
                self.assertLessEqual(target - now, datetime.timedelta(days=1))

    def test_nonsense_and_the_past_are_refused(self) -> None:
        for text in ("tomorrow-ish", "25:00", "07:99", "-3h"):
            with self.subTest(text=text):
                with self.assertRaises(self.lowpower.WakeTimeError):
                    self.lowpower.parse_wake_time(text)

        past = (datetime.datetime.now() - datetime.timedelta(hours=1)).isoformat()
        with self.assertRaises(self.lowpower.WakeTimeError):
            self.lowpower.parse_wake_time(past)


class TestSleepCycle(unittest.TestCase):
    def setUp(self) -> None:
        from helpers.core.cache import Cache
        from helpers.panel import display, lowpower

        self.lowpower = lowpower
        self.panel = _FakePanel()
        self._real = (display.off, display.on)
        display.off, display.on = self.panel.off, self.panel.on
        # enter() remembers the wake time it was given, and that is the user's
        # real cache file.
        self._saved = Cache.get_value(lowpower._LAST_WAKE_KEY, None)
        lowpower.reset_on_start()
        self.panel.calls.clear()

    def tearDown(self) -> None:
        from helpers.core.cache import Cache
        from helpers.panel import display

        self.lowpower.reset_on_start()
        display.off, display.on = self._real
        Cache.set_value(self.lowpower._LAST_WAKE_KEY, self._saved)

    def test_sleep_then_wake_and_waking_twice_is_harmless(self) -> None:
        self.lowpower.enter(wake_at="", reason="test")
        self.assertTrue(self.lowpower.is_asleep())
        self.assertFalse(self.panel.lit)
        self.assertIsNone(self.lowpower.status()["wake_at"])

        self.lowpower.wake(reason="test")
        self.assertFalse(self.lowpower.is_asleep())
        self.assertTrue(self.panel.lit)

        # The overlay posts /api/wake on any touch without checking first.
        self.lowpower.enter(reason="test")
        self.lowpower.wake(reason="test")
        before = len(self.panel.calls)
        self.lowpower.wake(reason="test")
        self.assertEqual(len(self.panel.calls), before)

    def test_a_bad_wake_time_leaves_the_screen_on(self) -> None:
        """The one failure that matters: dark, with no wake time and nobody
        expecting it."""
        with self.assertRaises(self.lowpower.WakeTimeError):
            self.lowpower.enter(wake_at="half past nine", reason="test")
        self.assertFalse(self.lowpower.is_asleep())
        self.assertTrue(self.panel.lit)
        self.assertEqual(self.panel.calls, [])

    def test_sleeping_again_re_arms_the_wake_time(self) -> None:
        self.lowpower.enter(wake_at="07:00", reason="test")
        first = self.lowpower.status()["wake_at"]
        self.lowpower.enter(wake_at="08:00", reason="test")
        second = self.lowpower.status()["wake_at"]
        self.assertNotEqual(first, second)
        self.assertIn("T08:00:00", second)
        self.assertTrue(self.lowpower.is_asleep())

    def test_the_scheduled_wake_arrives(self) -> None:
        woke = threading.Event()
        from helpers.core import events

        def listener(payload: dict) -> None:
            if payload.get("type") == "sleep" and not payload.get("asleep"):
                woke.set()

        events.subscribe(listener)
        try:
            # 0.6 seconds, expressed the way the parser takes it.
            self.lowpower.enter(wake_at="0.01m", reason="test")
            self.assertTrue(woke.wait(timeout=10), "the wake timer never fired")
        finally:
            events.unsubscribe(listener)

        self.assertFalse(self.lowpower.is_asleep())
        self.assertTrue(self.panel.lit)

    def test_only_a_touch_or_the_clock_can_wake_it(self) -> None:
        """Sleep is for not being disturbed. A message arriving overnight is
        recorded and waits until morning; it must not light the room up.

        Checked against the source rather than by raising a real notification,
        which would write to the database this test has no business touching.
        """
        import inspect

        from helpers.automation import notify
        from helpers.panel import lowpower

        self.assertFalse(hasattr(lowpower, "on_notification"))
        self.assertNotIn("lowpower", inspect.getsource(notify))

    def test_restart_turns_the_panel_back_on(self) -> None:
        """A crash mid-sleep leaves a dark panel and a process that has no idea."""
        self.lowpower.enter(reason="test")
        self.assertFalse(self.panel.lit)
        self.lowpower.reset_on_start()
        self.assertTrue(self.panel.lit)
        self.assertFalse(self.lowpower.is_asleep())


class TestLastWakeIsRemembered(unittest.TestCase):
    """The one persisted thing: last night's answer, so tonight is one tap."""

    def setUp(self) -> None:
        from helpers.core.cache import Cache
        from helpers.panel import display, lowpower

        self.lowpower = lowpower
        self.panel = _FakePanel()
        self._real = (display.off, display.on)
        display.off, display.on = self.panel.off, self.panel.on
        self._saved = Cache.get_value(lowpower._LAST_WAKE_KEY, None)
        lowpower.reset_on_start()

    def tearDown(self) -> None:
        from helpers.core.cache import Cache
        from helpers.panel import display

        self.lowpower.reset_on_start()
        display.off, display.on = self._real
        Cache.set_value(self.lowpower._LAST_WAKE_KEY, self._saved)

    def test_wake_on_touch_is_also_an_answer(self) -> None:
        """Empty is a choice — "until I touch it" — not an absence of one."""
        self.lowpower.enter(wake_at="", reason="test")
        self.assertEqual(self.lowpower.status()["last_wake"], "")

    def test_a_refused_time_is_not_remembered(self) -> None:
        """Storing it would hand the same error back tomorrow night."""
        self.lowpower.enter(wake_at="06:45", reason="test")
        self.lowpower.wake(reason="test")
        with self.assertRaises(self.lowpower.WakeTimeError):
            self.lowpower.enter(wake_at="quarter to seven", reason="test")
        self.assertEqual(self.lowpower.status()["last_wake"], "06:45")


class TestNothingIsConfigurable(unittest.TestCase):
    """Sleep has no settings on purpose: which command darkens a panel is a fact about
    the device."""

    def test_sleep_has_no_config_keys_or_settings(self) -> None:
        from helpers.core.config import Config

        self.assertIsNone(Config.get("kiosk.sleep", None))

        from helpers.core import settings

        keys = [field.key for _, fields in settings._all_sections() for field in fields]
        self.assertEqual([key for key in keys if "sleep" in key], [])


class TestPause(unittest.TestCase):
    def test_the_health_watcher_stops_and_comes_back(self) -> None:
        from helpers.system import health_watcher
        from helpers.system.assistant_controller import AssistantController

        controller = AssistantController(mock.Mock(), mock.Mock())
        with mock.patch("helpers.core.jobs.BackgroundJobs.suspend_all"), \
                mock.patch("helpers.core.jobs.BackgroundJobs.resume_suspended"):
            controller.start()
            self.assertFalse(health_watcher._stop_event.is_set())
            controller.stop()
            self.assertTrue(health_watcher._stop_event.is_set())
        self.assertFalse(health_watcher._thread.is_alive())


class TestMemoryModelUnloads(unittest.TestCase):
    def test_it_goes_when_idle_and_loads_again_when_asked(self) -> None:
        from helpers.memory import semantic

        engine = mock.Mock()
        with mock.patch.object(semantic, "_engine", engine), \
                mock.patch.object(semantic, "_last_used", time.monotonic()):
            semantic.unload_if_idle(60)
            self.assertIs(semantic._engine, engine)
            semantic._last_used -= 120
            semantic.unload_if_idle(60)
            self.assertIsNone(semantic._engine)

            with mock.patch.object(semantic, "is_available", return_value=True), \
                    mock.patch.object(semantic, "_get_engine", side_effect=lambda: None) as load:
                for _ in range(2):
                    semantic.warm()
                    deadline = time.monotonic() + 5
                    while semantic._warming.locked() and time.monotonic() < deadline:
                        time.sleep(0.01)
                self.assertEqual(load.call_count, 2)

    def test_the_minute_loop_asks_for_it_back(self) -> None:
        from helpers.memory import semantic
        from helpers.system import bootstrap

        with mock.patch.object(semantic, "unload_if_idle") as unload:
            bootstrap._unload_idle_models(15 * 60)
        unload.assert_called_once_with(15 * 60)
