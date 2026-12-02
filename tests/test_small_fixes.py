"""Small things that were quietly wrong: a list item split at a comma, a song
played as the album of the same name."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class TestListItems(unittest.TestCase):

    def test_a_comma_in_a_sentence_is_not_a_second_item(self) -> None:
        from modules.notes import _items

        self.assertEqual(_items("call Anna, ask about dinner"), ["call Anna, ask about dinner"])
        self.assertEqual(_items("buy two pints of milk, eggs"), ["buy two pints of milk, eggs"])


class TestSpotifyPrefersTheSong(unittest.TestCase):
    def _search(self, content_type: str = ""):
        from modules.spotify import Spotify

        data = {
            "tracks": {"items": [{"uri": "spotify:track:1", "name": "Thriller", "artists": [{"name": "MJ"}]}]},
            "albums": {"items": [{"uri": "spotify:album:1", "name": "Thriller", "artists": [{"name": "MJ"}]}]},
            "artists": {"items": []},
        }
        spotify = Spotify.__new__(Spotify)
        spotify._make_spotify_request = lambda method, url: mock.Mock(json=lambda: data, url=url)
        # retry_on_unauthorized wraps _search; call what is under it.
        return Spotify._search.__wrapped__(spotify, "Thriller", "", content_type)

    def test_play_a_title_starts_the_track_not_the_album_of_that_name(self) -> None:
        self.assertEqual(self._search()["type"], "tracks")

if __name__ == "__main__":
    unittest.main()
