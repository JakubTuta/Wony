"""One Microsoft sign-in per account, asking only for what the switches allow.

The failures this guards are all silent: a consent window popping up from a
background poll, a scope Microsoft refuses because it was asked for by name,
and a sign-in that expires without anyone being told.

Run directly: python tests/test_microsoft_auth.py
"""
import os
import sys
import unittest
from unittest import mock

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _REPO_ROOT)

from tests.test_accounts import AccountsTestCase  # noqa: E402


def _config(modules, switches=None):
    switches = switches or {}
    return (
        mock.patch("helpers.config.Config.is_module_enabled", side_effect=lambda m: m in modules),
        mock.patch("helpers.config.Config.get", side_effect=lambda key, default=None: switches.get(key, default)),
    )


class TestScopes(unittest.TestCase):
    def _wanted(self, modules, switches=None):
        from helpers.microsoft_auth import scopes_wanted

        on, get = _config(modules, switches)
        with on, get:
            return set(scopes_wanted())

    def test_read_until_a_switch_is_on(self) -> None:
        scopes = self._wanted({"outlook", "outlook_calendar", "todo", "onedrive"})
        self.assertLessEqual(
            {"Mail.ReadWrite", "Calendars.Read", "Tasks.Read", "Files.Read", "User.Read"}, scopes,
        )
        for write in ("Mail.Send", "Calendars.ReadWrite", "Tasks.ReadWrite", "Files.ReadWrite"):
            self.assertNotIn(write, scopes)

    def test_each_switch_adds_only_its_own_scope(self) -> None:
        scopes = self._wanted({"outlook", "onedrive"}, {"modules.onedrive.allow_write": True})
        self.assertIn("Files.ReadWrite", scopes)
        self.assertNotIn("Mail.Send", scopes)

    def test_switched_off_modules_ask_for_nothing(self) -> None:
        scopes = self._wanted({"todo"})
        self.assertEqual(scopes, {"User.Read", "Tasks.Read"})

    def test_the_scopes_msal_adds_itself_are_never_asked_for(self) -> None:
        """MSAL refuses openid, profile and offline_access when they are passed."""
        scopes = self._wanted({"outlook", "outlook_calendar", "todo", "onedrive"}, {
            "modules.outlook.allow_write": True, "modules.outlook_calendar.allow_write": True,
            "modules.todo.allow_write": True, "modules.onedrive.allow_write": True,
        })
        self.assertFalse(scopes & {"openid", "profile", "offline_access", "email"})

    def test_a_write_scope_covers_the_read_one(self) -> None:
        from helpers.microsoft_auth import _missing

        self.assertEqual(_missing(["Files.Read", "User.Read"], ["Files.ReadWrite", "User.Read"]), [])
        self.assertEqual(_missing(["Files.ReadWrite"], ["Files.Read"]), ["Files.ReadWrite"])


class AuthCase(AccountsTestCase):
    def setUp(self) -> None:
        super().setUp()
        from helpers import microsoft_auth
        from helpers.accounts import Accounts

        Accounts.add_account("me", "microsoft")
        self.auth = microsoft_auth
        microsoft_auth._apps.clear()
        self.addCleanup(microsoft_auth._apps.clear)
        on, get = _config({"outlook"})
        for patch in (on, get, mock.patch.object(microsoft_auth, "client_id", return_value="client")):
            patch.start()
            self.addCleanup(patch.stop)

    def _app(self, **answers):
        """A fake MSAL app whose cache starts empty and reports no change."""
        cache = mock.Mock(has_state_changed=False)
        cache.serialize.return_value = "{}"
        app = mock.Mock()
        app.get_accounts.return_value = answers.pop("accounts", [])
        for name, value in answers.items():
            getattr(app, name).return_value = value
        return app, cache


