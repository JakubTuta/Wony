"""OneDrive behind the files core (helpers/providers/files_core.py), through Microsoft Graph.

Reading downloads a file and reads it with helpers/memory/text_extract.py. Excel
workbooks are edited in place through Graph's workbook API; Word documents
cannot be (Graph has no way to change a Word body), so new ones are created
and old ones are read only.
"""
import io
import os
import re
import typing
import zipfile
from urllib.parse import quote as url_quote
from xml.sax.saxutils import escape

from helpers.core import net
from helpers.providers import graph
from helpers.providers.files_core import MAX_DOWNLOAD_BYTES, FileInfo

_SELECT = "id,name,size,lastModifiedDateTime,webUrl,file,folder,createdBy"
# Graph's simple upload takes 4 MB at most; bigger files go through a session.
_SIMPLE_UPLOAD_BYTES = 4 * 1024 * 1024
_UPLOAD_CHUNK_BYTES = 320 * 1024 * 10
_EXTENSIONS = {
    "doc": (".docx", ".doc", ".odt", ".rtf", ".txt", ".md"),
    "sheet": (".xlsx", ".xls", ".csv", ".ods"),
    "slides": (".pptx", ".ppt", ".odp"),
    "pdf": (".pdf",),
}


def _kind_of(raw: dict) -> str:
    if "folder" in raw:
        return "folder"
    name = raw.get("name", "").lower()
    for kind, extensions in _EXTENSIONS.items():
        if name.endswith(extensions):
            return kind
    return os.path.splitext(name)[1].lstrip(".") or "file"


def _file(raw: dict) -> FileInfo:
    name = raw.get("name", "")
    return FileInfo(
        id=raw.get("id", ""),
        name=name,
        kind=_kind_of(raw),
        mime=(raw.get("file") or {}).get("mimeType", ""),
        modified=raw.get("lastModifiedDateTime", ""),
        owner=((raw.get("createdBy") or {}).get("user") or {}).get("displayName", ""),
        size=int(raw.get("size") or 0),
        link=raw.get("webUrl", ""),
        editable="sheet" if name.lower().endswith(".xlsx") else "",
    )


