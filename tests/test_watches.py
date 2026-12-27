"""Watches, quiet hours and snooze, with made-up readings and a clock of our own."""
import os
import time
import unittest
from datetime import datetime, timedelta
from unittest import mock
from tests import pc_only
from tests import panel_only  # noqa: E402

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _drive(free_gb: float, mount: str = "/") -> dict:
    return {"mount": mount, "free_gb": free_gb, "total_gb": 64.0, "free_percent": round(free_gb / 64 * 100)}


class _Case(unittest.TestCase):
    def setUp(self) -> None:
        from helpers import memory_db, triggers, watches
        from helpers.config import Config

        Config.load(os.path.join(_REPO_ROOT, "config.example.yaml"))
        memory_db.wipe_all()
        watches._pending.clear()
        for seen in (triggers._last_polled, triggers._last_fired, triggers._last_fact):
            seen.clear()
        self.addCleanup(memory_db.wipe_all)
        self.watches = watches
        self.triggers = triggers


@pc_only
class TestBecomingTrue(_Case):
    def setUp(self) -> None:
        super().setUp()
        self.battery = {"percent": 80, "plugged_in": False}
        patch = mock.patch("modules.system.battery", lambda: self.battery)
        patch.start()
        self.addCleanup(patch.stop)

    def look(self, percent: int, watch: dict, now: datetime = None):
        self.battery["percent"] = percent
        return self.watches.poll(watch["id"], now)

    def test_a_one_off_is_told_once_and_then_gone(self) -> None:
        watch, already = self.watches.add("battery", value="20")
        self.assertEqual(already, "")
        self.assertIsNone(self.look(50, watch))
        self.assertEqual(self.look(15, watch), "The battery is at 15%.")
        self.watches.delivered(watch["id"])
        self.assertEqual(self.watches.all_watches(), [])

    def test_news_that_did_not_get_out_is_offered_again(self) -> None:
        watch, _ = self.watches.add("battery", value="20")
        self.assertTrue(self.look(15, watch))
        self.assertTrue(self.look(14, watch))
        self.assertEqual(len(self.watches.all_watches()), 1)

    def test_a_repeating_one_speaks_each_time_it_becomes_true(self) -> None:
        watch, _ = self.watches.add("battery", value="20%", repeat=True)
        self.assertTrue(self.look(15, watch))
        self.watches.delivered(watch["id"])
        self.assertIsNone(self.look(14, watch))  # still true
        self.assertIsNone(self.look(90, watch))  # over
        self.assertTrue(self.look(10, watch))

    def test_it_can_wait_until_the_condition_has_held(self) -> None:
        watch, _ = self.watches.add("battery", value="20", for_minutes=10)
        start = datetime.now()
        self.assertIsNone(self.look(15, watch, start))
        self.assertIsNone(self.look(15, watch, start + timedelta(minutes=5)))
        self.assertIsNone(self.look(50, watch, start + timedelta(minutes=8)))  # count starts again
        self.assertIsNone(self.look(15, watch, start + timedelta(minutes=9)))
        self.assertIsNone(self.look(15, watch, start + timedelta(minutes=15)))
        self.assertTrue(self.look(15, watch, start + timedelta(minutes=19)))

    def test_already_true_is_answered_at_once_and_not_announced(self) -> None:
        self.battery["percent"] = 10
        watch, already = self.watches.add("battery", value="20")
        self.assertIn("10%", already)
        self.assertIsNone(self.look(10, watch))
        self.look(60, watch)
        self.assertTrue(self.look(10, watch))

    def test_a_watch_removed_during_a_look_stays_removed(self) -> None:
        watch, _ = self.watches.add("battery", value="20")

        def gone_while_reading():
            self.watches.remove(watch["id"])
            return {"percent": 10, "plugged_in": False}

        with mock.patch("modules.system.battery", gone_while_reading):
            self.watches.poll(watch["id"])
        self.assertEqual(self.watches.all_watches(), [])


