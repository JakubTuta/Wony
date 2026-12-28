"""Google Drive behind the files core (helpers/providers/files_core.py).

Reading uses Drive's own export (Docs as Markdown, Sheets as CSV, Slides as
text); other files are downloaded and read with helpers/memory/text_extract.py.
"""
import typing

from helpers.providers.files_core import MAX_DOWNLOAD_BYTES, FileInfo

_FOLDER = "application/vnd.google-apps.folder"
_DOC = "application/vnd.google-apps.document"
_SHEET = "application/vnd.google-apps.spreadsheet"
_SLIDES = "application/vnd.google-apps.presentation"
# What each Google format is exported as when read.
_EXPORT = {_DOC: "text/markdown", _SHEET: "text/csv", _SLIDES: "text/plain"}
_KINDS = {
    "doc": [_DOC, "application/vnd.openxmlformats-officedocument.wordprocessingml.document"],
    "sheet": [_SHEET, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "text/csv"],
    "slides": [_SLIDES, "application/vnd.openxmlformats-officedocument.presentationml.presentation"],
    "pdf": ["application/pdf"],
    "folder": [_FOLDER],
}
_LIST_FIELDS = "files(id,name,mimeType,modifiedTime,webViewLink,owners(displayName))"


def _kind_name(mime: str) -> str:
    for name, mimes in _KINDS.items():
        if mime in mimes:
            return name
    return mime.rsplit("/", 1)[-1]


def _file(raw: dict) -> FileInfo:
    mime = raw.get("mimeType", "")
    return FileInfo(
        id=raw.get("id", ""),
        name=raw.get("name", ""),
        kind=_kind_name(mime),
        mime=mime,
        modified=raw.get("modifiedTime", ""),
        owner=", ".join(o.get("displayName", "") for o in raw.get("owners", [])),
        size=int(raw.get("size") or 0),
        link=raw.get("webViewLink", ""),
        native=mime.startswith("application/vnd.google-apps"),
        editable="doc" if mime == _DOC else "sheet" if mime == _SHEET else "",
    )


class GoogleFiles:
    """Google Drive, Docs and Sheets through the Google API client."""

    provider = "google"
    short_name = "Drive"
    sheet_word = "Google Sheet"

    @staticmethod
    def _api(name: str, version: str, account: str) -> typing.Any:
        from helpers.providers import google_auth

        return google_auth.service(name, version, account)

    def search(self, account: str, query: str, kind: str, limit: int) -> typing.List[FileInfo]:
        terms = ["trashed = false"]
        if query:
            q = query.replace("\\", "\\\\").replace("'", "\\'")
            terms.append(f"(name contains '{q}' or fullText contains '{q}')")
        if kind:
            terms.append("(" + " or ".join(f"mimeType = '{m}'" for m in _KINDS[kind]) + ")")
        params: typing.Dict[str, typing.Any] = {
            "q": " and ".join(terms), "pageSize": limit, "fields": _LIST_FIELDS,
            "supportsAllDrives": True, "includeItemsFromAllDrives": True,
        }
        if not query:
            # Drive refuses a sort order on a full-text search.
            params["orderBy"] = "modifiedTime desc"
        result = self._api("drive", "v3", account).files().list(**params).execute()
        return [_file(raw) for raw in result.get("files", [])]

    def get(self, account: str, file_id: str) -> typing.Optional[FileInfo]:
        raw = self._api("drive", "v3", account).files().get(
            fileId=file_id, fields="id,name,mimeType,size,webViewLink", supportsAllDrives=True,
        ).execute()
        return _file(raw)

    def text(self, account: str, info: FileInfo) -> str:
        from helpers.memory.text_extract import extract_bytes

        api = self._api("drive", "v3", account).files()
        mime = info.mime
        if mime in _EXPORT:
            data = api.export(fileId=info.id, mimeType=_EXPORT[mime]).execute()
            return data.decode("utf-8", errors="replace") if isinstance(data, bytes) else str(data)
        if info.native:
            return ""  # forms, drawings, shortcuts: nothing to read as text
        if info.size > MAX_DOWNLOAD_BYTES:
            return ""
        data = api.get_media(fileId=info.id, supportsAllDrives=True).execute()
        return extract_bytes(data, info.name, mime)

    def create_doc(self, account: str, title: str, text: str) -> str:
        from googleapiclient.http import MediaInMemoryUpload

        # Drive converts uploaded Markdown into a real Google Doc.
        media = MediaInMemoryUpload(text.encode("utf-8"), mimetype="text/markdown")
        created = self._api("drive", "v3", account).files().create(
            body={"name": title, "mimeType": _DOC}, media_body=media, fields="id,webViewLink",
        ).execute()
        return created.get("webViewLink", "")

    def upload(self, account: str, path: str) -> str:
        import os

        from googleapiclient.http import MediaFileUpload

        created = self._api("drive", "v3", account).files().create(
            body={"name": os.path.basename(path)}, media_body=MediaFileUpload(path),
            fields="id,webViewLink",
        ).execute()
        return created.get("webViewLink", "")

    def edit_text(self, account: str, info: FileInfo, action: str, text: str, find: str) -> str:
        docs = self._api("docs", "v1", account).documents()
        if action == "replace_text":
            request = {"replaceAllText": {"containsText": {"text": find, "matchCase": False}, "replaceText": text}}
            reply = docs.batchUpdate(documentId=info.id, body={"requests": [request]}).execute()
            changed = (reply.get("replies") or [{}])[0].get("replaceAllText", {}).get("occurrencesChanged", 0)
            return f"Replaced {changed} occurrence(s) of '{find}' in '{info.name}'."
        end = docs.get(documentId=info.id, fields="body(content(endIndex))").execute()
        index = max(1, (end["body"]["content"][-1]["endIndex"]) - 1)
        request = {"insertText": {"location": {"index": index}, "text": "\n" + text}}
        docs.batchUpdate(documentId=info.id, body={"requests": [request]}).execute()
        return f"Added the text to the end of '{info.name}'."

    def add_rows(self, account: str, info: FileInfo, values: typing.List[typing.List[str]]) -> None:
        self._api("sheets", "v4", account).spreadsheets().values().append(
            spreadsheetId=info.id, range="A1", valueInputOption="USER_ENTERED",
            insertDataOption="INSERT_ROWS", body={"values": values},
        ).execute()

    def update_cells(self, account: str, info: FileInfo, cells: str, values: typing.List[typing.List[str]]) -> None:
        self._api("sheets", "v4", account).spreadsheets().values().update(
            spreadsheetId=info.id, range=cells, valueInputOption="USER_ENTERED", body={"values": values},
        ).execute()

    def not_editable(self, kind: str, name: str) -> str:
        word = "Google Doc" if kind == "doc" else self.sheet_word
        return f"'{name}' isn't a {word}, so I can't edit it in place."
