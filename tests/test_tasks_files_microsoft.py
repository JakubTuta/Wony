"""Microsoft To Do and OneDrive through a fake Microsoft Graph.

Run directly: python tests/test_tasks_files_microsoft.py
"""
import io
import os
import sys
import unittest
import zipfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.graph_fake import GraphCase
from tests import pc_only

_LISTS = {"value": [
    {"id": "L2", "displayName": "Work", "wellknownListName": "none"},
    {"id": "L1", "displayName": "Tasks", "wellknownListName": "defaultList"},
]}


class TodoCase(GraphCase):
    def setUp(self) -> None:
        super().setUp()
        from modules.todo import Todo

        self.todo = Todo()
        self.graph.on("GET", "/me/todo/lists/L1/tasks", {"value": [
            {"id": "t1", "title": "Renew passport", "dueDateTime": {"dateTime": "2026-12-24T00:00:00.0000000", "timeZone": "UTC"}},
            {"id": "t2", "title": "Buy a present"}]})
        self.graph.on("GET", "/me/todo/lists/L2/tasks", {"value": [{"id": "t3", "title": "Renew licence"}]})
        self.graph.on("GET", "/me/todo/lists", _LISTS)
        patcher = mock.patch("helpers.undo.push")
        patcher.start()
        self.addCleanup(patcher.stop)


class TestTodo(TodoCase):
    def test_open_tasks_come_from_every_list_soonest_first(self) -> None:
        out = self.todo.manage_todo("list")
        self.assertIn("3 open task(s)", out)
        self.assertLess(out.index("Renew passport"), out.index("Buy a present"))
        self.assertIn("— due 2026-12-24", out)
        self.assertIn("[Work]", out)
        tasks_call = self.graph.to("GET", "/me/todo/lists/L1/tasks")[0]
        self.assertEqual(tasks_call.params["$filter"], "status ne 'completed'")

    def test_a_new_task_goes_on_the_default_list_with_its_day_intact(self) -> None:
        self.graph.on("POST", "/me/todo/lists/L1/tasks", {"id": "new1"})
        out = self.todo.manage_todo("add", title="Call Anna", due="2026-12-24", notes="dinner")
        self.assertEqual(out, "Added 'Call Anna', due 2026-12-24.")
        sent = self.graph.to("POST", "/me/todo/lists/L1/tasks")[0].json
        self.assertEqual(sent["dueDateTime"], {"dateTime": "2026-12-24T00:00:00", "timeZone": "UTC"})
        self.assertEqual(sent["body"]["content"], "dinner")

    def test_a_day_written_comes_back_as_the_same_day(self) -> None:
        from helpers.tasks_microsoft import _due, _due_entry
        from datetime import date

        self.assertEqual(_due({"dueDateTime": _due_entry(date(2026, 12, 24))}), date(2026, 12, 24))

    def test_ticking_off_then_undoing_reopens_it(self) -> None:
        from helpers import undo

        self.graph.on("PATCH", "/me/todo/lists/L1/tasks/t1", {})
        self.assertTrue(self.todo.manage_todo("done", query="passport").startswith("Ticked off"))
        self.assertEqual(self.graph.to("PATCH", "/tasks/t1")[0].json, {"status": "completed"})
        _, revert = undo.push.call_args.args
        revert()
        self.assertEqual(self.graph.to("PATCH", "/tasks/t1")[1].json, {"status": "notStarted"})

    def test_nothing_changes_while_the_switch_is_off(self) -> None:
        self.write = False
        self.assertIn("switched off", self.todo.manage_todo("delete", query="passport"))
        self.assertEqual(self.graph.to("DELETE", "/tasks"), [])

    def test_deleting_is_gated(self) -> None:
        from modules.todo import Todo

        self.assertEqual(Todo.manage_todo._job_confirms, {"delete"})


class FilesCase(GraphCase):
    def setUp(self) -> None:
        super().setUp()
        from modules.onedrive import Onedrive

        self.drive = Onedrive()


def _item(id, name, **fields):
    base = {"id": id, "name": name, "size": 100, "lastModifiedDateTime": "2026-01-02T10:00:00Z",
            "webUrl": f"https://onedrive/{id}", "file": {"mimeType": "application/octet-stream"},
            "createdBy": {"user": {"displayName": "Me"}}}
    base.update(fields)
    return base


