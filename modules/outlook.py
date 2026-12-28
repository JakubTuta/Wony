import typing

from helpers.core import edition
from helpers.core.decorators import capture_response
from helpers.core.registry import method_job, register_service
from helpers.core.requirements import Requirement
from helpers.providers.mail_core import MailCore
from helpers.providers.mail_microsoft import GraphMail

# What the user says about Outlook mail, in the neutral words the shared core
# (helpers/providers/mail_core.py) uses.
_ACTIONS = {
    "read": "read", "unread": "unread", "flag": "star", "unflag": "unstar", "archive": "archive",
    "categorize": "label", "uncategorize": "unlabel", "delete": "delete",
}


@register_service(
    module_name="outlook",
    requires=Requirement(
        pip_modules=["msal"],
        setup_hint="Open Settings → Accounts and add a Microsoft account.",
    ),
)
class Outlook:
    """Outlook mail: the jobs only. The logic is helpers/providers/mail_core.py, shared with
    Gmail; what talks to Microsoft is helpers/providers/mail_microsoft.py."""

    def __init__(self):
        self.core = MailCore(GraphMail(), "outlook")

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
    def find_outlook_emails(
        self,
        query: str = "",
        sender: str = "",
        subject: str = "",
        category: str = "",
        folder: str = "",
        days_back: int = 0,
        unread_only: bool = False,
        flagged: bool = False,
        important: bool = False,
        has_attachment: bool = False,
        max_results: int = 0,
        view: typing.Literal["list", "full", "thread", "overview", "attachments"] = "list",
        save_attachments: bool = False,
        account: str = "",
    ) -> str:
        """
        [OUTLOOK MAIL JOB] Finds and reads email in Outlook or Hotmail. This is the single
        tool for every kind of lookup there — unread mail, recent mail, mail from a person,
        by category, flagged, important, or with attachments — and `view` decides how much
        comes back: a list of previews, one full message, a whole conversation, a summary
        of the inbox, or what the attached files say. With no filters it lists recent
        inbox mail.

        Args:
            query (str): Words to search for in the mail.
            sender (str): Only mail from this name or address.
            subject (str): Only mail whose subject matches these keywords.
            category (str): Only mail carrying this Outlook category.
            folder (str): Which folder to search: inbox (default), sent, drafts, archive.
            days_back (int): Only mail newer than this many days.
            unread_only (bool): Only unread mail.
            flagged (bool): Only flagged mail.
            important (bool): Only mail in the Focused inbox.
            has_attachment (bool): Only mail with file attachments.
            max_results (int): Cap on how many to return (defaults to 20).
            view (str): How much to return. "list" (the default) is headers and
                previews for several; "full" is the whole body of the best match;
                "thread" is the entire conversation it belongs to; "overview" is
                unread counts and top senders instead of messages; "attachments" is
                the text of the best match's attached files.
            save_attachments (bool): With view "attachments", also save the files to
                the Downloads folder.
            account (str): Microsoft account to use (default: every Microsoft account).

        Returns:
            str: Matching emails with sender, subject, date and a preview.
        """
        return self.core.find(
            query=query, sender=sender, subject=subject, label=category, folder=folder,
            days_back=days_back, unread_only=unread_only, starred=flagged, important=important,
            has_attachment=has_attachment, max_results=max_results, view=view,
            save_attachments=save_attachments, account=account,
        )

    @capture_response
    @method_job
    def list_outlook_categories(self, account: str = "") -> str:
        """
        [OUTLOOK MAIL JOB] Lists the Outlook categories and the standard mail folders.

        Args:
            account (str): Microsoft account to use (default: every Microsoft account).

        Returns:
            str: All category names.
        """
        return self.core.list_labels(account)

    @capture_response
    @method_job(confirms=True)
    @edition.on_panel(without=("attach",), reword=((" Files can be attached.", ""),))
    def send_outlook_email(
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
        [OUTLOOK MAIL JOB] Sends an email from an Outlook or Hotmail account — a new message
        to an address, a reply to a conversation found by reply_to_query, or a forward of one
        found by forward_query. Files can be attached. While sending is switched off it saves
        the message as an Outlook draft instead, so nothing is lost.

        Args:
            to (str): Recipient — an email address; several separated by commas.
                (required for a new message or a forward)
            subject (str): Email subject line (provide subject or body or both).
            body (str): Plain text body of the email; for a forward, the note above
                the forwarded message. (required when replying)
            reply_to_query (str): Words that find the email to reply to — a sender or a
                subject. Set this instead of `to` to reply.
            account (str): Microsoft account to send from (default: the default one).
            cc (str): People to copy on a new message.
            reply_all (bool): With reply_to_query, answer everyone on the email,
                not only whoever sent it.
            forward_query (str): Words that find the email to forward to `to`, with its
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
    def modify_outlook_emails(
        self,
        action: typing.Literal[
            "read", "unread", "flag", "unflag", "archive", "categorize", "uncategorize", "delete"
        ] = "read",
        query: str = "",
        sender: str = "",
        subject: str = "",
        category: str = "",
        account: str = "",
    ) -> str:
        """
        [OUTLOOK MAIL JOB] Changes the state of matching Outlook emails: marks them read or
        unread, flags or unflags them, archives them, adds or removes a category, or moves
        them to Deleted Items.

        Args:
            action (str): "read" (the default), "unread", "flag", "unflag", "archive",
                "categorize", "uncategorize" or "delete".
            query (str): Words that find the emails to change.
            sender (str): Filter by sender address or name.
            subject (str): Subject or partial subject to filter.
            category (str): Which category to add or remove. (required for categorize/uncategorize)
            account (str): Microsoft account to use (default: every Microsoft account).

        Returns:
            str: Confirmation with the count of messages changed.
        """
        return self.core.modify(
            action=_ACTIONS.get(action, action), query=query, sender=sender, subject=subject,
            label=category, account=account,
        )

    @capture_response
    @method_job(confirms={"delete", "send"})
    def manage_outlook_drafts(
        self,
        action: typing.Literal["list", "create", "edit", "send", "delete"] = "list",
        draft_id: str = "",
        to: str = "",
        subject: str = "",
        body: str = "",
        account: str = "",
    ) -> str:
        """
        [OUTLOOK MAIL JOB] Works with Outlook drafts: list them, create one, edit one, send
        one, or delete one. Editing keeps any field left empty as it was.

        Args:
            action (str): "list" (the default), "create", "edit", "send" or "delete".
            draft_id (str): Which draft to edit, send or delete, as shown by the list action.
            to (str): Recipient address. (required when creating)
            subject (str): Subject line.
            body (str): Plain text body.
            account (str): Microsoft account to use (default: the default one).

        Returns:
            str: The draft list, or confirmation of the change.
        """
        return self.core.drafts(
            action=action, draft_id=draft_id, to=to, subject=subject, body=body, account=account,
        )
