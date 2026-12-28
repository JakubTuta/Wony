"""Microsoft To Do behind the tasks core (helpers/providers/tasks_core.py), through Microsoft Graph."""
import typing
from datetime import date

from helpers.providers import graph
from helpers.providers.tasks_core import Task, TaskList


def _due(raw: dict) -> typing.Optional[date]:
    """To Do keeps a due day as midnight UTC of that day, whichever clock the
    user lives by, so the day is the date part as it stands."""
    text = (raw.get("dueDateTime") or {}).get("dateTime", "")
    return date.fromisoformat(text[:10]) if text else None


def _task(raw: dict) -> Task:
    return Task(
        id=raw.get("id", ""),
        title=raw.get("title", ""),
        due=_due(raw),
        notes=(raw.get("body") or {}).get("content", ""),
    )


def _due_entry(day: date) -> typing.Dict[str, str]:
    return {"dateTime": f"{day.isoformat()}T00:00:00", "timeZone": "UTC"}


class GraphTasks:
    """Microsoft To Do through Microsoft Graph, for every Microsoft account."""

    provider = "microsoft"
    app_name = "Microsoft To Do"

    def lists(self, account: str) -> typing.List[TaskList]:
        raws = graph.pages(account, "/me/todo/lists", {"$top": 100}, limit=100)
        return [TaskList(r["id"], r.get("displayName", "")) for r in raws]

    def default_list(self, account: str) -> str:
        raws = graph.pages(account, "/me/todo/lists", {"$top": 100}, limit=100)
        for raw in raws:
            if raw.get("wellknownListName") == "defaultList":
                return raw["id"]
        if raws:
            return raws[0]["id"]
        raise RuntimeError("This Microsoft account has no To Do list yet.")

    def open_tasks(self, account: str, task_list: TaskList) -> typing.List[Task]:
        raws = graph.pages(
            account, f"/me/todo/lists/{task_list.id}/tasks",
            {"$filter": "status ne 'completed'", "$top": 100}, limit=100,
        )
        return [_task(raw) for raw in raws]

    def add(self, account: str, list_id: str, title: str, due: typing.Optional[date], notes: str) -> Task:
        body: typing.Dict[str, typing.Any] = {"title": title}
        if due:
            body["dueDateTime"] = _due_entry(due)
        if notes:
            body["body"] = {"content": notes, "contentType": "text"}
        created = graph.call(account, "POST", f"/me/todo/lists/{list_id}/tasks", json=body)
        return Task(id=created["id"], title=title, due=due, notes=notes, list_id=list_id)

    def set_done(self, account: str, task: Task, done: bool) -> None:
        graph.call(
            account, "PATCH", f"/me/todo/lists/{task.list_id}/tasks/{task.id}",
            json={"status": "completed" if done else "notStarted"},
        )

    def update(self, account: str, task: Task, title: str, due: typing.Optional[date], notes: str) -> None:
        patch: typing.Dict[str, typing.Any] = {}
        if title:
            patch["title"] = title
        if due:
            patch["dueDateTime"] = _due_entry(due)
        if notes:
            patch["body"] = {"content": notes, "contentType": "text"}
        graph.call(account, "PATCH", f"/me/todo/lists/{task.list_id}/tasks/{task.id}", json=patch)

    def delete(self, account: str, task: Task) -> None:
        graph.call(account, "DELETE", f"/me/todo/lists/{task.list_id}/tasks/{task.id}")