def _docx(title: str, text: str) -> bytes:
    """A minimal Word document: the title, then one paragraph per line."""
    def paragraph(line: str, bold: bool = False) -> str:
        run = ("<w:rPr><w:b/></w:rPr>" if bold else "") + f'<w:t xml:space="preserve">{escape(line)}</w:t>'
        return f"<w:p><w:r>{run}</w:r></w:p>"

    body = paragraph(title, bold=True)
    for line in text.splitlines():
        heading = re.match(r"#+\s*(.*)", line)
        body += paragraph(heading.group(1), bold=True) if heading else paragraph(line)
    parts = {
        "[Content_Types].xml": (
            '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            "</Types>"
        ),
        "_rels/.rels": (
            '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
            "</Relationships>"
        ),
        "word/document.xml": (
            '<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            f"<w:body>{body}</w:body></w:document>"
        ),
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in parts.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def _column_number(letters: str) -> int:
    number = 0
    for ch in letters.upper():
        number = number * 26 + ord(ch) - 64
    return number


def _column_letters(number: int) -> str:
    letters = ""
    while number:
        number, rest = divmod(number - 1, 26)
        letters = chr(65 + rest) + letters
    return letters


def _range_for(start: str, rows: int, columns: int) -> str:
    """'B2' sized to hold rows × columns of values: 'B2:D4'. A range already
    given as 'A1:C3' is used as it stands."""
    if ":" in start:
        return start
    match = re.fullmatch(r"([A-Za-z]+)(\d+)", start.strip())
    if match is None:
        raise ValueError(f"I couldn't read the cell '{start}'. Use something like B2 or Sheet1!A1:C3.")
    first_column, first_row = _column_number(match.group(1)), int(match.group(2))
    return f"{start.strip().upper()}:{_column_letters(first_column + columns - 1)}{first_row + rows - 1}"


def _clean_name(title: str) -> str:
    return re.sub(r'[\\/:*?"<>|]', "-", title).strip() or "Untitled"


class GraphFiles:
    """OneDrive through Microsoft Graph, for every Microsoft account."""

    provider = "microsoft"
    short_name = "OneDrive"
    sheet_word = "Excel workbook"

    def search(self, account: str, query: str, kind: str, limit: int) -> typing.List[FileInfo]:
        if query:
            path = f"/me/drive/root/search(q='{url_quote(graph.quote(query), safe='')}')"
        else:
            path = "/me/drive/recent"
        raws = graph.pages(account, path, {"$select": _SELECT, "$top": 50}, limit=limit * 4 if kind else limit)
        files = [_file(raw) for raw in raws]
        if kind:
            files = [f for f in files if f.kind == kind]
        return files[:limit]

    def get(self, account: str, file_id: str) -> typing.Optional[FileInfo]:
        return _file(graph.call(account, "GET", f"/me/drive/items/{file_id}", params={"$select": _SELECT}))

    def text(self, account: str, info: FileInfo) -> str:
        from helpers.memory.text_extract import extract_bytes

        if info.size > MAX_DOWNLOAD_BYTES or info.kind == "folder":
            return ""
        data = graph.call(account, "GET", f"/me/drive/items/{info.id}/content", raw=True)
        return extract_bytes(data, info.name, info.mime)

    def _put(self, account: str, name: str, data: bytes) -> str:
        """Put the bytes in the drive's top folder as `name` (renamed, never overwritten)."""
        path = f"/me/drive/root:/{url_quote(name)}:"
        conflict = {"item": {"@microsoft.graph.conflictBehavior": "rename"}}
        if len(data) <= _SIMPLE_UPLOAD_BYTES:
            item = graph.call(
                account, "PUT", f"{path}/content", params={"@microsoft.graph.conflictBehavior": "rename"},
                data=data, headers={"Content-Type": "application/octet-stream"},
            )
            return item.get("webUrl", "")
        session = graph.call(account, "POST", f"{path}/createUploadSession", json=conflict)
        total, item = len(data), {}
        for start in range(0, total, _UPLOAD_CHUNK_BYTES):
            chunk = data[start:start + _UPLOAD_CHUNK_BYTES]
            # The upload URL carries its own permission: no bearer token goes to it.
            response = net.put(
                session["uploadUrl"], data=chunk, timeout=(3.0, 120.0),
                headers={"Content-Range": f"bytes {start}-{start + len(chunk) - 1}/{total}"},
            )
            if response.status_code >= 400:
                raise graph.GraphError(f"Microsoft said: '{name}' did not upload.")
            if response.content:
                item = response.json()
        return item.get("webUrl", "")

    def create_doc(self, account: str, title: str, text: str) -> str:
        return self._put(account, _clean_name(title) + ".docx", _docx(title, text))

    def upload(self, account: str, path: str) -> str:
        with open(path, "rb") as handle:
            return self._put(account, os.path.basename(path), handle.read())

    def edit_text(self, account: str, info: FileInfo, action: str, text: str, find: str) -> str:
        return self.not_editable("doc", info.name)

    # Excel

    @staticmethod
    def _sheet_path(info: FileInfo, sheet: str) -> str:
        return f"/me/drive/items/{info.id}/workbook/worksheets/{url_quote(sheet, safe='')}"

    def _first_sheet(self, account: str, info: FileInfo) -> str:
        sheets = graph.call(account, "GET", f"/me/drive/items/{info.id}/workbook/worksheets", params={"$select": "name"})
        names = [s["name"] for s in sheets.get("value", [])]
        if not names:
            raise RuntimeError(f"'{info.name}' has no sheets.")
        return names[0]

    def add_rows(self, account: str, info: FileInfo, values: typing.List[typing.List[str]]) -> None:
        sheet = self._first_sheet(account, info)
        used = graph.call(
            account, "GET", f"{self._sheet_path(info, sheet)}/usedRange(valuesOnly=true)",
            params={"$select": "rowIndex,rowCount,columnCount,values"},
        )
        empty = used.get("rowCount", 0) <= 1 and used.get("columnCount", 0) <= 1 and not any(
            str(cell) for row in used.get("values", [[]]) for cell in row
        )
        first_row = 1 if empty else used["rowIndex"] + used["rowCount"] + 1
        self._write(account, info, sheet, f"A{first_row}", values)

    def update_cells(self, account: str, info: FileInfo, cells: str, values: typing.List[typing.List[str]]) -> None:
        sheet, _, address = cells.rpartition("!")
        self._write(account, info, sheet.strip("'") or self._first_sheet(account, info), address, values)

    def _write(self, account: str, info: FileInfo, sheet: str, start: str, values: typing.List[typing.List[str]]) -> None:
        width = max(len(row) for row in values)
        padded = [row + [""] * (width - len(row)) for row in values]
        address = _range_for(start, len(padded), width)
        graph.call(
            account, "PATCH", f"{self._sheet_path(info, sheet)}/range(address='{address}')", json={"values": padded},
        )

    def not_editable(self, kind: str, name: str) -> str:
        if kind == "doc":
            return f"'{name}' is a document I can't change in place — I can read it, or create a new one."
        return f"'{name}' isn't an Excel workbook (.xlsx), so I can't edit it in place."
