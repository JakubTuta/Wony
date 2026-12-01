"""Cloud files, whichever provider holds them (Google Drive, OneDrive).

Finding, choosing the one file meant, paged reading, size limits, the write
gate and its preview, and the check on what leaves this computer live here
once. A backend (helpers/files_google.py, helpers/files_microsoft.py) only
speaks its provider's API.

Shared documents are written by other people, so everything read comes back
fenced as third-party text.
"""
import dataclasses
import json
import os
import typing

from helpers import local_files
from helpers.accounts import Accounts
from helpers.config import Config
from helpers.untrusted import wrap

# The file modules, one per provider.
MODULES = ("drive", "onedrive")

_LIST_LIMIT = 10
_READ_CHARS = 6000
# Downloads past this are not read: a 200 MB video is not a document.
MAX_DOWNLOAD_BYTES = 20 * 1024 * 1024


@dataclasses.dataclass
class FileInfo:
    id: str = ""
    name: str = ""
    # doc, sheet, slides, pdf, folder — or the file's own type when none fits.
    kind: str = ""
    mime: str = ""
    modified: str = ""
    owner: str = ""
    size: int = 0
    link: str = ""
    # The provider's own document format, read through its export: no size limit.
    native: bool = False
    # "doc" or "sheet" when the file can be changed in place, else "".
    editable: str = ""


class FilesBackend(typing.Protocol):
    """One provider's file API. Every method takes an account name that is
    already resolved, and raises on failure."""

    provider: str
    short_name: str  # "Drive", "OneDrive"
    sheet_word: str  # "Google Sheet"

    def search(self, account: str, query: str, kind: str, limit: int) -> typing.List[FileInfo]: ...

    def get(self, account: str, file_id: str) -> typing.Optional[FileInfo]:
        """The file with this id, or None when the text is not one."""

    def text(self, account: str, info: FileInfo) -> str:
        """What the file says, or "" when there is nothing to read."""

    def create_doc(self, account: str, title: str, text: str) -> str:
        """A new document from Markdown text. Returns its link."""

    def upload(self, account: str, path: str) -> str:
        """Upload a file from this computer. Returns its link."""

    def edit_text(self, account: str, info: FileInfo, action: str, text: str, find: str) -> str:
        """append or replace_text on a document. Returns the sentence to say."""

    def add_rows(self, account: str, info: FileInfo, values: typing.List[typing.List[str]]) -> None: ...

    def update_cells(self, account: str, info: FileInfo, cells: str, values: typing.List[typing.List[str]]) -> None: ...

    def not_editable(self, kind: str, name: str) -> str:
        """The sentence for a file that cannot be changed in place."""


def parse_rows(rows: str) -> typing.List[typing.List[str]]:
    try:
        parsed = json.loads(rows)
    except (json.JSONDecodeError, TypeError):
        # One row per line, cells split by | — what a model writes when it forgets JSON.
        return [[cell.strip() for cell in line.split("|")] for line in (rows or "").splitlines() if line.strip()]
    if isinstance(parsed, list) and parsed and not isinstance(parsed[0], list):
        parsed = [parsed]
    return [[str(cell) for cell in row] for row in parsed] if isinstance(parsed, list) else []


