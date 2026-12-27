"""Automations: a watch that also does something.

The watch (helpers/watches.py) says when; its `do` says what:

    {"calls": [{"job": ..., "args": {...}}]}   run here, with no model
    {"steps": "..."} or {"routine": "..."}     carried out by the model

Exact calls are the ones the user agreed to when the automation was made, so they
run without asking again. Steps go through helpers/errands.py, which asks before
anything that changes something. One that fires too often switches itself off.
"""
import inspect
import json
import threading
import time
import typing
from datetime import datetime

from helpers import approvals, edition, watches
from helpers.logger import logger

MAX_FIRES_A_DAY = 20
TICK_SECONDS = 10.0  # also how often devices and people are looked at
_JOB = "automations"
_FAST = ("home_device", "person")
_MAX_CALLS = 10
_MAX_STEPS_CHARS = 2000
# Seconds a failing check is left alone, so a house that is offline does not
# fill the log six times a minute.
_BACK_OFF = 60.0

# Never run by a rule with no one watching: what types or clicks blind, what
# manages Wony itself, and what would let an automation make more of them.
_BLOCKED = frozenset({
    "automation", "background_jobs", "clear_conversation", "click", "clipboard", "errand", "exit",
    "file", "find_file", "identify_song", "look_at_screen", "manage_accounts", "manage_mcp_server",
    "meeting", "routine", "smarter_answer", "type_text", "undo", "use_feature", "watch_for",
})

# watch id -> when to look again (time.monotonic)
_due: typing.Dict[str, float] = {}


def all_automations() -> typing.List[typing.Dict]:
    return [w for w in watches.all_watches() if w.get("do")]


def find(automation_id: str) -> typing.Optional[typing.Dict]:
    return next((w for w in all_automations() if w["id"] == str(automation_id)), None)


# ------------------------------------------------------------------ what it does


def action_of(calls: typing.Any = None, steps: str = "", routine: str = "") -> typing.Dict:
    """What an automation will do, checked. Raises watches.Problem."""
    steps, routine = str(steps or "").strip(), str(routine or "").strip()
    if sum(map(bool, (calls, steps, routine))) != 1:
        raise watches.Problem(
            "Say what to do as one of these: exact calls, steps in words, or a routine."
        )
    if steps:
        return {"steps": steps[:_MAX_STEPS_CHARS]}
    if routine:
        _routine_text(routine)
        return {"routine": routine}
    return {"calls": _checked_calls(calls)}


def _checked_calls(calls: typing.Any) -> typing.List[typing.Dict]:
    from helpers.agent import _resolve_job_name
    from helpers.registry import ServiceRegistry
    from helpers.tools import validate_args

    if isinstance(calls, str):
        try:
            calls = json.loads(calls)
        except ValueError:
            raise watches.Problem("The calls have to be a list of {job, args}.") from None
    if isinstance(calls, dict):
        calls = [calls]
    if not isinstance(calls, list) or len(calls) > _MAX_CALLS:
        raise watches.Problem(f"The calls have to be a list of at most {_MAX_CALLS} {{job, args}}.")

    jobs = ServiceRegistry.get_all_jobs()
    checked = []
    for call in calls:
        if isinstance(call, str):
            try:
                call = json.loads(call)
            except ValueError:
                call = {}
        if not isinstance(call, dict):
            raise watches.Problem("Each call has to be {job, args}.")
        asked = str(call.get("job") or call.get("name") or "")
        job = _resolve_job_name(asked, jobs) if asked else None
        if job is None:
            raise watches.Problem(f"I have no job called '{asked}'.")
        if job in _BLOCKED:
            raise watches.Problem(f"An automation can't run {job}.")
        args = call.get("args") or call.get("arguments") or {}
        if not isinstance(args, dict):
            raise watches.Problem(f"The args of {job} have to be names and values.")
        # It will run with nobody there to correct it: names have to be right
        # too, not only the choices.
        try:
            inspect.signature(jobs[job]).bind(**args)
        except TypeError as e:
            raise watches.Problem(f"{job}: {e}.") from None
        invalid = validate_args(jobs[job], args)
        if invalid is not None:
            raise watches.Problem(invalid)
        checked.append({"job": job, "args": args})
    return checked


