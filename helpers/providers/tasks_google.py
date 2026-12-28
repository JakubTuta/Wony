"""Google Tasks behind the tasks core (helpers/providers/tasks_core.py)."""
import typing
from datetime import date

from helpers.providers.tasks_core import Task, TaskList


def _task(raw: dict) -> Task:
    return Task(
        id=raw.get("id", ""),
        title=raw.get("title", ""),
        due=date.fromisoformat(raw["due"][:10]) if raw.get("due") else None,
        notes=raw.get("notes", ""),
    )


def _rfc3339(day: date) -> str:
    return f"{day.isoformat()}T00:00:00.000Z"


class GoogleTasks:
    """Google Tasks through the Google API client, for every Google account."""

    provider = "google"
    app_name = "Google Tasks"

    @staticmethod
    def _api(account: str) -> typing.Any:
        from helpers.providers import google_auth

        return google_auth.service("tasks", "v1", account)

    def lists(self, account: str) -> typing.List[TaskList]:
        items = self._api(account).tasklists().list(maxResults=100).execute().get("items", [])
        return [TaskList(item["id"], item.get("title", "")) for item in items]

    def default_list(self, account: str) -> str:
        return "@default"

    def open_tasks(self, account: str, task_list: TaskList) -> typing.List[Task]:
        reply = self._api(account).tasks().list(tasklist=task_list.id, showCompleted=False, maxResults=100).execute()
        return [_task(raw) for raw in reply.get("items", [])]

    def add(self, account: str, list_id: str, title: str, due: typing.Optional[date], notes: str) -> Task:
        body: typing.Dict[str, str] = {"title": title}
        if due:
            body["due"] = _rfc3339(due)
        if notes:
            body["notes"] = notes
        created = self._api(account).tasks().insert(tasklist=list_id, body=body).execute()
        return Task(id=created["id"], title=title, due=due, notes=notes, list_id=list_id)

    def set_done(self, account: str, task: Task, done: bool) -> None:
        body = {"status": "completed"} if done else {"status": "needsAction", "completed": None}
        self._api(account).tasks().patch(tasklist=task.list_id, task=task.id, body=body).execute()

    def update(self, account: str, task: Task, title: str, due: typing.Optional[date], notes: str) -> None:
        wanted = (("title", title), ("due", _rfc3339(due) if due else ""), ("notes", notes))
        patch = {key: value for key, value in wanted if value}
        self._api(account).tasks().patch(tasklist=task.list_id, task=task.id, body=patch).execute()

    def delete(self, account: str, task: Task) -> None:
        self._api(account).tasks().delete(tasklist=task.list_id, task=task.id).execute()
