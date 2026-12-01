"""Gmail behind the mail core (helpers/mail_core.py): Gmail's search syntax,
label ids and MIME messages, and nothing else."""
import base64
import dataclasses
import email.message
import typing

from helpers.accounts import Accounts
from helpers.local_files import OutFile
from helpers.mail_core import (
    Attachment, Draft, LabelMissing, MailQuery, Msg, Outgoing, Sent, strip_html,
)

_METADATA_HEADERS = ["From", "To", "Cc", "Bcc", "Subject", "Date"]

# Files carried on an outgoing message, together. Gmail refuses 25 MB once the
# attachments are encoded, which makes them a third bigger.
_MAX_SEND_BYTES = 18 * 1024 * 1024

_FOLDERS = {
    "sent": "in:sent",
    "inbox": "in:inbox",
    "starred": "is:starred",
    "important": "is:important",
    "drafts": "in:drafts",
    # "anywhere" is not a Gmail operator — it is the absence of one, and it is
    # what "have I written to this person before" needs, because the answer is
    # as likely to be in Sent as in the inbox.
    "anywhere": "",
}

# Gmail's built-in labels say what unread/starred and the folder already say.
_SYSTEM_LABELS = frozenset({
    "INBOX", "SENT", "TRASH", "SPAM", "STARRED", "IMPORTANT", "UNREAD", "DRAFT", "CHAT",
})

# What each state change does to a message's labels.
_LABEL_CHANGES: typing.Dict[str, typing.Dict[str, typing.List[str]]] = {
    "read": {"remove": ["UNREAD"]},
    "unread": {"add": ["UNREAD"]},
    "star": {"add": ["STARRED"]},
    "unstar": {"remove": ["STARRED"]},
    "archive": {"remove": ["INBOX"]},
}


def _is_system(name: str) -> bool:
    return name in _SYSTEM_LABELS or name.startswith("CATEGORY_")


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
                msg.date = parsedate_to_datetime(value).isoformat()
            except Exception:
                msg.date = value

    label_ids = raw.get("labelIds", [])
    msg.unread = "UNREAD" in label_ids
    msg.starred = "STARRED" in label_ids
    names = (label_map.get(lid, lid) for lid in label_ids)
    msg.label_names = [n for n in names if not _is_system(n)]

    if payload:
        msg.plain, msg.html, msg.attachments = _walk_parts(payload)

    return msg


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


def _forward_text(msg: Msg, note: str) -> str:
    original = msg.plain or strip_html(msg.html) or msg.snippet
    return "\n".join([
        f"{note}\n" if note else "",
        "---------- Forwarded message ---------",
        f"From: {msg.sender}", f"Date: {msg.date}",
        f"Subject: {msg.subject}", f"To: {msg.recipient}",
        "", original,
    ])