def _routine_text(name: str) -> str:
    """The saved steps of a routine. Raises watches.Problem."""
    from helpers.config import Config

    if not Config.is_module_enabled("routines"):
        where = edition.pick("under Features", "in Settings")
        raise watches.Problem(f"Routines are switched off. Turn them on {where}.")
    from modules.routines import instructions

    text = instructions(name)
    if not text:
        raise watches.Problem(f"There is no '{name}' routine.")
    return text


def describe_action(do: typing.Dict) -> str:
    if do.get("calls"):
        return ", then ".join(approvals.describe(c["job"], c["args"]) for c in do["calls"])
    if do.get("routine"):
        return f"run the '{do['routine']}' routine"
    return f"“{do.get('steps', '')}”"


def describe(watch: typing.Dict) -> str:
    once = "" if watch.get("repeat") else " (once)"
    return f"when {watches.describe(watch)}: {describe_action(watch['do'])}{once}"


# ------------------------------------------------------------------ changes by the user


def add(
    kind: str, target: str = "", condition: str = "", value: str = "", for_minutes: int = 0,
    once: bool = False, after: str = "", before: str = "", days: str = "",
    calls: typing.Any = None, steps: str = "", routine: str = "",
) -> typing.Dict:
    """Make an automation. Raises watches.Problem."""
    do = action_of(calls, steps, routine)
    watch, _already = watches.add(
        kind, target, condition, value, for_minutes, repeat=not once,
        after=after, before=before, days=days, do=do,
    )
    sync()
    return watch


def remove(id_or_text: str) -> typing.List[typing.Dict]:
    """Delete the automations matching an id, some of their wording, or "all"."""
    needle = (id_or_text or "").strip().lower()
    if not needle:
        return []
    found = all_automations()
    if needle not in ("all", "everything"):
        exact = [w for w in found if w["id"] == needle]
        found = exact or [w for w in found if needle in describe(w).lower()]
    for watch in found:
        watches.delete(watch["id"])
        _stop_errands(watch["id"])
    sync()
    return found


def put_back(removed: typing.Iterable[typing.Dict]) -> None:
    watches.put_back(removed)
    sync()


def set_enabled(automation_id: str, on: bool) -> typing.Optional[typing.Dict]:
    """Switch one on or off; None when there is no such automation. Switched on,
    it starts from now: what happened while it was off sets nothing off.
    Raises watches.Problem."""
    watch = find(automation_id)
    if watch is None:
        return None
    if on and not watch.get("enabled", True):
        watches.start_from_now(watch)
        watch.pop("fired", None)
    watch["enabled"] = bool(on)
    watches.update(watch)
    _due.pop(watch["id"], None)
    if not on:
        _stop_errands(watch["id"])
    sync()
    return watch


def _stop_errands(automation_id: str) -> None:
    from helpers import errands

    errands.stop_automation(automation_id)


def run_now(automation_id: str) -> str:
    """Do what it does without waiting for its condition."""
    watch = find(automation_id)
    if watch is None:
        return f"There's no automation {automation_id}."
    said: typing.List[str] = []
    # A thread of its own: a turn that asked for this keeps its own tool results.
    worker = threading.Thread(
        target=lambda: said.append(fire(watch, "You asked to run it now.")),
        daemon=True, name="automation-now",
    )
    worker.start()
    worker.join(60)
    return said[0] if said else "It's still running."


def snapshot() -> typing.Dict[str, typing.Any]:
    """Every automation, for the web page and the panel."""
    return {
        "automations": [
            {
                "id": w["id"],
                "when": watches.describe(w),
                "does": describe_action(w["do"]),
                "enabled": w.get("enabled", True),
                "last_run": w.get("last_run", ""),
                "last_result": w.get("last_result", ""),
            }
            for w in all_automations()
        ]
    }


# ------------------------------------------------------------------ running


def sync() -> None:
    """Run the thread exactly while an automation is switched on."""
    from helpers.jobs import BackgroundJobs

    if any(w.get("enabled", True) for w in all_automations()):
        # A paused PC app pauses them; the panel's screen going off does not.
        BackgroundJobs.start(_JOB, tick, interval=TICK_SECONDS, suspendable=edition.is_pc())
    else:
        BackgroundJobs.stop(_JOB)


