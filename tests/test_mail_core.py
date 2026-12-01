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

from tests.test_accounts import AccountsTestCase  # noqa: E402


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

    def test_a_label_or_star_search_is_not_confined_to_the_inbox(self) -> None:
        self.core.find(label="Work")
        self.core.find(starred=True)
        self.core.find()
        self.core.find(label="Work", folder="sent")
        folders = [query.folder for _, query in self.backend.calls[::2]]
        self.assertEqual(folders[:2], ["anywhere", "anywhere"])
        self.assertEqual(folders[2], "")
        self.assertEqual(folders[3], "sent")

    def test_a_name_that_belongs_to_the_other_provider_is_refused(self) -> None:
        from helpers.accounts import Accounts

        Accounts.add_account("outlook_home", "microsoft")
        with self.assertRaises(RuntimeError) as raised:
            self.core.find(account="outlook_home")
        self.assertIn("Microsoft account", str(raised.exception))

    def test_unknown_view_says_so(self) -> None:
        self.assertIn("Unknown view", self.core.find(view="nonsense"))

    def test_the_overview_adds_up_every_account(self) -> None:
        out = self.core.find(view="overview")
        self.assertIn("You have 3 unread email(s)", out)
        self.assertIn("work: 2, home: 1", out)

    def test_a_thread_is_oldest_first(self) -> None:
        out = self.core.find(view="thread", query="plan")
        self.assertIn("Thread with 2 message(s)", out)
        self.assertLess(out.index("2026-01-01"), out.index("2026-01-02"))

    def test_a_thread_needs_something_to_look_for(self) -> None:
        self.assertIn("provide a query or subject", self.core.find(view="thread"))


class TestWatchers(CoreCase):
    def test_new_messages_skip_the_ones_already_seen(self) -> None:
        found = self.core.new_messages({"1", "3"})
        self.assertEqual([m.id for m in found], ["2"])
        _, query = self.backend.calls[0]
        self.assertEqual((query.unread, query.days, query.important), (True, 1, False))

    def test_the_inbox_panel_counts_every_account(self) -> None:
        snapshot = self.core.inbox_snapshot()
        self.assertEqual(snapshot["unread_total"], 3)
        self.assertEqual(snapshot["messages"][0]["subject"], "Lunch")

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

    def test_sending_with_the_switch_on_sends(self) -> None:
        out = self.core.send(to="a@x.com", subject="Hi", body="there")
        self.assertEqual(out, "Email sent to a@x.com with subject 'Hi'.")
        self.assertFalse(self.backend.sent[0][2])

    def test_a_failed_send_is_a_sentence_not_a_crash(self) -> None:
        self.backend.send = mock.Mock(side_effect=RuntimeError("quota"))
        self.assertEqual(self.core.send(to="a@x.com", body="x"), "Failed to send email: quota")

    def test_a_delete_with_nothing_to_find_it_by_is_refused(self) -> None:
        self.assertIn("at least one", self.core.modify(action="delete"))
        self.assertEqual(self.backend.changed, [])

    def test_state_changes_go_to_every_account_that_has_a_match(self) -> None:
        out = self.core.modify(action="star", sender="boss")
        self.assertEqual(out, "3 message(s) starred.")
        self.assertEqual({c[0] for c in self.backend.changed}, {"work", "home"})

    def test_an_unknown_label_is_a_sentence(self) -> None:
        self.assertEqual(self.core.modify(action="label", sender="boss", label="Nope"),
                         "No label called 'Nope' in work, home.")
        self.assertIn("labelled 'Work'", self.core.modify(action="label", sender="boss", label="Work"))

    def test_a_label_needs_a_name(self) -> None:
        self.assertIn("'label' is required", self.core.modify(action="label", sender="boss"))


