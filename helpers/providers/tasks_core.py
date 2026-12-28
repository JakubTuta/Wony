"""To-do lists, whichever provider holds them (Google Tasks, Microsoft To Do).

List matching, due days, "which task did they mean", the write gate and undo
live here once. A backend (helpers/providers/tasks_google.py, helpers/providers/tasks_microsoft.py)
only speaks its provider's API.
"""
import dataclasses
import typing
from datetime import date

from helpers.providers.provider_core import ProviderCore, running_cores
from helpers.safety.untrusted import wrap

# The task modules, one per provider.
MODULES = ("tasks", "todo")

# Tasks shown by one "what is on my to-do list". Past this a read-out is a wall.
_LIST_LIMIT = 25
# Rows the to-do panel shows — a glance at what is next, not the whole list.
_PANEL_LIMIT = 8


class TaskList(typing.NamedTuple):
    id: str
    title: str


@dataclasses.dataclass
class Task:
    id: str = ""
    title: str = ""
    # Tasks keep a day, not a time.
    due: typing.Optional[date] = None
    notes: str = ""
    list_id: str = ""
    list_title: str = ""


class TasksBackend(typing.Protocol):
    """One provider's task API. Every method takes an account name that is
    already resolved, and raises on failure."""

    provider: str
    app_name: str  # "Google Tasks"

    def lists(self, account: str) -> typing.List[TaskList]: ...

    def default_list(self, account: str) -> str:
        """The id of the user's main list."""

    def open_tasks(self, account: str, task_list: TaskList) -> typing.List[Task]: ...

    def add(self, account: str, list_id: str, title: str, due: typing.Optional[date], notes: str) -> Task: ...

    def set_done(self, account: str, task: Task, done: bool) -> None: ...

    def update(self, account: str, task: Task, title: str, due: typing.Optional[date], notes: str) -> None:
        """Change what is not empty."""

    def delete(self, account: str, task: Task) -> None: ...


