"""What is sent to Spotify: the endpoints it still has, and searches that find
the song the user named."""
import unittest
import urllib.parse
from unittest import mock


def _spotify(*answers):
    """A Spotify whose requests are recorded and answered in turn."""
    from modules.spotify import Spotify

    spotify = Spotify.__new__(Spotify)
    replies = [mock.Mock(**{"json.return_value": a}) for a in answers]
    spotify._make_spotify_request = mock.Mock(
        side_effect=replies if replies else lambda *a, **k: mock.Mock())
    return spotify


def _sent(spotify):
    return [(c.args[0], urllib.parse.unquote(c.args[1]), c.kwargs.get("json"))
            for c in spotify._make_spotify_request.call_args_list]


class TestEndpoints(unittest.TestCase):
    API = "https://api.spotify.com/v1"

    def test_likes_and_deleted_playlists_go_through_the_library(self) -> None:
        spotify = _spotify()
        spotify._library("delete", "spotify:playlist:9")
        self.assertEqual(_sent(spotify), [("delete", f"{self.API}/me/library?uris=spotify:playlist:9", None)])

    def test_playlist_songs_are_items(self) -> None:
        spotify = _spotify()
        playlist = {"id": "9", "name": "Run"}
        spotify._change_tracks(playlist, ["spotify:track:1"], "x", True)
        spotify._change_tracks(playlist, ["spotify:track:1"], "x", False)
        self.assertEqual(_sent(spotify), [
            ("post", f"{self.API}/playlists/9/items", {"uris": ["spotify:track:1"]}),
            ("delete", f"{self.API}/playlists/9/items", {"items": [{"uri": "spotify:track:1"}]}),
        ])

    def test_the_heart_asks_the_library_too_and_only_once_a_track(self) -> None:
        spotify = _spotify([True])
        self.assertEqual([spotify._is_liked("7"), spotify._is_liked("7")], [True, True])
        self.assertEqual(_sent(spotify), [("get", f"{self.API}/me/library/contains?uris=spotify:track:7", None)])


def _track(name: str, artist: str) -> dict:
    return {"uri": f"spotify:track:{name}", "name": name, "artists": [{"name": artist}]}


class TestSearch(unittest.TestCase):
    def _search(self, spotify, *args):
        from modules.spotify import Spotify

        return Spotify._search.__wrapped__(spotify, *args)

    def test_the_artist_narrows_the_search_and_need_not_be_exact(self) -> None:
        spotify = _spotify({"tracks": {"items": [_track("Help", "The Beatles")]}})
        found = self._search(spotify, "Help", "beatles", "track")
        self.assertEqual(found["artist"], "The Beatles")
        self.assertIn("track:Help artist:beatles", _sent(spotify)[0][1])

    def test_plain_words_are_tried_when_the_narrow_search_finds_nothing(self) -> None:
        spotify = _spotify({"tracks": {"items": []}}, {"tracks": {"items": [_track("Halo", "Beyoncé")]}})
        self.assertEqual(self._search(spotify, "Halo", "Beyonce", "track")["name"], "Halo")

    def test_another_artists_song_is_not_played_instead(self) -> None:
        other = {"tracks": {"items": [_track("Help", "Someone Else")]}}
        self.assertIsNone(self._search(_spotify(other, other), "Help", "Beatles", "track"))

    def test_only_an_artist_named_plays_the_artist(self) -> None:
        spotify = _spotify({"artists": {"items": [{"uri": "spotify:artist:q", "id": "q", "name": "Queen"}]}})
        self.assertEqual(self._search(spotify, "", "Queen", "")["type"], "artists")


class TestSpotifyTokenPersistence(unittest.TestCase):
    def test_a_refreshed_token_is_written_back(self) -> None:
        """A refreshed token's expiry is cached too, or every start refreshes again."""
        import inspect

        from modules import spotify

        source = inspect.getsource(spotify.Spotify._refresh_access_token)
        self.assertIn("_save_tokens", source)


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