class TestOtherReadings(_Case):
    def test_a_forecast_watch_ends_with_its_day(self) -> None:
        today = datetime.now().date()
        days = [{"date": (today + timedelta(days=n)).isoformat(), "rain": 0} for n in range(3)]
        forecast = {"error": "", "days": days, "today": today.isoformat(), "city": "Here"}
        with mock.patch("helpers.weather.forecast", lambda *a: forecast):
            watch, _ = self.watches.add("rain", target="tomorrow")
            self.assertIn("tomorrow", self.watches.describe(watch))
            days[1]["rain"] = 80
            self.assertEqual(self.watches.poll(watch["id"]), "Rain is likely tomorrow: a 80% chance in Here.")
            forecast["today"] = (today + timedelta(days=2)).isoformat()
            self.assertIsNone(self.watches.poll(watch["id"]))
        self.assertEqual(self.watches.all_watches(), [])

    @pc_only
    def test_a_page_that_changes(self) -> None:
        page = ["Tickets are not on sale yet. " * 20]
        with mock.patch("modules.web._static_text", lambda url: page[0]), \
                mock.patch("helpers.net.is_public_url", return_value=True), \
                mock.patch("helpers.config.Config.is_module_enabled", return_value=True):
            watch, _ = self.watches.add("web_page", target="shop.example/tickets")
            self.assertIsNone(self.watches.poll(watch["id"]))
            page[0] = "Tickets are on sale now. " * 20
            self.assertIn("https://shop.example/tickets", self.watches.poll(watch["id"]))

    def test_a_page_on_the_local_network_is_refused(self) -> None:
        with mock.patch("helpers.config.Config.is_module_enabled", return_value=True):
            with self.assertRaises(self.watches.Problem):
                self.watches.add("web_page", target="http://192.168.0.1/admin")

    @panel_only
    def test_the_small_boot_partition_does_not_answer_for_the_card(self) -> None:
        drives = [_drive(0.3, "/boot/firmware"), _drive(40, "/")]
        with mock.patch("modules.system.disks", lambda: drives):
            watch, already = self.watches.add("disk_space", value="5")
            self.assertEqual(already, "")
            self.assertIsNone(self.watches.poll(watch["id"]))
            _, already = self.watches.add("disk_space", target="/boot/firmware", value="5")
            self.assertIn("0.3 GB free on /boot/firmware", already)


