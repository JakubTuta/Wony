"""Outlook mail behind the mail core (helpers/mail_core.py), through Microsoft
Graph: its filter and search syntaxes, categories, and draft-then-send."""
import base64
import dataclasses
import typing
from datetime import datetime, timedelta, timezone
from email.utils import getaddresses

from helpers import graph, net
from helpers.local_files import OutFile
from helpers.mail_core import (
    Attachment, Draft, LabelMissing, MailQuery, Msg, Outgoing, Sent,
)
from helpers.timeutil import local_tz

_SELECT = (
    "id,conversationId,subject,bodyPreview,from,toRecipients,ccRecipients,bccRecipients,"
    "receivedDateTime,isRead,flag,categories,hasAttachments,internetMessageId,replyTo,"
    "parentFolderId,inferenceClassification"
)
# Ask for plain-text bodies, so no HTML has to be stripped.
_TEXT = ('outlook.body-content-type="text"',)

# Graph's well-known folder names for the folders the user can name.
_FOLDERS = {"": "inbox", "inbox": "inbox", "sent": "sentitems", "drafts": "drafts", "archive": "archive"}
# A search is ranked and capped by Graph, and the rest of what was asked
# (age, unread, flag) is checked here, so more is fetched than is returned.
_SEARCH_OVERFETCH = 5
_MAX_FETCH = 250
_PAGE = 50
# A file this size or smaller goes inline in one call; larger ones need an
# upload session. Graph's own line is 3 MB.
_INLINE_ATTACHMENT_BYTES = 3 * 1024 * 1024
_UPLOAD_CHUNK_BYTES = 320 * 1024 * 10
# Outlook takes 150 MB per message; stay well inside it.
_MAX_SEND_BYTES = 100 * 1024 * 1024


def _local_iso(utc_text: str) -> str:
    """Graph answers in UTC with no offset on some fields; times are shown local."""
    try:
        moment = datetime.fromisoformat(utc_text.replace("Z", "+00:00"))
    except ValueError:
        return utc_text
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(local_tz()).isoformat()


def _person(entry: typing.Optional[dict]) -> str:
    address = (entry or {}).get("emailAddress", {})
    name, mail = address.get("name", ""), address.get("address", "")
    return f"{name} <{mail}>" if name and name != mail else mail


def _recipients(text: str) -> typing.List[dict]:
    return [
        {"emailAddress": {"address": address, **({"name": name} if name else {})}}
        for name, address in getaddresses([text]) if address
    ]


def _msg(raw: dict, account: str) -> Msg:
    body = raw.get("body") or {}
    is_text = body.get("contentType", "text").lower() == "text"
    reply_to = (raw.get("replyTo") or [None])[0]
    return Msg(
        id=raw.get("id", ""),
        thread_id=raw.get("conversationId", ""),
        sender=_person(raw.get("from")),
        recipient=", ".join(_person(p) for p in raw.get("toRecipients", [])),
        cc=[_person(p) for p in raw.get("ccRecipients", [])],
        bcc=[_person(p) for p in raw.get("bccRecipients", [])],
        subject=raw.get("subject") or "",
        date=_local_iso(raw.get("receivedDateTime", "")) if raw.get("receivedDateTime") else "",
        snippet=raw.get("bodyPreview", ""),
        plain=body.get("content", "") if is_text else "",
        html="" if is_text else body.get("content", ""),
        unread=not raw.get("isRead", True),
        starred=(raw.get("flag") or {}).get("flagStatus") == "flagged",
        label_names=list(raw.get("categories", [])),
        message_id=raw.get("internetMessageId", ""),
        reply_to=_person(reply_to) if reply_to else "",
        account=account,
    )


def _kql(query: MailQuery) -> str:
    """Graph's $search syntax (KQL). Quotes inside a term would end the string."""
    def clean(text: str) -> str:
        return text.replace('"', " ").strip()

    terms = []
    if query.text:
        terms.append(clean(query.text))
    if query.sender:
        terms.append(f"from:{clean(query.sender)}")
    if query.subject:
        terms.append(f"subject:{clean(query.subject)}")
    if query.participants:
        terms.append("(" + " OR ".join(f"participants:{clean(p)}" for p in query.participants) + ")")
    if query.has_attachment:
        terms.append("hasAttachment:true")
    return " ".join(terms)


