"""Spotify volume: the device it targets, and whether the change actually landed.

These all failed silently before — the job returned "Volume set to 70%" while
the write went to a device nobody was listening to, or to one that ignores
volume entirely. Nothing but a test notices that.

Run directly: python tests/test_spotify_volume.py
"""
import os
import sys
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _REPO_ROOT)


def _device(device_id="live-device", volume=50, name="Laptop", supports_volume=True):
    return {
        "id": device_id,
        "name": name,
        "volume_percent": volume,
        "supports_volume": supports_volume,
    }


class TestSpotifyVolume(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from helpers.decorators import set_agent_active

        # Same switch the agent loop uses: stops capture_response echoing every
        # job's return value into the test output.
        set_agent_active(True)

    @classmethod
    def tearDownClass(cls) -> None:
        from helpers.decorators import set_agent_active

        set_agent_active(False)

    def setUp(self) -> None:
        from modules.spotify import Spotify

        # __new__, not __init__: the constructor runs OAuth, and none of the
        # volume logic touches anything it sets up.
        self.spotify = Spotify.__new__(Spotify)
        self.spotify._VOLUME_CONFIRM_DELAY = 0  # no real sleeping in tests
        self.writes: list = []
        self.device = _device()

        self.spotify._get_playback_state = lambda: {"device": dict(self.device)}

        def _write(method, url, **kwargs):
            self.writes.append((method, url))
            # Spotify applies the write; later state reads see the new level.
            if "volume_percent=" in url:
                value = url.split("volume_percent=")[1].split("&")[0]
                self.device["volume_percent"] = int(value)
            return None

        self.spotify._make_spotify_request = _write

    # ── the device the write goes to ────────────────────────────────────

    def test_relative_change_targets_the_playing_device_not_the_chosen_one(self):
        """The regression: reading one device's level and writing it to another
        (the one music starts on) is a 204, and nothing gets louder."""
        self.spotify._pick_device = lambda devices: {"id": "chosen-but-silent"}

        self.spotify.set_volume(direction="up")

        self.assertEqual(len(self.writes), 1)
        _method, url = self.writes[0]
        self.assertIn("device_id=live-device", url)
        self.assertNotIn("chosen-but-silent", url)
        self.assertIn("volume_percent=60", url)

    # ── writes that do not land ─────────────────────────────────────────

    def test_device_that_ignores_volume_is_reported_not_claimed_as_done(self):
        self.device = _device(name="Kitchen speaker", supports_volume=False)

        result = self.spotify.set_volume(level=80)

        self.assertEqual(self.writes, [])
        self.assertIn("Kitchen speaker", result)
        self.assertIn("does not accept volume changes", result)

    def test_volume_that_does_not_move_is_an_error_not_a_success(self):
        self.spotify._make_spotify_request = lambda method, url, **kw: self.writes.append(
            (method, url)
        )  # Spotify accepts the write and ignores it

        result = self.spotify.set_volume(level=80)

        self.assertIn("would not change the volume", result)
        self.assertIn("still at 50%", result)

    def test_nothing_playing_says_so(self):
        self.spotify._get_playback_state = lambda: None

        result = self.spotify.set_volume(level=40)

        self.assertEqual(self.writes, [])
        self.assertIn("Nothing is playing", result)

    # ── reporting the current volume ────────────────────────────────────

    def test_get_is_spoken_even_though_the_job_is_muted(self):
        """set_volume is mute=True because a volume change is audible on its own.
        A reported number is not — the turn must not count as a quiet success."""
        from helpers.decorators import (
            begin_tool_outcomes,
            turn_is_quiet_success,
            turn_wants_one_message,
        )

        begin_tool_outcomes()
        self.spotify.set_volume(direction="get")
        self.assertFalse(turn_is_quiet_success())
        self.assertFalse(turn_wants_one_message())

        begin_tool_outcomes()
        self.spotify.set_volume(level=40)
        self.assertTrue(turn_is_quiet_success())
        self.assertTrue(turn_wants_one_message())

    def test_get_reports_the_live_volume_without_writing(self):
        self.device["volume_percent"] = 63

        result = self.spotify.set_volume(direction="get")

        self.assertEqual(self.writes, [])
        self.assertEqual(result, "Spotify volume is 63% on Laptop.")


class TestSpotifyNetworkErrors(unittest.TestCase):
    """A dropped connection reached the screen, and the speaker, as the library's
    own "HTTPSConnectionPool(host='api.spotify.com'...): Read timed out"."""

    def _request_that_raises(self, error: Exception) -> Exception:
        from unittest import mock

        from modules.spotify import Spotify

        spotify = Spotify.__new__(Spotify)
        with mock.patch.object(Spotify, "_get_auth_headers", return_value={}), \
                mock.patch("modules.spotify.net.get", side_effect=error):
            with self.assertRaises(Exception) as ctx:
                spotify._make_spotify_request("get", "https://api.spotify.com/v1/me")
        return ctx.exception

    def test_a_timeout_says_spotify_did_not_answer(self) -> None:
        import requests

        error = self._request_that_raises(requests.exceptions.ReadTimeout("Read timed out."))
        self.assertIn("didn't respond in time", str(error))
        self.assertNotIn("HTTPSConnectionPool", str(error))


if __name__ == "__main__":
    unittest.main(verbosity=2)
