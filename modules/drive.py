"""Google Drive: find files, read them, and — when "Change my Drive files" is
on — create and edit Google Docs and Sheets. The logic is helpers/providers/files_core.py,
shared with OneDrive; what talks to Google is helpers/providers/files_google.py.
"""
import typing

from helpers.core import edition
from helpers.core.decorators import capture_response
from helpers.core.registry import method_job, register_service
from helpers.core.requirements import Requirement
from helpers.providers.accounts import CREDENTIALS_FILE, GOOGLE_SETUP_HINT
from helpers.providers.files_core import FilesCore
from helpers.providers.files_google import GoogleFiles


@register_service(
    module_name="drive",
    requires=Requirement(
        files=[CREDENTIALS_FILE],
        pip_modules=["googleapiclient", "google_auth_oauthlib"],
        setup_hint=GOOGLE_SETUP_HINT,
    ),
)
class Drive:
    """Google Drive, Docs and Sheets for one or more Google accounts."""

    def __init__(self) -> None:
        self.core = FilesCore(GoogleFiles(), "drive")

    @capture_response
    @method_job
    def find_files(
        self,
        query: str = "",
        kind: typing.Literal["", "doc", "sheet", "slides", "pdf", "folder"] = "",
        view: typing.Literal["list", "read"] = "list",
        file: str = "",
        offset: int = 0,
        account: str = "",
    ) -> str:
        """
        [DRIVE JOB] Finds files in Google Drive by name or by what is written in them,
        and reads one: a Google Doc, Sheet or Slides deck, a PDF or an Office file.

        Args:
            query (str): Words in the file name or contents, e.g. "budget 2025".
            kind (str): Only "doc", "sheet", "slides", "pdf" or "folder" files.
            view (str): "list" (the default) shows matching files; "read" returns the
                text of the best match.
            file (str): When reading, the file's name or id (otherwise the best match
                for query).
            offset (int): When reading, where to continue a long file.
            account (str): Google account to use (default: primary).

        Returns:
            str: Matching files, or the file's text.
        """
        return self.core.find(query=query, kind=kind, view=view, file=file, offset=offset, account=account)

    @capture_response
    @method_job(confirms=True)
    @edition.on_panel(
        without=("path",),
        choices={"action": ("create_doc", "append", "replace_text", "add_rows", "update_cells")},
        reword=(
            ("adds rows to a Sheet or changes cells, or uploads a file from this computer.",
             "or adds rows to a Sheet or changes cells."),
            ('"add_rows", "update_cells" or "upload".', '"add_rows" or "update_cells".'),
        ),
    )
    def edit_file(
        self,
        action: typing.Literal["create_doc", "append", "replace_text", "add_rows", "update_cells", "upload"],
        file: str = "",
        title: str = "",
        text: str = "",
        find: str = "",
        rows: str = "",
        cells: str = "",
        path: str = "",
        account: str = "",
    ) -> str:
        """
        [DRIVE JOB] Changes Google Drive: creates a Google Doc, adds text to a Doc or
        replaces words in it, adds rows to a Sheet or changes cells, or uploads a file
        from this computer.

        Args:
            action (str): "create_doc", "append", "replace_text", "add_rows",
                "update_cells" or "upload". (required)
            file (str): The Doc or Sheet to change, by name or id.
            title (str): The new Doc's title (create_doc).
            text (str): The text to write — Markdown for create_doc and append; the
                replacement for replace_text.
            find (str): The words to replace (replace_text).
            rows (str): Rows as a JSON list of lists, e.g. '[["Rent", "1200"]]'
                (add_rows, update_cells).
            cells (str): Where to write, e.g. "B2" or "Sheet1!A1:C3" (update_cells).
            path (str): The file on this computer to upload (upload).
            account (str): Google account to use (default: primary).

        Returns:
            str: What changed, or what would have been written while changing is off.
        """
        return self.core.edit(
            action=action, file=file, title=title, text=text, find=find, rows=rows,
            cells=cells, path=path, account=account,
        )