class GraphMail:
    """Outlook and Hotmail mail through Microsoft Graph, for every Microsoft account."""

    provider = "microsoft"
    app_name = "Outlook"
    label_word = "category"
    labels_heading = "Categories"
    system_labels = ("Inbox", "Sent Items", "Drafts", "Archive", "Deleted Items", "Junk Email")
    max_send_bytes = _MAX_SEND_BYTES

    def __init__(self) -> None:
        self._junk_ids: typing.Dict[str, typing.List[str]] = {}

    # --------------------------------------------------------------- queries

    def _unwanted_folders(self, account: str) -> typing.List[str]:
        """Junk and deleted items, which a search "anywhere" leaves out."""
        if account not in self._junk_ids:
            self._junk_ids[account] = [
                graph.call(account, "GET", f"/me/mailFolders/{name}", params={"$select": "id"})["id"]
                for name in ("junkemail", "deleteditems")
            ]
        return self._junk_ids[account]

    @staticmethod
    def _normalized(query: MailQuery) -> MailQuery:
        """starred and important are not folders here: they are searched for anywhere."""
        folder = (query.folder or "").strip().lower()
        if folder == "starred":
            return dataclasses.replace(query, folder="anywhere", starred=True)
        if folder == "important":
            return dataclasses.replace(query, folder="anywhere", important=True)
        return dataclasses.replace(query, folder=folder)

    @staticmethod
    def _path(query: MailQuery) -> str:
        wellknown = _FOLDERS.get(query.folder)
        return f"/me/mailFolders/{wellknown}/messages" if wellknown else "/me/messages"

    @staticmethod
    def _since(query: MailQuery) -> typing.Optional[datetime]:
        return datetime.now(timezone.utc) - timedelta(days=query.days) if query.days > 0 else None

    def _filter(self, account: str, query: MailQuery) -> typing.Tuple[str, bool]:
        """($filter, whether the result still needs sorting here). Graph rejects
        a sorted filter unless receivedDateTime is the first condition."""
        since = self._since(query)
        conditions = [f"receivedDateTime ge {(since or datetime(1970, 1, 1, tzinfo=timezone.utc)).strftime('%Y-%m-%dT%H:%M:%SZ')}"]
        if query.unread is not None:
            conditions.append(f"isRead eq {'false' if query.unread else 'true'}")
        if query.starred is not None:
            conditions.append(f"flag/flagStatus {'eq' if query.starred else 'ne'} 'flagged'")
        if query.important:
            conditions.append("inferenceClassification eq 'focused'")
        if query.has_attachment:
            conditions.append("hasAttachments eq true")
        if query.folder == "anywhere":
            conditions += [f"parentFolderId ne '{folder_id}'" for folder_id in self._unwanted_folders(account)]
        if query.label:
            # A lambda filter and a sort do not mix on Graph: sorted here instead.
            conditions.append(f"categories/any(c:c eq '{graph.quote(query.label)}')")
            return " and ".join(conditions), True
        return " and ".join(conditions), False

    def _keeps(self, raw: dict, query: MailQuery, unwanted: typing.Collection[str]) -> bool:
        """What a $search cannot say, checked on what came back."""
        if unwanted and raw.get("parentFolderId") in unwanted:
            return False
        since = self._since(query)
        if since and datetime.fromisoformat(raw.get("receivedDateTime", "1970-01-01T00:00:00Z").replace("Z", "+00:00")) < since:
            return False
        if query.unread is not None and (not raw.get("isRead", True)) != query.unread:
            return False
        if query.starred is not None and ((raw.get("flag") or {}).get("flagStatus") == "flagged") != query.starred:
            return False
        if query.important and raw.get("inferenceClassification") != "focused":
            return False
        if query.label and query.label.lower() not in (c.lower() for c in raw.get("categories", [])):
            return False
        return True

    def _fetch(self, account: str, query: MailQuery, limit: int, detail: bool) -> typing.List[dict]:
        query = self._normalized(query)
        path = self._path(query)
        params: typing.Dict[str, typing.Any] = {"$select": _SELECT + (",body" if detail else "")}
        searching = bool(query.text or query.sender or query.subject or query.participants)
        if searching:
            # $search takes no $filter and no $orderby: the rest is checked here.
            params["$search"] = f'"{_kql(query)}"'
            params["$top"] = _PAGE
            unwanted = self._unwanted_folders(account) if query.folder == "anywhere" else ()
            raw = graph.pages(account, path, params, min(limit * _SEARCH_OVERFETCH, _MAX_FETCH), prefer=_TEXT)
            raw = [r for r in raw if self._keeps(r, query, unwanted)]
        else:
            params["$filter"], needs_sort = self._filter(account, query)
            if not needs_sort:
                params["$orderby"] = "receivedDateTime desc"
            params["$top"] = min(limit, _PAGE)
            raw = graph.pages(account, path, params, limit * 3 if needs_sort else limit, prefer=_TEXT)
        raw.sort(key=lambda r: r.get("receivedDateTime", ""), reverse=True)
        return raw[:limit]

    def _with_attachments(self, account: str, raws: typing.List[dict]) -> typing.List[Msg]:
        """Messages, with their attached files listed (one batch for those that have any)."""
        msgs = [_msg(raw, account) for raw in raws]
        wanted = [(m, raw) for m, raw in zip(msgs, raws) if raw.get("hasAttachments")]
        if wanted:
            replies = graph.batch(account, [
                {"method": "GET", "url": f"/me/messages/{raw['id']}/attachments?$select=id,name,contentType,size,isInline"}
                for _, raw in wanted
            ])
            for (msg, _), reply in zip(wanted, replies):
                msg.attachments = [
                    Attachment(a.get("name", "attachment"), a.get("contentType", ""), int(a.get("size", 0)), a.get("id", ""))
                    for a in (reply.get("body") or {}).get("value", []) if not a.get("isInline")
                ]
        return msgs

    # ---------------------------------------------------------------- read

    def search(self, account: str, query: MailQuery, limit: int, detail: bool = True) -> typing.List[Msg]:
        raws = self._fetch(account, query, limit, detail)
        return self._with_attachments(account, raws) if detail else [_msg(raw, account) for raw in raws]

    def ids(self, account: str, query: MailQuery, cap: int) -> typing.List[str]:
        return [raw["id"] for raw in self._fetch(account, query, cap, detail=False)]

    def count(self, account: str, query: MailQuery) -> int:
        query = self._normalized(query)
        if query.folder in ("", "inbox") and dataclasses.replace(query, folder="") == MailQuery(unread=True):
            return int(graph.call(account, "GET", "/me/mailFolders/inbox", params={"$select": "unreadItemCount"})["unreadItemCount"])
        if query.text or query.sender or query.subject or query.participants:
            return len(self._fetch(account, query, 100, detail=False))
        params = {"$filter": self._filter(account, query)[0], "$count": "true", "$top": 1}
        reply = graph.call(
            account, "GET", self._path(query), params=params, headers={"ConsistencyLevel": "eventual"},
        )
        return int(reply.get("@odata.count", len(reply.get("value", []))))

    def thread(self, account: str, query: MailQuery) -> typing.List[Msg]:
        first = self._fetch(account, query, 1, detail=False)
        if not first or not first[0].get("conversationId"):
            return []
        raws = graph.pages(
            account, "/me/messages",
            {"$filter": f"conversationId eq '{graph.quote(first[0]['conversationId'])}'", "$select": _SELECT + ",body", "$top": _PAGE},
            limit=_PAGE, prefer=_TEXT,
        )
        return self._with_attachments(account, raws)

    def attachment(self, account: str, msg: Msg, att: Attachment) -> bytes:
        return graph.call(account, "GET", f"/me/messages/{msg.id}/attachments/{att.attachment_id}/$value", raw=True)

    def labels(self, account: str) -> typing.List[str]:
        reply = graph.call(account, "GET", "/me/outlook/masterCategories")
        return [c.get("displayName", "") for c in reply.get("value", []) if c.get("displayName")]

    # -------------------------------------------------------------- change

    def modify(self, account: str, ids: typing.List[str], action: str, label: str = "") -> int:
        if action in ("label", "unlabel"):
            return self._recategorize(account, ids, action, label)
        if action in ("archive", "delete"):
            requests = [
                {"method": "POST", "url": f"/me/messages/{i}/move",
                 "body": {"destinationId": "archive" if action == "archive" else "deleteditems"}}
                for i in ids
            ]
        else:
            patch = {
                "read": {"isRead": True}, "unread": {"isRead": False},
                "star": {"flag": {"flagStatus": "flagged"}}, "unstar": {"flag": {"flagStatus": "notFlagged"}},
            }[action]
            requests = [{"method": "PATCH", "url": f"/me/messages/{i}", "body": patch} for i in ids]
        return sum(1 for reply in graph.batch(account, requests) if reply.get("status", 500) < 300)

    def _recategorize(self, account: str, ids: typing.List[str], action: str, label: str) -> int:
        """Categories are one list on the message, so adding or removing one
        means reading the others first."""
        known = {name.lower(): name for name in self.labels(account)}
        if label.lower() not in known:
            raise LabelMissing(label)
        name = known[label.lower()]
        current = graph.batch(account, [
            {"method": "GET", "url": f"/me/messages/{i}?$select=id,categories"} for i in ids
        ])
        patches = []
        for message_id, reply in zip(ids, current):
            categories = [c for c in (reply.get("body") or {}).get("categories", []) if c.lower() != name.lower()]
            if action == "label":
                categories.append(name)
            patches.append({"method": "PATCH", "url": f"/me/messages/{message_id}", "body": {"categories": categories}})
        return sum(1 for reply in graph.batch(account, patches) if reply.get("status", 500) < 300)

    # ---------------------------------------------------------------- send

    def _draft(self, account: str, out: Outgoing) -> str:
        """Create the message as a draft and return its id. Replies and
        forwards are made by Outlook itself, so they carry the conversation, the
        quoted original and the attachments."""
        if out.reply_to is not None:
            draft = graph.call(
                account, "POST", f"/me/messages/{out.reply_to.id}/createReply", json={"comment": out.body},
            )
            patch: typing.Dict[str, typing.Any] = {"toRecipients": _recipients(out.to)}
            if out.cc:
                patch["ccRecipients"] = _recipients(out.cc)
            graph.call(account, "PATCH", f"/me/messages/{draft['id']}", json=patch)
        elif out.forward_of is not None:
            draft = graph.call(
                account, "POST", f"/me/messages/{out.forward_of.id}/createForward",
                json={"comment": out.body, "toRecipients": _recipients(out.to)},
            )
        else:
            draft = graph.call(account, "POST", "/me/messages", json={
                "subject": out.subject,
                "body": {"contentType": "Text", "content": out.body},
                "toRecipients": _recipients(out.to),
                "ccRecipients": _recipients(out.cc),
            })
        for file in out.files:
            self._attach(account, draft["id"], file)
        return draft["id"]

    def _attach(self, account: str, draft_id: str, file: OutFile) -> None:
        if len(file.data) <= _INLINE_ATTACHMENT_BYTES:
            graph.call(account, "POST", f"/me/messages/{draft_id}/attachments", json={
                "@odata.type": "#microsoft.graph.fileAttachment",
                "name": file.filename,
                "contentType": file.mime,
                "contentBytes": base64.b64encode(file.data).decode(),
            })
            return
        session = graph.call(
            account, "POST", f"/me/messages/{draft_id}/attachments/createUploadSession",
            json={"AttachmentItem": {"attachmentType": "file", "name": file.filename, "size": len(file.data)}},
        )
        total = len(file.data)
        for start in range(0, total, _UPLOAD_CHUNK_BYTES):
            chunk = file.data[start:start + _UPLOAD_CHUNK_BYTES]
            # The upload URL carries its own permission: no bearer token goes to it.
            response = net.put(
                session["uploadUrl"], data=chunk, timeout=(3.0, 60.0),
                headers={"Content-Range": f"bytes {start}-{start + len(chunk) - 1}/{total}"},
            )
            if response.status_code >= 400:
                raise graph.GraphError(f"Microsoft said: the attachment '{file.filename}' did not upload.")

    def send(self, account: str, out: Outgoing, draft_only: bool) -> Sent:
        # Always a draft first, then sent: sendMail takes 4 MB at most, and has
        # no draft to fall back on when sending is switched off.
        draft_id = self._draft(account, out)
        if draft_only:
            return Sent(draft_id=draft_id)
        graph.call(account, "POST", f"/me/messages/{draft_id}/send")
        return Sent()

    # -------------------------------------------------------------- drafts

    def drafts(self, account: str) -> typing.List[Draft]:
        raws = graph.pages(
            account, "/me/mailFolders/drafts/messages",
            {"$select": "id,subject,toRecipients", "$orderby": "lastModifiedDateTime desc", "$top": 20}, limit=20,
        )
        return [
            Draft(r["id"], ", ".join(_person(p) for p in r.get("toRecipients", [])), r.get("subject") or "(no subject)")
            for r in raws
        ]

    def edit_draft(self, account: str, draft_id: str, to: str, subject: str, body: str) -> typing.Tuple[str, str, int]:
        existing = graph.call(account, "GET", f"/me/messages/{draft_id}", params={"$select": "subject,toRecipients"})
        patch: typing.Dict[str, typing.Any] = {}
        if to:
            patch["toRecipients"] = _recipients(to)
        if subject:
            patch["subject"] = subject
        if body.strip():
            patch["body"] = {"contentType": "Text", "content": body}
        if patch:
            graph.call(account, "PATCH", f"/me/messages/{draft_id}", json=patch)
        old_to = ", ".join(_person(p) for p in existing.get("toRecipients", []))
        return to or old_to, subject or existing.get("subject", ""), 0

    def send_draft(self, account: str, draft_id: str) -> None:
        graph.call(account, "POST", f"/me/messages/{draft_id}/send")

    def delete_draft(self, account: str, draft_id: str) -> None:
        graph.call(account, "DELETE", f"/me/messages/{draft_id}")
