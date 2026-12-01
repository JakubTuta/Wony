"""Email, whichever provider holds it.

Everything a mail job does — searching, reading, rendering and fencing what
other people wrote, replying, forwarding, the "save a draft while sending is
off" rule, changing mail behind a gate — lives here once. A backend
(helpers/mail_google.py, helpers/mail_microsoft.py) only speaks its provider's
API: it takes a MailQuery or an Outgoing and returns Msg objects, so the two
providers cannot drift apart in what they do, only in how they talk.
"""
import dataclasses
import re
import typing
from datetime import datetime

from helpers import private_data
from helpers.accounts import Accounts
from helpers.cache import Cache
from helpers.config import Config
from helpers.local_files import OutFile, read_many
from helpers.untrusted import wrap

# The mail modules, one per provider. Anything that reads "all of the user's
# mail" loops over the enabled ones through services().
MODULES = ("gmail", "outlook")

# Tuning knobs, not settings: a user asking "read my email" has no way to judge
# any of these numbers, and the right answer doesn't vary by person.
# How many messages a search returns when the caller doesn't cap it.
_DEFAULT_MAX_RESULTS = 20
# Body text kept per message. Above this, a spoken read-out drags and a
# summarisation request costs tokens for boilerplate and signatures.
_MAX_BODY_CHARS = 1500
# Unread messages the new_email trigger scans. Above the display default so a
# burst of new mail between two polls is announced in full.
_POLL_SCAN_LIMIT = 100
# Unread messages the overview reads headers for to work out who they are from.
# Enough to make "top senders" meaningful without a slow batch on a big backlog.
_OVERVIEW_SENDER_SCAN = 50
# Rows the inbox panel shows — a widget, not an inbox browser.
_INBOX_PANEL_LIMIT = 8
# Attachments past this are not downloaded to be read, and text past this per
# file is cut — a 40-page contract is not read out in one go.
_MAX_ATTACHMENT_BYTES = 15 * 1024 * 1024
_MAX_ATTACHMENT_CHARS = 4000
# Messages a bulk change touches at most; deleting is held lower on purpose.
_CHANGE_CAP = 500
_TRASH_CAP = 100


class Attachment(typing.NamedTuple):
    filename: str
    mime: str
    size: int
    attachment_id: str


@dataclasses.dataclass
class Msg:
    id: str = ""
    thread_id: str = ""
    sender: str = ""
    recipient: str = ""
    cc: typing.List[str] = dataclasses.field(default_factory=list)
    bcc: typing.List[str] = dataclasses.field(default_factory=list)
    subject: str = ""
    date: str = ""
    snippet: str = ""
    plain: str = ""
    html: str = ""
    unread: bool = False
    starred: bool = False
    # The user's own labels or categories; the provider's built-in ones are
    # what unread/starred and the folder already say.
    label_names: typing.List[str] = dataclasses.field(default_factory=list)
    attachments: typing.List[Attachment] = dataclasses.field(default_factory=list)
    account: str = ""
    # What a reply needs to land in the same conversation in the other person's
    # mail app, and to go where the sender asked (Reply-To).
    message_id: str = ""
    references: str = ""
    reply_to: str = ""


@dataclasses.dataclass
class MailQuery:
    """What to look for, in no provider's syntax. `unread` and `starred` are
    three-way: True, False ("not yet read") or None (don't care)."""

    text: str = ""
    sender: str = ""
    subject: str = ""
    participants: typing.List[str] = dataclasses.field(default_factory=list)
    label: str = ""
    # inbox (the default), sent, drafts, starred, important, anywhere.
    folder: str = ""
    days: int = 0
    unread: typing.Optional[bool] = None
    starred: typing.Optional[bool] = None
    important: bool = False
    has_attachment: bool = False


@dataclasses.dataclass
class Outgoing:
    to: str
    subject: str
    body: str
    cc: str = ""
    files: typing.List[OutFile] = dataclasses.field(default_factory=list)
    # The message this answers; the backend threads it.
    reply_to: typing.Optional[Msg] = None
    # The message this passes on, with its attachments; the backend carries them.
    forward_of: typing.Optional[Msg] = None


@dataclasses.dataclass
class Sent:
    draft_id: str = ""
    # Attachments of a forwarded message that were too big to carry.
    left_out: int = 0


