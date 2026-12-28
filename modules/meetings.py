"""Meeting notes (helpers/voice/meetings.py): "take notes" and "stop the notes"."""
import typing

from helpers.core.decorators import capture_response
from helpers.core.registry import register_job
from helpers.core.requirements import Requirement


def _needs_confirm(args: typing.Dict[str, typing.Any]) -> bool:
    action = str(args.get("action", "")).strip().lower()
    if action in ("add_actions", "delete"):
        return True
    if action != "start":
        return False
    from helpers.safety import turn_context

    # Recording people is never something a page or a mail gets to start.
    return turn_context.untrusted_read() or not turn_context.user_present()


def _read_back(args: typing.Dict[str, typing.Any]) -> str:
    """The action items about to be added, or the meeting about to be deleted."""
    action = str(args.get("action", "")).strip().lower()
    if action not in ("add_actions", "delete"):
        return ""
    from helpers.voice import meetings

    meeting = meetings.find(args.get("which", ""))
    if meeting is None:
        return "There is no such meeting; say so instead of asking."
    if action == "delete":
        return f"Delete the notes of “{meeting['title']}” for good."
    if not meeting["actions"]:
        return "That meeting has no action items; say so instead of asking."
    items = "; ".join(meetings.action_line(a) for a in meeting["actions"])
    return f"Add to your tasks, from “{meeting['title']}”: {items}."


_needs_confirm.gate_words = ("add_actions", "delete")  # type: ignore[attr-defined]
_needs_confirm.read_back = _read_back  # type: ignore[attr-defined]


@register_job(
    module_name="meetings",
    requires=Requirement(
        pip_modules=["faster_whisper", "sounddevice", "soxr", "numpy"],
        setup_hint="Run install.bat again and tick Meeting notes.",
    ),
    summary="Take notes of a meeting",
    confirms=_needs_confirm,
)
@capture_response
def meeting(
    action: typing.Literal["start", "stop", "list", "show", "add_actions", "redo", "delete"] = "list",
    which: str = "",
) -> str:
    """
    [MEETING JOB] Records a meeting or call and writes its notes: "take notes",
    "take notes of this call", "stop the notes", "show the notes of the budget
    meeting". To find what was said or decided in one, use recall with scope
    "meetings". Not for shopping lists or jotting something down; that is `note`.

    Args:
        action (str): "start" or "stop" recording, "list" the meetings, "show" the
            notes of one, "add_actions" to put its action items on the user's task
            list, "redo" to write failed notes again, or "delete".
        which (str): Which meeting, by its number or words from its title. Empty
            means the latest.

    Returns:
        str: What happened, or the notes.
    """
    from helpers.safety.untrusted import wrap
    from helpers.voice import meetings

    wanted = (action or "list").strip().lower()
    try:
        if wanted == "start":
            return meetings.start()
        if wanted == "stop":
            return meetings.stop()
        if wanted == "list":
            found = meetings.snapshot()["meetings"][:10]
            if not found:
                return "No meeting notes yet. Say “take notes” when a meeting starts."
            return "Meetings:\n" + wrap("\n".join(
                f"  [{m['id']}] {m['title']} — {m['started'][:10]}, {m['minutes']} minutes"
                + ("" if m["status"] == "done" else f" ({m['status']})")
                for m in found
            ), "meeting notes")

        meeting = meetings.find(which)
        if meeting is None:
            return f"No meeting matches '{which}'." if which else "No meeting notes yet."
        if wanted == "show":
            return wrap(meetings.as_notes(meeting), "meeting notes")
        if wanted == "add_actions":
            return meetings.add_actions(meeting["id"])
        if wanted == "redo":
            return meetings.redo(meeting["id"])
        if wanted == "delete":
            return meetings.delete(meeting["id"])
    except meetings.Problem as e:
        return str(e)
    return f"Unknown action '{action}'."
