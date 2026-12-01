"""Outgoing mail: replies land in their conversation, reach the right people, and
carry what they should. No network: the Gmail service is a mock."""
import base64
import email
import os
import sys
import unittest
from email import policy
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _parsed(built: dict):
    return email.message_from_bytes(base64.urlsafe_b64decode(built["raw"]), policy=policy.default)


def _original(**fields):
    from modules.gmail import Msg

    base = dict(
        id="m1", thread_id="t1", sender="Marta K. <marta@x.com>", recipient="Me <me@x.com>, Ola <ola@x.com>",
        cc=["Piotr <piotr@x.com>", "Me <me@x.com>"], subject="Plan", message_id="<abc@x.com>",
        references="<first@x.com>", plain="See you at 5.",
    )
    base.update(fields)
    return Msg(**base)


class TestMime(unittest.TestCase):
    def test_a_reply_carries_the_headers_that_keep_it_in_the_thread(self) -> None:
        from modules.gmail import _build_mime_raw

        built = _build_mime_raw(
            "me@x.com", "marta@x.com", "Re: Plan", "ok", thread_id="t1",
            in_reply_to="<abc@x.com>", references="<first@x.com>",
        )
        message = _parsed(built)
        self.assertEqual(built["threadId"], "t1")
        self.assertEqual(message["In-Reply-To"], "<abc@x.com>")
        self.assertEqual(message["References"], "<first@x.com> <abc@x.com>")

    def test_the_parent_is_not_listed_twice_when_editing_a_reply_draft(self) -> None:
        from modules.gmail import _build_mime_raw

        message = _parsed(_build_mime_raw(
            "me@x.com", "a@x.com", "Re: Plan", "ok",
            in_reply_to="<abc@x.com>", references="<first@x.com> <abc@x.com>",
        ))
        self.assertEqual(message["References"], "<first@x.com> <abc@x.com>")

    def test_cc_and_files_are_on_the_message(self) -> None:
        from modules.gmail import OutFile, _build_mime_raw

        message = _parsed(_build_mime_raw(
            "me@x.com", "a@x.com", "Files", "here", cc="b@x.com",
            attachments=[OutFile("a.pdf", "application/pdf", b"%PDF-1")],
        ))
        self.assertEqual(message["Cc"], "b@x.com")
        files = [part for part in message.iter_attachments()]
        self.assertEqual([f.get_filename() for f in files], ["a.pdf"])
        self.assertEqual(files[0].get_content(), b"%PDF-1")

    def test_message_id_and_reply_to_are_read_from_the_headers(self) -> None:
        from modules.gmail import _parse_raw

        msg = _parse_raw({"id": "1", "payload": {"headers": [
            {"name": "Message-ID", "value": "<abc@x.com>"},
            {"name": "References", "value": "<first@x.com>"},
            {"name": "Reply-To", "value": "list@x.com"},
        ]}}, {})
        self.assertEqual((msg.message_id, msg.references, msg.reply_to), ("<abc@x.com>", "<first@x.com>", "list@x.com"))


class TestReplyRecipients(unittest.TestCase):
    def test_a_reply_goes_to_the_sender_only(self) -> None:
        from modules.gmail import _reply_recipients

        self.assertEqual(_reply_recipients(_original(), "me@x.com", False), ("Marta K. <marta@x.com>", ""))

    def test_reply_to_wins_over_the_sender(self) -> None:
        from modules.gmail import _reply_recipients

        to, _ = _reply_recipients(_original(reply_to="desk@x.com"), "me@x.com", False)
        self.assertEqual(to, "desk@x.com")

    def test_reply_all_adds_everyone_but_the_user(self) -> None:
        """Replies went to the sender only, so the people copied were dropped."""
        from modules.gmail import _reply_recipients

        to, cc = _reply_recipients(_original(), "me@x.com", True)
        self.assertEqual(to, "Marta K. <marta@x.com>, Ola <ola@x.com>")
        self.assertEqual(cc, "Piotr <piotr@x.com>")

    def test_answering_a_message_the_user_sent_goes_to_its_recipients(self) -> None:
        from modules.gmail import _reply_recipients

        sent = _original(sender="Me <me@x.com>", recipient="Ola <ola@x.com>", cc=[])
        self.assertEqual(_reply_recipients(sent, "me@x.com", False), ("Ola <ola@x.com>", ""))


def _gmail_with(service):
    from modules.gmail import Gmail

    gmail = Gmail.__new__(Gmail)
    gmail._label_maps = {}
    gmail._svc = lambda account: service
    return gmail