class GoogleMail:
    """Gmail through the Google API client, for every Google account."""

    provider = "google"
    app_name = "Gmail"
    label_word = "label"
    labels_heading = "Labels"
    system_labels = ("INBOX", "SENT", "TRASH", "SPAM", "STARRED", "IMPORTANT", "DRAFT")
    max_send_bytes = _MAX_SEND_BYTES

    def __init__(self) -> None:
        self._label_maps: typing.Dict[str, typing.Dict[str, str]] = {}

    # ----------------------------------------------------------------- API

    def _svc(self, account: str):
        """Auto-refreshing googleapiclient Gmail resource (helpers/google_auth.py)."""
        from helpers import google_auth

        return google_auth.service("gmail", "v1", account)

    def _label_map(self, account: str) -> typing.Dict[str, str]:
        """Cached {label_id: label_name} per account. Fetched once."""
        if account not in self._label_maps:
            res = self._svc(account).users().labels().list(userId="me").execute()
            self._label_maps[account] = {lbl["id"]: lbl["name"] for lbl in res.get("labels", [])}
        return self._label_maps[account]

    @staticmethod
    def _q(query: MailQuery) -> str:
        """Gmail search syntax. Spam and trash are always left out."""
        folder = (query.folder or "").strip().lower()
        prefix = _FOLDERS.get(folder, "in:inbox") if folder else "in:inbox"
        terms: typing.List[str] = []
        if query.text:
            terms.append(query.text)
        if query.sender:
            terms.append(f"from:{query.sender}")
        if query.subject:
            terms.append(f"subject:{query.subject}")
        if query.participants:
            terms.append("(" + " OR ".join(f"from:{p} OR to:{p}" for p in query.participants) + ")")
        if query.label:
            terms.append(f'label:"{query.label}"' if " " in query.label else f"label:{query.label}")
        if query.unread is not None:
            terms.append("is:unread" if query.unread else "-is:unread")
        if query.starred is not None:
            terms.append("is:starred" if query.starred else "-is:starred")
        if query.important:
            terms.append("is:important")
        if query.has_attachment:
            terms.append("has:attachment")
        if query.days > 0:
            terms.append(f"newer_than:{query.days}d")
        return " ".join(p for p in [prefix, *terms, "-in:spam -in:trash"] if p)

    @staticmethod
    def _list_ids(svc, query: str, cap: int) -> typing.List[dict]:
        """Fetch up to cap message refs ({id, threadId}) without downloading bodies."""
        refs: typing.List[dict] = []
        kwargs: typing.Dict[str, typing.Any] = {"userId": "me", "q": query, "maxResults": min(cap, 500)}
        while len(refs) < cap:
            resp = svc.users().messages().list(**kwargs).execute()
            batch = resp.get("messages", [])
            refs.extend(batch)
            if not batch or len(refs) >= cap or "nextPageToken" not in resp:
                break
            kwargs["pageToken"] = resp["nextPageToken"]
            kwargs["maxResults"] = min(cap - len(refs), 500)
        return refs[:cap]

    @staticmethod
    def _batch_get(svc, refs: typing.List[dict], fmt: str, label_map: typing.Dict[str, str]) -> typing.List[Msg]:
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
            batch_req = svc.new_batch_http_request()
            for j, ref in enumerate(refs[start:start + 100]):
                req_kwargs: typing.Dict[str, typing.Any] = {"userId": "me", "id": ref["id"], "format": fmt}
                if fmt == "metadata":
                    req_kwargs["metadataHeaders"] = _METADATA_HEADERS
                batch_req.add(svc.users().messages().get(**req_kwargs), callback=_make_cb(start + j))
            batch_req.execute()

        return [m for m in results if m is not None]

    @staticmethod
    def _batch_modify(svc, ids: typing.List[str], add: typing.List[str], remove: typing.List[str]) -> int:
        """Batch modify labels on messages. Returns count of successfully modified."""
        count = 0

        def _cb(request_id, response, exception):
            nonlocal count
            if exception is None:
                count += 1

        for start in range(0, len(ids), 100):
            batch_req = svc.new_batch_http_request()
            for mid in ids[start:start + 100]:
                batch_req.add(
                    svc.users().messages().modify(
                        userId="me", id=mid, body={"addLabelIds": add, "removeLabelIds": remove},
                    ),
                    callback=_cb,
                )
            batch_req.execute()
        return count

    @staticmethod
    def _fetch_files(svc, message_id: str, attachments: typing.List[Attachment]) -> typing.Tuple[typing.List[OutFile], int]:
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

    # ---------------------------------------------------------------- read

    def search(self, account: str, query: MailQuery, limit: int, detail: bool = True) -> typing.List[Msg]:
        svc = self._svc(account)
        refs = self._list_ids(svc, self._q(query), limit)
        return self._batch_get(svc, refs, "full" if detail else "metadata", self._label_map(account))

    def ids(self, account: str, query: MailQuery, cap: int) -> typing.List[str]:
        return [ref["id"] for ref in self._list_ids(self._svc(account), self._q(query), cap)]

    def count(self, account: str, query: MailQuery) -> int:
        svc = self._svc(account)
        inbox_only = dataclasses.replace(query, folder="" if query.folder in ("", "inbox") else query.folder)
        if inbox_only == MailQuery(unread=True):
            # The label counter is one cheap call for the whole mailbox; a
            # filtered count has to be searched for.
            return svc.users().labels().get(userId="me", id="INBOX").execute().get("messagesUnread", 0)
        resp = svc.users().messages().list(userId="me", q=self._q(query), maxResults=1).execute()
        return resp.get("resultSizeEstimate", len(resp.get("messages", [])))

    def thread(self, account: str, query: MailQuery) -> typing.List[Msg]:
        svc = self._svc(account)
        refs = self._list_ids(svc, self._q(query), 1)
        if not refs or not refs[0].get("threadId"):
            return []
        raw = svc.users().threads().get(userId="me", id=refs[0]["threadId"], format="full").execute()
        label_map = self._label_map(account)
        return [_parse_raw(message, label_map) for message in raw.get("messages", [])]

    def attachment(self, account: str, msg: Msg, att: Attachment) -> bytes:
        raw = self._svc(account).users().messages().attachments().get(
            userId="me", messageId=msg.id, id=att.attachment_id,
        ).execute()
        return base64.urlsafe_b64decode(raw.get("data", "") + "==")

    def labels(self, account: str) -> typing.List[str]:
        return [name for name in self._label_map(account).values() if not _is_system(name)]

    # -------------------------------------------------------------- change

    def modify(self, account: str, ids: typing.List[str], action: str, label: str = "") -> int:
        svc = self._svc(account)
        if action == "delete":
            trashed = 0
            for message_id in ids:
                try:
                    svc.users().messages().trash(userId="me", id=message_id).execute()
                    trashed += 1
                except Exception:
                    pass
            return trashed
        if action in ("label", "unlabel"):
            # Gmail's modify API takes label ids, not the names the user says.
            label_id = {v: k for k, v in self._label_map(account).items()}.get(label)
            if label_id is None:
                raise LabelMissing(label)
            add, remove = ([label_id], []) if action == "label" else ([], [label_id])
        else:
            change = _LABEL_CHANGES[action]
            add, remove = list(change.get("add", [])), list(change.get("remove", []))
        return self._batch_modify(svc, ids, add, remove)

    # ---------------------------------------------------------------- send

    def send(self, account: str, out: Outgoing, draft_only: bool) -> Sent:
        svc = self._svc(account)
        files = list(out.files)
        body = out.body
        left_out = 0
        threading: typing.Dict[str, str] = {}
        if out.reply_to is not None:
            threading = {
                "thread_id": out.reply_to.thread_id, "in_reply_to": out.reply_to.message_id,
                "references": out.reply_to.references,
            }
        if out.forward_of is not None:
            carried, left_out = self._fetch_files(svc, out.forward_of.id, out.forward_of.attachments)
            files = carried + files
            body = _forward_text(out.forward_of, out.body)
        raw = _build_mime_raw(
            Accounts.record(account).get("email", ""), out.to, out.subject, body,
            cc=out.cc, attachments=files, **threading,
        )
        if draft_only:
            draft = svc.users().drafts().create(userId="me", body={"message": raw}).execute()
            return Sent(draft_id=draft.get("id", "unknown"), left_out=left_out)
        svc.users().messages().send(userId="me", body=raw).execute()
        return Sent(left_out=left_out)

    # -------------------------------------------------------------- drafts

    def drafts(self, account: str) -> typing.List[Draft]:
        svc = self._svc(account)
        found = []
        for entry in svc.users().drafts().list(userId="me", maxResults=20).execute().get("drafts", []):
            entry_id = entry.get("id", "")
            try:
                detail = svc.users().drafts().get(userId="me", id=entry_id, format="metadata").execute()
                headers = {
                    h["name"].lower(): h["value"]
                    for h in detail.get("message", {}).get("payload", {}).get("headers", [])
                }
                found.append(Draft(entry_id, headers.get("to", ""), headers.get("subject", "(no subject)")))
            except Exception:
                found.append(Draft(entry_id, "", ""))
        return found

    def edit_draft(self, account: str, draft_id: str, to: str, subject: str, body: str) -> typing.Tuple[str, str, int]:
        svc = self._svc(account)
        # format="full" so an edit that keeps the body can carry it forward
        existing = svc.users().drafts().get(userId="me", id=draft_id, format="full").execute()
        payload = existing.get("message", {}).get("payload", {})
        headers = {h["name"].lower(): h["value"] for h in payload.get("headers", [])}
        plain, html, drafted_files = _walk_parts(payload)
        kept, left_out = self._fetch_files(svc, existing["message"]["id"], drafted_files)

        new_to = to or headers.get("to", "")
        new_subject = subject or headers.get("subject", "")
        new_body = body if body.strip() else (plain or strip_html(html))
        svc.users().drafts().update(
            userId="me",
            id=draft_id,
            body={
                "message": _build_mime_raw(
                    Accounts.record(account).get("email", ""), new_to, new_subject or "(no subject)", new_body,
                    thread_id=existing["message"].get("threadId"),
                    cc=headers.get("cc", ""),
                    in_reply_to=headers.get("in-reply-to", ""),
                    references=headers.get("references", ""),
                    attachments=kept,
                )
            },
        ).execute()
        return new_to, new_subject, left_out

    def send_draft(self, account: str, draft_id: str) -> None:
        self._svc(account).users().drafts().send(userId="me", body={"id": draft_id}).execute()

    def delete_draft(self, account: str, draft_id: str) -> None:
        self._svc(account).users().drafts().delete(userId="me", id=draft_id).execute()
