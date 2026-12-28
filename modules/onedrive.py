"""OneDrive: find files, read them, and — when "Change my OneDrive files" is on —
create documents, add to Excel sheets and upload. The logic is
helpers/providers/files_core.py, shared with Google Drive; what talks to Microsoft is
helpers/providers/files_microsoft.py.
"""
import typing

from helpers.core import edition
from helpers.core.decorators import capture_response
from helpers.core.registry import method_job, register_service
from helpers.core.requirements import Requirement
from helpers.providers.files_core import FilesCore
from helpers.providers.files_microsoft import GraphFiles


@register_service(
    module_name="onedrive",
    requires=Requirement(
        pip_modules=["msal"],
        setup_hint="Open Settings → Accounts and add a Microsoft account.",
    ),
)
class Onedrive:
    """OneDrive for one or more Microsoft accounts."""

    def __init__(self) -> None:
        self.core = FilesCore(GraphFiles(), "onedrive")

    @capture_response
    @method_job
    def find_onedrive_files(
        self,
        query: str = "",
        kind: typing.Literal["", "doc", "sheet", "slides", "pdf", "folder"] = "",
        view: typing.Literal["list", "read"] = "list",
        file: str = "",
        offset: int = 0,
        account: str = "",
    ) -> str:
        """
        [ONEDRIVE JOB] Finds files in OneDrive by name or by what is written in them, and
        reads one: a Word, Excel or PowerPoint file, a PDF or a text file. With no query it
        shows what was used lately.

        Args:
            query (str): Words in the file name or contents, e.g. "budget 2025".
            kind (str): Only "doc", "sheet", "slides", "pdf" or "folder" files.
            view (str): "list" (the default) shows matching files; "read" returns the
                text of the best match.
            file (str): When reading, the file's name or id (otherwise the best match
                for query).
            offset (int): When reading, where to continue a long file.
            account (str): Microsoft account to use (default: the default one).

        Returns:
            str: Matching files, or the file's text.
        """
        return self.core.find(query=query, kind=kind, view=view, file=file, offset=offset, account=account)

    @capture_response
    @method_job(confirms=True)
    @edition.on_panel(
        without=("path",),
        choices={"action": ("create_doc", "add_rows", "update_cells")},
        reword=(
            ("adds rows to an Excel workbook or changes cells, or uploads a file from this computer.",
             "or adds rows to an Excel workbook or changes cells."),
            ('"add_rows", "update_cells" or "upload".', '"add_rows" or "update_cells".'),
        ),
    )
    def edit_onedrive_file(
        self,
        action: typing.Literal["create_doc", "add_rows", "update_cells", "upload"],
        file: str = "",
        title: str = "",
        text: str = "",
        rows: str = "",
        cells: str = "",
        path: str = "",
        account: str = "",
    ) -> str:
        """
        [ONEDRIVE JOB] Changes OneDrive: creates a Word document, adds rows to an Excel
        workbook or changes cells, or uploads a file from this computer. A Word document
        that already exists cannot be changed in place.

        Args:
            action (str): "create_doc", "add_rows", "update_cells" or "upload". (required)
            file (str): The Excel workbook to change, by name or id.
            title (str): The new document's title (create_doc).
            text (str): The document's text, one paragraph per line (create_doc).
            rows (str): Rows as a JSON list of lists, e.g. '[["Rent", "1200"]]'
                (add_rows, update_cells).
            cells (str): Where to write, e.g. "B2" or "Sheet1!A1:C3" (update_cells).
            path (str): The file on this computer to upload (upload).
            account (str): Microsoft account to use (default: the default one).

        Returns:
            str: What changed, or what would have been written while changing is off.
        """
        return self.core.edit(
            action=action, file=file, title=title, text=text, rows=rows, cells=cells,
            path=path, account=account,
        )
