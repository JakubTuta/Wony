import base64
import dataclasses
import email.message
import re
import typing
from datetime import datetime

from helpers import private_data
from helpers.accounts import CREDENTIALS_FILE, GoogleAccounts
from helpers.cache import Cache
from helpers.config import Config
from helpers.decorators import capture_response
from helpers.registry import method_job, register_service
from helpers.requirements import Requirement
from helpers.untrusted import wrap


_METADATA_HEADERS = ["From", "To", "Cc", "Bcc", "Subject", "Date"]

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
# Files carried on an outgoing message, together. Gmail refuses 25 MB once the
# attachments are encoded, which makes them a third bigger.
_MAX_SEND_BYTES = 18 * 1024 * 1024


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
    label_names: typing.List[str] = dataclasses.field(default_factory=list)
    attachments: typing.List["Attachment"] = dataclasses.field(default_factory=list)
    account: str = ""
    # What a reply needs to land in the same conversation in the other person's
    # mail app, and to go where the sender asked (Reply-To).
    message_id: str = ""
    references: str = ""
    reply_to: str = ""


class Attachment(typing.NamedTuple):
    filename: str
    mime: str
    size: int
    attachment_id: str


def _walk_parts(payload: dict) -> typing.Tuple[str, str, typing.List[Attachment]]:
    """Walk MIME payload tree, return (plain_text, html_text, attachments)."""
    plain_parts: typing.List[str] = []
    html_parts: typing.List[str] = []
    attachments: typing.List[Attachment] = []

    def _walk(part: dict) -> None:
        mime = part.get("mimeType", "")
        body = part.get("body", {})
        filename = part.get("filename", "")

        if filename:
            attachments.append(Attachment(
                filename, mime, int(body.get("size", 0) or 0), body.get("attachmentId", ""),
            ))
            return

        if "parts" in part:
            for sub in part["parts"]:
                _walk(sub)
            return

        data = body.get("data", "")
        if not data:
            return

        try:
            text = base64.urlsafe_b64decode(data + "==").decode("utf-8", errors="replace")
        except Exception:
            return

        if mime == "text/plain":
            plain_parts.append(text)
        elif mime == "text/html":
            html_parts.append(text)

    _walk(payload)
    return "".join(plain_parts), "".join(html_parts), attachments


def _save_unique(folder: str, filename: str, data: bytes) -> str:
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


def _parse_raw(raw: dict, label_map: typing.Dict[str, str]) -> Msg:
    """Parse a raw Gmail API message dict into a Msg."""
    from email.utils import parsedate_to_datetime

    msg = Msg(
        id=raw.get("id", ""),
        thread_id=raw.get("threadId", ""),
        snippet=raw.get("snippet", ""),
    )

    payload = raw.get("payload", {})
    for h in payload.get("headers", []):
        name = h.get("name", "").lower()
        value = h.get("value", "")
        if name == "from":
            msg.sender = value
        elif name == "to":
            msg.recipient = value
        elif name == "cc":
            msg.cc = [x.strip() for x in value.split(",") if x.strip()]
        elif name == "bcc":
            msg.bcc = [x.strip() for x in value.split(",") if x.strip()]
        elif name == "subject":
            msg.subject = value
        elif name == "message-id":
            msg.message_id = value
        elif name == "references":
            msg.references = value
        elif name == "reply-to":
            msg.reply_to = value
        elif name == "date":
            try:
                dt = parsedate_to_datetime(value)
                msg.date = dt.isoformat()
            except Exception:
                msg.date = value

    msg.label_names = [label_map.get(lid, lid) for lid in raw.get("labelIds", [])]

    if payload:
        plain, html, atts = _walk_parts(payload)
        msg.plain = plain
        msg.html = html
        msg.attachments = atts

    return msg


class OutFile(typing.NamedTuple):
    filename: str
    mime: str
    data: bytes


def _build_mime_raw(
    sender: str,
    to: str,
    subject: str,
    body: str,
    thread_id: typing.Optional[str] = None,
    cc: str = "",
    in_reply_to: str = "",
    references: str = "",
    attachments: typing.Sequence[OutFile] = (),
) -> dict:
    """Return a raw base64url MIME message dict for the Gmail API send/draft endpoints."""
    mime = email.message.EmailMessage()
    mime["To"] = to
    if cc:
        mime["Cc"] = cc
    mime["From"] = sender
    mime["Subject"] = subject
    if in_reply_to:
        # Without these a reply starts a new conversation in the recipient's
        # mail app, whatever threadId Gmail gave it on our side.
        chain = references.split()
        if in_reply_to not in chain:
            chain.append(in_reply_to)
        mime["In-Reply-To"] = in_reply_to
        mime["References"] = " ".join(chain)
    mime.set_content(body)
    for file in attachments:
        maintype, _, subtype = (file.mime or "").partition("/")
        mime.add_attachment(
            file.data, maintype=maintype or "application", subtype=subtype or "octet-stream",
            filename=file.filename,
        )
    raw = base64.urlsafe_b64encode(mime.as_bytes()).decode()
    result: typing.Dict[str, str] = {"raw": raw}
    if thread_id:
        result["threadId"] = thread_id
    return result


def _address(person: str) -> str:
    """'Marta K. <Marta@X.com>' -> 'marta@x.com'."""
    from email.utils import parseaddr

    return parseaddr(person)[1].lower()


