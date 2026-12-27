"""What every mail job does, whichever provider is under it. A fake backend
stands in for Gmail and Outlook, so a change to the shared logic is tested once
for both. Their query and API shapes are tests/test_gmail_query.py and
tests/test_mail_microsoft.py.

Run directly: python tests/test_mail_core.py
"""
import os
import sys
import unittest
from unittest import mock

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _REPO_ROOT)

from tests.test_accounts import AccountsTestCase
from tests import pc_only


def _msg(id, date, sender="Marta K. <marta@x.com>", subject="Plan", **fields):
    from helpers.mail_core import Msg

    return Msg(id=id, date=date, sender=sender, subject=subject, plain=fields.pop("plain", "See you at 5."), **fields)


class FakeMail:
    provider = "google"
    app_name = "Fake"
    label_word = "label"
    labels_heading = "Labels"
    system_labels = ("INBOX",)
    max_send_bytes = 1000

    def __init__(self, mail_by_account=None):
        self.mail = mail_by_account or {}
        self.calls = []
        self.sent = []
        self.changed = []

    def search(self, account, query, limit, detail=True):
        self.calls.append((account, query))
        return [_copy(m) for m in self.mail.get(account, [])]

    def ids(self, account, query, cap):
        self.calls.append((account, query))
        return [m.id for m in self.mail.get(account, [])]

    def count(self, account, query):
        return len(self.mail.get(account, []))

    def thread(self, account, query):
        return [_copy(m) for m in self.mail.get(account, [])]

    def attachment(self, account, msg, att):
        return b"data"

    def labels(self, account):
        return ["Work"]

    def modify(self, account, ids, action, label=""):
        from helpers.mail_core import LabelMissing

        if action in ("label", "unlabel") and label != "Work":
            raise LabelMissing(label)
        self.changed.append((account, ids, action, label))
        return len(ids)

    def send(self, account, out, draft_only):
        from helpers.mail_core import Sent

        self.sent.append((account, out, draft_only))
        return Sent(draft_id="d1")

    def drafts(self, account):
        from helpers.mail_core import Draft

        return [Draft("d1", "a@x.com", "Hello")]

    def edit_draft(self, account, draft_id, to, subject, body):
        return to or "a@x.com", subject or "Hello", 0

    def send_draft(self, account, draft_id):
        self.sent.append((account, draft_id, False))

    def delete_draft(self, account, draft_id):
        self.changed.append((account, draft_id, "delete_draft", ""))


def _copy(msg):
    import dataclasses

    return dataclasses.replace(msg)


class CoreCase(AccountsTestCase):
    def setUp(self) -> None:
        super().setUp()
        from helpers.accounts import Accounts
        from helpers.mail_core import MailCore

        Accounts.add_account("work", "google")
        Accounts.add_account("home", "google")
        Accounts.update("work", email="me@work.com")
        self.write = True
        self.backend = FakeMail({
            "work": [_msg("1", "2026-01-02T10:00:00"), _msg("2", "2026-01-01T10:00:00")],
            "home": [_msg("3", "2026-01-03T10:00:00", subject="Lunch")],
        })
        self.core = MailCore(self.backend, "gmail")
        for patch in (
            mock.patch("helpers.config.Config.module_settings", side_effect=lambda m: {"allow_write": self.write}),
            mock.patch("helpers.cache.Cache.get_audio", return_value=False),
            mock.patch("helpers.private_data.covers", return_value=False),
        ):
            patch.start()
            self.addCleanup(patch.stop)


class TestReading(CoreCase):
    def test_every_account_is_searched_and_the_newest_comes_first(self) -> None:
        out = self.core.find()
        self.assertEqual({a for a, _ in self.backend.calls}, {"work", "home"})
        self.assertLess(out.index("Lunch"), out.index("Plan"))
        self.assertIn("Account: home", out)

    def test_what_other_people_wrote_is_fenced(self) -> None:
        out = self.core.find()
        self.assertIn('<<<untrusted source="email">>>', out)

    def test_a_list_the_user_keeps_from_the_ai_has_no_bodies(self) -> None:
        with mock.patch("helpers.private_data.covers", return_value=True):
            out = self.core.find()
        self.assertIn("Lunch", out)
        self.assertNotIn("See you at 5", out)

    def test_a_name_that_belongs_to_the_other_provider_is_refused(self) -> None:
        from helpers.accounts import Accounts

        Accounts.add_account("outlook_home", "microsoft")
        with self.assertRaises(RuntimeError) as raised:
            self.core.find(account="outlook_home")
        self.assertIn("Microsoft account", str(raised.exception))

    def test_the_overview_adds_up_every_account(self) -> None:
        out = self.core.find(view="overview")
        self.assertIn("You have 3 unread email(s)", out)
        self.assertIn("work: 2, home: 1", out)


