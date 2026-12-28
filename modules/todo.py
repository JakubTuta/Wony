"""Microsoft To Do: real to-dos with due dates, in a Microsoft account. Quick
shopping lists stay in `notes`. The logic is helpers/providers/tasks_core.py, shared with
Google Tasks.
"""
import typing

from helpers.core.decorators import capture_response
from helpers.core.registry import method_job, register_service
from helpers.core.requirements import Requirement
from helpers.providers.tasks_core import TasksCore
from helpers.providers.tasks_microsoft import GraphTasks


@register_service(
    module_name="todo",
    requires=Requirement(
        pip_modules=["msal"],
        setup_hint="Open Settings → Accounts and add a Microsoft account.",
    ),
)
class Todo:
    """Microsoft To Do. Uses the same sign-in as the other Microsoft features."""

    def __init__(self):
        self.core = TasksCore(GraphTasks(), "todo")

    @capture_response
    @method_job(confirms={"delete"})
    def manage_todo(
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
        [TO DO JOB] The user's Microsoft To Do list: shows what is open, adds a task with
        an optional due date, ticks one off, changes one, or deletes one. Quick shopping
        lists are `note`; things to do by a day belong here.

        Args:
            action (str): "list" (the default), "add", "done", "edit", "delete" or
                "lists" to name the task lists.
            title (str): The task. When editing, the new wording. (required for add)
            query (str): Which task, by part of its wording. (required for done, edit, delete)
            due (str): The day it is due, e.g. "friday", "2026-12-24". Editing sets it.
            notes (str): Extra detail kept with the task.
            list_name (str): Which task list (default: the main one; listing covers all).
            account (str): Microsoft account to use (default: the default one).

        Returns:
            str: The tasks, or confirmation of the change.
        """
        return self.core.manage(
            action=action, title=title, query=query, due=due, notes=notes,
            list_name=list_name, account=account,
        )
