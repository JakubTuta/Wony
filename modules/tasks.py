"""Google Tasks: real to-dos with due dates, in the same Google account as Gmail
and Calendar. Quick shopping lists stay in `notes`.
"""
import typing

from helpers.accounts import CREDENTIALS_FILE
from helpers.config import Config
from helpers.decorators import capture_response
from helpers.registry import method_job, register_service
from helpers.requirements import Requirement
from helpers.untrusted import wrap

# Tasks shown by one "what is on my to-do list". Past this a read-out is a wall.
_LIST_LIMIT = 25


@register_service(
    module_name="tasks",
    requires=Requirement(
        files=[CREDENTIALS_FILE],
        pip_modules=["googleapiclient", "google_auth_oauthlib"],
        setup_hint="Open Settings → Google accounts and sign in.",
    ),
)
class Tasks:
    """Google Tasks. Uses the same sign-in as the other Google features."""

    @staticmethod
    def _api(account: str) -> typing.Any:
        from helpers import google_auth

        return google_auth.service("tasks", "v1", account)

    @staticmethod
    def _write_allowed() -> bool:
        return bool(Config.get("modules.tasks.allow_write", False))

    @staticmethod
    def _write_disabled_note(what: str) -> str:
        from helpers.settings import where

        return f"{what} is switched off. Turn on {where('modules.tasks.allow_write')} to allow it."

    def _lists(self, account: str) -> typing.List[typing.Dict[str, str]]:
        return self._api(account).tasklists().list(maxResults=100).execute().get("items", [])

    def _list_id(self, name: str, account: str) -> typing.Tuple[str, str]:
        """(list id, problem). No name is the user's main list."""
        if not name.strip():
            return "@default", ""
        wanted = name.strip().lower()
        for item in self._lists(account):
            if wanted in item.get("title", "").lower():
                return item["id"], ""
        return "", f"I couldn't find a task list called '{name}'."

    def _open_tasks(self, account: str, list_name: str = "") -> typing.List[typing.Dict[str, typing.Any]]:
        """Unfinished tasks, each marked with the list it is on."""
        api = self._api(account)
        if list_name.strip():
            list_id, problem = self._list_id(list_name, account)
            if problem:
                raise ValueError(problem)
            lists = [{"id": list_id, "title": list_name.strip()}]
        else:
            lists = self._lists(account)
        found: typing.List[typing.Dict[str, typing.Any]] = []
        for item in lists:
            reply = api.tasks().list(tasklist=item["id"], showCompleted=False, maxResults=100).execute()
            for task in reply.get("items", []):
                if task.get("title", "").strip():
                    task["_list_id"], task["_list_title"] = item["id"], item.get("title", "")
                    found.append(task)
        return found

    @staticmethod
    def _due(text: str) -> typing.Tuple[str, str]:
        """(RFC 3339 date Google Tasks takes, problem). Tasks keep a day, not a time."""
        from helpers.timeutil import parse_when

        if not text.strip():
            return "", ""
        when = parse_when(text)
        if when is None:
            return "", f"I couldn't understand the date '{text}'."
        return f"{when.date().isoformat()}T00:00:00.000Z", ""

    @staticmethod
    def _show(task: typing.Dict[str, typing.Any]) -> str:
        due = task.get("due", "")[:10]
        return task.get("title", "").strip() + (f" — due {due}" if due else "")

    @capture_response
    @method_job(confirms={"delete"})
    def manage_tasks(
        self,
        action: typing.Literal["list", "add", "done", "edit", "delete", "lists"] = "list",
        title: str = "",
        query: str = "",
        due: str = "",
        notes: str = "",
        list_name: str = "",
        account: str = "",
    ) -> str:
        """
        [TASKS JOB] The user's Google Tasks to-do list: shows what is open, adds a task
        with an optional due date, ticks one off, changes one, or deletes one. Quick
        shopping lists are `note`; things to do by a day belong here.

        Args:
            action (str): "list" (the default), "add", "done", "edit", "delete" or
                "lists" to name the task lists.
            title (str): The task. When editing, the new wording. (required for add)
            query (str): Which task, by part of its wording. (required for done, edit, delete)
            due (str): The day it is due, e.g. "friday", "2026-12-24". Editing sets it.
            notes (str): Extra detail kept with the task.
            list_name (str): Which task list (default: the main one; listing covers all).
            account (str): Google account to use (default: primary).

        Returns:
            str: The tasks, or confirmation of the change.
        """
        wanted = (action or "list").strip().lower()
        try:
            if wanted == "lists":
                names = [item.get("title", "") for item in self._lists(account)]
                return "Task lists: " + wrap(", ".join(names), "tasks") if names else "No task lists yet."
            if wanted == "list":
                return self._read(account, list_name)
            if wanted == "add":
                return self._add(title, due, notes, list_name, account)
            if wanted in ("done", "complete", "tick"):
                return self._change(query or title, "done", account, list_name)
            if wanted in ("edit", "update"):
                return self._edit(query, title, due, notes, account, list_name)
            if wanted in ("delete", "remove"):
                return self._change(query or title, "delete", account, list_name)
        except ValueError as e:
            return str(e)
        return f"Unknown action '{action}'. Use list, add, done, edit, delete or lists."

    def _read(self, account: str, list_name: str) -> str:
        tasks = self._open_tasks(account, list_name)
        if not tasks:
            return "Nothing on your to-do list."
        # Soonest due first; the ones with no day come last.
        tasks.sort(key=lambda t: (not t.get("due"), t.get("due", "")))
        lines = [f"  • {self._show(t)}" + (f" [{t['_list_title']}]" if not list_name else "") for t in tasks[:_LIST_LIMIT]]
        more = f"\n  …and {len(tasks) - _LIST_LIMIT} more." if len(tasks) > _LIST_LIMIT else ""
        return f"{len(tasks)} open task(s):\n" + wrap("\n".join(lines), "tasks") + more

    def _add(self, title: str, due: str, notes: str, list_name: str, account: str) -> str:
        if not title.strip():
            return "Error: What is the task?"
        date, problem = self._due(due)
        if problem:
            return problem
        if not self._write_allowed():
            return (
                f"{self._write_disabled_note('Changing your tasks')}\n"
                f"Task to add yourself: {title.strip()}" + (f", due {due}" if due else "")
            )
        list_id, problem = self._list_id(list_name, account)
        if problem:
            return problem
        body: typing.Dict[str, str] = {"title": title.strip()}
        if date:
            body["due"] = date
        if notes:
            body["notes"] = notes
        created = self._api(account).tasks().insert(tasklist=list_id, body=body).execute()

        def revert() -> str:
            self._api(account).tasks().delete(tasklist=list_id, task=created["id"]).execute()
            return f"Took '{title.strip()}' off your list again."

        from helpers import undo

        undo.push(f"adding '{title.strip()}' to your tasks", revert)
        return f"Added '{title.strip()}'" + (f", due {date[:10]}." if date else ".")

    def _find(self, query: str, account: str, list_name: str) -> typing.Dict[str, typing.Any]:
        """The one open task `query` names. Raises ValueError saying why not."""
        if not query.strip():
            raise ValueError("Which task?")
        needle = query.strip().lower()
        matches = [t for t in self._open_tasks(account, list_name) if needle in t["title"].lower()]
        if not matches:
            raise ValueError(f"No open task matches '{query}'.")
        if len(matches) > 1:
            names = "; ".join(self._show(t) for t in matches[:5])
            raise ValueError(f"Several tasks match '{query}': {wrap(names, 'tasks')}. Which one?")
        return matches[0]

    def _change(self, query: str, how: str, account: str, list_name: str) -> str:
        """Tick off or delete the one open task `query` names."""
        task = self._find(query, account, list_name)
        title = task["title"].strip()
        if not self._write_allowed():
            return self._write_disabled_note("Changing your tasks")
        api = self._api(account).tasks()
        if how == "delete":
            api.delete(tasklist=task["_list_id"], task=task["id"]).execute()
            return f"Deleted '{wrap(title, 'tasks')}'."
        api.patch(tasklist=task["_list_id"], task=task["id"], body={"status": "completed"}).execute()

        def revert() -> str:
            api.patch(tasklist=task["_list_id"], task=task["id"], body={"status": "needsAction", "completed": None}).execute()
            return f"'{title}' is open again."

        from helpers import undo

        undo.push(f"ticking off '{title}'", revert)
        return f"Ticked off '{wrap(title, 'tasks')}'."

    def _edit(self, query: str, title: str, due: str, notes: str, account: str, list_name: str) -> str:
        task = self._find(query, account, list_name)
        date, problem = self._due(due)
        if problem:
            return problem
        patch = {key: value for key, value in (("title", title.strip()), ("due", date), ("notes", notes)) if value}
        if not patch:
            return "Nothing to change: give a new title, due day or notes."
        if not self._write_allowed():
            return self._write_disabled_note("Changing your tasks")
        self._api(account).tasks().patch(tasklist=task["_list_id"], task=task["id"], body=patch).execute()
        return f"Updated '{wrap(task['title'].strip(), 'tasks')}'."