class FilesCore:
    """All the cloud-file logic, for one backend. `module` is the switch name
    (drive, onedrive)."""

    def __init__(self, backend: FilesBackend, module: str) -> None:
        self.backend = backend
        self.module = module

    def _write_allowed(self) -> bool:
        return bool(Config.get(f"modules.{self.module}.allow_write", False))

    def _account(self, account: str) -> str:
        return Accounts.resolve(account or None, self.backend.provider)

    # ------------------------------------------------------------------ read

    def find(self, query: str = "", kind: str = "", view: str = "list", file: str = "", offset: int = 0, account: str = "") -> str:
        account = self._account(account)
        if (view or "list") == "read":
            return self._read(file or query, kind, max(0, int(offset or 0)), account)
        files = self.backend.search(account, query, kind, _LIST_LIMIT)
        short = self.backend.short_name
        if not files:
            return f"No {short} files match '{query}'." if query else f"Your {short} has no files to show."
        lines = [
            f"- {f.name} ({f.kind}, changed {f.modified[:10]}"
            + (f", owner {f.owner}" if f.owner else "") + f") id={f.id}"
            for f in files
        ]
        # File names in a shared drive are chosen by whoever shared them.
        return f"{short} files{f' matching {query!r}' if query else ''}:\n" + wrap("\n".join(lines), "drive")

    def _find_one(self, file: str, kind: str, account: str) -> typing.Tuple[typing.Optional[FileInfo], str]:
        """The file meant by a name or id, or why there is not exactly one."""
        if not file:
            return None, "Which file? Give its name."
        if " " not in file and len(file) > 20:
            try:
                info = self.backend.get(account, file)
            except Exception:
                info = None  # not an id after all; search by name
            if info is not None:
                return info, ""
        matches = self.backend.search(account, file, kind, 5)
        exact = [f for f in matches if f.name.lower() == file.lower()]
        if len(exact) == 1 or len(matches) == 1:
            return (exact or matches)[0], ""
        if not matches:
            return None, f"No {self.backend.short_name} file called '{file}'."
        # File names in a shared drive are chosen by whoever shared them.
        names = "; ".join(f"{m.name} (id={m.id})" for m in matches)
        return None, f"Several files match '{file}': {wrap(names, 'drive')}. Which one?"

    def _read(self, file: str, kind: str, offset: int, account: str) -> str:
        found, problem = self._find_one(file, kind, account)
        if found is None:
            return problem
        name = wrap(found.name, "drive")
        if found.size > MAX_DOWNLOAD_BYTES and not found.native:
            return (
                f"'{name}' is too big for me to read ({found.size // (1024 * 1024)} MB; "
                f"the limit is {MAX_DOWNLOAD_BYTES // (1024 * 1024)} MB)."
            )
        text = self.backend.text(account, found)
        if not text.strip():
            return f"I couldn't read any text in '{name}' — it may be an image, a scan or a format I can't read."
        page = text[offset:offset + _READ_CHARS]
        end = offset + len(page)
        more = f"\n[Characters {offset}–{end} of {len(text)}. Read on with offset={end}.]" if end < len(text) else ""
        return f"'{name}':\n{wrap(page, 'drive')}{more}"

    # ------------------------------------------------------------------ write

    def edit(
        self, action: str, file: str = "", title: str = "", text: str = "", find: str = "",
        rows: str = "", cells: str = "", path: str = "", account: str = "",
    ) -> str:
        wanted = (action or "").strip().lower()
        if not self._write_allowed():
            from helpers.settings import where

            preview = text or rows or path or ""
            return (
                f"Changing {self.backend.short_name} files is switched off. Turn on "
                f"{where(f'modules.{self.module}.allow_write')} to allow it."
                + (f"\nWhat I would have written:\n{preview}" if preview else "")
            )
        account = self._account(account)
        if wanted == "create_doc":
            if not title:
                return "Error: What should the new document be called?"
            return f"Created the document '{title}': {self.backend.create_doc(account, title, text or '')}"
        if wanted == "upload":
            return self._upload(path, account)
        if wanted in ("append", "replace_text"):
            return self._edit_doc(wanted, file, text, find, account)
        if wanted in ("add_rows", "update_cells"):
            return self._edit_sheet(wanted, file, rows, cells, account)
        return f"Unknown action '{action}'. Use create_doc, append, replace_text, add_rows, update_cells or upload."

    def _upload(self, path: str, account: str) -> str:
        # The same check as an attachment: a path can come from a page the
        # model read, and must not carry Wony's keys out of the door.
        resolved, problem = local_files.resolve_one(path, verb="upload")
        if resolved is None:
            return problem
        return f"Uploaded '{os.path.basename(resolved)}': {self.backend.upload(account, resolved)}"

    def _edit_doc(self, action: str, file: str, text: str, find: str, account: str) -> str:
        found, problem = self._find_one(file, "doc", account)
        if found is None:
            return problem
        if found.editable != "doc":
            return self.backend.not_editable("doc", found.name)
        if not text and action == "append":
            return "Error: What should I add?"
        if action == "replace_text" and not find:
            return "Error: Which words should I replace?"
        return self.backend.edit_text(account, found, action, text, find)

    def _edit_sheet(self, action: str, file: str, rows: str, cells: str, account: str) -> str:
        found, problem = self._find_one(file, "sheet", account)
        if found is None:
            return problem
        if found.editable != "sheet":
            return self.backend.not_editable("sheet", found.name)
        values = parse_rows(rows)
        if not values:
            return 'Error: Give the rows as a JSON list of lists, e.g. [["Rent", "1200"]].'
        if action == "add_rows":
            self.backend.add_rows(account, found, values)
            return f"Added {len(values)} row(s) to '{found.name}'."
        if not cells:
            return "Error: Which cells? e.g. B2 or Sheet1!A1:C3."
        self.backend.update_cells(account, found, cells, values)
        return f"Updated {cells} in '{found.name}'."
