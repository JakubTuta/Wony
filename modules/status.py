import typing

from helpers.decorators import capture_response
from helpers.registry import ServiceRegistry, register_job


@register_job(module_name="status", summary="What Wony can do, how it is set up, and how to change it")
@capture_response
def system_status(
    scope: typing.Literal["modules", "setup", "commands", "retry", "about"] = "modules",
    query: str = "",
) -> str:
    """
    [SYSTEM INFORMATION JOB] Answers questions about Wony itself: a setting's current
    value, what it can be and where to change it; how to install, set up or switch on
    a feature; which modules are working and what a broken one needs; everything Wony
    can be asked to do; or a retry of whatever failed to start.

    Args:
        scope (str): "modules" (the default) for each module's state and how to fix it,
            "about" for a question about a setting, a feature, installing or setting
            up Wony (give query),
            "setup" for a full checklist of .env, config and every integration,
            "commands" for everything Wony can be asked to do, or
            "retry" to try starting the broken modules again.
        query (str): A few keywords naming what the question is about, for "about",
            e.g. "speaking speed", "gmail", "install". Empty lists what can be asked.

    Returns:
        str: The requested report.
    """
    wanted = (scope or "modules").strip().lower()

    if wanted in ("modules", "module", "status"):
        return _module_status()
    if wanted == "about":
        from helpers import guide

        return guide.answer(query)
    if wanted in ("setup", "doctor", "diagnostics", "check"):
        from helpers.cache import Cache
        from modules.doctor import run_doctor

        return run_doctor(voice_mode=bool(Cache.get_audio()))
    if wanted in ("commands", "jobs"):
        return _commands()
    if wanted == "retry":
        return _retry_broken()

    return f"Unknown scope '{scope}'. Use modules, about, setup, commands or retry."


def _manage_triggers_needs_confirm(args: typing.Dict[str, typing.Any]) -> bool:
    """Turning a watcher on asks only after this turn has read something
    someone other than the user wrote — a page that says "watch my inbox"
    must not get to turn that on silently."""
    if str(args.get("action", "list")).strip().lower() != "on":
        return False
    from helpers import confirm
    return confirm.after_untrusted(args)


@register_job(module_name="status", summary="Load a feature's tools")
@capture_response(unrecorded=True)
def use_feature(feature: str) -> str:
    """
    [TOOL ACCESS JOB] Loads the tools of a feature that were not sent with this
    request. Call it when the tool you need is missing, then call that tool.

    Args:
        feature (str): The feature's name as your instructions list it, e.g.
            "Spotify" or "Google Calendar". (required)

    Returns:
        str: The tools now available.
    """
    from helpers import toolset

    return toolset.load_feature(feature)


@register_job(module_name="status", summary="What Wony watches on its own", confirms=_manage_triggers_needs_confirm)
@capture_response
def manage_triggers(action: typing.Literal["list", "off", "on"] = "list", name: str = "") -> str:
    """
    [SYSTEM INFORMATION JOB] Lists the things Wony watches for on its own — a
    meeting about to start, new mail, new calendar events — and turns one on or off. New mail covers only important mail until "watch
    my inbox", which turns on new_email for all of it; "stop watching my inbox"
    silences it. "Watch my calendar" is new_event (events added to it); "remind
    me before meetings" is event_soon. The choice is remembered.

    Args:
        action (str): "list" (the default), "off" or "on".
        name (str): Which one, e.g. "new_email". (required for off and on)

    Returns:
        str: What is being watched, or confirmation of the change.
    """
    from helpers import triggers

    wanted = (action or "list").strip().lower()

    if wanted == "list":
        return _trigger_list()

    if wanted not in ("off", "on"):
        return f"Unknown action '{action}'. Use list, off or on."
    if not name:
        return "Error: which one? Ask for the list to see the names."

    known = {trigger.name for trigger in triggers.all_triggers()}
    if name not in known:
        return f"There is no '{name}'. Known: {', '.join(sorted(known))}."

    turning_on = wanted == "on"
    triggers.set_enabled(name, turning_on)
    state = "watching for" if turning_on else "no longer watching for"
    return f"I'm {state} {name.replace('_', ' ')}."


def _trigger_list() -> str:
    from helpers import triggers

    lines = ["Things I can watch for on my own:"]
    for trigger in triggers.all_triggers():
        state = "on" if triggers.is_on(trigger.name) else "off"
        lines.append(f"  - {trigger.name} ({state}): {trigger.watches}")
    if not triggers.enabled():
        lines.append(
            "'Speak up on its own' is off in Settings, so only the ones you "
            "turned on yourself are watched."
        )
    return "\n".join(lines)


def _module_status() -> str:
    statuses = ServiceRegistry.get_module_status()
    hints = ServiceRegistry.get_module_hints()

    if not statuses:
        return "No module status information available."

    col_name = max(len(name) for name in statuses) + 2
    col_state = 16

    lines = ["Module status:"]
    lines.append(f"  {'Module':<{col_name}} {'State':<{col_state}} Reason")
    lines.append("  " + "-" * (col_name + col_state + 30))

    state_order = {"enabled": 0, "disabled": 1, "misconfigured": 2, "unavailable": 3, "error": 4}
    sorted_items = sorted(statuses.items(), key=lambda x: (state_order.get(x[1][0], 5), x[0]))

    for name, (state, reason) in sorted_items:
        reason_str = f"  {reason}" if reason else ""
        lines.append(f"  {name:<{col_name}} {state:<{col_state}}{reason_str}")
        hint = hints.get(name, "")
        if hint and state != "enabled":
            lines.append(f"  {'':>{col_name}}   Fix: {hint}")

    return "\n".join(lines)


def _commands() -> str:
    job_modules = ServiceRegistry.get_job_modules()
    job_summaries = ServiceRegistry.get_job_summaries()

    grouped: dict = {}
    for job_name in ServiceRegistry.get_all_jobs():
        module = job_modules.get(job_name, "general")
        grouped.setdefault(module, []).append((job_name, job_summaries.get(job_name, "")))

    lines = ["Available commands:"]
    for module in sorted(grouped):
        lines.append(f"\n  [{module or 'general'}]")
        for name, summary in sorted(grouped[module]):
            display = name.replace("_", " ")
            lines.append(f"    {display} — {summary}" if summary else f"    {display}")

    return "\n".join(lines)


def _retry_broken() -> str:
    """Re-run initialization for everything that failed to start.

    Same path the background health watcher uses, exposed so a user who has just
    installed a missing package does not have to restart the app or wait for the
    next sweep.
    """
    retryable = ServiceRegistry.get_retryable_modules()
    if not retryable:
        return "Nothing is waiting to be retried."

    recovered, still_broken = [], []
    for module_name in retryable:
        try:
            if ServiceRegistry.reinitialize_module(module_name):
                recovered.append(module_name)
            else:
                still_broken.append(module_name)
        except Exception as e:
            still_broken.append(f"{module_name} ({e})")

    parts = []
    if recovered:
        parts.append(f"Now working: {', '.join(recovered)}.")
    if still_broken:
        parts.append(f"Still not working: {', '.join(still_broken)}.")
    return " ".join(parts)
