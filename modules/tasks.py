"""Google Tasks: real to-dos with due dates, in the same Google account as Gmail
and Calendar. Quick shopping lists stay in `notes`. The logic is
helpers/tasks_core.py, shared with Microsoft To Do.
"""
import typing

from helpers.accounts import CREDENTIALS_FILE
from helpers.decorators import capture_response
from helpers.registry import method_job, register_service
from helpers.requirements import Requirement
from helpers.tasks_core import TasksCore
from helpers.tasks_google import GoogleTasks


@register_service(
    module_name="tasks",
    requires=Requirement(
        files=[CREDENTIALS_FILE],
        pip_modules=["googleapiclient", "google_auth_oauthlib"],
        setup_hint="Run: ./wony.sh setup configure — it sets up Google sign-in.",
    ),
)
class Tasks:
    """Google Tasks. Uses the same sign-in as the other Google features."""

    def __init__(self):
        self.core = TasksCore(GoogleTasks(), "tasks")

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
        return self.core.manage(
            action=action, title=title, query=query, due=due, notes=notes,
            list_name=list_name, account=account,
        )
