"""The account list holds Google and Microsoft accounts side by side.

The failure this guards is silent: a name from one provider quietly landing on
the other provider's default account, so a reply goes out from the wrong mailbox.

Run directly: python tests/test_accounts.py
"""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _REPO_ROOT)


class AccountsTestCase(unittest.TestCase):
    def setUp(self) -> None:
        from helpers import accounts

        self.dir = tempfile.mkdtemp()
        for patch in (
            mock.patch.object(accounts, "_ACCOUNTS_FILE", os.path.join(self.dir, "accounts.json")),
            mock.patch.object(accounts, "repo_path", side_effect=lambda *p: os.path.join(self.dir, *p)),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        accounts.Accounts._data = None
        self.addCleanup(setattr, accounts.Accounts, "_data", None)


class TestUpgrade(AccountsTestCase):
    def test_a_google_only_file_gets_providers_and_one_default_each(self) -> None:
        from helpers.accounts import Accounts

        with open(os.path.join(self.dir, "accounts.json"), "w") as fh:
            json.dump({"primary": "work", "accounts": {
                "work": {"token": "credentials/google_token_work.json", "email": "a@x.com"},
                "home": {"token": "credentials/google_token_home.json", "email": ""},
            }}, fh)

        self.assertEqual(Accounts.names("google"), ["work", "home"])
        self.assertEqual(Accounts.names("microsoft"), [])
        self.assertEqual(Accounts.primary("google"), "work")
        self.assertEqual(Accounts.provider_of("home"), "google")


class TestProviders(AccountsTestCase):
    def test_each_provider_has_its_own_default(self) -> None:
        from helpers.accounts import Accounts

        Accounts.add_account("work", "google")
        Accounts.add_account("outlook_home", "microsoft")
        self.assertEqual(Accounts.primary("google"), "work")
        self.assertEqual(Accounts.primary("microsoft"), "outlook_home")
        Accounts.add_account("second", "microsoft")
        self.assertEqual(Accounts.primary("microsoft"), "outlook_home")
        Accounts.set_primary("second")
        self.assertEqual(Accounts.primary("microsoft"), "second")
        self.assertEqual(Accounts.primary("google"), "work")

    def test_a_name_is_taken_across_both_providers(self) -> None:
        from helpers.accounts import Accounts

        Accounts.add_account("work", "google")
        with self.assertRaises(ValueError):
            Accounts.add_account("Work", "microsoft")

    def test_a_name_from_the_other_provider_is_refused_not_swapped(self) -> None:
        from helpers.accounts import Accounts

        Accounts.add_account("work", "google")
        Accounts.add_account("me", "microsoft")
        with self.assertRaises(RuntimeError) as raised:
            Accounts.resolve("work", "microsoft")
        self.assertIn("Google account", str(raised.exception))
        self.assertEqual(Accounts.resolve("me", "microsoft"), "me")
        self.assertEqual(Accounts.resolve(None, "microsoft"), "me")

    def test_removing_a_default_hands_it_to_the_same_providers_next_account(self) -> None:
        from helpers.accounts import Accounts

        Accounts.add_account("a", "google")
        Accounts.add_account("b", "microsoft")
        Accounts.add_account("c", "google")
        Accounts.remove_account("a")
        self.assertEqual(Accounts.primary("google"), "c")
        self.assertEqual(Accounts.primary("microsoft"), "b")


class TestAccountsJob(AccountsTestCase):
    def _service(self):
        from modules.accounts import AccountsService

        return AccountsService()

    def test_add_needs_a_provider(self) -> None:
        from helpers.accounts import Accounts

        reply = self._service().manage_accounts(action="add", name="work")
        self.assertIn("Google or Microsoft", reply)
        self.assertEqual(Accounts.names(), [])

    def test_add_signs_in_through_that_providers_module(self) -> None:
        from helpers import microsoft_auth
        from helpers.accounts import Accounts

        service = self._service()
        with mock.patch.object(microsoft_auth, "unavailable", return_value=""), \
                mock.patch.object(microsoft_auth, "sign_in", return_value="me@outlook.com") as sign_in:
            reply = service.manage_accounts(action="add", name="home", provider="microsoft")
        sign_in.assert_called_once_with("home")
        self.assertIn("Microsoft account 'home' added and signed in", reply)
        self.assertEqual(Accounts.provider_of("home"), "microsoft")

    def test_a_name_taken_by_the_other_provider_is_said_and_nothing_is_signed_in(self) -> None:
        """The form checks this first; the job still answers in words if it is skipped."""
        from helpers import microsoft_auth
        from helpers.accounts import Accounts

        Accounts.add_account("work", "google")
        with mock.patch.object(microsoft_auth, "unavailable", return_value=""),                 mock.patch.object(microsoft_auth, "sign_in") as sign_in:
            reply = self._service().manage_accounts(action="add", name="Work", provider="microsoft")
        self.assertEqual(reply, "Account 'work' already exists.")
        sign_in.assert_not_called()
        self.assertEqual(Accounts.provider_of("work"), "google")


if __name__ == "__main__":
    sys.exit(0 if unittest.main(exit=False).result.wasSuccessful() else 1)