class TestFinding(FilesCase):
    def test_a_name_is_searched_with_quotes_doubled_and_the_rest_encoded(self) -> None:
        self.graph.on("GET", "/me/drive/root/search", {"value": [_item("1", "Budget.xlsx")]})
        out = self.drive.find_onedrive_files(query="tom's #1")
        url = self.graph.calls[0].url
        self.assertIn("search(q='tom%27%27s%20%231')", url)
        self.assertIn("Budget.xlsx (sheet, changed 2026-01-02, owner Me) id=1", out)
        self.assertIn('<<<untrusted source="drive">>>', out)

    def test_a_file_is_read_through_its_content(self) -> None:
        self.graph.on("GET", "/me/drive/root/search", {"value": [_item("1", "notes.txt", file={"mimeType": "text/plain"})]})
        self.graph.on("GET", "/me/drive/items/1/content", None, content=b"Buy milk")
        out = self.drive.find_onedrive_files(view="read", file="notes.txt")
        self.assertIn("Buy milk", out)

    def test_nothing_found_is_said(self) -> None:
        self.graph.on("GET", "/me/drive/root/search", {"value": []})
        self.assertEqual(self.drive.find_onedrive_files(query="zzz"), "No OneDrive files match 'zzz'.")


class TestEditing(FilesCase):
    def _workbook(self, used):
        self.graph.on("GET", "/me/drive/root/search", {"value": [_item("1", "Budget.xlsx")]})
        self.graph.on("GET", "/workbook/worksheets/Sheet1/usedRange", used)
        self.graph.on("GET", "/workbook/worksheets", {"value": [{"name": "Sheet1"}]})
        self.graph.on("PATCH", "/range(address=", {})

    def test_a_word_document_cannot_be_changed_in_place_and_says_so(self) -> None:
        self.graph.on("GET", "/me/drive/root/search", {"value": [_item("1", "Notes.docx")]})
        out = self.drive.core.edit("append", file="Notes.docx", text="more")
        self.assertIn("I can't change in place", out)
        self.assertEqual(self.graph.to("PATCH", "/"), [])

    def test_a_workbook_that_is_not_xlsx_is_refused_for_rows(self) -> None:
        self.graph.on("GET", "/me/drive/root/search", {"value": [_item("1", "data.csv")]})
        out = self.drive.edit_onedrive_file("add_rows", file="data.csv", rows='[["x"]]')
        self.assertEqual(out, "'data.csv' isn't an Excel workbook (.xlsx), so I can't edit it in place.")

    def test_a_new_document_is_a_real_docx_uploaded_without_overwriting(self) -> None:
        self.graph.on("PUT", "/content", {"webUrl": "https://onedrive/new"})
        out = self.drive.edit_onedrive_file("create_doc", title="Plan: 2026?", text="# Goals\nShip it")
        self.assertEqual(out, "Created the document 'Plan: 2026?': https://onedrive/new")
        put = self.graph.to("PUT", "/content")[0]
        self.assertIn("/me/drive/root:/Plan-%202026-.docx:/content", put.url)
        self.assertEqual(put.params, {"@microsoft.graph.conflictBehavior": "rename"})
        with zipfile.ZipFile(io.BytesIO(put.data)) as archive:
            document = archive.read("word/document.xml").decode()
        self.assertIn("Goals", document)
        self.assertIn("Ship it", document)

    @pc_only
    def test_a_secret_file_is_never_uploaded(self) -> None:
        with mock.patch("modules.desktop._resolve_file", return_value=("D:/Wony/.env", [])), \
                mock.patch("modules.desktop._is_wony_secret", return_value=True), \
                mock.patch("modules.desktop._within_known_dirs", return_value=True):
            out = self.drive.edit_onedrive_file("upload", path=".env")
        self.assertIn("only upload files from your", out)
        self.assertEqual(self.graph.to("PUT", "/content"), [])

    def test_nothing_is_written_while_the_switch_is_off(self) -> None:
        self.write = False
        out = self.drive.edit_onedrive_file("create_doc", title="Plan", text="x")
        self.assertIn("Change my OneDrive files", out)
        self.assertEqual(self.graph.calls, [])

    def test_rows_go_under_the_used_range(self) -> None:
        self._workbook({"rowIndex": 0, "rowCount": 5, "columnCount": 2, "values": [["a", "b"]]})
        out = self.drive.edit_onedrive_file("add_rows", file="Budget.xlsx", rows='[["Rent", "1200"]]')
        self.assertEqual(out, "Added 1 row(s) to 'Budget.xlsx'.")
        patch = self.graph.to("PATCH", "/range(address=")[0]
        self.assertIn("range(address='A6:B6')", patch.url)
        self.assertEqual(patch.json, {"values": [["Rent", "1200"]]})


if __name__ == "__main__":
    sys.exit(0 if unittest.main(exit=False).result.wasSuccessful() else 1)