class Draft(typing.NamedTuple):
    id: str
    to: str
    subject: str


class LabelMissing(Exception):
    """The account has no such label (or category)."""


class MailBackend(typing.Protocol):
    """One provider's mail API. Every method takes an account name that is
    already resolved, and raises on failure; the core words the failure."""

    provider: str
    app_name: str
    label_word: str  # "label" or "category"
    labels_heading: str
    system_labels: typing.Sequence[str]
    max_send_bytes: int

    def search(self, account: str, query: MailQuery, limit: int, detail: bool = True) -> typing.List[Msg]:
        """Newest-first matches. detail=False is enough for sender and subject."""

    def ids(self, account: str, query: MailQuery, cap: int) -> typing.List[str]: ...

    def count(self, account: str, query: MailQuery) -> int: ...

    def thread(self, account: str, query: MailQuery) -> typing.List[Msg]:
        """The whole conversation of the best match, or []."""

    def attachment(self, account: str, msg: Msg, att: Attachment) -> bytes: ...

    def labels(self, account: str) -> typing.List[str]: ...

    def modify(self, account: str, ids: typing.List[str], action: str, label: str = "") -> int:
        """read, unread, star, unstar, archive, label, unlabel or delete. Returns
        how many changed; raises LabelMissing for an unknown label."""

    def send(self, account: str, out: Outgoing, draft_only: bool) -> Sent: ...

    def drafts(self, account: str) -> typing.List[Draft]: ...

    def edit_draft(self, account: str, draft_id: str, to: str, subject: str, body: str) -> typing.Tuple[str, str, int]:
        """Change what is not empty. Returns (to, subject, attachments lost)."""

    def send_draft(self, account: str, draft_id: str) -> None: ...

    def delete_draft(self, account: str, draft_id: str) -> None: ...


# ---------------------------------------------------------------- small helpers


