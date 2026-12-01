"""Small things that were quietly wrong: a list item split at a comma, a song
played as the album of the same name, a big file called a scan, two people with
one name treated as one."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class TestListItems(unittest.TestCase):
    def test_a_plain_list_splits_at_commas_or_semicolons(self) -> None:
        from modules.notes import _items

        self.assertEqual(_items("milk, eggs, bread"), ["milk", "eggs", "bread"])
        self.assertEqual(_items("milk; two pints of oat milk; bread"), ["milk", "two pints of oat milk", "bread"])
        self.assertEqual(_items("milk\neggs"), ["milk", "eggs"])

    def test_a_comma_in_a_sentence_is_not_a_second_item(self) -> None:
        from modules.notes import _items

        self.assertEqual(_items("call Anna, ask about dinner"), ["call Anna, ask about dinner"])
        self.assertEqual(_items("buy two pints of milk, eggs"), ["buy two pints of milk, eggs"])

    def test_nothing_is_nothing(self) -> None:
        from modules.notes import _items

        self.assertEqual(_items(" ;  \n "), [])
        self.assertEqual(_items(" , , "), [])
        self.assertEqual(_items(""), [])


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

    def test_an_album_is_still_found_when_it_is_asked_for(self) -> None:
        self.assertEqual(self._search("album")["type"], "albums")


class TestBigDriveFiles(unittest.TestCase):
    def test_a_file_over_the_limit_is_called_too_big_not_a_scan(self) -> None:
        from helpers.files_core import MAX_DOWNLOAD_BYTES, FileInfo, FilesCore

        core = FilesCore(mock.Mock(), "drive")
        big = FileInfo(id="1", name="video.mp4", mime="video/mp4", size=MAX_DOWNLOAD_BYTES + 1)
        with mock.patch.object(core, "_find_one", return_value=(big, "")):
            out = core._read("video.mp4", "", 0, "")
        self.assertIn("too big", out)
        self.assertNotIn("scan", out)


class TestTwoPeopleOneName(unittest.TestCase):
    def test_a_number_is_not_put_on_whichever_anna_came_first(self) -> None:
        from modules.contacts import Contacts

        service = mock.MagicMock()
        service.people().searchContacts().execute.return_value = {"results": [
            {"person": {"resourceName": "people/1", "names": [{"displayName": "Anna Nowak"}]}},
            {"person": {"resourceName": "people/2", "names": [{"displayName": "Anna Nowak"}]}},
        ]}
        with mock.patch("helpers.google_auth.service", return_value=service), \
                mock.patch("helpers.config.Config.get", return_value=True):
            out = Contacts.__new__(Contacts)._add_number("Anna Nowak", "+48 600 100 200", "mobile", "")
        self.assertIn("2 contacts called Anna Nowak", out)
        service.people().updateContact.assert_not_called()


if __name__ == "__main__":
    unittest.main()
