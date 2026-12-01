"""The Gmail search strings Wony sends, pinned.

Gmail's query syntax is the one place a refactor can change what a job finds
without any test noticing: a dropped `-in:trash`, an inbox prefix on a label
search that hides everything filed elsewhere. These tests go through the jobs
and read the `q` that reaches Google's API, so they hold whatever the code
behind the jobs looks like. Gmail ignores the order of terms, so they are
compared as sets of terms.

Run directly: python tests/test_gmail_query.py
"""
import os
import sys
import tempfile
import unittest
from unittest import mock

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _REPO_ROOT)


def _terms(query: str) -> list:
    return sorted(query.split())


class FakeGmailApi:
    """Records every `q` sent to messages().list, and answers with no mail."""

    def __init__(self) -> None:
        self.queries: list = []
        self.api = mock.MagicMock()
        messages = self.api.users().messages()
        messages.list.side_effect = self._list
        self.api.users().labels().list().execute.return_value = {"labels": []}
        self.api.users().labels().get().execute.return_value = {"messagesUnread": 0}

    def _list(self, **kwargs):
        self.queries.append(kwargs.get("q", ""))
        request = mock.Mock()
        request.execute.return_value = {"messages": [], "resultSizeEstimate": 0}
        return request


class GmailQueryCase(unittest.TestCase):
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
        accounts.Accounts.add_account("main", "google")
        accounts.Accounts.update("main", email="me@x.com")

        from modules.gmail import Gmail

        self.fake = FakeGmailApi()
        for patch in (
            mock.patch("helpers.google_auth.service", return_value=self.fake.api),
            mock.patch("helpers.config.Config.module_settings", return_value={"allow_write": True}),
            mock.patch("helpers.config.Config.is_module_enabled", side_effect=lambda m: m == "gmail"),
            mock.patch("helpers.cache.Cache.get_audio", return_value=False),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.gmail = Gmail()

    def assertQuery(self, expected: str, which: int = 0) -> None:
        self.assertGreater(len(self.fake.queries), which, f"queries sent: {self.fake.queries}")
        self.assertEqual(_terms(self.fake.queries[which]), _terms(expected))


class TestListing(GmailQueryCase):
    def test_no_filters_lists_the_inbox_without_spam_or_trash(self) -> None:
        self.gmail.find_emails()
        self.assertQuery("in:inbox -in:spam -in:trash")

    def test_every_filter_becomes_its_gmail_term(self) -> None:
        self.gmail.find_emails(
            query="invoice", sender="boss", subject="report", unread_only=True,
            days_back=3, has_attachment=True,
        )
        self.assertQuery(
            "in:inbox invoice from:boss subject:report is:unread newer_than:3d has:attachment "
            "-in:spam -in:trash"
        )

    def test_a_label_search_does_not_hide_mail_filed_outside_the_inbox(self) -> None:
        self.gmail.find_emails(label="Work")
        self.assertQuery("label:Work -in:spam -in:trash")

    def test_a_label_with_a_space_is_quoted(self) -> None:
        self.gmail.find_emails(label="My Label")
        self.assertQuery('label:"My Label" -in:spam -in:trash')

    def test_starred_and_important_are_cross_folder(self) -> None:
        self.gmail.find_emails(starred=True)
        self.gmail.find_emails(important=True)
        self.assertQuery("is:starred -in:spam -in:trash", 0)
        self.assertQuery("is:important -in:spam -in:trash", 1)

    def test_a_named_folder_is_searched_instead_of_the_inbox(self) -> None:
        self.gmail.find_emails(folder="sent")
        self.gmail.find_emails(folder="drafts")
        self.gmail.find_emails(folder="sent", label="Work")
        self.assertQuery("in:sent -in:spam -in:trash", 0)
        self.assertQuery("in:drafts -in:spam -in:trash", 1)
        self.assertQuery("in:sent label:Work -in:spam -in:trash", 2)

    def test_anywhere_has_no_folder_term(self) -> None:
        self.gmail.find_emails(folder="anywhere", sender="a@x.com")
        self.assertQuery("from:a@x.com -in:spam -in:trash")


class TestViews(GmailQueryCase):
    def test_full_reads_the_newest_match_in_the_folder(self) -> None:
        self.gmail.find_emails(view="full", sender="boss", folder="sent")
        self.assertQuery("in:sent from:boss -in:spam -in:trash")

    def test_a_thread_is_found_from_its_text_or_its_subject(self) -> None:
        self.gmail.find_emails(view="thread", query="budget")
        self.gmail.find_emails(view="thread", subject="plan")
        self.assertQuery("in:inbox budget -in:spam -in:trash", 0)
        self.assertQuery("in:inbox subject:plan -in:spam -in:trash", 1)

    def test_attachments_look_only_at_mail_that_has_some(self) -> None:
        self.gmail.find_emails(view="attachments", subject="lease")
        self.assertQuery("in:inbox subject:lease has:attachment -in:spam -in:trash")

    def test_the_overview_counts_attachments_and_samples_unread_senders(self) -> None:
        self.gmail.find_emails(view="overview")
        self.assertIn(_terms("in:inbox has:attachment newer_than:7d -in:spam -in:trash"),
                      [_terms(q) for q in self.fake.queries])
        self.assertIn(_terms("in:inbox is:unread -in:spam -in:trash"),
                      [_terms(q) for q in self.fake.queries])

    def test_a_narrowed_overview_counts_with_the_same_narrowing(self) -> None:
        self.gmail.find_emails(view="overview", sender="boss")
        self.assertIn(_terms("in:inbox is:unread from:boss -in:spam -in:trash"),
                      [_terms(q) for q in self.fake.queries])


class TestWatchers(GmailQueryCase):
    def test_new_mail_is_unread_inbox_mail_from_the_last_day(self) -> None:
        self.gmail.core.new_messages(set())
        self.assertQuery("in:inbox is:unread newer_than:1d -in:spam -in:trash")

    def test_important_only_adds_gmails_important_marker(self) -> None:
        self.gmail.core.new_messages(set(), important_only=True)
        self.assertQuery("in:inbox is:unread newer_than:1d is:important -in:spam -in:trash")

    def test_mail_with_people_searches_every_folder_for_either_direction(self) -> None:
        from helpers.people import recent_mail

        with mock.patch(
            "helpers.registry.ServiceRegistry.get_service_instance",
            side_effect=lambda name: self.gmail if name == "gmail" else None,
        ):
            recent_mail(["a@x.com", "b@x.com"], days=14, limit=2)
        self.assertQuery(
            "(from:a@x.com OR to:a@x.com OR from:b@x.com OR to:b@x.com) newer_than:14d "
            "-in:spam -in:trash"
        )


class TestChanges(GmailQueryCase):
    def test_marking_read_only_touches_unread_mail_anywhere(self) -> None:
        self.gmail.modify_emails(action="read", sender="boss")
        self.assertQuery("is:unread from:boss -in:spam -in:trash")

    def test_each_state_change_skips_mail_already_in_that_state(self) -> None:
        for action in ("unread", "star", "unstar"):
            self.gmail.modify_emails(action=action, sender="boss")
        self.assertQuery("-is:unread from:boss -in:spam -in:trash", 0)
        self.assertQuery("-is:starred from:boss -in:spam -in:trash", 1)
        self.assertQuery("is:starred from:boss -in:spam -in:trash", 2)

    def test_archiving_is_the_only_change_confined_to_the_inbox(self) -> None:
        self.gmail.modify_emails(action="archive", sender="boss")
        self.assertQuery("in:inbox from:boss -in:spam -in:trash")

    def test_labelling_searches_every_folder(self) -> None:
        self.gmail.modify_emails(action="label", sender="boss", label="Work")
        self.assertQuery("from:boss -in:spam -in:trash")

    def test_trashing_is_confined_to_the_inbox_and_needs_a_locator(self) -> None:
        self.assertIn("at least one", self.gmail.modify_emails(action="delete"))
        self.assertEqual(self.fake.queries, [])
        self.gmail.modify_emails(action="delete", sender="boss")
        self.assertQuery("in:inbox from:boss -in:spam -in:trash")

    def test_nothing_changes_while_the_switch_is_off(self) -> None:
        with mock.patch("helpers.config.Config.module_settings", return_value={"allow_write": False}):
            out = self.gmail.modify_emails(action="read", sender="boss")
        self.assertIn("switched off", out)
        self.assertEqual(self.fake.queries, [])


class TestReplyLookup(GmailQueryCase):
    def test_a_reply_finds_its_message_in_the_inbox(self) -> None:
        self.gmail.send_email(reply_to_query="plan", body="ok")
        self.assertQuery("in:inbox plan -in:spam -in:trash")


if __name__ == "__main__":
    sys.exit(0 if unittest.main(exit=False).result.wasSuccessful() else 1)