class TasksCore(ProviderCore):
    """All the to-do logic, for one backend. `module` is the switch name
    (tasks, todo)."""

    def _list_id(self, name: str, account: str) -> typing.Tuple[str, str]:
        """(list id, problem). No name is the user's main list."""
        if not name.strip():
            return self.backend.default_list(account), ""
        wanted = name.strip().lower()
        for item in self.backend.lists(account):
            if wanted in item.title.lower():
                return item.id, ""
        return "", f"I couldn't find a task list called '{name}'."

    def _open_tasks(self, account: str, list_name: str = "") -> typing.List[Task]:
        """Unfinished tasks, each marked with the list it is on."""
        if list_name.strip():
            list_id, problem = self._list_id(list_name, account)
            if problem:
                raise ValueError(problem)
            lists = [TaskList(list_id, list_name.strip())]
        else:
            lists = self.backend.lists(account)
        found: typing.List[Task] = []
        for item in lists:
            for task in self.backend.open_tasks(account, item):
                if task.title.strip():
                    task.list_id, task.list_title = item.id, item.title
                    found.append(task)
        return found

    @staticmethod
    def _due(text: str) -> typing.Tuple[typing.Optional[date], str]:
        """(the day, problem)."""
        from helpers.core.timeutil import parse_when

        if not text.strip():
            return None, ""
        when = parse_when(text)
        if when is None:
            return None, f"I couldn't understand the date '{text}'."
        return when.date(), ""

    @staticmethod
    def _show(task: Task) -> str:
        return task.title.strip() + (f" — due {task.due.isoformat()}" if task.due else "")

    def manage(
        self, action: str = "list", title: str = "", query: str = "", due: str = "",
        notes: str = "", list_name: str = "", account: str = "",
    ) -> str:
        wanted = (action or "list").strip().lower()
        try:
            account = self._account(account)
            if wanted == "lists":
                names = [item.title for item in self.backend.lists(account)]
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
        tasks.sort(key=lambda t: (t.due is None, t.due or date.max))
        lines = [
            f"  • {self._show(t)}" + (f" [{t.list_title}]" if not list_name else "")
            for t in tasks[:_LIST_LIMIT]
        ]
        more = f"\n  …and {len(tasks) - _LIST_LIMIT} more." if len(tasks) > _LIST_LIMIT else ""
        return f"{len(tasks)} open task(s):\n" + wrap("\n".join(lines), "tasks") + more

    def tasks_snapshot(self) -> typing.Dict[str, typing.Any]:
        """Open tasks as data, for the to-do panel.

        Not a job: manage_tasks writes a sentence, which has nowhere to put a
        tick box. Same lists, structure kept.
        """
        found: typing.List[typing.Tuple[Task, str]] = []
        try:
            for account in self._names(""):
                found.extend((task, account) for task in self._open_tasks(account))
        except Exception as e:
            return {"tasks": [], "total": 0, "error": str(e)}
        found.sort(key=lambda row: (row[0].due is None, row[0].due or date.max))
        return {
            "tasks": [
                {
                    "title": task.title.strip(),
                    "due": task.due.isoformat() if task.due else None,
                    "list": task.list_title,
                    "module": self.module,
                    "account": account,
                }
                for task, account in found[:_PANEL_LIMIT]
            ],
            "total": len(found),
            "error": None,
        }

    def _add(self, title: str, due: str, notes: str, list_name: str, account: str) -> str:
        if not title.strip():
            return "Error: What is the task?"
        day, problem = self._due(due)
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
        created = self.backend.add(account, list_id, title.strip(), day, notes)

        def revert() -> str:
            self.backend.delete(account, Task(id=created.id, list_id=list_id))
            return f"Took '{title.strip()}' off your list again."

        from helpers.safety import undo

        undo.push(f"adding '{title.strip()}' to your tasks", revert)
        return f"Added '{title.strip()}'" + (f", due {day.isoformat()}." if day else ".")

    def _find(self, query: str, account: str, list_name: str) -> Task:
        """The one open task `query` names. Raises ValueError saying why not."""
        if not query.strip():
            raise ValueError("Which task?")
        needle = query.strip().lower()
        matches = [t for t in self._open_tasks(account, list_name) if needle in t.title.lower()]
        if not matches:
            raise ValueError(f"No open task matches '{query}'.")
        if len(matches) > 1:
            names = "; ".join(self._show(t) for t in matches[:5])
            raise ValueError(f"Several tasks match '{query}': {wrap(names, 'tasks')}. Which one?")
        return matches[0]

    def _change(self, query: str, how: str, account: str, list_name: str) -> str:
        """Tick off or delete the one open task `query` names."""
        task = self._find(query, account, list_name)
        title = task.title.strip()
        if not self._write_allowed():
            return self._write_disabled_note("Changing your tasks")
        if how == "delete":
            self.backend.delete(account, task)
            return f"Deleted '{wrap(title, 'tasks')}'."
        self.backend.set_done(account, task, True)

        def revert() -> str:
            self.backend.set_done(account, task, False)
            return f"'{title}' is open again."

        from helpers.safety import undo

        undo.push(f"ticking off '{title}'", revert)
        return f"Ticked off '{wrap(title, 'tasks')}'."

    def _edit(self, query: str, title: str, due: str, notes: str, account: str, list_name: str) -> str:
        task = self._find(query, account, list_name)
        day, problem = self._due(due)
        if problem:
            return problem
        if not (title.strip() or day or notes):
            return "Nothing to change: give a new title, due day or notes."
        if not self._write_allowed():
            return self._write_disabled_note("Changing your tasks")
        self.backend.update(account, task, title.strip(), day, notes)
        return f"Updated '{wrap(task.title.strip(), 'tasks')}'."


def services() -> typing.List[TasksCore]:
    """The cores of the to-do modules that are switched on and running."""
    return running_cores(MODULES)


def tasks_all() -> typing.Dict[str, typing.Any]:
    """The to-do panel's data, from every to-do module together, soonest due first."""
    snapshots = [core.tasks_snapshot() for core in services()]
    rows = [row for snap in snapshots for row in snap["tasks"]]
    rows.sort(key=lambda row: (row["due"] is None, row["due"] or ""))
    errors = [snap["error"] for snap in snapshots if snap["error"]]
    return {
        "tasks": rows[:_PANEL_LIMIT],
        "total": sum(snap["total"] for snap in snapshots),
        "error": errors[0] if errors and len(errors) == len(snapshots) else None,
    }
