"""Gmail's side of outgoing mail: the MIME it builds and the API calls it makes.
No network: the Gmail service is a mock. What the jobs do with a mail backend,
whichever provider, is tests/test_mail_core.py."""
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
    from helpers.mail_core import Msg

    base = dict(
        id="m1", thread_id="t1", sender="Marta K. <marta@x.com>", recipient="Me <me@x.com>, Ola <ola@x.com>",
        cc=["Piotr <piotr@x.com>", "Me <me@x.com>"], subject="Plan", message_id="<abc@x.com>",
        references="<first@x.com>", plain="See you at 5.",
    )
    base.update(fields)
    return Msg(**base)


class TestMime(unittest.TestCase):
    def test_a_reply_carries_the_headers_that_keep_it_in_the_thread(self) -> None:
        from helpers.mail_google import _build_mime_raw

        built = _build_mime_raw(
            "me@x.com", "marta@x.com", "Re: Plan", "ok", thread_id="t1",
            in_reply_to="<abc@x.com>", references="<first@x.com>",
        )
        message = _parsed(built)
        self.assertEqual(built["threadId"], "t1")
        self.assertEqual(message["In-Reply-To"], "<abc@x.com>")
        self.assertEqual(message["References"], "<first@x.com> <abc@x.com>")

    def test_the_parent_is_not_listed_twice_when_editing_a_reply_draft(self) -> None:
        from helpers.mail_google import _build_mime_raw

        message = _parsed(_build_mime_raw(
            "me@x.com", "a@x.com", "Re: Plan", "ok",
            in_reply_to="<abc@x.com>", references="<first@x.com> <abc@x.com>",
        ))
        self.assertEqual(message["References"], "<first@x.com> <abc@x.com>")

    def test_cc_and_files_are_on_the_message(self) -> None:
        from helpers.local_files import OutFile
        from helpers.mail_google import _build_mime_raw

        message = _parsed(_build_mime_raw(
            "me@x.com", "a@x.com", "Files", "here", cc="b@x.com",
            attachments=[OutFile("a.pdf", "application/pdf", b"%PDF-1")],
        ))
        self.assertEqual(message["Cc"], "b@x.com")
        files = [part for part in message.iter_attachments()]
        self.assertEqual([f.get_filename() for f in files], ["a.pdf"])
        self.assertEqual(files[0].get_content(), b"%PDF-1")

    def test_message_id_and_reply_to_are_read_from_the_headers(self) -> None:
        from helpers.mail_google import _parse_raw

        msg = _parse_raw({"id": "1", "payload": {"headers": [
            {"name": "Message-ID", "value": "<abc@x.com>"},
            {"name": "References", "value": "<first@x.com>"},
            {"name": "Reply-To", "value": "list@x.com"},
        ]}}, {})
        self.assertEqual((msg.message_id, msg.references, msg.reply_to), ("<abc@x.com>", "<first@x.com>", "list@x.com"))

    def test_unread_and_starred_come_from_the_labels_and_system_labels_are_dropped(self) -> None:
        from helpers.mail_google import _parse_raw

        msg = _parse_raw(
            {"id": "1", "labelIds": ["INBOX", "UNREAD", "STARRED", "CATEGORY_PROMOTIONS", "L1"]},
            {"L1": "Work", "INBOX": "INBOX", "UNREAD": "UNREAD", "STARRED": "STARRED"},
        )
        self.assertTrue(msg.unread)
        self.assertTrue(msg.starred)
        self.assertEqual(msg.label_names, ["Work"])


def _gmail_with(service):
    from helpers.mail_google import GoogleMail

    backend = GoogleMail()
    backend._svc = lambda account: service
    return backend


class TestSend(unittest.TestCase):
    def setUp(self) -> None:
        patcher = mock.patch("helpers.mail_google.Accounts")
        accounts = patcher.start()
        self.addCleanup(patcher.stop)
        accounts.record.return_value = {"email": "me@x.com"}

    def test_a_reply_saved_as_a_draft_keeps_its_thread_and_headers(self) -> None:
        from helpers.mail_core import Outgoing

        service = mock.MagicMock()
        service.users().drafts().create().execute.return_value = {"id": "d7"}
        backend = _gmail_with(service)
        sent = backend.send(
            "main", Outgoing("a@x.com", "Re: Plan", "ok", reply_to=_original()), draft_only=True,
        )
        self.assertEqual(sent.draft_id, "d7")
        raw = service.users().drafts().create.call_args.kwargs["body"]["message"]
        self.assertEqual(raw["threadId"], "t1")
        self.assertEqual(_parsed(raw)["In-Reply-To"], "<abc@x.com>")
        service.users().messages().send.assert_not_called()

    def test_a_forward_carries_the_original_and_its_files(self) -> None:
        from helpers.mail_core import Attachment, Outgoing

        service = mock.MagicMock()
        service.users().messages().attachments().get().execute.return_value = {
            "data": base64.urlsafe_b64encode(b"DATA").decode()
        }
        original = _original(attachments=[Attachment("deck.pdf", "application/pdf", 4, "att1")])
        sent = _gmail_with(service).send(
            "main", Outgoing("ola@x.com", "Fwd: Plan", "FYI", forward_of=original), draft_only=False,
        )
        self.assertEqual(sent.left_out, 0)
        message = _parsed(service.users().messages().send.call_args.kwargs["body"])
        self.assertEqual(message["Subject"], "Fwd: Plan")
        text = message.get_body(("plain",)).get_content()
        self.assertIn("Forwarded message", text)
        self.assertIn("See you at 5.", text)
        self.assertEqual([f.get_filename() for f in message.iter_attachments()], ["deck.pdf"])

    def test_an_attachment_too_big_to_carry_is_counted_not_dropped_silently(self) -> None:
        from helpers.mail_core import Attachment, Outgoing

        service = mock.MagicMock()
        original = _original(attachments=[Attachment("huge.bin", "application/zip", 99 * 1024 * 1024, "att1")])
        sent = _gmail_with(service).send(
            "main", Outgoing("ola@x.com", "Fwd: Plan", "", forward_of=original), draft_only=False,
        )
        self.assertEqual(sent.left_out, 1)


class TestDrafts(unittest.TestCase):
    def setUp(self) -> None:
        patcher = mock.patch("helpers.mail_google.Accounts")
        accounts = patcher.start()
        self.addCleanup(patcher.stop)
        accounts.record.return_value = {"email": "me@x.com"}

    def test_a_draft_is_sent_by_id(self) -> None:
        service = mock.MagicMock()
        _gmail_with(service).send_draft("main", "d1")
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
        to, subject, left_out = _gmail_with(service).edit_draft("main", "d1", "", "", "new text")
        self.assertEqual((to, subject, left_out), ("a@x.com", "Re: Plan", 0))
        sent_body = service.users().drafts().update.call_args.kwargs["body"]["message"]
        self.assertEqual(sent_body["threadId"], "t9")
        message = _parsed(sent_body)
        self.assertEqual(message["Cc"], "c@x.com")
        self.assertEqual(message["In-Reply-To"], "<abc@x.com>")
        self.assertEqual([f.get_filename() for f in message.iter_attachments()], ["deck.pdf"])


class TestLocalFiles(unittest.TestCase):
    def _files(self):
        from helpers.local_files import read_many

        return read_many("report.txt", 10 ** 9)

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


if __name__ == "__main__":
    unittest.main()