class TestNoSurpriseBrowser(AuthCase):
    def test_background_code_never_opens_consent(self) -> None:
        from helpers.accounts import SignInNeeded

        with mock.patch("msal.PublicClientApplication") as msal_app:
            with self.assertRaises(SignInNeeded) as raised:
                self.auth.token("me")
        msal_app.assert_not_called()
        self.assertIn("authorize me", str(raised.exception))

    def test_a_chat_from_a_phone_is_told_to_come_to_the_pc(self) -> None:
        from helpers.accounts import SignInNeeded
        from helpers.turn_context import user_request

        with user_request("check my mail", at_machine=False), mock.patch("msal.PublicClientApplication") as msal_app:
            with self.assertRaises(SignInNeeded) as raised:
                self.auth.token("me")
        msal_app.assert_not_called()
        self.assertIn("at your PC", str(raised.exception))

    def test_a_user_request_may_open_it_and_what_comes_back_is_kept(self) -> None:
        from helpers.accounts import Accounts
        from helpers.turn_context import user_request

        app, cache = self._app()
        app.acquire_token_interactive.return_value = {
            "access_token": "tok", "scope": "Mail.ReadWrite MailboxSettings.Read User.Read openid profile",
            "id_token_claims": {"preferred_username": "me@outlook.com"},
        }
        with user_request("check my mail"), \
                mock.patch.object(self.auth, "_app", return_value=(app, cache)), \
                mock.patch.object(self.auth, "_save_cache"):
            token = self.auth.token("me")
        self.assertEqual(token, "tok")
        asked = app.acquire_token_interactive.call_args.kwargs["scopes"]
        self.assertFalse(set(asked) & {"openid", "profile", "offline_access"})
        self.assertIn("Mail.ReadWrite", asked)
        record = Accounts.record("me")
        self.assertEqual(record["email"], "me@outlook.com")
        self.assertFalse(record["needs_sign_in"])
        self.assertIn("User.Read", record["granted"])

    def test_a_new_permission_asks_again_only_when_the_user_is_there(self) -> None:
        from helpers.accounts import Accounts, SignInNeeded

        Accounts.update("me", granted=["Mail.ReadWrite", "User.Read"])  # MailboxSettings.Read is new
        path = Accounts.record("me")["token"]
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, "w").close()
        with self.assertRaises(SignInNeeded) as raised:
            self.auth.token("me")
        self.assertIn("needs your OK for something new", str(raised.exception))


class TestExpiredSignIn(AuthCase):
    def test_an_expired_sign_in_is_announced_once(self) -> None:
        from helpers.accounts import Accounts, SignInNeeded

        path = Accounts.record("me")["token"]
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, "w").close()
        Accounts.update("me", granted=self.auth.scopes_wanted())
        app, cache = self._app(accounts=[{"username": "me@outlook.com"}])
        app.acquire_token_silent_with_error.return_value = {"error": "invalid_grant"}
        with mock.patch.object(self.auth, "_app", return_value=(app, cache)), \
                mock.patch.object(self.auth, "_save_cache"), mock.patch("helpers.notify.notify") as notify:
            for _ in range(3):
                with self.assertRaises(SignInNeeded):
                    self.auth.token("me")
        self.assertEqual(notify.call_count, 1)
        self.assertTrue(Accounts.record("me")["needs_sign_in"])
        self.assertIn("Microsoft signed me out of 'me'", notify.call_args.args[0])


class TestTokenFile(AuthCase):
    def test_the_cache_is_written_only_when_it_changed(self) -> None:
        from helpers.accounts import Accounts

        path = Accounts.record("me")["token"]
        cache = mock.Mock(has_state_changed=False)
        cache.serialize.return_value = '{"a": 1}'
        self.auth._save_cache("me", cache)
        self.assertFalse(os.path.exists(path))
        cache.has_state_changed = True
        self.auth._save_cache("me", cache)
        with open(path) as fh:
            self.assertEqual(fh.read(), '{"a": 1}')

    def test_signing_out_deletes_the_file(self) -> None:
        from helpers.accounts import Accounts

        path = Accounts.record("me")["token"]
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, "w").close()
        self.auth.sign_out("me")
        self.assertFalse(os.path.exists(path))

    def test_the_accounts_page_never_prompts_and_notices_a_missing_permission(self) -> None:
        from helpers.accounts import Accounts

        self.assertTrue(self.auth.status("me")["needs_sign_in"])
        path = Accounts.record("me")["token"]
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, "w").close()
        Accounts.update("me", granted=self.auth.scopes_wanted(), needs_sign_in=False)
        status = self.auth.status("me")
        self.assertFalse(status["needs_sign_in"])
        self.assertTrue(status["modules"]["outlook"])


class TestAvailability(unittest.TestCase):
    def test_a_missing_app_id_is_said_with_what_to_do(self) -> None:
        from helpers import microsoft_auth

        on, get = _config({"outlook"})
        with on, get, mock.patch.object(microsoft_auth, "client_id", return_value=""):
            self.assertIn("MICROSOFT_CLIENT_ID", microsoft_auth.unavailable())

    def test_the_env_var_overrides_the_shipped_id(self) -> None:
        from helpers import microsoft_auth

        with mock.patch.dict(os.environ, {"MICROSOFT_CLIENT_ID": " company-id "}):
            self.assertEqual(microsoft_auth.client_id(), "company-id")

    def test_nothing_to_sign_in_to_with_no_microsoft_module_on(self) -> None:
        from helpers import microsoft_auth

        on, get = _config(set())
        with on, get:
            self.assertIn("nothing to sign in to", microsoft_auth.unavailable())


if __name__ == "__main__":
    sys.exit(0 if unittest.main(exit=False).result.wasSuccessful() else 1)
