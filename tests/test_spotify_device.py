"""Spotify device choice: where music goes, and that a change counts at once.

Before this the target was the first device Spotify listed as active, cached
for the whole session, so there was no way to say "the speaker", and a change
of mind needed a restart. Nothing but a test notices a command going to the
wrong device: the request still succeeds.

Run directly: python tests/test_spotify_device.py
"""
import os
import sys
import unittest
from unittest import mock

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _REPO_ROOT)


def _device(device_id, name, active=False):
    return {"id": device_id, "name": name, "is_active": active}


class TestSpotifyDevice(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from helpers.decorators import set_agent_active

        set_agent_active(True)

    @classmethod
    def tearDownClass(cls) -> None:
        from helpers.decorators import set_agent_active

        set_agent_active(False)

    def setUp(self) -> None:
        from modules.spotify import Spotify

        # __new__, not __init__: the constructor runs OAuth.
        self.spotify = Spotify.__new__(Spotify)
        self.devices = [
            _device("phone-id", "Pixel 8", active=True),
            _device("pc-id", "JAKUBS-PC"),
            _device("kitchen-id", "Kitchen speaker"),
        ]
        self.chosen = None
        self.requests: list = []

        self.spotify._devices = lambda: list(self.devices)
        self.spotify._make_spotify_request = lambda method, url, **kw: self.requests.append(
            (method, url)
        )

        for patcher in (
            mock.patch("modules.spotify.socket.gethostname", lambda: "Jakubs-PC"),
            mock.patch("modules.spotify.Config.get", lambda key, default=None: self.chosen),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _target(self):
        return self.spotify._pick_device(self.devices)

    # ── which device is picked ──────────────────────────────────────────

    def test_default_is_the_device_this_app_runs_on_even_when_another_is_playing(self):
        self.assertEqual(self._target()["id"], "pc-id")

    def test_a_chosen_device_beats_this_one(self):
        self.chosen = "Kitchen speaker"
        self.assertEqual(self._target()["id"], "kitchen-id")

    def test_a_chosen_device_that_is_closed_falls_back_instead_of_failing(self):
        self.chosen = "Bedroom speaker"
        self.assertEqual(self._target()["id"], "pc-id")

    def test_without_this_device_the_playing_one_is_used_and_then_any(self):
        self.devices = [_device("a", "Speaker"), _device("b", "Phone", active=True)]
        self.assertEqual(self._target()["id"], "b")

        self.devices = [_device("a", "Speaker"), _device("b", "Phone")]
        self.assertEqual(self._target()["id"], "a")

    def test_hostname_matches_a_device_name_that_spells_it_differently(self):
        self.devices = [_device("x", "Pixel"), _device("pi-id", "raspotify (jakubs-pc)")]
        self.assertEqual(self._target()["id"], "pi-id")

    def test_no_devices_means_no_target(self):
        self.assertIsNone(self.spotify._pick_device([]))

    # ── the pick is read every time ─────────────────────────────────────

    def test_a_changed_choice_applies_to_the_next_command(self):
        """The regression: the id was cached, so Settings changed nothing until
        Wony was restarted."""
        self.spotify._device_call("put", "https://api.spotify.com/v1/me/player/pause")
        self.chosen = "Kitchen speaker"
        self.spotify._device_call("put", "https://api.spotify.com/v1/me/player/pause")

        self.assertIn("device_id=pc-id", self.requests[0][1])
        self.assertIn("device_id=kitchen-id", self.requests[1][1])

    def test_no_device_says_how_to_get_one(self):
        self.devices = []
        with self.assertRaises(Exception) as caught:
            self.spotify._device_call("put", "https://api.spotify.com/v1/me/player/pause")
        self.assertIn("open Spotify", str(caught.exception))

    # ── choosing ────────────────────────────────────────────────────────

    def test_choosing_while_playing_moves_the_music_and_remembers_it(self):
        self.spotify._get_playback_state = lambda: {"is_playing": True}
        with mock.patch("helpers.settings.apply") as apply:
            said = self.spotify.choose_device("Kitchen speaker")

        apply.assert_called_once_with({"modules.spotify.device": "Kitchen speaker"})
        self.assertIn("Kitchen speaker", said)
        method, url = self.requests[0]
        self.assertEqual((method, url), ("put", "https://api.spotify.com/v1/me/player"))

    def test_choosing_while_paused_only_remembers_it(self):
        """Picking a device must not start music nobody asked for."""
        self.spotify._get_playback_state = lambda: {"is_playing": False}
        with mock.patch("helpers.settings.apply") as apply:
            self.spotify.choose_device("Kitchen speaker")

        apply.assert_called_once()
        self.assertEqual(self.requests, [])

    def test_a_device_that_is_not_listed_is_refused(self):
        with mock.patch("helpers.settings.apply") as apply:
            with self.assertRaises(Exception) as caught:
                self.spotify.choose_device("Bedroom speaker")

        apply.assert_not_called()
        self.assertIn("Bedroom speaker", str(caught.exception))

    def test_the_assistant_has_no_way_to_move_or_choose_a_device(self):
        """The choice is the user's. control_playback used to take a device name."""
        said = self.spotify.control_playback(action="transfer", value="kitchen")

        self.assertIn("Unknown action", said)
        self.assertEqual(self.requests, [])

    def test_the_panel_marks_where_music_will_go(self):
        rows = self.spotify.devices_snapshot()["devices"]
        self.assertEqual(
            [(r["name"], r["selected"]) for r in rows],
            [("Pixel 8", False), ("JAKUBS-PC", True), ("Kitchen speaker", False)],
        )


class TestChooseDeviceEndpoint(unittest.TestCase):
    def setUp(self) -> None:
        from fastapi.testclient import TestClient

        from helpers.web_app import build_app

        self.client = TestClient(build_app(), base_url="http://127.0.0.1:8123")

    def _with_service(self, service):
        return mock.patch(
            "helpers.registry.ServiceRegistry.get_service_instance", return_value=service
        )

    def test_the_pick_reaches_spotify_and_its_answer_comes_back(self):
        spotify = mock.Mock()
        spotify.choose_device.return_value = "Music plays on Kitchen speaker."
        with self._with_service(spotify):
            reply = self.client.post("/api/music/device", json={"name": "Kitchen speaker"})

        self.assertEqual(reply.status_code, 200)
        self.assertEqual(reply.json(), {"text": "Music plays on Kitchen speaker."})
        spotify.choose_device.assert_called_once_with("Kitchen speaker")

    def test_a_refusal_is_sent_back_for_the_screen_to_show(self):
        spotify = mock.Mock()
        spotify.choose_device.side_effect = Exception("Bedroom speaker is not open on Spotify right now.")
        with self._with_service(spotify):
            reply = self.client.post("/api/music/device", json={"name": "Bedroom speaker"})

        self.assertEqual(reply.status_code, 502)
        self.assertIn("not open", reply.json()["detail"])

    def test_spotify_not_running_is_said(self):
        with self._with_service(None):
            reply = self.client.post("/api/music/device", json={"name": "Anything"})

        self.assertEqual(reply.status_code, 503)


class TestSpotifyDeviceSetting(unittest.TestCase):
    def test_the_page_offers_this_device_and_every_open_one(self):
        from helpers import settings

        field = settings._field_by_key("modules.spotify.device")
        self.assertIsNotNone(field)
        with mock.patch.dict(
            settings._DYNAMIC_CHOICES, {field.key: lambda: ["Pixel 8", "JAKUBS-PC"]}
        ):
            self.assertEqual(
                settings._choices_for(field, None), ["This device", "Pixel 8", "JAKUBS-PC"]
            )
            self.assertIsNone(settings._coerce(field, "This device"))
            self.assertEqual(settings._coerce(field, "Pixel 8"), "Pixel 8")
            with self.assertRaises(settings.SettingsError):
                settings._coerce(field, "Not a device")

    def test_spotify_being_closed_leaves_the_page_working(self):
        from helpers import settings

        with mock.patch("helpers.registry.ServiceRegistry.get_service_instance", return_value=None):
            self.assertEqual(settings._spotify_devices(), [])

        broken = mock.Mock()
        broken.device_names.side_effect = Exception("offline")
        with mock.patch("helpers.registry.ServiceRegistry.get_service_instance", return_value=broken):
            self.assertEqual(settings._spotify_devices(), [])


if __name__ == "__main__":
    unittest.main()