class TestReplying(CoreCase):
    def test_a_reply_is_sent_from_the_account_that_received_it(self) -> None:
        with mock.patch("modules.contacts.resolve_addresses", return_value=([], "")):
            out = self.core.send(reply_to_query="lunch", body="Sounds good")
        account, outgoing, draft_only = self.backend.sent[0]
        self.assertEqual(account, "home")
        self.assertEqual(outgoing.reply_to.id, "3")
        self.assertEqual(outgoing.subject, "Re: Lunch")
        self.assertIn("Reply sent to", out)

    def test_a_reply_needs_a_body(self) -> None:
        self.assertEqual(self.core.send(reply_to_query="lunch"), "Error: a reply needs a body.")

    def test_a_forward_goes_to_the_address_it_was_given(self) -> None:
        with mock.patch("modules.contacts.resolve_addresses", return_value=(["ola@x.com"], "")):
            out = self.core.send(forward_query="lunch", to="Ola", body="FYI")
        _, outgoing, _ = self.backend.sent[0]
        self.assertEqual((outgoing.to, outgoing.subject), ("ola@x.com", "Fwd: Lunch"))
        self.assertEqual(outgoing.forward_of.id, "3")
        self.assertEqual(out, "Forwarded 'Lunch' to ola@x.com.")

    def test_contacts_are_only_looked_up_in_google_for_a_google_account(self) -> None:
        self.backend.provider = "microsoft"
        from helpers.accounts import Accounts

        Accounts.add_account("outlook_me", "microsoft")
        with mock.patch("modules.contacts.resolve_addresses", return_value=(["a@x.com"], "")) as resolve:
            self.core.send(to="Anna", body="x", account="outlook_me")
        self.assertEqual(resolve.call_args.args[1], "")

    def test_an_attachment_too_big_to_carry_is_mentioned(self) -> None:
        from helpers.mail_core import Sent

        self.backend.send = mock.Mock(return_value=Sent(left_out=2))
        with mock.patch("modules.contacts.resolve_addresses", return_value=(["ola@x.com"], "")):
            out = self.core.send(forward_query="lunch", to="Ola")
        self.assertIn("2 attachment(s) were too big", out)


class TestDrafts(CoreCase):
    def test_the_list_names_each_draft_by_id(self) -> None:
        self.assertIn("[d1] To: a@x.com  Subject: Hello", self.core.drafts())

    def test_creating_one_never_needs_the_switch(self) -> None:
        self.write = False
        out = self.core.drafts(action="create", to="a@x.com", subject="Hi")
        self.assertIn("Draft created (id: d1)", out)
        self.assertTrue(self.backend.sent[0][2])

    def test_editing_reports_what_it_kept(self) -> None:
        self.assertEqual(self.core.drafts(action="edit", draft_id="d1", body="new"),
                         "Draft [d1] updated — To: a@x.com, Subject: 'Hello'.")


class TestReplyRecipients(unittest.TestCase):
    def _original(self, **fields):
        return _msg(
            "m1", "", recipient="Me <me@x.com>, Ola <ola@x.com>",
            cc=["Piotr <piotr@x.com>", "Me <me@x.com>"], message_id="<abc@x.com>", **fields,
        )

    def test_a_reply_goes_to_the_sender_only(self) -> None:
        from helpers.mail_core import reply_recipients

        self.assertEqual(reply_recipients(self._original(), "me@x.com", False), ("Marta K. <marta@x.com>", ""))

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

    def test_answering_a_message_the_user_sent_goes_to_its_recipients(self) -> None:
        from helpers.mail_core import reply_recipients

        sent = _msg("m2", "", sender="Me <me@x.com>", recipient="Ola <ola@x.com>")
        self.assertEqual(reply_recipients(sent, "me@x.com", False), ("Ola <ola@x.com>", ""))


class TestWriteNote(unittest.TestCase):
    def test_a_switch_that_is_off_points_at_the_page_for_its_own_module(self) -> None:
        from helpers.mail_core import MailCore

        note = MailCore(FakeMail(), "outlook")._write_disabled_note("Sending email")
        self.assertIn("under Settings →", note)
        self.assertNotIn("allow_", note)


if __name__ == "__main__":
    sys.exit(0 if unittest.main(exit=False).result.wasSuccessful() else 1)