def as_int(value: typing.Any, fallback: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return fallback


def strip_html(html_str: str) -> str:
    text = re.sub(r"<[^>]+>", " ", html_str)
    return re.sub(r"\s+", " ", text).strip()


def parse_date(value: str) -> datetime:
    try:
        dt = datetime.fromisoformat(value.strip()) if value else datetime.min
        return dt.replace(tzinfo=None) if dt.tzinfo is not None else dt
    except (ValueError, AttributeError):
        return datetime.min


def save_unique(folder: str, filename: str, data: bytes) -> str:
    """Write `data` into `folder` without replacing a file already there."""
    import os

    safe = os.path.basename(filename) or "attachment"
    stem, ext = os.path.splitext(safe)
    path = os.path.join(folder, safe)
    counter = 1
    while os.path.exists(path):
        path = os.path.join(folder, f"{stem} ({counter}){ext}")
        counter += 1
    with open(path, "wb") as fh:
        fh.write(data)
    return path


def _address(person: str) -> str:
    """'Marta K. <Marta@X.com>' -> 'marta@x.com'."""
    from email.utils import parseaddr

    return parseaddr(person)[1].lower()


def reply_recipients(msg: Msg, own: str, reply_all: bool) -> typing.Tuple[str, str]:
    """(to, cc) for a reply to `msg`: whoever it asks answers go to, else the
    sender. With reply_all, everyone else on it too — never the user themselves."""
    from email.utils import getaddresses

    sent_by_me = _address(msg.sender) == own.lower() and bool(msg.recipient)
    to_people = [msg.recipient] if sent_by_me else [msg.reply_to or msg.sender]
    cc_people: typing.List[str] = []
    if reply_all:
        if not sent_by_me:
            to_people.append(msg.recipient)
        cc_people = list(msg.cc)

    def _clean(entries: typing.List[str], taken: typing.Set[str]) -> typing.List[str]:
        out = []
        for entry in entries:
            for name, address in getaddresses([entry]):
                if address and address.lower() not in taken and address.lower() != own.lower():
                    taken.add(address.lower())
                    out.append(f"{name} <{address}>" if name else address)
        return out

    taken: typing.Set[str] = set()
    return ", ".join(_clean(to_people, taken)), ", ".join(_clean(cc_people, taken))


def sender_name(raw: str) -> str:
    """'Marta K. <marta@x.com>' -> 'Marta K.'; falls back to the bare address."""
    from email.utils import parseaddr

    name, address = parseaddr(raw)
    return name or address or raw


# What each state change searches for first, so it cannot touch mail it would
# not change (marking read mail read, starring what is already starred). Only
# archive is confined to the inbox: every other change is a state the user
# names, and confining it would silently skip the mail they meant.
_STATE_CHANGES: typing.Dict[str, typing.Dict[str, typing.Any]] = {
    "read": {"only": {"unread": True}, "verb": "marked as read"},
    "unread": {"only": {"unread": False}, "verb": "marked as unread"},
    "star": {"only": {"starred": False}, "verb": "starred"},
    "unstar": {"only": {"starred": True}, "verb": "unstarred"},
    "archive": {"only": {}, "verb": "archived", "folder": "inbox"},
}


class MailCore:
    """All the mail logic, for one backend. `module` is the switch name
    (gmail, outlook): it picks the write gate, the privacy setting and the words."""

    def __init__(self, backend: MailBackend, module: str) -> None:
        self.backend = backend
        self.module = module

    # ------------------------------------------------------------ settings

    def _write_allowed(self) -> bool:
        return bool(Config.module_settings(self.module).get("allow_write", False))

    def _write_disabled_note(self, what: str) -> str:
        from helpers.settings import where

        return f"{what} is switched off. Turn on {where(f'modules.{self.module}.allow_write')} to allow it."

    def _names(self, account: str) -> typing.List[str]:
        """The named account, else every account of this provider: an
        unspecified account searches all. Raises when none is configured."""
        return Accounts.targets(self.backend.provider, account)

    # ---------------------------------------------------------- formatting

    @staticmethod
    def _format_sender(sender: str) -> str:
        return sender.split("<")[0].strip()

    @staticmethod
    def format_time(time: str) -> str:
        try:
            return datetime.fromisoformat(time).strftime("%Y-%m-%d %H:%M")
        except ValueError:
            return time

    def _format_message(self, message: Msg, verbose: bool = False, max_body: int = 0) -> str:
        sender = self._format_sender(message.sender.strip()) if message.sender else "Unknown"
        date = self.format_time(message.date.strip()) if message.date else "Unknown date"
        subject = message.subject.strip() if message.subject else "(no subject)"
        parts = [f"From: {sender}", f"Date: {date}", f"Subject: {subject}"]

        if verbose:
            if message.account and len(Accounts.names(self.backend.provider)) > 1:
                parts.append(f"Account: {message.account}")
            if message.recipient:
                parts.append(f"To: {message.recipient.strip()}")
            if message.cc:
                parts.append(f"CC: {', '.join(message.cc)}")
            if message.bcc:
                parts.append(f"BCC: {', '.join(message.bcc)}")
            if message.label_names:
                parts.append(f"{self.backend.labels_heading}: {', '.join(message.label_names)}")
            parts.append(f"Read: {'No' if message.unread else 'Yes'}")
            if message.attachments:
                parts.append(f"Attachments: {', '.join(a.filename for a in message.attachments)}")

            body = (message.plain or "").strip() or strip_html(message.html) or (message.snippet or "").strip()
            if body:
                limit = max_body if max_body > 0 else 3000
                if len(body) > limit:
                    body = body[:limit] + "..."
                parts.append(f"Body:\n    {body}")

        return "\n  ".join(parts)

    def _render(self, messages: typing.List[Msg], header: str, audio: bool) -> str:
        lines = [header, f"Found {len(messages)} email(s)."]
        # Whole bodies are for the model to summarise. A list the user reads as
        # it is (helpers/private_data.py) is senders and subjects.
        verbose = not audio and not private_data.covers(self.module)
        max_body = _MAX_BODY_CHARS if audio else 0
        for msg in messages:
            lines.append("")
            lines.append(self._format_message(msg, verbose=verbose, max_body=max_body))
        if not messages:
            return "\n".join(lines)
        # Senders, subjects and bodies are all written by other people.
        return "\n".join(lines[:2]) + "\n" + wrap("\n".join(lines[2:]), "email")

    # -------------------------------------------------------------- search

    @staticmethod
    def _sorted_desc(messages: typing.List[Msg]) -> typing.List[Msg]:
        return sorted(messages, key=lambda m: parse_date(m.date), reverse=True)

    def _search(self, query: MailQuery, limit: int, account: str, detail: bool = True) -> typing.List[Msg]:
        """Run the query across the target account(s), tag each message with its
        account, and return them newest-first."""
        if limit <= 0:
            limit = _DEFAULT_MAX_RESULTS
        out: typing.List[Msg] = []
        for name in self._names(account):
            for msg in self.backend.search(name, query, limit, detail):
                msg.account = name
                out.append(msg)
        return self._sorted_desc(out)

    def _find_latest(self, query: MailQuery, account: str) -> typing.Optional[typing.Tuple[str, Msg]]:
        """Newest match across the target account(s), with the account holding it.

        Write jobs must act on that account: an unspecified account searches
        every one, so replying via the default account would answer an email
        it never received.
        """
        best: typing.Optional[typing.Tuple[str, Msg]] = None
        for name in self._names(account):
            msgs = self._sorted_desc(self.backend.search(name, query, 10))
            if not msgs:
                continue
            msgs[0].account = name
            if best is None or parse_date(msgs[0].date) > parse_date(best[1].date):
                best = (name, msgs[0])
        return best

    def _find_ids(self, query: MailQuery, account: str, cap: int) -> typing.List[typing.Tuple[str, typing.List[str]]]:
        """(account, message ids) per account, for a bulk operation."""
        found = []
        for name in self._names(account):
            ids = self.backend.ids(name, query, cap)
            if ids:
                found.append((name, ids))
        return found

    def new_messages(self, seen: typing.Set[str], important_only: bool = False) -> typing.List[Msg]:
        """Unread inbox mail from the last day whose ids are not in `seen`, across
        every account — for the new_email trigger. `important_only` keeps to
        what the provider itself marks important."""
        query = MailQuery(unread=True, days=1, important=important_only)
        return [m for m in self._search(query, _POLL_SCAN_LIMIT, "") if m.id not in seen]

    def search_messages(self, query: MailQuery, max_results: int = 0, account: str = "") -> typing.List[Msg]:
        """A search for callers outside the jobs: the same lookup before it
        became words, for code that needs the fields (helpers/triggers.py,
        helpers/people.py, helpers/learn.py)."""
        return self._search(query, max_results, account)

    def inbox_snapshot(self, account: str = "") -> typing.Dict[str, typing.Any]:
        """Unread mail as data, for the inbox panel.

        Not a job: find_emails writes a sentence, which has nowhere to put a
        per-message sender/subject row. Same search, structure kept.
        """
        try:
            unread = MailQuery(unread=True)
            total = sum(
                self.backend.count(name, dataclasses.replace(unread, folder="inbox"))
                for name in self._names(account)
            )
            messages = self._search(unread, _INBOX_PANEL_LIMIT, account)
        except Exception as e:
            return {"unread_total": 0, "messages": [], "error": str(e)}

        return {
            "unread_total": total,
            "messages": [
                {
                    "id": m.id,
                    "sender": sender_name(m.sender),
                    "subject": m.subject.strip() or "(no subject)",
                    "snippet": m.snippet,
                    "date": m.date,
                }
                for m in messages
            ],
            "error": None,
        }

    # ---------------------------------------------------------------- read

    def find(
        self, query: str = "", sender: str = "", subject: str = "", label: str = "", folder: str = "",
        days_back: int = 0, unread_only: bool = False, starred: bool = False, important: bool = False,
        has_attachment: bool = False, max_results: int = 0, view: str = "list",
        save_attachments: bool = False, account: str = "",
    ) -> str:
        wanted = (view or "list").strip().lower()
        locator = MailQuery(text=query, sender=sender, subject=subject)
        if wanted == "overview":
            return self._overview(locator, account)
        if wanted == "full":
            return self._read_one(dataclasses.replace(locator, folder=folder), account)
        if wanted == "thread":
            return self._read_thread(query, subject, account)
        if wanted == "attachments":
            return self._read_attachments(dataclasses.replace(locator, folder=folder), save_attachments, account)
        if wanted != "list":
            return f"Unknown view '{view}'. Use list, full, thread, overview or attachments."

        described: typing.List[str] = []
        if query:
            described.append(f"matching '{query}'")
        if sender:
            described.append(f"from {sender}")
        if subject:
            described.append(f"about '{subject}'")
        if label:
            described.append(f"labelled '{label}'")
        if unread_only:
            described.append("unread")
        if starred:
            described.append("starred")
        if important:
            described.append("important")
        if has_attachment:
            described.append("with attachments")
        days = as_int(days_back)
        if days > 0:
            described.append(f"from the past {days} day(s)")

        # label/starred/important are cross-folder; forcing the inbox on them
        # silently hides everything filed elsewhere.
        where_to = folder or ("anywhere" if (label or starred or important) else "")
        wanted_query = dataclasses.replace(
            locator, label=label, folder=where_to, days=max(days, 0),
            unread=True if unread_only else None, starred=True if starred else None,
            important=important, has_attachment=has_attachment,
        )
        messages = self._search(wanted_query, as_int(max_results), account)
        folder_label = f" in {folder}" if folder else ""
        criteria = (" " + ", ".join(described)) if described else ""
        return self._render(messages, f"Emails{criteria}{folder_label}:", Cache.get_audio())

    def _read_one(self, query: MailQuery, account: str) -> str:
        """The full body of the most recent matching email (view="full").

        With no filters this is the latest email in the folder, so it also
        answers "read my last email" / "what was the last thing I sent"."""
        messages = self._search(query, 10, account)
        if not messages:
            return "No matching email found."
        max_body = _MAX_BODY_CHARS if Cache.get_audio() else 0
        return wrap(self._format_message(messages[0], verbose=True, max_body=max_body), "email")

    def _read_attachments(self, query: MailQuery, save: bool, account: str) -> str:
        """The attached files of the newest matching email that has any (view="attachments")."""
        from helpers.paths import downloads_dir
        from helpers.text_extract import extract_bytes

        found = self._find_latest(dataclasses.replace(query, has_attachment=True), account)
        if found is None:
            return "No matching email with attachments found."
        name, msg = found
        if not msg.attachments:
            return f"'{wrap(msg.subject, 'email subject')}' has no attached files."

        blocks, saved = [], []
        for att in msg.attachments:
            if att.size > _MAX_ATTACHMENT_BYTES:
                blocks.append(f"[{att.filename}] too large to read ({att.size // 1_000_000} MB).")
                continue
            data = self.backend.attachment(name, msg, att)
            if save:
                saved.append(save_unique(downloads_dir(), att.filename, data))
            text = extract_bytes(data, att.filename, att.mime)
            if text:
                cut = text[:_MAX_ATTACHMENT_CHARS] + ("…" if len(text) > _MAX_ATTACHMENT_CHARS else "")
                blocks.append(f"[{att.filename}]\n{cut}")
            else:
                blocks.append(f"[{att.filename}] {att.mime} — no text I can read.")

        header = (
            f"Attachments of '{wrap(msg.subject, 'email subject')}' "
            f"from {wrap(self._format_sender(msg.sender), 'email sender')}:"
        )
        footer = f"\nSaved to: {', '.join(saved)}" if saved else ""
        # Attached files are written by the sender.
        return header + "\n" + wrap("\n\n".join(blocks), "email attachment") + footer

    def _overview(self, locator: MailQuery, account: str) -> str:
        """How much unread mail there is and who it is from (view="overview").

        `locator` narrows it the same way it narrows the list view, so the daily
        briefing can ask for "unread since yesterday" and get a summary rather
        than a wall of previews.
        """
        names = self._names(account)
        unread = dataclasses.replace(locator, unread=True)
        unread_total = 0
        per_account: typing.List[str] = []
        attachments = 0
        senders: typing.Dict[str, int] = {}

        for name in names:
            count = self.backend.count(name, unread)
            unread_total += count
            per_account.append(f"{name}: {count}")
            attachments += self.backend.count(name, MailQuery(has_attachment=True, days=7))
            for msg in self.backend.search(name, unread, _OVERVIEW_SENDER_SCAN, detail=False):
                who = self._format_sender(msg.sender or "Unknown")
                senders[who] = senders.get(who, 0) + 1

        headline = f"You have {unread_total} unread email(s)"
        if len(names) > 1:
            headline += " — " + ", ".join(per_account)
        headline += "."

        lines = [headline, f"With attachments (last 7 days): {attachments}"]
        top = sorted(senders.items(), key=lambda item: item[1], reverse=True)[:5]
        if top:
            senders_line = ", ".join(f"{who} ({count})" for who, count in top)
            lines.append("Top unread senders: " + wrap(senders_line, "email sender"))
        return "\n".join(lines)

    def _read_thread(self, query: str, subject: str, account: str) -> str:
        """The whole conversation the best match belongs to, oldest message
        first (view="thread")."""
        if not query and not subject:
            return "Please provide a query or subject to find the thread."

        wanted = MailQuery(text=query) if query else MailQuery(subject=subject)
        thread: typing.List[Msg] = []
        for name in self._names(account):
            thread = self.backend.thread(name, wanted)
            if thread:
                break
        if not thread:
            return "No matching email found."

        thread.sort(key=lambda m: parse_date(m.date))
        max_body = _MAX_BODY_CHARS if Cache.get_audio() else 0
        lines = []
        for i, message in enumerate(thread, 1):
            lines.append(f"\n--- Message {i} ---")
            lines.append(self._format_message(message, verbose=True, max_body=max_body))
        return f"Thread with {len(thread)} message(s):\n" + wrap("\n".join(lines), "email")

    def list_labels(self, account: str = "") -> str:
        word = self.backend.label_word
        names: typing.List[str] = []
        for name in self._names(account):
            names.extend(self.backend.labels(name))
        names = list(dict.fromkeys(names))

        if Cache.get_audio():
            return (
                f"You have {len(names)} custom {word}(s): "
                + (", ".join(names) if names else "none") + "."
            )
        lines = [f"System {word}s: {', '.join(self.backend.system_labels)}"]
        if names:
            lines.append(f"Custom {word}s ({len(names)}):")
            lines.extend(f"  {name}" for name in sorted(names))
        else:
            lines.append(f"No custom {word}s.")
        return "\n".join(lines)

    # ---------------------------------------------------------------- send

    def send(
        self, to: str = "", subject: str = "", body: str = "", reply_to_query: str = "",
        account: str = "", cc: str = "", reply_all: bool = False, forward_query: str = "",
        attach: str = "",
    ) -> str:
        files, problem = read_many(attach or "", self.backend.max_send_bytes)
        if problem:
            return problem
        if reply_to_query:
            return self._reply(reply_to_query, body, account, reply_all, files)
        if forward_query:
            return self._forward(forward_query, to, body, account, files)

        if not to:
            return "Error: Recipient address (to) is required."
        addresses, problem = self._addresses(to, account)
        if problem:
            return problem
        to = ", ".join(addresses)
        copied = ""
        if cc:
            copies, problem = self._addresses(cc, account)
            if problem:
                return problem
            copied = ", ".join(copies)
        if not subject and not body:
            return "Error: Email must have a subject or body."

        subj = subject or "(no subject)"
        return self._deliver(
            account, Outgoing(to, subj, body or "", copied, files),
            f"Email sent to {to} with subject '{subj}'.",
        )

    def _addresses(self, names: str, account: str) -> typing.Tuple[typing.List[str], str]:
        """Contact names to addresses. Contacts are Google's, so another
        provider's account name is never passed on as a Google one."""
        from modules.contacts import resolve_addresses

        return resolve_addresses(names, account if self.backend.provider == "google" else "")

    def _reply(
        self, reply_to_query: str, reply_body: str, account: str, reply_all: bool,
        files: typing.List[OutFile],
    ) -> str:
        """Reply to the newest email matching reply_to_query, or save it as a
        draft when sending is switched off."""
        if not reply_body:
            return "Error: a reply needs a body."
        try:
            found = self._find_latest(MailQuery(text=reply_to_query), account)
        except Exception as e:
            return f"Error searching for message: {e}"
        if found is None:
            return "No matching email found to reply to."

        name, msg = found
        reply_subject = msg.subject if msg.subject.lower().startswith("re:") else f"Re: {msg.subject}"
        to, copied = reply_recipients(msg, Accounts.record(name).get("email", ""), reply_all)
        return self._deliver(
            name, Outgoing(to, reply_subject, reply_body, copied, files, reply_to=msg),
            f"Reply sent to {to} in thread '{reply_subject}'.",
        )

    def _forward(self, query: str, to: str, note: str, account: str, files: typing.List[OutFile]) -> str:
        """Forward the newest email matching `query`, attachments included."""
        if not to:
            return "Error: Who should I forward it to? (to)"
        addresses, problem = self._addresses(to, account)
        if problem:
            return problem
        to = ", ".join(addresses)
        try:
            found = self._find_latest(MailQuery(text=query), account)
        except Exception as e:
            return f"Error searching for message: {e}"
        if found is None:
            return "No matching email found to forward."

        name, msg = found
        subject = msg.subject if msg.subject.lower().startswith("fwd:") else f"Fwd: {msg.subject}"
        return self._deliver(
            name, Outgoing(to, subject, note, files=files, forward_of=msg),
            f"Forwarded '{msg.subject}' to {to}.",
        )

    def _deliver(self, account: str, out: Outgoing, sent: str) -> str:
        """Send the message and answer `sent`, or save it as a draft while sending
        is switched off — a message the user asked for is never just dropped."""
        name = Accounts.resolve(account or None, self.backend.provider)
        if not self._write_allowed():
            try:
                self.backend.send(name, out, draft_only=True)
            except Exception as e:
                return f"Sending is switched off; saving a draft also failed: {e}"
            return (
                f"Saved as a draft instead — To: {out.to}, Subject: '{out.subject}'.\n"
                + self._write_disabled_note("Sending email")
            )
        try:
            result = self.backend.send(name, out, draft_only=False)
        except Exception as e:
            return f"Failed to send email: {e}"
        if result.left_out:
            sent += f" {result.left_out} attachment(s) were too big to include."
        return sent

    # -------------------------------------------------------------- change

    def modify(
        self, action: str = "read", query: str = "", sender: str = "", subject: str = "",
        label: str = "", account: str = "",
    ) -> str:
        wanted = (action or "read").strip().lower()
        if not self._write_allowed():
            return self._write_disabled_note("Changing email")

        locator = MailQuery(text=query, sender=sender, subject=subject)

        if wanted in ("delete", "trash"):
            # Deletes need a locator: an empty one would trash the whole inbox.
            if not (query or sender or subject):
                return "Error: Provide at least one of query, sender, or subject."
            return self._trash(locator, account)

        if wanted in ("label", "unlabel"):
            if not label:
                return f"Error: '{self.backend.label_word}' is required for action '{wanted}'."
            return self._apply_label(wanted, locator, label, account)

        spec = _STATE_CHANGES.get(wanted)
        if spec is None:
            return (
                f"Unknown action '{action}'. Use read, unread, star, unstar, "
                "archive, label, unlabel or delete."
            )
        scoped = dataclasses.replace(locator, folder=spec.get("folder", "anywhere"), **spec["only"])
        try:
            per_account = self._find_ids(scoped, account, _CHANGE_CAP)
        except Exception as e:
            return f"Error searching for messages: {e}"
        if not per_account:
            return "No messages matched."

        changed = sum(self.backend.modify(name, ids, wanted) for name, ids in per_account)
        return f"{changed} message(s) {spec['verb']}."

    def _apply_label(self, action: str, locator: MailQuery, label: str, account: str) -> str:
        """Add or remove one label (category) across every matching message."""
        try:
            per_account = self._find_ids(dataclasses.replace(locator, folder="anywhere"), account, _CHANGE_CAP)
        except Exception as e:
            return f"Error searching for messages: {e}"
        if not per_account:
            return "No messages matched."

        changed = 0
        missing: typing.List[str] = []
        for name, ids in per_account:
            try:
                changed += self.backend.modify(name, ids, action, label)
            except LabelMissing:
                missing.append(name)

        if not changed and missing:
            return f"No {self.backend.label_word} called '{label}' in {', '.join(missing)}."
        verb = "labelled" if action == "label" else "unlabelled"
        return f"{changed} message(s) {verb} '{label}'."

    def _trash(self, locator: MailQuery, account: str) -> str:
        try:
            per_account = self._find_ids(locator, account, _TRASH_CAP)
        except Exception as e:
            return f"Error searching for messages: {e}"
        if not per_account:
            return "No messages matched."
        trashed = sum(self.backend.modify(name, ids, "delete") for name, ids in per_account)
        return f"Moved {trashed} message(s) to trash."

    # -------------------------------------------------------------- drafts

    def drafts(
        self, action: str = "list", draft_id: str = "", to: str = "", subject: str = "",
        body: str = "", account: str = "",
    ) -> str:
        wanted = (action or "list").strip().lower()
        name = Accounts.resolve(account or None, self.backend.provider)

        if wanted == "list":
            try:
                found = self.backend.drafts(name)
            except Exception as e:
                return f"Error listing drafts: {e}"
            if not found:
                return "No drafts found."
            lines = [f"Drafts ({len(found)}):"]
            lines.extend(f"  [{d.id}] To: {d.to}  Subject: {d.subject}" for d in found)
            return "\n".join(lines)

        if wanted == "create":
            if not to:
                return "Error: Recipient address (to) is required."
            if not subject and not body:
                return "Error: A draft needs a subject or a body."
            try:
                made = self.backend.send(name, Outgoing(to, subject or "(no subject)", body or ""), draft_only=True)
            except Exception as e:
                return f"Failed to create draft: {e}"
            return f"Draft created (id: {made.draft_id}) — To: {to}, Subject: '{subject or '(no subject)'}'."

        if wanted == "edit":
            if not draft_id:
                return "Error: draft_id is required — use action 'list' to see them."
            try:
                new_to, new_subject, left_out = self.backend.edit_draft(name, draft_id, to.strip(), subject.strip(), body)
            except Exception as e:
                return f"Failed to update draft: {e}"
            lost = f" {left_out} attachment(s) were too big to keep." if left_out else ""
            return f"Draft [{draft_id}] updated — To: {new_to}, Subject: '{new_subject}'.{lost}"

        if wanted == "send":
            if not self._write_allowed():
                return self._write_disabled_note("Sending a draft")
            if not draft_id:
                return "Error: draft_id is required — use action 'list' to see them."
            try:
                self.backend.send_draft(name, draft_id)
            except Exception as e:
                return f"Failed to send draft: {e}"
            return f"Draft [{draft_id}] sent."

        if wanted == "delete":
            # Creating and editing drafts stay ungated: with allow_write off,
            # saving a draft is what sending falls back to. Deleting one
            # destroys something the user wrote.
            if not self._write_allowed():
                return self._write_disabled_note("Deleting a draft")
            if not draft_id:
                return "Error: draft_id is required — use action 'list' to see them."
            try:
                self.backend.delete_draft(name, draft_id)
            except Exception as e:
                return f"Failed to delete draft: {e}"
            return f"Draft [{draft_id}] deleted."

        return f"Unknown action '{action}'. Use list, create, edit, send or delete."


# --------------------------------------------------- across every mail module


def services() -> typing.List[MailCore]:
    """The cores of the mail modules that are switched on and running."""
    from helpers.registry import ServiceRegistry

    cores = []
    for module in MODULES:
        if not Config.is_module_enabled(module):
            continue
        service = ServiceRegistry.get_service_instance(module)
        if service is not None:
            cores.append(service.core)
    return cores


def inbox_all() -> typing.Dict[str, typing.Any]:
    """The inbox panel's data, from every mail module together."""
    snapshots = [core.inbox_snapshot() for core in services()]
    rows = [row for snap in snapshots for row in snap["messages"]]
    rows.sort(key=lambda row: parse_date(row["date"]), reverse=True)
    errors = [snap["error"] for snap in snapshots if snap["error"]]
    return {
        "unread_total": sum(snap["unread_total"] for snap in snapshots),
        "messages": rows[:_INBOX_PANEL_LIMIT],
        "error": errors[0] if errors and len(errors) == len(snapshots) else None,
    }


def search_all(query: MailQuery, max_results: int = 0) -> typing.List[Msg]:
    """One search across every mail module, newest first. A module that fails
    is skipped: one service being down must not lose the rest."""
    found: typing.List[Msg] = []
    for core in services():
        try:
            found.extend(core.search_messages(query, max_results))
        except Exception:
            continue
    found = MailCore._sorted_desc(found)
    return found[:max_results] if max_results > 0 else found