def tick() -> None:
    """Look at every automation that is due, and act on what happened."""
    now = time.monotonic()
    for watch in all_automations():
        if not watch.get("enabled", True) or now < _due.get(watch["id"], 0.0):
            continue
        every = TICK_SECONDS if watch["kind"] in _FAST else watches.interval(watch)
        # A second early rather than a whole tick late.
        _due[watch["id"]] = now + every - 1.0
        try:
            fact = watches.poll(watch["id"])
            if not fact:
                continue
            # Marked before acting: a crash must not run it a second time.
            watches.delivered(watch["id"])
            fire(watch, fact)
        except Exception as e:
            _due[watch["id"]] = now + max(every, _BACK_OFF)
            logger.log_error(str(e), f"automation:{watch['id']}")


def fire(watch: typing.Dict, fact: str, now: typing.Optional[datetime] = None) -> str:
    """Do what one automation does. Returns how it went, in a sentence."""
    now = now or datetime.now()
    today = now.date().isoformat()
    current = find(watch["id"])  # gone already when it was a one-off
    watch = current or watch
    fired = watch.get("fired") or {}
    count = fired.get("count", 0) if fired.get("day") == today else 0
    if count >= MAX_FIRES_A_DAY:
        return _switch_off(watch)
    watch["fired"] = {"day": today, "count": count + 1}
    watch["last_run"] = now.isoformat(timespec="seconds")
    if current:
        watches.update(watch)

    logger.log_system_event("automation", f"{watch['id']}: {fact}")
    do = watch["do"]
    result = _run_calls(watch, do["calls"], today) if do.get("calls") else _run_steps(watch, fact)

    latest = find(watch["id"])
    if latest:
        latest["last_result"] = result[:300]
        if watch.get("warned"):
            latest["warned"] = watch["warned"]
        watches.update(latest)
    return result


def _switch_off(watch: typing.Dict) -> str:
    from helpers.notify import notify

    said = (
        f"I switched off an automation that ran {MAX_FIRES_A_DAY} times today, in case it is going"
        f" round in circles: {describe(watch)}."
    )
    watch["enabled"], watch["last_result"] = False, "Switched off: it ran too often."
    if find(watch["id"]):
        watches.update(watch)
    notify(said, kind="error", source=f"automation:{watch['id']}", untrusted=True)
    sync()
    return said


def _run_calls(watch: typing.Dict, calls: typing.List[typing.Dict], today: str) -> str:
    from helpers import private_data, turn_context
    from helpers.agent import run_call
    from helpers.decorators import begin_tool_outcomes, is_error_response, set_agent_active, turn_outcomes_ok
    from helpers.notify import notify

    failed: typing.List[str] = []
    private = False
    with turn_context.unattended():
        # So that no job speaks or prints its own result.
        set_agent_active(True)
        try:
            for call in calls:
                begin_tool_outcomes()
                text = run_call(call["job"], dict(call["args"])) or ""
                if is_error_response(text) or text.startswith("Error") or not turn_outcomes_ok():
                    failed.append(text)
                    private = private or private_data.withheld(call["job"])
        finally:
            set_agent_active(False)

    if not failed:
        return "Done."
    said = " ".join(failed)
    # Once a day: a device that stays offline is one piece of news.
    if watch.get("warned") != today:
        watch["warned"] = today
        notify(
            f"An automation failed ({describe(watch)}): {said}",
            kind="error", source=f"automation:{watch['id']}", untrusted=True, private=private,
        )
    return f"Failed: {said}"


def _run_steps(watch: typing.Dict, fact: str) -> str:
    from helpers import errands, private_data

    do = watch["do"]
    if errands.unfinished(watch["id"]):
        return "Skipped: the last run has not finished."
    detail = ""
    if do.get("routine"):
        try:
            detail = _routine_text(do["routine"])
        except watches.Problem as e:
            from helpers.notify import notify

            notify(f"An automation failed: {e}", kind="error", source=f"automation:{watch['id']}")
            return f"Failed: {e}"
    others = watches.others_words(watch)
    if any(private_data.covers(module) for module in others):
        fact = "It happened; its details are being kept from you."
    goal = do.get("steps") or f"Run my '{do['routine']}' routine."
    errands.start_for(goal, detail, fact, watch["id"], bool(others))
    return "Started."
