"""Google Tasks: what is shown, what needs the write switch, and that a vague
request never changes the wrong task. The Google service is a mock."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_LISTS = [{"id": "L1", "title": "My Tasks"}, {"id": "L2", "title": "Work"}]
_TASKS = {
    "L1": [{"id": "t1", "title": "Renew passport", "due": "2026-12-24T00:00:00.000Z"},
           {"id": "t2", "title": "Buy a present"}],
    "L2": [{"id": "t3", "title": "Renew licence", "due": "2026-12-05T00:00:00.000Z"}],
}


class _Tasks(unittest.TestCase):
    def setUp(self) -> None:
        from modules.tasks import Tasks

        self.write = True
        self.service = mock.MagicMock()
        self.service.tasklists().list().execute.return_value = {"items": _LISTS}
        self.service.tasks().list.side_effect = lambda tasklist, **kw: mock.Mock(
            execute=lambda: {"items": [dict(t) for t in _TASKS[tasklist]]}
        )
        for patcher in (
            mock.patch("helpers.google_auth.service", return_value=self.service),
            mock.patch("helpers.accounts.Accounts.resolve", return_value="main"),
            mock.patch("helpers.tasks_core.Config.get", side_effect=lambda key, default=None: self.write if key.endswith("allow_write") else default),
            mock.patch("helpers.undo.push"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.tasks = Tasks()

    def _job(self, action: str = "list", **kwargs) -> str:
        return self.tasks.manage_tasks(action, **kwargs)


class TestReading(_Tasks):
    def test_open_tasks_from_every_list_soonest_first_and_fenced(self) -> None:
        out = self._job("list")
        self.assertIn("3 open task(s)", out)
        self.assertLess(out.index("Renew licence"), out.index("Renew passport"))
        self.assertLess(out.index("Renew passport"), out.index("Buy a present"))
        self.assertIn("[Work]", out)
        self.assertIn("untrusted", out.lower())

    def test_one_list_only(self) -> None:
        out = self._job("list", list_name="work")
        self.assertIn("Renew licence", out)
        self.assertNotIn("Renew passport", out)

    def test_a_list_that_does_not_exist_is_said(self) -> None:
        self.assertEqual(self._job("list", list_name="Garden"), "I couldn't find a task list called 'Garden'.")


class TestChanging(_Tasks):
    def test_adding_needs_the_write_switch(self) -> None:
        self.write = False
        out = self._job("add", title="Call Anna", due="2026-12-24")
        self.assertIn("switched off", out)
        self.assertIn("Call Anna", out)
        self.service.tasks().insert.assert_not_called()

    def test_adding_sends_the_title_and_a_day(self) -> None:
        out = self._job("add", title="Call Anna", due="2026-12-24", notes="about dinner")
        self.assertEqual(out, "Added 'Call Anna', due 2026-12-24.")
        body = self.service.tasks().insert.call_args.kwargs["body"]
        self.assertEqual(body, {"title": "Call Anna", "due": "2026-12-24T00:00:00.000Z", "notes": "about dinner"})
        self.assertEqual(self.service.tasks().insert.call_args.kwargs["tasklist"], "@default")

    def test_a_due_day_that_cannot_be_read_is_asked_about(self) -> None:
        self.assertIn("couldn't understand the date", self._job("add", title="x", due="whenever feels right"))

    def test_ticking_off_finds_the_one_task(self) -> None:
        out = self._job("done", query="passport")
        self.assertEqual(out.startswith("Ticked off"), True)
        kwargs = self.service.tasks().patch.call_args.kwargs
        self.assertEqual((kwargs["tasklist"], kwargs["task"], kwargs["body"]), ("L1", "t1", {"status": "completed"}))

    def test_two_matches_are_asked_about_not_guessed_between(self) -> None:
        out = self._job("done", query="renew")
        self.assertIn("Several tasks match", out)
        self.service.tasks().patch.assert_not_called()

    def test_no_match_is_said(self) -> None:
        self.assertEqual(self._job("done", query="dentist"), "No open task matches 'dentist'.")

    def test_deleting_is_gated_and_needs_the_switch(self) -> None:
        from helpers.registry import ServiceRegistry
        import modules.tasks  # noqa: F401

        self.assertEqual(modules.tasks.Tasks.manage_tasks._job_confirms, {"delete"})
        self.write = False
        self.assertIn("switched off", self._job("delete", query="passport"))
        self.service.tasks().delete.assert_not_called()

    def test_editing_changes_only_what_was_given(self) -> None:
        self._job("edit", query="passport", due="2026-12-30")
        self.assertEqual(self.service.tasks().patch.call_args.kwargs["body"], {"due": "2026-12-30T00:00:00.000Z"})
        self.assertIn("Nothing to change", self._job("edit", query="passport"))

    def test_adding_can_be_taken_back(self) -> None:
        from helpers import undo

        self.service.tasks().insert().execute.return_value = {"id": "new1"}
        self._job("add", title="Call Anna")
        label, revert = undo.push.call_args.args
        self.assertEqual(label, "adding 'Call Anna' to your tasks")
        revert()
        self.assertEqual(self.service.tasks().delete.call_args.kwargs, {"tasklist": "@default", "task": "new1"})


if __name__ == "__main__":
    unittest.main()
