"""Browsers do not apply CORS to WebSockets, so any website open on a machine that
can reach the server could open /api/ws, read every turn and send chat messages
— or post to the password-less API. helpers/web/local_only.py is the one check both
the web page and the wall panel use.
"""
import unittest

from tests import panel_only


def _scope(host: str, origin: str = "", **headers: str) -> dict:
    pairs = [(b"host", host.encode())]
    if origin:
        pairs.append((b"origin", origin.encode()))
    pairs += [(k.replace("_", "-").encode(), v.encode()) for k, v in headers.items()]
    return {"type": "websocket", "headers": pairs}


class TestLocalOnly(unittest.TestCase):
    def _allowed(self, scope: dict, hosts="loopback") -> bool:
        from helpers.web import local_only

        return local_only.allowed(scope, local_only.LOOPBACK_NAMES if hosts == "loopback" else hosts)

    def test_other_sites_are_refused(self) -> None:
        self.assertFalse(self._allowed(_scope("localhost:8000", "https://evil.example")))
        self.assertFalse(self._allowed(_scope("localhost:8000", "http://evil.example:8000")))
        self.assertFalse(self._allowed(_scope("localhost:8000", "null")))

        self.assertFalse(self._allowed(_scope("evil.example:8000", "http://evil.example:8000")))
        self.assertFalse(self._allowed(_scope("evil.example:8000")))

        for site in ("cross-site", "same-site"):
            with self.subTest(site=site):
                scope = _scope("localhost:8000", "http://localhost:8000", sec_fetch_site=site)
                self.assertFalse(self._allowed(scope))

        self.assertFalse(self._allowed(_scope("127.0.0.1:9000", "http://127.0.0.1:9001")))
        self.assertFalse(self._allowed(_scope("localhost:8000", "https://localhost:8000")))

        # A page served from a dev server on another port is another site.
        self.assertFalse(self._allowed(_scope("127.0.0.1:9000", "http://localhost:5173")))

    def test_served_hosts_and_non_browsers_are_allowed(self) -> None:
        self.assertTrue(self._allowed(_scope("127.0.0.1:8000")))

        served = ("127.0.0.1", "localhost", "192.168.1.20")
        self.assertTrue(self._allowed(_scope("192.168.1.20:8000", "http://192.168.1.20:8000"), served))
        self.assertFalse(self._allowed(_scope("192.168.1.99:8000", "http://192.168.1.99:8000"), served))

        self.assertTrue(self._allowed(_scope("10.0.0.5:8000", "http://10.0.0.5:8000"), None))
        self.assertFalse(self._allowed(_scope("10.0.0.5:8000", "http://evil.example"), None))

        self.assertFalse(self._allowed(_scope("[::1]:8000", "http://[::1]:8000")))
        self.assertTrue(self._allowed(_scope("[::1]:8000", "http://[::1]:8000"), ("::1",)))


class TestServedHosts(unittest.TestCase):
    """`server.host` is a setting here, so the names the panel answers to follow it."""

    def _hosts(self, configured):
        from unittest import mock

        from helpers.web.web_app import _allowed_hosts

        with mock.patch(
            "helpers.core.config.Config.get",
            side_effect=lambda key, default=None: configured if key == "server.host" else default,
        ):
            return _allowed_hosts()

    def test_loopback_is_served_by_default(self) -> None:
        self.assertEqual(set(self._hosts("127.0.0.1")), {"127.0.0.1", "localhost"})

    @panel_only
    def test_a_configured_or_wildcard_address_is_served_too(self) -> None:
        self.assertIn("192.168.1.20", self._hosts("192.168.1.20"))
        self.assertIn("localhost", self._hosts("192.168.1.20"))

        self.assertIsNone(self._hosts("0.0.0.0"))
        self.assertIsNone(self._hosts("::"))