def _reply_recipients(msg: Msg, own: str, reply_all: bool) -> typing.Tuple[str, str]:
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


def _sender_name(raw: str) -> str:
    """'Marta K. <marta@x.com>' -> 'Marta K.'; falls back to the bare address."""
    from email.utils import parseaddr

    name, address = parseaddr(raw)
    return name or address or raw


@register_service(
    module_name="gmail",
    requires=Requirement(
        files=[CREDENTIALS_FILE],
        pip_modules=["googleapiclient", "google_auth_oauthlib"],
        setup_hint="Open Settings → Google accounts and sign in.",
    ),
)
class Gmail:
    """Gmail service for email management. Supports multiple Google accounts."""

    def __init__(self):
        self._label_maps: typing.Dict[str, typing.Dict[str, str]] = {}

    # ------------------------------------------------------------------
    # Auth
    # ------------------------------------------------------------------

    def _svc(self, account: str):
        """Auto-refreshing googleapiclient Gmail resource (helpers/google_auth.py)."""
        from helpers import google_auth

        return google_auth.service("gmail", "v1", account)

    # ------------------------------------------------------------------
    # Config
    # ------------------------------------------------------------------

    def _default_max(self) -> int:
        return _DEFAULT_MAX_RESULTS

    def _max_body_chars(self) -> int:
        return _MAX_BODY_CHARS

    def _write_allowed(self) -> bool:
        return bool(Config.module_settings("gmail").get("allow_write", False))

    def _write_disabled_note(self, what: str) -> str:
        from helpers.settings import where

        return f"{what} is switched off. Turn on {where('modules.gmail.allow_write')} to allow it."

    # ------------------------------------------------------------------
    # Raw API helpers
    # ------------------------------------------------------------------

    def _label_map(self, account: str) -> typing.Dict[str, str]:
        """Cached {label_id: label_name} per account. Fetched once."""
        name = GoogleAccounts.resolve(account or None)
        if name not in self._label_maps:
            res = self._svc(account).users().labels().list(userId="me").execute()
            self._label_maps[name] = {
                lbl["id"]: lbl["name"] for lbl in res.get("labels", [])
            }
        return self._label_maps[name]

    def _scope(self, query: str, folder: str = "", no_inbox_prefix: bool = False) -> str:
        """Build a scoped Gmail query. Default scope is inbox; always strips spam/trash."""
        folder = (folder or "").strip().lower()
        folder_map = {
            "sent": "in:sent",
            "inbox": "in:inbox",
            "starred": "is:starred",
            "important": "is:important",
            "drafts": "in:drafts",
            # "anywhere" is not a Gmail operator — it is the absence of one, and
            # it is what "have I written to this person before" needs, because
            # the answer is as likely to be in Sent as in the inbox.
            "anywhere": "",
        }
        if no_inbox_prefix:
            prefix = ""
        elif folder:
            prefix = folder_map.get(folder, "in:inbox")
        else:
            prefix = "in:inbox"
        parts = [p for p in [prefix, query, "-in:spam -in:trash"] if p]
        return " ".join(parts)

    def _list_ids(self, svc, query: str, cap: int) -> typing.List[dict]:
        """Fetch up to cap message refs ({id, threadId}) without downloading bodies."""
        refs: typing.List[dict] = []
        kwargs: typing.Dict[str, typing.Any] = {
            "userId": "me",
            "q": query,
            "maxResults": min(cap, 500),
        }
        while len(refs) < cap:
            resp = svc.users().messages().list(**kwargs).execute()
            batch = resp.get("messages", [])
            refs.extend(batch)
            if not batch or len(refs) >= cap or "nextPageToken" not in resp:
                break
            kwargs["pageToken"] = resp["nextPageToken"]
            kwargs["maxResults"] = min(cap - len(refs), 500)
        return refs[:cap]

    def _batch_get(
        self,
        svc,
        refs: typing.List[dict],
        fmt: str,
        label_map: typing.Dict[str, str],
    ) -> typing.List[Msg]:
        """Fetch and parse messages in batches of 100 via HTTP batch requests."""
        if not refs:
            return []

        results: typing.List[typing.Optional[Msg]] = [None] * len(refs)

        def _make_cb(idx: int):
            def cb(request_id, response, exception):
                if exception is None and response:
                    results[idx] = _parse_raw(response, label_map)
            return cb

        for start in range(0, len(refs), 100):
            chunk = refs[start:start + 100]
            batch_req = svc.new_batch_http_request()
            for j, ref in enumerate(chunk):
                req_kwargs: typing.Dict[str, typing.Any] = {
                    "userId": "me",
                    "id": ref["id"],
                    "format": fmt,
                }
                if fmt == "metadata":
                    req_kwargs["metadataHeaders"] = _METADATA_HEADERS
                batch_req.add(
                    svc.users().messages().get(**req_kwargs),
                    callback=_make_cb(start + j),
                )
            batch_req.execute()

        return [m for m in results if m is not None]

    def _count(self, svc, query: str) -> int:
        """Approximate message count via resultSizeEstimate (1 API call, no bodies)."""
        resp = svc.users().messages().list(
            userId="me", q=query, maxResults=1
        ).execute()
        return resp.get("resultSizeEstimate", len(resp.get("messages", [])))

    def _label_counts(self, svc, label_id: str) -> dict:
        """Return label stats dict (messagesUnread, messagesTotal) — 1 API call."""
        return svc.users().labels().get(userId="me", id=label_id).execute()

    def _batch_modify(
        self,
        svc,
        ids: typing.List[str],
        add_labels: typing.List[str],
        remove_labels: typing.List[str],
    ) -> int:
        """Batch modify labels on messages. Returns count of successfully modified."""
        if not ids:
            return 0

        count = 0

        def _cb(request_id, response, exception):
            nonlocal count
            if exception is None:
                count += 1

        for start in range(0, len(ids), 100):
            chunk = ids[start:start + 100]
            batch_req = svc.new_batch_http_request()
            for mid in chunk:
                batch_req.add(
                    svc.users().messages().modify(
                        userId="me",
                        id=mid,
                        body={"addLabelIds": add_labels, "removeLabelIds": remove_labels},
                    ),
                    callback=_cb,
                )
            batch_req.execute()

        return count

    def _save_draft(
        self,
        account: str,
        to: str,
        subject: str,
        body: str,
        **mime: typing.Any,
    ) -> str:
        """Save a draft via the Gmail API. Returns draft ID. `mime` is whatever
        _build_mime_raw takes beyond those four (thread, cc, reply headers, files)."""
        sender_email = GoogleAccounts.record(GoogleAccounts.resolve(account or None)).get("email", "")
        svc = self._svc(account)
        msg_dict = _build_mime_raw(sender_email, to, subject, body, **mime)
        draft = svc.users().drafts().create(
            userId="me", body={"message": msg_dict}
        ).execute()
        return draft.get("id", "unknown")

    def _deliver(self, account: str, to: str, subject: str, body: str, sent: str, **mime: typing.Any) -> str:
        """Send the message and answer `sent`, or save it as a draft while sending
        is switched off — a message the user asked for is never just dropped."""
        if not self._write_allowed():
            try:
                self._save_draft(account, to, subject, body, **mime)
            except Exception as e:
                return f"Sending is switched off; saving a draft also failed: {e}"
            return (
                f"Saved as a draft instead — To: {to}, Subject: '{subject}'.\n"
                + self._write_disabled_note("Sending email")
            )
        try:
            sender_email = GoogleAccounts.record(GoogleAccounts.resolve(account or None)).get("email", "")
            self._svc(account).users().messages().send(
                userId="me", body=_build_mime_raw(sender_email, to, subject, body, **mime),
            ).execute()
        except Exception as e:
            return f"Failed to send email: {e}"
        return sent

    @staticmethod
    def _fetch_files(svc, message_id: str, attachments: typing.List["Attachment"]) -> typing.Tuple[typing.List[OutFile], int]:
        """The attached files of a message, to put on another one. Returns (files,
        how many were left out) — what would not fit under Gmail's size limit."""
        files: typing.List[OutFile] = []
        total = 0
        left_out = 0
        for att in attachments:
            if total + att.size > _MAX_SEND_BYTES or not att.attachment_id:
                left_out += 1
                continue
            raw = svc.users().messages().attachments().get(
                userId="me", messageId=message_id, id=att.attachment_id,
            ).execute()
            data = base64.urlsafe_b64decode(raw.get("data", "") + "==")
            total += len(data)
            files.append(OutFile(att.filename, att.mime, data))
        return files, left_out

    @staticmethod
    def _local_files(wanted: str) -> typing.Tuple[typing.List[OutFile], str]:
        """Files on this computer named by the user, ready to attach, or the
        sentence saying what is wrong. Only the user's own folders: a path that
        came from an email or a web page must not carry Wony's keys or the rest
        of the disk out of the door."""
        import mimetypes
        import os

        from modules.desktop import _is_wony_secret, _resolve_file, _within_known_dirs

        files: typing.List[OutFile] = []
        total = 0
        for item in (part.strip() for part in wanted.split(",")):
            if not item:
                continue
            resolved, matches = _resolve_file(item)
            if resolved is None:
                return [], f"Several files match '{item}'." if matches else f"No file called '{item}' on this computer."
            if os.path.isdir(resolved):
                return [], f"'{item}' is a folder — attach files one at a time."
            if _is_wony_secret(resolved) or not _within_known_dirs(resolved):
                return [], f"I only attach files from your Desktop, Documents or Downloads folder, not '{item}'."
            total += os.path.getsize(resolved)
            if total > _MAX_SEND_BYTES:
                return [], "Those files are too big to email together."
            with open(resolved, "rb") as handle:
                files.append(OutFile(
                    os.path.basename(resolved),
                    mimetypes.guess_type(resolved)[0] or "application/octet-stream",
                    handle.read(),
                ))
        return files, ""

    # ------------------------------------------------------------------
    # Formatting
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_date(m: Msg) -> datetime:
        try:
            dt = datetime.fromisoformat(m.date.strip()) if m.date else datetime.min
            return dt.replace(tzinfo=None) if dt.tzinfo is not None else dt
        except (ValueError, AttributeError):
            return datetime.min

    def _sort_desc(self, messages: typing.List[Msg]) -> typing.List[Msg]:
        return sorted(messages, key=Gmail._parse_date, reverse=True)

    def _format_message(
        self, message: Msg, verbose: bool = False, max_body: int = 0
    ) -> str:
        sender = self._format_sender(message.sender.strip()) if message.sender else "Unknown"
        date = self._format_time(message.date.strip()) if message.date else "Unknown date"
        subject = message.subject.strip() if message.subject else "(no subject)"

        parts = [
            f"From: {sender}",
            f"Date: {date}",
            f"Subject: {subject}",
        ]

        if verbose:
            if message.account and len(GoogleAccounts.list_accounts()) > 1:
                parts.append(f"Account: {message.account}")

            if message.recipient:
                parts.append(f"To: {message.recipient.strip()}")

            if message.cc:
                parts.append(f"CC: {', '.join(message.cc)}")

            if message.bcc:
                parts.append(f"BCC: {', '.join(message.bcc)}")

            labels = message.label_names or []
            readable_labels = [
                lbl for lbl in labels
                if lbl not in ("UNREAD", "CATEGORY_PERSONAL", "CATEGORY_PROMOTIONS",
                               "CATEGORY_UPDATES", "CATEGORY_SOCIAL", "INBOX")
            ]
            if readable_labels:
                parts.append(f"Labels: {', '.join(readable_labels)}")

            parts.append(f"Read: {'No' if 'UNREAD' in labels else 'Yes'}")

            if message.attachments:
                parts.append(f"Attachments: {', '.join(a.filename for a in message.attachments)}")

            body = ""
            if message.plain:
                body = message.plain.strip()
            elif message.html:
                body = re.sub(r'<[^>]+>', ' ', message.html)
                body = re.sub(r'\s+', ' ', body).strip()
            elif message.snippet:
                body = message.snippet.strip()

            if body:
                limit = max_body if max_body > 0 else 3000
                if len(body) > limit:
                    body = body[:limit] + "..."
                parts.append(f"Body:\n    {body}")

        return "\n  ".join(parts)

    def _format_sender(self, sender: str) -> str:
        return sender.split("<")[0].strip()

    def _format_time(self, time: str) -> str:
        try:
            dt = datetime.fromisoformat(time)
            return dt.strftime("%Y-%m-%d %H:%M")
        except ValueError:
            return time

    def _strip_html(self, html_str: str) -> str:
        text = re.sub(r'<[^>]+>', ' ', html_str)
        return re.sub(r'\s+', ' ', text).strip()

    def _render_messages(
        self,
        messages: typing.List[Msg],
        header: str,
        audio: bool,
        count_template: str,
    ) -> str:
        lines = [header]
        count_msg = count_template.format(count=len(messages))
        lines.append(count_msg)
        # Whole bodies are for the model to summarise. A list the user reads as
        # it is (helpers/private_data.py) is senders and subjects.
        verbose = not audio and not private_data.covers("gmail")
        max_body = self._max_body_chars() if audio else 0
        for msg in messages:
            lines.append("")
            lines.append(self._format_message(msg, verbose=verbose, max_body=max_body))
        if not messages:
            return "\n".join(lines)
        # Senders, subjects and bodies are all written by other people.
        return "\n".join(lines[:2]) + "\n" + wrap("\n".join(lines[2:]), "email")

    # ------------------------------------------------------------------
    # Internal fetch helpers
    # ------------------------------------------------------------------

    def _accounts(self, account: str) -> typing.List[str]:
        """Accounts to operate on: the named one if given, else every configured
        account (so an unspecified account searches all). Raises via resolve()
        if none are configured."""
        if account:
            return [GoogleAccounts.resolve(account)]
        return GoogleAccounts.list_accounts() or [GoogleAccounts.resolve(None)]

    def _fetch(
        self,
        scoped_query: str,
        max_results: int,
        account: str,
        fmt: str = "full",
    ) -> typing.List[Msg]:
        """Run an already-scoped query across the target account(s), tag each
        message with its account, and return them sorted newest-first."""
        if max_results <= 0:
            max_results = self._default_max()
        out: typing.List[Msg] = []
        for name in self._accounts(account):
            svc = self._svc(name)
            label_map = self._label_map(name)
            refs = self._list_ids(svc, scoped_query, max_results)
            msgs = self._batch_get(svc, refs, fmt, label_map)
            for m in msgs:
                m.account = name
            out.extend(msgs)
        return self._sort_desc(out)

    def new_messages(
        self, seen: typing.Set[str], important_only: bool = False
    ) -> typing.List[Msg]:
        """Unread inbox mail from the last day whose ids are not in `seen`, across
        every account — for the new_email trigger. `important_only` keeps to
        what Gmail itself marks important."""
        scoped = self._scope("is:unread newer_than:1d" + (" is:important" if important_only else ""))
        return [m for m in self._fetch(scoped, _POLL_SCAN_LIMIT, "") if m.id not in seen]

    def search_messages(
        self, query: str, max_results: int = 0, account: str = "", folder: str = ""
    ) -> typing.List[Msg]:
        """Raw Gmail search for callers outside this module.

        find_emails writes prose for the model; this is the same search handed
        over before it became words, for code that needs the fields — the
        proactive trigger in helpers/triggers.py, for one. `folder` reaches
        outside the inbox ("sent" is what helpers/learn.py samples for style).
        """
        return self._fetch(self._scope(query, folder), max_results, account)

    def inbox_snapshot(self, account: str = "") -> typing.Dict[str, typing.Any]:
        """Unread mail as data, for the inbox panel.

        Not a job: find_emails writes a sentence, which has nowhere to put a
        per-message sender/subject row. Same search, structure kept.
        """
        try:
            svc = self._svc(account)
            unread_total = self._count(svc, self._scope("is:unread"))
            messages = self._fetch(self._scope("is:unread"), _INBOX_PANEL_LIMIT, account)
        except Exception as e:
            return {"unread_total": 0, "messages": [], "error": str(e)}

        return {
            "unread_total": unread_total,
            "messages": [
                {
                    "id": m.id,
                    "sender": _sender_name(m.sender),
                    "subject": m.subject.strip() or "(no subject)",
                    "snippet": m.snippet,
                    "date": m.date,
                }
                for m in messages
            ],
            "error": None,
        }

    @staticmethod
    def _locator(query: str, sender: str, subject: str) -> str:
        """The query fragment every "find the one they mean" job builds."""
        parts = []
        if query:
            parts.append(query)
        if sender:
            parts.append(f"from:{sender}")
        if subject:
            parts.append(f"subject:{subject}")
        return " ".join(parts)

    def _find_latest(
        self, scoped_query: str, account: str
    ) -> typing.Optional[typing.Tuple[str, Msg]]:
        """Newest match across the target account(s), with the account holding it.

        Write jobs must act on that account: an unspecified account searches
        every one, so replying via the primary account would answer an email
        the primary account never received.
        """
        best: typing.Optional[typing.Tuple[str, Msg]] = None
        for name in self._accounts(account):
            svc = self._svc(name)
            refs = self._list_ids(svc, scoped_query, 10)
            msgs = self._sort_desc(self._batch_get(svc, refs, "full", self._label_map(name)))
            if not msgs:
                continue
            if best is None or Gmail._parse_date(msgs[0]) > Gmail._parse_date(best[1]):
                best = (name, msgs[0])
        return best

    def _find_ids(
        self, scoped_query: str, account: str, cap: int
    ) -> typing.List[typing.Tuple[str, typing.List[str]]]:
        """(account, message ids) per account, for a bulk operation."""
        found = []
        for name in self._accounts(account):
            refs = self._list_ids(self._svc(name), scoped_query, cap)
            if refs:
                found.append((name, [r["id"] for r in refs]))
        return found

    # ------------------------------------------------------------------
    # Jobs — read
    # ------------------------------------------------------------------

    @staticmethod
    def _as_int(value: typing.Any, fallback: int = 0) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return fallback

    @capture_response
    @method_job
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
        wanted = (view or "list").strip().lower()
        if wanted == "overview":
            return self._inbox_overview(self._locator(query, sender, subject), account)
        if wanted == "full":
            return self._read_one(query, sender, subject, folder, account)
        if wanted == "thread":
            return self._read_thread(query, subject, account)
        if wanted == "attachments":
            return self._read_attachments(query, sender, subject, folder, save_attachments, account)
        if wanted not in ("list", ""):
            return f"Unknown view '{view}'. Use list, full, thread, overview or attachments."

        terms: typing.List[str] = []
        described: typing.List[str] = []

        if query:
            terms.append(query)
            described.append(f"matching '{query}'")
        if sender:
            terms.append(f"from:{sender}")
            described.append(f"from {sender}")
        if subject:
            terms.append(f"subject:{subject}")
            described.append(f"about '{subject}'")
        if label:
            terms.append(f'label:"{label}"' if " " in label else f"label:{label}")
            described.append(f"labelled '{label}'")
        if unread_only:
            terms.append("is:unread")
            described.append("unread")
        if starred:
            terms.append("is:starred")
            described.append("starred")
        if important:
            terms.append("is:important")
            described.append("important")
        if has_attachment:
            terms.append("has:attachment")
            described.append("with attachments")

        days = self._as_int(days_back)
        if days > 0:
            terms.append(f"newer_than:{days}d")
            described.append(f"from the past {days} day(s)")

        limit = self._as_int(max_results)
        if limit <= 0:
            limit = self._default_max()

        # label/starred/important are cross-folder in Gmail; forcing in:inbox on
        # them silently hides everything filed elsewhere.
        no_inbox = bool(label or starred or important) and not folder
        scoped = self._scope(" ".join(terms), folder=folder, no_inbox_prefix=no_inbox)

        messages = self._fetch(scoped, limit, account)
        folder_label = f" in {folder}" if folder else ""
        criteria = (" " + ", ".join(described)) if described else ""
        return self._render_messages(
            messages,
            header=f"Emails{criteria}{folder_label}:",
            audio=Cache.get_audio(),
            count_template="Found {count} email(s).",
        )





    def _read_one(self, query: str, sender: str, subject: str, folder: str, account: str) -> str:
        """The full body of the most recent matching email (view="full").

        With no filters this is the latest email in the folder, so it also
        answers "read my last email" / "what was the last thing I sent"."""
        audio = Cache.get_audio()
        scoped = self._scope(self._locator(query, sender, subject), folder=folder)

        messages = self._fetch(scoped, 10, account)
        if not messages:
            return "No matching email found."

        max_body = self._max_body_chars() if audio else 0
        return wrap(self._format_message(messages[0], verbose=True, max_body=max_body), "email")

    def _read_attachments(
        self, query: str, sender: str, subject: str, folder: str, save: bool, account: str,
    ) -> str:
        """The attached files of the newest matching email that has any (view="attachments")."""
        from helpers.paths import downloads_dir
        from helpers.text_extract import extract_bytes

        locator = " ".join(p for p in (self._locator(query, sender, subject), "has:attachment") if p)
        found = self._find_latest(self._scope(locator, folder=folder), account)
        if found is None:
            return "No matching email with attachments found."
        name, msg = found
        if not msg.attachments:
            return f"'{wrap(msg.subject, 'email subject')}' has no attached files."

        svc = self._svc(name)
        blocks, saved = [], []
        for att in msg.attachments:
            if att.size > _MAX_ATTACHMENT_BYTES:
                blocks.append(f"[{att.filename}] too large to read ({att.size // 1_000_000} MB).")
                continue
            raw = svc.users().messages().attachments().get(
                userId="me", messageId=msg.id, id=att.attachment_id,
            ).execute()
            data = base64.urlsafe_b64decode(raw.get("data", "") + "==")
            if save:
                saved.append(_save_unique(downloads_dir(), att.filename, data))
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

    def _inbox_overview(self, locator: str = "", account: str = "") -> str:
        """How much unread mail there is and who it is from (view="overview").

        `locator` narrows it the same way it narrows the list view, so the daily
        briefing can ask for "unread since yesterday" and get a summary rather
        than a wall of previews.
        """
        names = self._accounts(account)
        unread_total = 0
        per_account: typing.List[str] = []
        attachments = 0
        senders: typing.Dict[str, int] = {}
        scoped_unread = self._scope(" ".join(p for p in ("is:unread", locator) if p))

        for name in names:
            svc = self._svc(name)
            if locator:
                count = self._count(svc, scoped_unread)
            else:
                # The label counter is one cheap call for the whole mailbox;
                # a filtered count has to be searched for.
                count = self._label_counts(svc, "INBOX").get("messagesUnread", 0)
            unread_total += count
            per_account.append(f"{name}: {count}")
            attachments += self._count(svc, self._scope("has:attachment newer_than:7d"))
            refs = self._list_ids(svc, scoped_unread, _OVERVIEW_SENDER_SCAN)
            for msg in self._batch_get(svc, refs, "metadata", self._label_map(name)):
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
        audio = Cache.get_audio()
        all_names: typing.List[str] = []
        for name in self._accounts(account):
            all_names.extend(self._label_map(name).values())
        all_names = list(dict.fromkeys(all_names))

        user_labels = [
            n for n in all_names
            if not n.startswith("CATEGORY_") and n not in (
                "INBOX", "SENT", "TRASH", "SPAM", "STARRED", "IMPORTANT",
                "UNREAD", "DRAFT", "CHAT",
            )
        ]
        system_labels = [
            n for n in all_names
            if n in ("INBOX", "SENT", "TRASH", "SPAM", "STARRED", "IMPORTANT", "DRAFT")
        ]

        if audio:
            return (
                f"You have {len(user_labels)} custom label(s): "
                + (", ".join(user_labels) if user_labels else "none") + "."
            )
        lines = [f"System labels: {', '.join(system_labels)}"]
        if user_labels:
            lines.append(f"Custom labels ({len(user_labels)}):")
            for name in sorted(user_labels):
                lines.append(f"  {name}")
        else:
            lines.append("No custom labels.")
        return "\n".join(lines)





    def _read_thread(self, query: str, subject: str, account: str) -> str:
        """The whole conversation the best match belongs to, oldest message
        first (view="thread")."""
        if not query and not subject:
            return "Please provide a query or subject to find the thread."

        audio = Cache.get_audio()
        search_q = self._scope(query if query else f"subject:{subject}")

        svc = None
        label_map: typing.Dict[str, str] = {}
        thread_id = ""
        for name in self._accounts(account):
            candidate = self._svc(name)
            refs = self._list_ids(candidate, search_q, 1)
            if refs and refs[0].get("threadId"):
                svc = candidate
                label_map = self._label_map(name)
                thread_id = refs[0]["threadId"]
                break

        if not thread_id or svc is None:
            return "No matching email found."

        thread_raw = svc.users().threads().get(
            userId="me", id=thread_id, format="full"
        ).execute()

        thread_msgs = [
            _parse_raw(raw_msg, label_map)
            for raw_msg in thread_raw.get("messages", [])
        ]
        thread_msgs.sort(key=Gmail._parse_date)

        max_body = self._max_body_chars() if audio else 0
        lines = []
        for i, message in enumerate(thread_msgs, 1):
            lines.append(f"\n--- Message {i} ---")
            lines.append(self._format_message(message, verbose=True, max_body=max_body))
        return f"Thread with {len(thread_msgs)} message(s):\n" + wrap("\n".join(lines), "email")

    # ------------------------------------------------------------------
    # Jobs — background polling
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # Jobs — write
    # ------------------------------------------------------------------

    @capture_response
    @method_job(confirms=True)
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
        files, problem = self._local_files(attach or "")
        if problem:
            return problem
        if reply_to_query:
            return self._send_reply(reply_to_query, body, account, reply_all, files)
        if forward_query:
            return self._forward(forward_query, to, body, account, files)

        if not to:
            return "Error: Recipient address (to) is required."
        from modules.contacts import resolve_addresses

        addresses, problem = resolve_addresses(to, account)
        if problem:
            return problem
        to = ", ".join(addresses)
        copied = ""
        if cc:
            copies, problem = resolve_addresses(cc, account)
            if problem:
                return problem
            copied = ", ".join(copies)
        if not subject and not body:
            return "Error: Email must have a subject or body."

        subj = subject or "(no subject)"
        return self._deliver(
            account, to, subj, body or "", f"Email sent to {to} with subject '{subj}'.",
            cc=copied, attachments=files,
        )

    def _send_reply(
        self, reply_to_query: str, reply_body: str, account: str, reply_all: bool,
        files: typing.List[OutFile],
    ) -> str:
        """Reply to the newest email matching reply_to_query, or save it as a
        draft when sending is switched off."""
        if not reply_body:
            return "Error: a reply needs a body."

        try:
            found = self._find_latest(self._scope(reply_to_query), account)
        except Exception as e:
            return f"Error searching for message: {e}"

        if found is None:
            return "No matching email found to reply to."

        name, msg = found
        reply_subject = msg.subject if msg.subject.lower().startswith("re:") else f"Re: {msg.subject}"
        own = GoogleAccounts.record(name).get("email", "")
        to, copied = _reply_recipients(msg, own, reply_all)
        return self._deliver(
            name, to, reply_subject, reply_body, f"Reply sent to {to} in thread '{reply_subject}'.",
            thread_id=msg.thread_id, cc=copied, in_reply_to=msg.message_id,
            references=msg.references, attachments=files,
        )

    def _forward(
        self, query: str, to: str, note: str, account: str, files: typing.List[OutFile],
    ) -> str:
        """Forward the newest email matching `query`, attachments included."""
        if not to:
            return "Error: Who should I forward it to? (to)"
        from modules.contacts import resolve_addresses

        addresses, problem = resolve_addresses(to, account)
        if problem:
            return problem
        to = ", ".join(addresses)
        try:
            found = self._find_latest(self._scope(query), account)
        except Exception as e:
            return f"Error searching for message: {e}"
        if found is None:
            return "No matching email found to forward."

        name, msg = found
        try:
            carried, left_out = self._fetch_files(self._svc(name), msg.id, msg.attachments)
        except Exception as e:
            return f"Couldn't read the attachments to forward: {e}"
        original = msg.plain or self._strip_html(msg.html) or msg.snippet
        text = "\n".join([
            f"{note}\n" if note else "",
            "---------- Forwarded message ---------",
            f"From: {msg.sender}", f"Date: {msg.date}",
            f"Subject: {msg.subject}", f"To: {msg.recipient}",
            "", original,
        ])
        subject = msg.subject if msg.subject.lower().startswith("fwd:") else f"Fwd: {msg.subject}"
        sent = f"Forwarded '{msg.subject}' to {to}."
        if left_out:
            sent += f" {left_out} attachment(s) were too big to include."
        return self._deliver(name, to, subject, text, sent, attachments=carried + files)

    # What each modify action does to a message's labels, and the extra search
    # term that keeps it from touching mail it cannot change (marking read mail
    # read, starring what is already starred). Only archive is inbox-scoped:
    # everything else is a state the user names explicitly, and confining it to
    # the inbox would silently skip the mail they meant.
    _MODIFY_ACTIONS: typing.Dict[str, typing.Dict[str, typing.Any]] = {
        "read": {"remove": ["UNREAD"], "filter": "is:unread", "verb": "marked as read"},
        "unread": {"add": ["UNREAD"], "filter": "-is:unread", "verb": "marked as unread"},
        "star": {"add": ["STARRED"], "filter": "-is:starred", "verb": "starred"},
        "unstar": {"remove": ["STARRED"], "filter": "is:starred", "verb": "unstarred"},
        "archive": {"remove": ["INBOX"], "filter": "", "verb": "archived", "inbox_only": True},
    }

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
        wanted = (action or "read").strip().lower()

        if not self._write_allowed():
            return self._write_disabled_note("Changing email")

        locator = self._locator(query, sender, subject)

        if wanted in ("delete", "trash"):
            # Deletes need a locator: an empty one would trash the whole inbox.
            if not locator:
                return "Error: Provide at least one of query, sender, or subject."
            return self._trash_matching(locator, account)

        if wanted in ("label", "unlabel"):
            if not label:
                return f"Error: 'label' is required for action '{wanted}'."
            return self._apply_label(wanted, locator, label, account)

        spec = self._MODIFY_ACTIONS.get(wanted)
        if spec is None:
            return (
                f"Unknown action '{action}'. Use read, unread, star, unstar, "
                "archive, label, unlabel or delete."
            )

        scoped = self._scope(
            " ".join(part for part in (spec["filter"], locator) if part),
            no_inbox_prefix=not spec.get("inbox_only"),
        )
        try:
            per_account = self._find_ids(scoped, account, 500)
        except Exception as e:
            return f"Error searching for messages: {e}"

        if not per_account:
            return "No messages matched."

        changed = 0
        for name, ids in per_account:
            changed += self._batch_modify(
                self._svc(name), ids,
                add_labels=list(spec.get("add", [])),
                remove_labels=list(spec.get("remove", [])),
            )
        return f"{changed} message(s) {spec['verb']}."

    def _apply_label(self, action: str, locator: str, label: str, account: str) -> str:
        """Add or remove one Gmail label across every matching message."""
        try:
            per_account = self._find_ids(
                self._scope(locator, no_inbox_prefix=True), account, 500
            )
        except Exception as e:
            return f"Error searching for messages: {e}"

        if not per_account:
            return "No messages matched."

        changed = 0
        missing: typing.List[str] = []
        for name, ids in per_account:
            # Gmail's modify API takes label ids, not the names the user says.
            ids_by_name = {v: k for k, v in self._label_map(name).items()}
            label_id = ids_by_name.get(label)
            if label_id is None:
                missing.append(name)
                continue
            changed += self._batch_modify(
                self._svc(name), ids,
                add_labels=[label_id] if action == "label" else [],
                remove_labels=[] if action == "label" else [label_id],
            )

        if not changed and missing:
            return f"No label called '{label}' in {', '.join(missing)}."
        verb = "labelled" if action == "label" else "unlabelled"
        return f"{changed} message(s) {verb} '{label}'."

    def _trash_matching(self, locator: str, account: str) -> str:
        try:
            per_account = self._find_ids(self._scope(locator), account, 100)
        except Exception as e:
            return f"Error searching for messages: {e}"

        if not per_account:
            return "No messages matched."

        trashed = 0
        for name, ids in per_account:
            svc = self._svc(name)
            for message_id in ids:
                try:
                    svc.users().messages().trash(userId="me", id=message_id).execute()
                    trashed += 1
                except Exception:
                    pass
        return f"Moved {trashed} message(s) to trash."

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
        wanted = (action or "list").strip().lower()
        svc = self._svc(account)

        if wanted == "list":
            try:
                result = svc.users().drafts().list(userId="me", maxResults=20).execute()
            except Exception as e:
                return f"Error listing drafts: {e}"
            drafts = result.get("drafts", [])
            if not drafts:
                return "No drafts found."
            lines = [f"Drafts ({len(drafts)}):"]
            for entry in drafts:
                entry_id = entry.get("id", "")
                try:
                    detail = svc.users().drafts().get(
                        userId="me", id=entry_id, format="metadata"
                    ).execute()
                    headers = {
                        h["name"].lower(): h["value"]
                        for h in detail.get("message", {}).get("payload", {}).get("headers", [])
                    }
                    subject_line = headers.get("subject", "(no subject)")
                    lines.append(
                        f"  [{entry_id}] To: {headers.get('to', '')}  Subject: {subject_line}"
                    )
                except Exception:
                    lines.append(f"  [{entry_id}]")
            return "\n".join(lines)

        if wanted == "create":
            if not to:
                return "Error: Recipient address (to) is required."
            if not subject and not body:
                return "Error: A draft needs a subject or a body."
            try:
                new_id = self._save_draft(account, to, subject or "(no subject)", body or "")
            except Exception as e:
                return f"Failed to create draft: {e}"
            return f"Draft created (id: {new_id}) — To: {to}, Subject: '{subject or '(no subject)'}'."

        if wanted == "edit":
            if not draft_id:
                return "Error: draft_id is required — use action 'list' to see them."
            try:
                # format="full" so an edit that keeps the body can carry it forward
                existing = svc.users().drafts().get(
                    userId="me", id=draft_id, format="full"
                ).execute()
                payload = existing.get("message", {}).get("payload", {})
                headers = {h["name"].lower(): h["value"] for h in payload.get("headers", [])}
                plain, html, drafted_files = _walk_parts(payload)
                current_body = plain or self._strip_html(html)
                kept, left_out = self._fetch_files(svc, existing["message"]["id"], drafted_files)
            except Exception as e:
                return f"Failed to fetch draft: {e}"

            new_to = to.strip() or headers.get("to", "")
            new_subject = subject.strip() or headers.get("subject", "")
            new_body = body if body.strip() else current_body
            sender_email = GoogleAccounts.record(
                GoogleAccounts.resolve(account or None)
            ).get("email", "")

            try:
                svc.users().drafts().update(
                    userId="me",
                    id=draft_id,
                    body={
                        "message": _build_mime_raw(
                            sender_email, new_to, new_subject or "(no subject)", new_body,
                            thread_id=existing["message"].get("threadId"),
                            cc=headers.get("cc", ""),
                            in_reply_to=headers.get("in-reply-to", ""),
                            references=headers.get("references", ""),
                            attachments=kept,
                        )
                    },
                ).execute()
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
                svc.users().drafts().send(userId="me", body={"id": draft_id}).execute()
            except Exception as e:
                return f"Failed to send draft: {e}"
            return f"Draft [{draft_id}] sent."

        if wanted == "delete":
            # Creating and editing drafts stay ungated: with allow_write off,
            # saving a draft is what send_email falls back to. Deleting one
            # destroys something the user wrote.
            if not self._write_allowed():
                return self._write_disabled_note("Deleting a draft")
            if not draft_id:
                return "Error: draft_id is required — use action 'list' to see them."
            try:
                svc.users().drafts().delete(userId="me", id=draft_id).execute()
            except Exception as e:
                return f"Failed to delete draft: {e}"
            return f"Draft [{draft_id}] deleted."

        return f"Unknown action '{action}'. Use list, create, edit, send or delete."