class TestDeliver(unittest.TestCase):
    def setUp(self) -> None:
        patcher = mock.patch("modules.gmail.GoogleAccounts")
        self.accounts = patcher.start()
        self.addCleanup(patcher.stop)
        self.accounts.resolve.return_value = "main"
        self.accounts.record.return_value = {"email": "me@x.com"}

    def test_a_reply_that_cannot_be_sent_is_saved_with_its_thread_and_headers(self) -> None:
        gmail = _gmail_with(mock.Mock())
        gmail._write_allowed = lambda: False
        with mock.patch.object(gmail, "_save_draft") as save:
            out = gmail._deliver("", "a@x.com", "Re: Plan", "ok", "sent", thread_id="t1", in_reply_to="<abc@x.com>")
        self.assertIn("Saved as a draft", out)
        self.assertEqual(save.call_args.kwargs, {"thread_id": "t1", "in_reply_to": "<abc@x.com>"})

    def test_a_forward_carries_the_original_and_its_files(self) -> None:
        from modules.gmail import Attachment

        service = mock.MagicMock()
        service.users().messages().attachments().get().execute.return_value = {
            "data": base64.urlsafe_b64encode(b"DATA").decode()
        }
        gmail = _gmail_with(service)
        gmail._write_allowed = lambda: True
        original = _original(attachments=[Attachment("deck.pdf", "application/pdf", 4, "att1")])
        with mock.patch.object(gmail, "_find_latest", return_value=("main", original)),                 mock.patch("modules.contacts.resolve_addresses", return_value=(["ola@x.com"], "")):
            out = gmail._forward("plan", "Ola", "FYI", "", [])
        self.assertEqual(out, "Forwarded 'Plan' to ola@x.com.")
        message = _parsed(service.users().messages().send.call_args.kwargs["body"])
        self.assertEqual(message["Subject"], "Fwd: Plan")
        text = message.get_body(("plain",)).get_content()
        self.assertIn("Forwarded message", text)
        self.assertIn("See you at 5.", text)
        self.assertEqual([f.get_filename() for f in message.iter_attachments()], ["deck.pdf"])


class TestLocalFiles(unittest.TestCase):
    def _files(self, **patches):
        from modules.gmail import Gmail

        return Gmail._local_files("report.txt")

    def test_a_file_outside_the_users_folders_is_refused(self) -> None:
        with mock.patch("modules.desktop._resolve_file", return_value=("C:/Windows/x.txt", [])), \
                mock.patch("modules.desktop._is_wony_secret", return_value=False), \
                mock.patch("modules.desktop._within_known_dirs", return_value=False):
            files, problem = self._files()
        self.assertEqual(files, [])
        self.assertIn("only attach files from your", problem)

    def test_wonys_own_files_are_never_attached(self) -> None:
        with mock.patch("modules.desktop._resolve_file", return_value=("D:/Wony/.env", [])), \
                mock.patch("modules.desktop._is_wony_secret", return_value=True), \
                mock.patch("modules.desktop._within_known_dirs", return_value=True):
            files, problem = self._files()
        self.assertEqual(files, [])
        self.assertTrue(problem)

    def test_a_file_in_the_downloads_folder_is_attached(self) -> None:
        import tempfile

        with tempfile.NamedTemporaryFile(suffix=".txt", delete=False) as handle:
            handle.write(b"hello")
        self.addCleanup(os.unlink, handle.name)
        with mock.patch("modules.desktop._resolve_file", return_value=(handle.name, [])), \
                mock.patch("modules.desktop._is_wony_secret", return_value=False), \
                mock.patch("modules.desktop._within_known_dirs", return_value=True):
            files, problem = self._files()
        self.assertEqual(problem, "")
        self.assertEqual((files[0].mime, files[0].data), ("text/plain", b"hello"))


class TestDrafts(unittest.TestCase):
    def setUp(self) -> None:
        patcher = mock.patch("modules.gmail.GoogleAccounts")
        accounts = patcher.start()
        self.addCleanup(patcher.stop)
        accounts.resolve.return_value = "main"
        accounts.record.return_value = {"email": "me@x.com"}

    def test_sending_a_draft_needs_the_write_switch(self) -> None:
        gmail = _gmail_with(mock.Mock())
        gmail._write_allowed = lambda: False
        self.assertIn("switched off", gmail.manage_drafts("send", draft_id="d1"))

    def test_a_draft_is_sent_by_id(self) -> None:
        service = mock.MagicMock()
        gmail = _gmail_with(service)
        gmail._write_allowed = lambda: True
        self.assertEqual(gmail.manage_drafts("send", draft_id="d1"), "Draft [d1] sent.")
        service.users().drafts().send.assert_called_once_with(userId="me", body={"id": "d1"})

    def test_editing_a_draft_keeps_its_conversation(self) -> None:
        """Editing rebuilt the message from the body alone, so a reply draft lost
        its thread, its copies and its attachments."""
        service = mock.MagicMock()
        body = base64.urlsafe_b64encode(b"old text").decode()
        service.users().drafts().get().execute.return_value = {"message": {
            "id": "dm1", "threadId": "t9",
            "payload": {
                "headers": [
                    {"name": "To", "value": "a@x.com"}, {"name": "Subject", "value": "Re: Plan"},
                    {"name": "Cc", "value": "c@x.com"}, {"name": "In-Reply-To", "value": "<abc@x.com>"},
                    {"name": "References", "value": "<first@x.com>"},
                ],
                "mimeType": "multipart/mixed",
                "parts": [
                    {"mimeType": "text/plain", "body": {"data": body}},
                    {"mimeType": "application/pdf", "filename": "deck.pdf",
                     "body": {"size": 4, "attachmentId": "att1"}},
                ],
            },
        }}
        service.users().messages().attachments().get().execute.return_value = {
            "data": base64.urlsafe_b64encode(b"DATA").decode()
        }
        gmail = _gmail_with(service)
        gmail.manage_drafts("edit", draft_id="d1", body="new text")
        sent_body = service.users().drafts().update.call_args.kwargs["body"]["message"]
        self.assertEqual(sent_body["threadId"], "t9")
        message = _parsed(sent_body)
        self.assertEqual(message["Cc"], "c@x.com")
        self.assertEqual(message["In-Reply-To"], "<abc@x.com>")
        self.assertEqual([f.get_filename() for f in message.iter_attachments()], ["deck.pdf"])


if __name__ == "__main__":
    unittest.main()