class TestWatchers(CoreCase):

    def test_the_panel_of_every_mail_module_is_one_list(self) -> None:
        from helpers import mail_core

        other = mail_core.MailCore(FakeMail({"work": [_msg("9", "2026-02-01T10:00:00", subject="Newest")]}), "outlook")
        with mock.patch("helpers.mail_core.services", return_value=[self.core, other]):
            merged = mail_core.inbox_all()
        self.assertEqual(merged["unread_total"], 4)
        self.assertEqual(merged["messages"][0]["subject"], "Newest")

    def test_a_search_across_modules_skips_one_that_is_down(self) -> None:
        from helpers import mail_core

        broken = mail_core.MailCore(FakeMail(), "outlook")
        broken.search_messages = mock.Mock(side_effect=RuntimeError("down"))
        with mock.patch("helpers.mail_core.services", return_value=[broken, self.core]):
            found = mail_core.search_all(mail_core.MailQuery(folder="sent"), max_results=2)
        self.assertEqual([m.id for m in found], ["3", "1"])


    def test_the_new_mail_check_downloads_nothing_when_nothing_is_new(self) -> None:
        with mock.patch.object(self.backend, "search", wraps=self.backend.search) as search:
            self.assertEqual(self.core.new_messages({"1", "2", "3"}), [])
            search.assert_not_called()

            new = self.core.new_messages({"2", "3"})
        self.assertEqual([(m.id, m.account) for m in new], [("1", "work")])
        # Only as far down as the oldest new one, and without the bodies.
        self.assertEqual(search.call_args.args[2], 1)
        self.assertFalse(search.call_args.kwargs["detail"])


class TestWritingIsGated(CoreCase):
    def test_nothing_changes_while_the_switch_is_off(self) -> None:
        self.write = False
        for out in (
            self.core.modify(action="read", sender="boss"),
            self.core.drafts(action="send", draft_id="d1"),
            self.core.drafts(action="delete", draft_id="d1"),
        ):
            self.assertIn("switched off", out)
        self.assertEqual((self.backend.changed, self.backend.sent), ([], []))

    def test_sending_with_the_switch_off_saves_a_draft_instead(self) -> None:
        self.write = False
        out = self.core.send(to="a@x.com", subject="Hi", body="there")
        self.assertIn("Saved as a draft", out)
        self.assertTrue(self.backend.sent[0][2])

    def test_a_failed_send_is_a_sentence_not_a_crash(self) -> None:
        self.backend.send = mock.Mock(side_effect=RuntimeError("quota"))
        self.assertEqual(self.core.send(to="a@x.com", body="x"), "Failed to send email: quota")

    def test_a_delete_with_nothing_to_find_it_by_is_refused(self) -> None:
        self.assertIn("at least one", self.core.modify(action="delete"))
        self.assertEqual(self.backend.changed, [])


class TestReplying(CoreCase):
    def test_a_reply_is_sent_from_the_account_that_received_it(self) -> None:
        with mock.patch("modules.contacts.resolve_addresses", return_value=([], "")):
            out = self.core.send(reply_to_query="lunch", body="Sounds good")
        account, outgoing, draft_only = self.backend.sent[0]
        self.assertEqual(account, "home")
        self.assertEqual(outgoing.reply_to.id, "3")
        self.assertEqual(outgoing.subject, "Re: Lunch")
        self.assertIn("Reply sent to", out)

    @pc_only
    def test_contacts_are_only_looked_up_in_google_for_a_google_account(self) -> None:
        self.backend.provider = "microsoft"
        from helpers.accounts import Accounts

        Accounts.add_account("outlook_me", "microsoft")
        with mock.patch("modules.contacts.resolve_addresses", return_value=(["a@x.com"], "")) as resolve:
            self.core.send(to="Anna", body="x", account="outlook_me")
        self.assertEqual(resolve.call_args.args[1], "")

    @pc_only
    def test_an_attachment_too_big_to_carry_is_mentioned(self) -> None:
        from helpers.mail_core import Sent

        self.backend.send = mock.Mock(return_value=Sent(left_out=2))
        with mock.patch("modules.contacts.resolve_addresses", return_value=(["ola@x.com"], "")):
            out = self.core.send(forward_query="lunch", to="Ola")
        self.assertIn("2 attachment(s) were too big", out)


class TestDrafts(CoreCase):

    def test_creating_one_never_needs_the_switch(self) -> None:
        self.write = False
        out = self.core.drafts(action="create", to="a@x.com", subject="Hi")
        self.assertIn("Draft created (id: d1)", out)
        self.assertTrue(self.backend.sent[0][2])


class TestReplyRecipients(unittest.TestCase):
    def _original(self, **fields):
        return _msg(
            "m1", "", recipient="Me <me@x.com>, Ola <ola@x.com>",
            cc=["Piotr <piotr@x.com>", "Me <me@x.com>"], message_id="<abc@x.com>", **fields,
        )

    def test_reply_to_wins_over_the_sender(self) -> None:
        from helpers.mail_core import reply_recipients

        to, _ = reply_recipients(self._original(reply_to="desk@x.com"), "me@x.com", False)
        self.assertEqual(to, "desk@x.com")

    def test_reply_all_adds_everyone_but_the_user(self) -> None:
        """Replies went to the sender only, so the people copied were dropped."""
        from helpers.mail_core import reply_recipients

        to, cc = reply_recipients(self._original(), "me@x.com", True)
        self.assertEqual(to, "Marta K. <marta@x.com>, Ola <ola@x.com>")
        self.assertEqual(cc, "Piotr <piotr@x.com>")


class TestWriteNote(unittest.TestCase):
    def test_a_switch_that_is_off_points_at_the_page_for_its_own_module(self) -> None:
        from helpers.mail_core import MailCore

        note = MailCore(FakeMail(), "outlook")._write_disabled_note("Sending email")
        self.assertIn("under Settings →", note)
        self.assertNotIn("allow_", note)


if __name__ == "__main__":
    sys.exit(0 if unittest.main(exit=False).result.wasSuccessful() else 1)
