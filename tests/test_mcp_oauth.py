"""Signing in to remote MCP servers: the user's browser is only opened when they
asked, tokens survive a restart, and the page the provider sends them back to
answers one sign-in and nothing else."""
import asyncio
import os
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    import mcp.shared.auth  # noqa: F401
    _HAVE_MCP = True
except ImportError:
    _HAVE_MCP = False


class TestCallbackPage(unittest.TestCase):
    def setUp(self) -> None:
        from helpers.mcp_oauth import _Listener

        self.listener = _Listener()
        self.addCleanup(self.listener.close)

    def _get(self, url: str, host: str = "") -> int:
        request = urllib.request.Request(url, headers={"Host": host} if host else {})
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status
        except urllib.error.HTTPError as e:
            return e.code

    def test_the_provider_redirect_is_handed_to_the_waiting_sign_in(self) -> None:
        self.assertEqual(self._get(f"{self.listener.url}?code=abc&state=xyz"), 200)
        query = self.listener.query.result(timeout=2)
        self.assertEqual((query["code"], query["state"]), (["abc"], ["xyz"]))

    def test_anything_without_a_state_is_ignored(self) -> None:
        self.assertEqual(self._get(f"{self.listener.url}?code=abc"), 404)
        self.assertEqual(self._get(self.listener.url.replace("/callback", "/other") + "?state=x"), 404)
        self.assertFalse(self.listener.query.done())

    def test_a_request_for_another_host_name_is_refused(self) -> None:
        """A page that points its own name at 127.0.0.1 must not be answered."""
        self.assertEqual(self._get(f"{self.listener.url}?state=x&code=c", host="evil.example"), 404)
        self.assertFalse(self.listener.query.done())

    def test_the_first_answer_wins(self) -> None:
        self._get(f"{self.listener.url}?code=one&state=a")
        self._get(f"{self.listener.url}?code=two&state=a")
        self.assertEqual(self.listener.query.result(timeout=2)["code"], ["one"])


class TestErrors(unittest.TestCase):
    def test_a_sign_in_is_found_inside_the_groups_tasks_wrap_it_in(self) -> None:
        from helpers.mcp_client import _root_error
        from helpers.mcp_oauth import SignInRequired

        wrapped = ExceptionGroup("tasks", [RuntimeError("closed"), ExceptionGroup("inner", [SignInRequired("x")])])
        self.assertIsInstance(_root_error(wrapped), SignInRequired)

    def test_otherwise_the_first_real_error_is_reported(self) -> None:
        from helpers.mcp_client import _root_error

        wrapped = ExceptionGroup("tasks", [ValueError("bad url"), RuntimeError("later")])
        self.assertEqual(str(_root_error(wrapped)), "bad url")
        self.assertEqual(str(_root_error(KeyError("plain"))), "'plain'")


@unittest.skipUnless(_HAVE_MCP, "mcp is not installed")
class TestTokenStorage(unittest.TestCase):
    def setUp(self) -> None:
        import helpers.memory_db as db

        self._tmp = tempfile.TemporaryDirectory()
        self._real = db._DB_FILE
        db.close()
        db._DB_FILE = os.path.join(self._tmp.name, "test.db")
        db.upsert_mcp_server({"name": "notion", "transport": "http", "url": "https://x/mcp"})
        self.addCleanup(self._restore)

    def _restore(self) -> None:
        import helpers.memory_db as db

        db.close()
        db._DB_FILE = self._real
        self._tmp.cleanup()

    def test_tokens_and_the_registered_client_come_back_after_a_restart(self) -> None:
        from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

        from helpers.mcp_oauth import DbTokenStorage

        storage = DbTokenStorage("notion")
        client = OAuthClientInformationFull(client_id="c1", redirect_uris=["http://127.0.0.1:5000/callback"])

        async def run():
            await storage.set_tokens(OAuthToken(access_token="a", token_type="Bearer", refresh_token="r"))
            await storage.set_client_info(client)
            again = DbTokenStorage("notion")  # a fresh object: nothing is held in memory
            return await again.get_tokens(), await again.get_client_info()

        tokens, info = asyncio.run(run())
        self.assertEqual((tokens.access_token, tokens.refresh_token, info.client_id), ("a", "r", "c1"))

    def test_a_silent_attempt_does_not_keep_the_client_it_registered(self) -> None:
        """It registers with an address that will never answer; keeping it would
        send the real sign-in to a dead redirect."""
        from mcp.shared.auth import OAuthClientInformationFull

        from helpers.mcp_oauth import DbTokenStorage

        storage = DbTokenStorage("notion", keep_client=False)
        asyncio.run(storage.set_client_info(
            OAuthClientInformationFull(client_id="c1", redirect_uris=["http://127.0.0.1/callback"])
        ))
        self.assertIsNone(asyncio.run(storage.get_client_info()))

    def test_nothing_stored_is_none_not_an_error(self) -> None:
        from helpers.mcp_oauth import DbTokenStorage

        self.assertIsNone(asyncio.run(DbTokenStorage("notion").get_tokens()))
        self.assertIsNone(asyncio.run(DbTokenStorage("unknown-server").get_client_info()))


class TestConnectingFromTheJob(unittest.TestCase):
    def test_a_server_that_needs_a_sign_in_opens_it_in_the_background(self) -> None:
        from helpers.mcp_oauth import SignInRequired
        from modules import mcp as job

        calls = []

        def connect_server(record, sign_in=False):
            calls.append(sign_in)
            if not sign_in:
                raise SignInRequired("needs you")

        fake = mock.Mock()
        fake.connect_server.side_effect = connect_server
        fake.get_session.return_value.list_tools.return_value = [{"name": "search"}]
        started = {}

        def run_now(name, target, **kwargs):
            started["name"] = name
            target()
            return True

        with mock.patch.object(job, "_client", return_value=fake), \
                mock.patch("helpers.jobs.BackgroundJobs.start", side_effect=run_now), \
                mock.patch("helpers.notify.notify") as notify:
            said = job._connect({"name": "notion"})

        self.assertIn("Opening your browser", said)
        self.assertEqual(started["name"], "mcp-sign-in:notion")
        self.assertEqual(calls, [False, True])  # silent first, then with the browser
        self.assertIn("Connected to 'notion'", notify.call_args.args[0])
        self.assertTrue(notify.call_args.kwargs["untrusted"])

    def test_a_second_ask_while_waiting_does_not_open_another_window(self) -> None:
        from helpers.mcp_oauth import SignInRequired
        from modules import mcp as job

        fake = mock.Mock()
        fake.connect_server.side_effect = SignInRequired("needs you")
        with mock.patch.object(job, "_client", return_value=fake), \
                mock.patch("helpers.jobs.BackgroundJobs.start", return_value=False):
            said = job._connect({"name": "notion"})
        self.assertEqual(said, "Already waiting for you to sign in to 'notion'.")

    def test_any_other_failure_is_reported_as_one(self) -> None:
        from modules import mcp as job

        fake = mock.Mock()
        fake.connect_server.side_effect = ConnectionError("refused")
        with mock.patch.object(job, "_client", return_value=fake):
            self.assertEqual(job._connect({"name": "notion"}), "Failed to connect to 'notion': refused")


if __name__ == "__main__":
    unittest.main()
