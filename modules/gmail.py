import typing

from helpers.core import edition
from helpers.core.decorators import capture_response
from helpers.core.registry import method_job, register_service
from helpers.core.requirements import Requirement
from helpers.providers.accounts import CREDENTIALS_FILE, GOOGLE_SETUP_HINT
from helpers.providers.mail_core import MailCore
from helpers.providers.mail_google import GoogleMail


@register_service(
    module_name="gmail",
    requires=Requirement(
        files=[CREDENTIALS_FILE],
        pip_modules=["googleapiclient", "google_auth_oauthlib"],
        setup_hint=GOOGLE_SETUP_HINT,
    ),
)
class Gmail:
    """Gmail: the jobs only. The logic is helpers/providers/mail_core.py, shared with Outlook;
    what talks to Google is helpers/providers/mail_google.py."""

    def __init__(self):
        self.core = MailCore(GoogleMail(), "gmail")

    @capture_response
    @method_job
    @edition.on_panel(
        without=("save_attachments",),
        choices={"view": ("list", "full", "thread", "overview")},
        reword=(
            ("of the inbox, or what the attached files say.", "of the inbox."),
            ('unread counts and top senders instead of messages; "attachments" is the text of the best '
             "match's attached files.", "unread counts and top senders instead of messages."),
        ),
    )
    def find_emails(
        self,
        query: str = "",
        sender: str = "",
        subject: str = "",
        label: str = "",
        folder: str = "",
        days_back: int = 0,
        unread_only: bool = False,
        starred: bool = False,
        important: bool = False,
        has_attachment: bool = False,
        max_results: int = 0,
        view: typing.Literal["list", "full", "thread", "overview", "attachments"] = "list",
        save_attachments: bool = False,
        account: str = "",
    ) -> str:
        """
        [EMAIL MANAGEMENT JOB] Finds and reads email. This is the single tool for every
        kind of email lookup — unread mail, recent mail, mail from a person, by label,
        starred, important, or with attachments — and `view` decides how much comes
        back: a list of previews, one full message, a whole conversation, a summary
        of the inbox, or what the attached files say. Combine filters freely; with no
        filters it lists recent inbox mail.

        Args:
            query (str): Raw Gmail search syntax, e.g. 'from:boss subject:report'. Use
                only for things the other filters can't express.
            sender (str): Only mail from this name or address.
            subject (str): Only mail whose subject matches these keywords.
            label (str): Only mail carrying this Gmail label.
            folder (str): Which folder to search: inbox (default), sent, drafts.
            days_back (int): Only mail newer than this many days.
            unread_only (bool): Only unread mail.
            starred (bool): Only starred mail.
            important (bool): Only mail Gmail marked important.
            has_attachment (bool): Only mail with file attachments.
            max_results (int): Cap on how many to return (defaults to 20).
            view (str): How much to return. "list" (the default) is headers and
                previews for several; "full" is the whole body of the best match;
                "thread" is the entire conversation it belongs to; "overview" is
                unread counts and top senders instead of messages; "attachments" is
                the text of the best match's attached files.
            save_attachments (bool): With view "attachments", also save the files to
                the Downloads folder.
            account (str): Google account to use (default: primary).

        Returns:
            str: Matching emails with sender, subject, date and a preview.
        """
        return self.core.find(
            query=query, sender=sender, subject=subject, label=label, folder=folder,
            days_back=days_back, unread_only=unread_only, starred=starred, important=important,
            has_attachment=has_attachment, max_results=max_results, view=view,
            save_attachments=save_attachments, account=account,
        )

    @capture_response
    @method_job
    def list_labels(self, account: str = "") -> str:
        """
        [EMAIL MANAGEMENT JOB] Lists all Gmail labels and folders.

        Args:
            account (str): Google account to use (default: primary).

        Returns:
            str: All label names.
        """
        return self.core.list_labels(account)

    @capture_response
    @method_job(confirms=True)
    @edition.on_panel(
        without=("attach",),
        reword=(
            (" Files can be attached.", ""),
            ("an email address or a contact's name;", "an email address;"),
            ("People to copy on a new message, addresses or contact names.", "People to copy on a new message."),
        ),
    )
    def send_email(
        self,
        to: str = "",
        subject: str = "",
        body: str = "",
        reply_to_query: str = "",
        account: str = "",
        cc: str = "",
        reply_all: bool = False,
        forward_query: str = "",
        attach: str = "",
    ) -> str:
        """
        [EMAIL MANAGEMENT JOB] Sends an email — a new message to an address, a reply
        to a conversation found by reply_to_query, or a forward of one found by
        forward_query. Files can be attached. While sending is switched off it saves
        the message as a Gmail draft instead, so nothing is lost.

        Args:
            to (str): Recipient — an email address or a contact's name; several
                separated by commas. (required for a new message or a forward)
            subject (str): Email subject line (provide subject or body or both).
            body (str): Plain text body of the email; for a forward, the note above
                the forwarded message. (required when replying)
            reply_to_query (str): Search for the email to reply to — a sender, a
                subject, or Gmail search syntax. Set this instead of `to` to reply.
            account (str): Google account to send from (default: primary).
            cc (str): People to copy on a new message, addresses or contact names.
            reply_all (bool): With reply_to_query, answer everyone on the email,
                not only whoever sent it.
            forward_query (str): Search for the email to forward to `to`, with its
                attachments.
            attach (str): Files on this computer to attach, by name or path,
                separated by commas.

        Returns:
            str: Confirmation that the email was sent or saved as draft.
        """
        return self.core.send(
            to=to, subject=subject, body=body, reply_to_query=reply_to_query, account=account,
            cc=cc, reply_all=reply_all, forward_query=forward_query, attach=attach,
        )

    @capture_response
    @method_job(confirms=True)
    def modify_emails(
        self,
        action: typing.Literal[
            "read", "unread", "star", "unstar", "archive", "label", "unlabel", "delete"
        ] = "read",
        query: str = "",
        sender: str = "",
        subject: str = "",
        label: str = "",
        account: str = "",
    ) -> str:
        """
        [EMAIL MANAGEMENT JOB] Changes the state of matching emails: marks them read or
        unread, stars or unstars them, archives them, adds or removes a label, or moves
        them to Trash.

        Args:
            action (str): "read" (the default), "unread", "star", "unstar", "archive",
                "label", "unlabel" or "delete".
            query (str): Gmail search query to find the emails to change.
            sender (str): Filter by sender address or name.
            subject (str): Subject or partial subject to filter.
            label (str): Which label to add or remove. (required for label/unlabel)
            account (str): Google account to use (default: every configured account).

        Returns:
            str: Confirmation with the count of messages changed.
        """
        return self.core.modify(
            action=action, query=query, sender=sender, subject=subject, label=label, account=account,
        )

    @capture_response
    @method_job(confirms={"delete", "send"})
    def manage_drafts(
        self,
        action: typing.Literal["list", "create", "edit", "send", "delete"] = "list",
        draft_id: str = "",
        to: str = "",
        subject: str = "",
        body: str = "",
        account: str = "",
    ) -> str:
        """
        [EMAIL MANAGEMENT JOB] Works with Gmail drafts: list them, create one, edit one,
        send one, or delete one. Editing keeps any field left empty as it was, and the
        draft's conversation and attachments.

        Args:
            action (str): "list" (the default), "create", "edit", "send" or "delete".
            draft_id (str): Which draft to edit, send or delete, as shown by the list action.
            to (str): Recipient address. (required when creating)
            subject (str): Subject line.
            body (str): Plain text body.
            account (str): Google account to use (default: primary).

        Returns:
            str: The draft list, or confirmation of the change.
        """
        return self.core.drafts(
            action=action, draft_id=draft_id, to=to, subject=subject, body=body, account=account,
        )