@pc_only
class TestTheLoop(_Case):
    def setUp(self) -> None:
        super().setUp()
        self.battery = {"percent": 80, "plugged_in": False}
        self.said = []
        for patch in (
            mock.patch("modules.system.battery", lambda: self.battery),
            mock.patch("helpers.notify.notify", lambda text, **kw: self.said.append(text)),
            mock.patch("helpers.jobs.BackgroundJobs.start", return_value=True),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def tick(self) -> None:
        self.triggers._last_polled.clear()  # every watch is due again
        self.triggers._tick()

    def test_a_watch_runs_with_speaking_up_switched_off(self) -> None:
        self.assertFalse(self.triggers.start())
        self.watches.add("battery", value="20")
        self.assertTrue(self.triggers.start())
        self.battery["percent"] = 10
        self.tick()
        self.assertEqual(self.said, ["The battery is at 10%."])
        self.assertEqual(self.watches.all_watches(), [])

    def test_it_waits_for_a_conversation_to_finish_but_not_for_the_gap(self) -> None:
        from helpers.decorators import agent_lock

        self.watches.add("battery", value="20")
        self.battery["percent"] = 10
        with mock.patch.object(self.triggers, "_last_any_fire", time.time()):
            with agent_lock:
                self.tick()
            self.assertEqual(self.said, [])
            self.tick()
        self.assertEqual(len(self.said), 1)


class TestTheJob(_Case):
    @pc_only
    def test_add_list_remove_and_undo(self) -> None:
        from helpers import undo
        from modules.status import watch_for

        battery = {"percent": 80, "plugged_in": False}
        undo.reset()
        with mock.patch("modules.system.battery", lambda: battery), \
                mock.patch("helpers.turn_context.user_present", return_value=True), \
                mock.patch("helpers.jobs.BackgroundJobs.start", return_value=True):
            self.assertIn("battery drops below 20%", watch_for(action="add", kind="battery"))
            self.assertIn("battery drops below 20%", watch_for())
            self.assertIn("Stopped watching", watch_for(action="remove", id_or_text="battery"))
            self.assertIn("not watching", watch_for())
            self.assertEqual(undo.undo(), "Undid: removing the watch for the battery drops below 20%.")
            self.assertEqual(len(self.watches.all_watches()), 1)

    def test_adding_after_reading_outside_text_asks_first(self) -> None:
        from modules.status import _watch_needs_confirm

        with mock.patch("helpers.turn_context.untrusted_read", return_value=True):
            self.assertTrue(_watch_needs_confirm({"action": "add", "kind": "battery"}))
            self.assertFalse(_watch_needs_confirm({"action": "list"}))

    def test_the_panel_lists_them(self) -> None:
        from helpers import panels

        with mock.patch("modules.system.disks", lambda: [_drive(80)]):
            watch, _ = self.watches.add("disk_space", value="20")
        self.assertEqual(panels.panel("watches"), {"watches": [{"id": watch["id"], "text": "free space drops below 20 GB"}]})

    def test_a_page_the_user_did_not_name_asks_first(self) -> None:
        from helpers import turn_context
        from modules.status import _watch_needs_confirm

        with turn_context.user_request("tell me when shop.example changes"):
            self.assertFalse(_watch_needs_confirm({"action": "add", "kind": "web_page", "target": "shop.example"}))
            self.assertTrue(_watch_needs_confirm({"action": "add", "kind": "web_page", "target": "evil.example/?x=1"}))


class TestQuietHours(_Case):
    def test_a_range_may_run_past_midnight(self) -> None:
        from helpers import quiet

        def at(hour: int, hours: str = "22:00-07:00") -> bool:
            return quiet.within(hours, datetime(2026, 1, 1, hour, 30).time())

        self.assertTrue(at(23))
        self.assertTrue(at(3))
        self.assertFalse(at(7))
        self.assertFalse(at(12))
        self.assertTrue(at(13, "13-14"))
        self.assertFalse(at(12, ""))

    def test_nonsense_is_refused(self) -> None:
        from helpers import settings

        with self.assertRaises(settings.SettingsError):
            settings.apply({"assistant.quiet.hours": "night time"})

    def test_only_what_the_user_set_makes_a_sound(self) -> None:
        from helpers.notify import notify

        with mock.patch("helpers.quiet.now", return_value=True), \
                mock.patch("helpers.audio.Audio.notify") as spoken, \
                mock.patch("helpers.events.emit_notification") as sent:
            notify("New mail.", kind="alert")
            spoken.assert_not_called()
            self.assertTrue(sent.call_args[0][0]["silent"])
            notify("Reminder: bins", kind="reminder")
            spoken.assert_called_once_with("Reminder: bins")
            self.assertNotIn("silent", sent.call_args[0][0])

    def test_only_what_the_user_set_rings_the_phone(self) -> None:
        from helpers.notify import notify

        with mock.patch("helpers.quiet.now", return_value=True), \
                mock.patch("helpers.events.emit_notification") as sent:
            notify("New mail.", kind="alert")
            self.assertTrue(sent.call_args[0][0]["silent"])
            notify("Reminder: bins", kind="reminder")
            self.assertNotIn("silent", sent.call_args[0][0])


class TestAboutMe(_Case):
    def test_a_fact_is_listed_corrected_and_forgotten_by_its_key(self) -> None:
        from helpers import panels
        from helpers.profile import Profile
        from modules.ai import AI

        Profile.set("boss", "Their boss is Ann.", source="auto")

        def listed() -> dict:
            return {f["key"]: f for f in panels.panel("facts")["facts"]}

        self.assertTrue(listed()["boss"]["auto"])
        AI.remember(action="save", topic="boss", fact="Their boss is Bob.")
        self.assertEqual((listed()["boss"]["value"], listed()["boss"]["auto"]), ("Their boss is Bob.", False))
        AI.remember(action="forget", topic="boss")
        self.assertNotIn("boss", listed())


class TestSnooze(_Case):
    def setUp(self) -> None:
        super().setUp()
        from modules.scheduler import Scheduler

        self.scheduler = Scheduler()
        self.addCleanup(self.scheduler._sched.shutdown, wait=False)

    def test_the_last_reminder_is_set_again(self) -> None:
        from helpers import memory_db

        memory_db.insert_notification("Reminder: call the bank", "reminder", "scheduler")
        memory_db.insert_notification("New mail.", "alert", "trigger:new_email")
        self.assertIn("call the bank", self.scheduler.manage_reminders(action="snooze"))
        (meta,) = self.scheduler._reminders.values()
        self.assertEqual(meta["text"], "call the bank")
        self.assertEqual(
            [n["text"] for n in memory_db.all_notifications()], ["New mail."],
        )

    def test_nothing_to_snooze(self) -> None:
        self.assertIn("No reminder", self.scheduler.manage_reminders(action="snooze"))


class TestPages(unittest.TestCase):
    class _Response:
        def __init__(self, body: str = "", location: str = "", charset: bool = True) -> None:
            self.is_redirect = bool(location)
            self.headers = {"content-type": "text/html" + ("; charset=utf-8" if charset else "")}
            if location:
                self.headers["location"] = location
            self.encoding = "utf-8" if charset else "ISO-8859-1"
            self._body = body.encode("utf-8")

        def raise_for_status(self) -> None:
            pass

        def iter_content(self, size: int):
            yield self._body

        def close(self) -> None:
            pass

    def test_only_the_words_of_the_page_are_read(self) -> None:
        from helpers import pages

        body = ("<html><head><style>p{}</style><script>var a = '<p>no</p>';</script></head>"
                "<body><nav>Menu</nav><p>Bilety: Łódź &amp; Gdańsk</p><footer>Cookies</footer></body></html>")
        with mock.patch("helpers.net.is_public_url", return_value=True), \
                mock.patch("helpers.net.get", return_value=self._Response(body, charset=False)):
            self.assertEqual(pages.static_text("https://shop.example/"), "Bilety: Łódź & Gdańsk")

    def test_a_redirect_into_the_home_network_is_not_followed(self) -> None:
        from helpers import pages

        public = lambda url: "192.168." not in url
        with mock.patch("helpers.net.is_public_url", side_effect=public), \
                mock.patch("helpers.net.get",
                           return_value=self._Response(location="http://192.168.0.1/admin")) as got:
            with self.assertRaises(ValueError):
                pages.static_text("https://shop.example/")
        self.assertEqual(got.call_count, 1)
        self.assertFalse(got.call_args.kwargs["allow_redirects"])

    def test_addresses_at_home_are_not_public(self) -> None:
        from helpers.net import is_public_url

        for url in ("http://localhost:8111/api/invoke", "http://homeassistant.local:8123",
                    "http://192.168.0.1/", "file:///etc/passwd"):
            with self.subTest(url=url):
                self.assertFalse(is_public_url(url))
