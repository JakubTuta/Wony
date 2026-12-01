"""Outlook mail through a fake Microsoft Graph: which request shape each job
makes, the headers every call carries, and draft-then-send.

Run directly: python tests/test_mail_microsoft.py
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.graph_fake import GraphCase  # noqa: E402


def _recent(days_ago: int = 0) -> str:
    from datetime import datetime, timedelta, timezone

    return (datetime.now(timezone.utc) - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _raw(id, received="2026-01-02T10:00:00Z", **fields):
    base = {
        "id": id, "conversationId": "c1", "subject": "Plan", "bodyPreview": "See you",
        "from": {"emailAddress": {"name": "Marta K.", "address": "marta@x.com"}},
        "toRecipients": [{"emailAddress": {"name": "Me", "address": "me@outlook.com"}}],
        "ccRecipients": [], "bccRecipients": [], "receivedDateTime": received, "isRead": False,
        "flag": {"flagStatus": "notFlagged"}, "categories": [], "hasAttachments": False,
        "internetMessageId": "<abc@x.com>", "parentFolderId": "inbox-id", "inferenceClassification": "focused",
        "body": {"contentType": "text", "content": "See you at 5."},
    }
    base.update(fields)
    return base


class MailCase(GraphCase):
    def setUp(self) -> None:
        super().setUp()
        from modules.outlook import Outlook

        self.outlook = Outlook()
        # What "anywhere" leaves out is looked up once per account.
        self.graph.on("GET", "/me/mailFolders/junkemail", {"id": "junk-id"})
        self.graph.on("GET", "/me/mailFolders/deleteditems", {"id": "bin-id"})

    def listing(self):
        """The call that fetched messages (not the folder lookups before it)."""
        return next(c for c in self.graph.calls if "conversationId" in str(c.params.get("$select", "")))


class TestFindingMail(MailCase):
    def test_a_plain_listing_is_a_filter_sorted_newest_first_with_the_date_condition_first(self) -> None:
        self.graph.on("GET", "/me/mailFolders/inbox/messages", {"value": [_raw("1")]})
        self.outlook.find_outlook_emails(unread_only=True, days_back=3)
        params = self.listing().params
        self.assertEqual(self.listing().url.split("/v1.0")[1], "/me/mailFolders/inbox/messages")
        self.assertTrue(params["$filter"].startswith("receivedDateTime ge "), params["$filter"])
        self.assertIn("isRead eq false", params["$filter"])
        self.assertEqual(params["$orderby"], "receivedDateTime desc")
        self.assertNotIn("$search", params)

    def test_every_call_asks_for_ids_that_survive_a_move(self) -> None:
        self.graph.on("GET", "/messages", {"value": []})
        self.outlook.find_outlook_emails()
        self.assertIn('IdType="ImmutableId"', self.graph.calls[0].headers["Prefer"])
        self.assertEqual(self.graph.calls[0].headers["Authorization"], "Bearer tok")

    def test_text_fields_make_a_search_with_no_filter_and_the_rest_is_checked_here(self) -> None:
        old = _raw("old", received="2020-01-01T10:00:00Z")
        self.graph.on("GET", "/me/mailFolders/inbox/messages", {"value": [_raw("1", received=_recent(1)), old]})
        out = self.outlook.find_outlook_emails(sender="boss", subject="report", days_back=30)
        params = self.listing().params
        self.assertEqual(params["$search"], '"from:boss subject:report"')
        self.assertNotIn("$filter", params)
        self.assertNotIn("$orderby", params)
        self.assertIn("Found 1 email(s)", out)

    def test_a_category_search_is_sorted_here_because_graph_refuses_it_sorted(self) -> None:
        self.graph.on("GET", "/me/messages", {"value": [
            _raw("older", received="2026-01-01T10:00:00Z"), _raw("newer", received="2026-01-03T10:00:00Z")]})
        out = self.outlook.find_outlook_emails(category="Work")
        params = self.listing().params
        self.assertIn("categories/any(c:c eq 'Work')", params["$filter"])
        self.assertNotIn("$orderby", params)
        self.assertEqual(self.listing().url.split("/v1.0")[1], "/me/messages")  # not confined to the inbox
        self.assertLess(out.index("2026-01-03"), out.index("2026-01-01"))

    def test_anywhere_leaves_out_junk_and_deleted_items(self) -> None:
        self.graph.on("GET", "/me/messages", {"value": []})
        self.outlook.find_outlook_emails(folder="anywhere", unread_only=True)
        listing = self.listing()
        self.assertIn("parentFolderId ne 'junk-id'", listing.params["$filter"])
        self.assertIn("parentFolderId ne 'bin-id'", listing.params["$filter"])

    def test_more_pages_are_followed(self) -> None:
        pages = iter([
            {"value": [_raw("1")], "@odata.nextLink": "https://graph.microsoft.com/v1.0/next-page"},
            {"value": [_raw("2", received="2026-01-01T10:00:00Z")]},
        ])
        self.graph.on("GET", "/messages", lambda call: next(pages))
        self.graph.on("GET", "next-page", lambda call: next(pages))
        out = self.outlook.find_outlook_emails(max_results=2)
        self.assertEqual(len(self.graph.calls), 2)
        self.assertIn("Found 2 email(s)", out)

    def test_a_message_reads_as_the_neutral_shape(self) -> None:
        from helpers.mail_microsoft import _msg

        msg = _msg(_raw("1", flag={"flagStatus": "flagged"}, categories=["Work"]), "me")
        self.assertEqual((msg.unread, msg.starred, msg.label_names), (True, True, ["Work"]))
        self.assertEqual(msg.sender, "Marta K. <marta@x.com>")
        self.assertEqual(msg.message_id, "<abc@x.com>")
        self.assertTrue(msg.date.startswith("2026-01-02T"))

    def test_the_unread_count_is_the_inbox_folders_own_counter(self) -> None:
        self.graph.on("GET", "/me/mailFolders/inbox", {"unreadItemCount": 7})
        self.graph.on("GET", "/messages", {"value": []})
        out = self.outlook.find_outlook_emails(view="overview")
        self.assertIn("You have 7 unread email(s)", out)

    def test_a_thread_is_every_message_of_the_conversation(self) -> None:
        self.graph.on("GET", "/me/mailFolders/inbox/messages", {"value": [_raw("1")]})
        self.graph.on("GET", "/me/messages", {"value": [_raw("1"), _raw("2", received="2026-01-03T10:00:00Z")]})
        out = self.outlook.find_outlook_emails(view="thread", query="plan")
        self.assertIn("conversationId eq 'c1'", self.graph.calls[-1].params["$filter"])
        self.assertIn("Thread with 2 message(s)", out)

    def test_an_expired_token_is_refreshed_once_and_the_call_retried(self) -> None:
        from tests.graph_fake import FakeResponse

        answers = iter([FakeResponse({"error": {"message": "expired"}}, 401), FakeResponse({"value": []})])
        with mock.patch("helpers.net.request", side_effect=lambda *a, **k: next(answers)) as request:
            self.outlook.find_outlook_emails()
        self.assertEqual(request.call_count, 2)
        self.assertFalse(self.token.call_args_list[0].kwargs["force_refresh"])
        self.assertTrue(self.token.call_args_list[1].kwargs["force_refresh"])

    def test_a_throttled_call_waits_for_retry_after_once(self) -> None:
        calls = []

        def respond(method, url, **kwargs):
            from tests.graph_fake import FakeResponse

            calls.append(url)
            if len(calls) == 1:
                return FakeResponse({"error": {"message": "busy"}}, 429, {"Retry-After": "1"})
            return FakeResponse({"value": []})

        with mock.patch("helpers.net.request", side_effect=respond), mock.patch("time.sleep") as sleep:
            self.outlook.find_outlook_emails()
        sleep.assert_called_once_with(1.0)
        self.assertEqual(len(calls), 2)

    def test_a_refusal_is_said_in_microsofts_words(self) -> None:
        from helpers.graph import GraphError

        self.graph.on("GET", "/messages", {"error": {"message": "Access is denied."}}, status=403)
        with self.assertRaises(GraphError) as raised:
            self.outlook.core.backend.search("me", __import__("helpers.mail_core", fromlist=["x"]).MailQuery(), 5)
        self.assertEqual(str(raised.exception), "Microsoft said: Access is denied.")


class TestSending(MailCase):
    def _draft_routes(self):
        self.graph.on("POST", "/me/messages/d1/send", None, 202)
        self.graph.on("POST", "/me/messages/d1/attachments", {"id": "a1"})
        self.graph.on("POST", "/createReply", {"id": "d1"})
        self.graph.on("POST", "/createForward", {"id": "d1"})
        self.graph.on("PATCH", "/me/messages/d1", {"id": "d1"})
        self.graph.on("POST", "/me/messages", {"id": "d1"})

    def test_a_message_is_a_draft_first_then_sent(self) -> None:
        self._draft_routes()
        with mock.patch("modules.contacts.resolve_addresses", return_value=(["a@x.com"], "")):
            out = self.outlook.send_outlook_email(to="a@x.com", subject="Hi", body="there")
        self.assertEqual(out, "Email sent to a@x.com with subject 'Hi'.")
        order = [u for u in self.graph.urls() if "/me/messages" in u]
        self.assertTrue(order[0].startswith("POST") and order[0].endswith("/me/messages"))
        self.assertTrue(order[-1].endswith("/me/messages/d1/send"))

    def test_with_the_switch_off_it_stays_a_draft(self) -> None:
        self.write = False
        self._draft_routes()
        with mock.patch("modules.contacts.resolve_addresses", return_value=(["a@x.com"], "")):
            out = self.outlook.send_outlook_email(to="a@x.com", subject="Hi", body="there")
        self.assertIn("Saved as a draft", out)
        self.assertEqual(self.graph.to("POST", "/send"), [])

    def test_a_reply_is_made_by_outlook_and_goes_to_the_computed_people(self) -> None:
        self._draft_routes()
        self.graph.on("GET", "/me/mailFolders/inbox/messages", {"value": [_raw("m9")]})
        out = self.outlook.send_outlook_email(reply_to_query="plan", body="Sounds good")
        self.assertIn("Reply sent to Marta K. <marta@x.com>", out)
        reply = self.graph.to("POST", "/me/messages/m9/createReply")[0]
        self.assertEqual(reply.json, {"comment": "Sounds good"})
        patch = self.graph.to("PATCH", "/me/messages/d1")[0]
        self.assertEqual(patch.json["toRecipients"][0]["emailAddress"]["address"], "marta@x.com")

    def test_a_forward_is_made_by_outlook_so_it_carries_the_attachments(self) -> None:
        self._draft_routes()
        self.graph.on("GET", "/me/mailFolders/inbox/messages", {"value": [_raw("m9")]})
        with mock.patch("modules.contacts.resolve_addresses", return_value=(["ola@x.com"], "")):
            out = self.outlook.send_outlook_email(forward_query="plan", to="Ola", body="FYI")
        self.assertEqual(out, "Forwarded 'Plan' to ola@x.com.")
        forward = self.graph.to("POST", "/createForward")[0]
        self.assertEqual(forward.json["toRecipients"][0]["emailAddress"]["address"], "ola@x.com")

    def test_a_small_file_goes_inline_and_a_big_one_through_an_upload_session(self) -> None:
        from helpers.local_files import OutFile
        from helpers.mail_core import Outgoing

        self.graph.on("POST", "/createUploadSession", {"uploadUrl": "https://upload.example/session"})
        self.graph.on("PUT", "upload.example", {})
        self._draft_routes()
        backend = self.outlook.core.backend
        backend.send("me", Outgoing("a@x.com", "S", "b", files=[OutFile("a.txt", "text/plain", b"hi")]), draft_only=True)
        inline = self.graph.to("POST", "/me/messages/d1/attachments")[0]
        self.assertEqual(inline.json["name"], "a.txt")
        self.assertEqual(inline.json["contentBytes"], "aGk=")

        big = OutFile("big.bin", "application/zip", b"x" * (3 * 1024 * 1024 + 1))
        backend.send("me", Outgoing("a@x.com", "S", "b", files=[big]), draft_only=True)
        put = self.graph.to("PUT", "upload.example")[0]
        self.assertNotIn("Authorization", put.headers)  # the upload URL carries its own permission
        self.assertTrue(put.headers["Content-Range"].startswith("bytes 0-"))

    def test_drafts_are_listed_and_sent_by_id(self) -> None:
        self.graph.on("GET", "/me/mailFolders/drafts/messages", {"value": [
            {"id": "d1", "subject": "Hello", "toRecipients": [{"emailAddress": {"address": "a@x.com"}}]}]})
        self.graph.on("POST", "/me/messages/d1/send", None, 202)
        self.assertIn("[d1] To: a@x.com  Subject: Hello", self.outlook.manage_outlook_drafts())
        self.assertEqual(self.outlook.manage_outlook_drafts("send", draft_id="d1"), "Draft [d1] sent.")


class TestChangingMail(MailCase):
    def _batch(self, status=200, body=None):
        self.graph.on("POST", "/$batch", lambda call: {"responses": [
            {"id": r["id"], "status": status, "body": body if body is not None else {}} for r in call.json["requests"]]})

    def test_marking_read_patches_only_unread_mail(self) -> None:
        self.graph.on("GET", "/me/messages", {"value": [_raw("1", received=_recent(1)), _raw("2", received=_recent(2))]})
        self._batch()
        out = self.outlook.modify_outlook_emails("read", sender="boss")
        self.assertEqual(out, "2 message(s) marked as read.")
        self.assertIn("from:boss", self.listing().params["$search"])
        requests = self.graph.to("POST", "/$batch")[0].json["requests"]
        self.assertEqual([r["body"] for r in requests], [{"isRead": True}] * 2)

    def test_archiving_and_deleting_move_the_message(self) -> None:
        self.graph.on("GET", "/me/mailFolders/inbox/messages", {"value": [_raw("1")]})
        self._batch()
        self.outlook.modify_outlook_emails("archive", sender="boss")
        self.outlook.modify_outlook_emails("delete", sender="boss")
        moves = [r for c in self.graph.to("POST", "/$batch") for r in c.json["requests"]]
        self.assertEqual([r["body"]["destinationId"] for r in moves], ["archive", "deleteditems"])
        self.assertTrue(all(r["url"].endswith("/move") for r in moves))

    def test_a_category_is_added_to_the_ones_already_there(self) -> None:
        self.graph.on("GET", "/me/outlook/masterCategories", {"value": [{"displayName": "Work"}, {"displayName": "Home"}]})
        self.graph.on("GET", "/me/messages", {"value": [_raw("1")]})
        self.graph.on("POST", "/$batch", lambda call: {"responses": [
            {"id": r["id"], "status": 200, "body": {"categories": ["Home"]}} for r in call.json["requests"]]})
        out = self.outlook.modify_outlook_emails("categorize", sender="boss", category="work")
        self.assertEqual(out, "1 message(s) labelled 'work'.")
        patch = self.graph.to("POST", "/$batch")[-1].json["requests"][0]
        self.assertEqual(patch["body"], {"categories": ["Home", "Work"]})

    def test_an_unknown_category_is_a_sentence(self) -> None:
        self.graph.on("GET", "/me/outlook/masterCategories", {"value": [{"displayName": "Home"}]})
        self.graph.on("GET", "/me/messages", {"value": [_raw("1")]})
        out = self.outlook.modify_outlook_emails("categorize", sender="boss", category="Nope")
        self.assertEqual(out, "No category called 'Nope' in me.")

    def test_nothing_changes_while_the_switch_is_off(self) -> None:
        self.write = False
        self.assertIn("switched off", self.outlook.modify_outlook_emails("read", sender="boss"))
        self.assertEqual(self.graph.calls, [])


class TestBatches(unittest.TestCase):
    def test_a_batch_is_twenty_requests_at_most(self) -> None:
        from helpers import graph

        sent = []

        def fake_call(account, method, path, **kwargs):
            sent.append(kwargs["json"]["requests"])
            return {"responses": [{"id": r["id"], "status": 200} for r in kwargs["json"]["requests"]]}

        with mock.patch.object(graph, "call", side_effect=fake_call):
            replies = graph.batch("me", [{"method": "GET", "url": f"/me/messages/{i}"} for i in range(45)])
        self.assertEqual([len(chunk) for chunk in sent], [20, 20, 5])
        self.assertEqual(len(replies), 45)

    def test_a_quote_in_a_search_is_doubled(self) -> None:
        from helpers.graph import quote

        self.assertEqual(quote("tom's"), "tom''s")


if __name__ == "__main__":
    sys.exit(0 if unittest.main(exit=False).result.wasSuccessful() else 1)
