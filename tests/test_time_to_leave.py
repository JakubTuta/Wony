"""The "time to leave" watcher, with a made-up calendar, route and clock."""
import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_NOON = datetime(2026, 3, 2, 12, 0, tzinfo=timezone.utc)


class TestTimeToLeave(unittest.TestCase):
    def setUp(self) -> None:
        from helpers.automation import triggers
        from helpers.core.config import Config
        from helpers.memory import memory_db
        from modules.maps import Trip

        Config.load(os.path.join(_REPO_ROOT, "config.example.yaml"))
        memory_db.wipe_all()
        self.addCleanup(memory_db.wipe_all)
        triggers._travel.clear()
        triggers._leave_seen._pending = []
        self.triggers = triggers
        self.now = _NOON
        self.minutes = 30
        self.looked_up = []
        self.event = {"id": "1", "title": "Dentist", "location": "Main Street 5",
                      "start": (_NOON + timedelta(hours=2)).isoformat()}

        def travel(destination: str) -> Trip:
            self.looked_up.append(destination)
            return Trip(self.minutes * 60, "by car", False)

        for patch in (
            mock.patch("helpers.core.timeutil.now_local", lambda: self.now),
            mock.patch("helpers.providers.calendar_core.services", return_value=[object()]),
            mock.patch("helpers.providers.calendar_core.agenda_all", lambda days=2: {"events": [self.event]}),
            mock.patch("modules.maps.travel_time", travel),
            mock.patch.object(triggers, "_module_on", return_value=True),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def at(self, hour: int, minute: int):
        self.now = _NOON.replace(hour=hour, minute=minute)
        return self.triggers._leave_time()

    def test_it_speaks_ten_minutes_before_it_is_time_and_once(self) -> None:
        # At 14:00, half an hour away: out of the door by 13:30.
        self.assertIsNone(self.at(12, 0))
        self.assertIsNone(self.at(13, 10))
        said = self.at(13, 22)
        self.assertIn("leave by 13:30", said)
        self.assertIn("Dentist", said)
        self.triggers._leave_seen.commit()
        self.assertIsNone(self.at(13, 27))

    def test_the_route_is_looked_up_once_and_rechecked_once(self) -> None:
        for minute in (0, 5, 10):
            self.at(12, minute)
        self.assertEqual(len(self.looked_up), 1)
        self.minutes = 50  # traffic
        said = self.at(13, 16)
        self.assertIn("about 50 minutes", said)
        self.at(13, 18)
        self.assertEqual(len(self.looked_up), 2)

    def test_too_late_is_said_so(self) -> None:
        self.assertIn("you'll be late", self.at(13, 45))

    def test_online_and_far_fetched_places_are_left_alone(self) -> None:
        self.event["location"] = "https://teams.microsoft.com/l/meetup"
        self.assertIsNone(self.at(13, 45))
        self.assertEqual(self.looked_up, [])
        self.event["location"] = "Room 12"
        self.minutes = 600  # the map found a "Room 12" across the continent
        self.assertIsNone(self.at(13, 45))


class TestTravelTime(unittest.TestCase):
    def setUp(self) -> None:
        from helpers.core.config import Config

        Config.load(os.path.join(_REPO_ROOT, "config.example.yaml"))

    def test_without_google_the_open_map_answers(self) -> None:
        from helpers.info.location import Place
        from modules import maps

        with mock.patch("helpers.info.location.here", return_value=Place(1.0, 2.0, "", "windows")), \
                mock.patch.object(maps, "_google_key", return_value=""), \
                mock.patch.object(maps, "_osm_point", return_value=(1.1, 2.1)), \
                mock.patch("helpers.info.osm.route", return_value={"seconds": 900, "meters": 8000}):
            trip = maps.travel_time("Main Street 5")
        self.assertEqual((trip.seconds, trip.rough), (900.0, False))
