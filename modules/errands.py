"""Hand Wony a long job and get on with something else (helpers/automation/errands.py)."""
import typing

from helpers.automation import errands
from helpers.core.decorators import capture_response
from helpers.core.registry import register_job

_STATUS = {
    "queued": "waiting to start",
    "running": "working",
    "waiting": "waiting for your answer",
    "done": "done",
    "failed": "failed",
    "stopped": "stopped",
}


def _needs_confirm(args: typing.Dict[str, typing.Any]) -> bool:
    """Starting one is asked about once the turn has read text someone else
    wrote: the goal could be theirs."""
    from helpers.safety.confirm import after_untrusted

    return str(args.get("action") or "start").strip().lower() == "start" and after_untrusted(args)


@register_job(
    module_name="errands",
    summary="Long jobs that run in the background and ask before changing anything",
    confirms=_needs_confirm,
)
@capture_response
def errand(
    action: typing.Literal["start", "list", "status", "stop"] = "start",
    goal: str = "",
    which: int = 0,
) -> str:
    """
    [ERRAND JOB] Carries out a long job in the background: finding and comparing things
    on the web, gathering from several places, preparing something over many steps.
    The user carries on talking while it works, is asked before it changes anything,
    and is told the result when it is done. Use it when a request needs many steps or
    the user asks for something to be done in the background — not for what one or two
    tool calls answer now.

    Args:
        action (str): "start" (the default), "list", "status" or "stop".
        goal (str): The whole job in the user's terms, with every detail it needs: it is
            carried out without this conversation. (required for start)
        which (int): The errand's number, for status and stop. Left out: the latest one.

    Returns:
        str: What was started, how the errands stand, or what was stopped.
    """
    from helpers.memory import memory_db

    wanted = (action or "start").strip().lower()

    if wanted == "start":
        if not goal.strip():
            return "Error: what should the errand do?"
        number = errands.start(goal)
        busy = len(memory_db.errand_rows(("queued", "running"))) > 1
        when = "once the one before it is done" if busy else "now"
        return f"Errand {number} is on its way: I'll work on it {when} and tell you what I find."

    rows = memory_db.errand_rows()
    if not rows:
        return "There are no errands."
    if wanted == "list":
        return "\n".join(_line(row) for row in rows[-10:])

    if wanted not in ("status", "stop"):
        return f"Unknown action '{action}'. Use start, list, status or stop."
    open_rows = [row for row in rows if row["status"] in errands.OPEN]
    number = int(which or (open_rows or rows)[-1]["id"])

    if wanted == "stop":
        return errands.stop(number)

    row = next((r for r in rows if r["id"] == number), None)
    if row is None:
        return f"There's no errand {number}."
    lines = [_line(row)]
    lines += [f"  {'✓' if n < row['step'] else '·'} {step}" for n, step in enumerate(row["plan"])]
    lines += [errands.question(a) for a in errands.pending() if a["errand_id"] == number]
    if row["result"]:
        lines.append(row["result"])
    return "\n".join(lines)


def _line(row: typing.Dict[str, typing.Any]) -> str:
    cost = f", ${row['cost']:.2f}" if row["cost"] >= 0.005 else ""
    return f"Errand {row['id']} ({_STATUS[row['status']]}{cost}): {' '.join(row['goal'].split())[:200]}"
