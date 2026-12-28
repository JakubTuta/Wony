import typing

from helpers.core import edition
from helpers.core.decorators import capture_response
from helpers.core.registry import ServiceRegistry, register_job


@register_job(module_name="status", summary="What Wony can do, how it is set up, and how to change it")
@capture_response
@edition.on_panel(reword=(('"speaking speed"', '"idle clock"'),))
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
        from helpers.core import guide

        return guide.answer(query)
    if wanted in ("setup", "doctor", "diagnostics", "check"):
        from helpers.core.cache import Cache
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
    from helpers.safety import confirm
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
    from helpers.ai import toolset

    return toolset.load_feature(feature)


@register_job(module_name="status", summary="What Wony watches on its own", confirms=_manage_triggers_needs_confirm)
@capture_response
@edition.on_panel(
    reword=(("a meeting about to start", "the device running hot, a full disk, a meeting about to start"),),
)
def manage_triggers(action: typing.Literal["list", "off", "on"] = "list", name: str = "") -> str:
    """
    [SYSTEM INFORMATION JOB] Lists the things Wony watches for on its own — a
    meeting about to start, the time to leave for one, new mail, new calendar events — and turns one on or off. New mail covers only important mail until "watch
    my inbox", which turns on new_email for all of it; "stop watching my inbox"
    silences it. "Watch my calendar" is new_event (events added to it); "remind
    me before meetings" is event_soon. The choice is remembered.

    Args:
        action (str): "list" (the default), "off" or "on".
        name (str): Which one, e.g. "new_email". (required for off and on)

    Returns:
        str: What is being watched, or confirmation of the change.
    """
    from helpers.automation import triggers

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


def _watch_needs_confirm(args: typing.Dict[str, typing.Any]) -> bool:
    """A watch runs on its own for as long as it lasts, so one asked for by
    something Wony read, or on a page the user never named, needs a yes."""
    if str(args.get("action", "")).strip().lower() != "add":
        return False
    from helpers.safety import confirm

    if confirm.after_untrusted(args):
        return True
    if str(args.get("kind", "")) == "web_page":
        from modules.web import _needs_ok

        url = str(args.get("target", "")).strip()
        return _needs_ok({"url": url if "://" in url else f"https://{url}"})
    return False


_watch_needs_confirm.gate_words = ("add",)  # type: ignore[attr-defined]


@register_job(module_name="status", summary="Tell me when something happens", confirms=_watch_needs_confirm)
@capture_response
@edition.on_panel(
    choices={"kind": (
        "", "home_device", "disk_space", "temperature", "rain", "web_page", "person", "new_mail", "event_soon",
    )},
    reword=(
        ('"warn me when the battery is under 20%"', '"warn me when there is less than 5 GB free"'),
        ('"battery" or "disk_space" (this computer)', '"disk_space" (this device)'),
        ('"5", "20", "Sold out"', '"5", "Sold out"'),
    ),
)
def watch_for(
    action: typing.Literal["list", "add", "remove"] = "list",
    kind: typing.Literal[
        "", "home_device", "battery", "disk_space", "temperature", "rain", "web_page", "person", "new_mail",
        "event_soon",
    ] = "",
    target: str = "",
    condition: typing.Literal[
        "", "is", "is_not", "above", "below", "changes", "contains", "missing", "arrives", "leaves", "starts"
    ] = "",
    value: str = "",
    for_minutes: int = 0,
    repeat: bool = False,
    id_or_text: str = "",
) -> str:
    """
    [WATCH JOB] Keeps an eye on something and tells the user when it happens:
    "tell me when the washer is done", "tell me if the garage stays open for 10
    minutes", "warn me when the battery is under 20%", "tell me if it will rain
    tomorrow", "tell me when tickets go on sale on this page". For a set time use
    add_reminder; to have something done rather than be told, use automation.

    Args:
        action (str): "list" (the default), "add" or "remove".
        kind (str): What to watch: "home_device" (a smart home device or sensor),
            "battery" or "disk_space" (this computer), "temperature" or "rain"
            (weather), "web_page", "person" (someone getting home or leaving),
            "new_mail" or "event_soon". (required for add)
        target (str): The device's or person's name, the page's address, the drive,
            the city (temperature), "today" or "tomorrow" (rain), part of the
            sender (new_mail) or of the title (event_soon).
        condition (str): "is" or "is_not" a state, "above" or "below" a number,
            "changes"; for a web page "changes", "contains" or "missing" a text;
            for a person "arrives" or "leaves".
        value (str): The state, number or text to compare with, e.g. "open",
            "5", "20", "Sold out". For rain, the chance in percent; for new_mail,
            part of the subject; for event_soon, minutes before.
        for_minutes (int): Only tell once it has held this long.
        repeat (bool): Tell again every time it becomes true. Otherwise the watch
            ends after telling once.
        id_or_text (str): For remove: the watch's id, part of its wording, or "all".

    Returns:
        str: The watches, or confirmation of the change.
    """
    from helpers.automation import triggers, watches
    from helpers.safety import undo

    wanted = (action or "list").strip().lower()
    if wanted == "list":
        current = watches.telling()
        if not current:
            return "I'm not watching for anything you asked for."
        return "\n".join(
            ["Watching for:"] + [f"  [{w['id']}] {watches.describe(w)}" for w in current]
        )

    if wanted == "remove":
        removed = watches.remove(id_or_text or target)
        if not removed:
            return f"No watch matches '{id_or_text or target}'."
        triggers.sync()
        said = "; ".join(watches.describe(w) for w in removed)

        def restore() -> str:
            watches.put_back(removed)
            triggers.sync()
            return ""

        undo.push(f"removing the watch for {said}", restore)
        return f"Stopped watching for: {said}."

    try:
        watch, already = watches.add(kind, target, condition, value, for_minutes, repeat)
    except watches.Problem as e:
        return str(e)
    triggers.sync()

    def forget() -> str:
        watches.remove(watch["id"])
        triggers.sync()
        return ""

    undo.push(f"watching for {watches.describe(watch)}", forget)
    answer = f"I'll tell you when {watches.describe(watch)} (id: {watch['id']})."
    if already:
        answer += f" Right now {already} already, so I'll tell you the next time it happens."
    return answer


def _automation_needs_confirm(args: typing.Dict[str, typing.Any]) -> bool:
    action = str(args.get("action", "")).strip().lower()
    if action == "add":
        return True
    if action in ("", "list"):
        return False
    from helpers.safety import turn_context

    return turn_context.untrusted_read() or not turn_context.user_present()


def _automation_read_back(args: typing.Dict[str, typing.Any]) -> str:
    """The new automation in words: its condition and every call it will make."""
    if str(args.get("action", "")).strip().lower() != "add":
        return ""
    from helpers.automation import automations, watches

    try:
        do = automations.action_of(args.get("calls"), args.get("steps", ""), args.get("routine", ""))
        kind = str(args.get("kind") or "")
        draft = {
            "kind": kind, "target": str(args.get("target") or ""), "name": str(args.get("target") or ""),
            "condition": args.get("condition") or watches.default_condition(kind),
            "value": str(args.get("value") or "") or watches.default_value(kind),
            "for_minutes": args.get("for_minutes") or 0, "do": do,
            "after": watches.clock_time(args.get("after", "")), "before": watches.clock_time(args.get("before", "")),
            "days": watches.week_days(args.get("days", "")), "repeat": not args.get("once"),
        }
        return automations.describe(draft) + "."
    except watches.Problem as e:
        return f"It cannot be set up as given: {e} Put the call right instead of asking."


_automation_needs_confirm.gate_words = ("add", "remove")  # type: ignore[attr-defined]
_automation_needs_confirm.read_back = _automation_read_back  # type: ignore[attr-defined]


@register_job(module_name="status", summary="Do something when something happens", confirms=_automation_needs_confirm)
@capture_response
@edition.on_panel(
    choices={"kind": (
        "", "home_device", "disk_space", "temperature", "rain", "web_page", "person", "new_mail", "event_soon",
    )},
    reword=(('"battery" or "disk_space" (this computer)', '"disk_space" (this device)'),),
)
def automation(
    action: typing.Literal["list", "add", "remove", "on", "off", "run"] = "list",
    kind: typing.Literal[
        "", "home_device", "battery", "disk_space", "temperature", "rain", "web_page", "person", "new_mail",
        "event_soon",
    ] = "",
    target: str = "",
    condition: typing.Literal[
        "", "is", "is_not", "above", "below", "changes", "contains", "missing", "arrives", "leaves", "starts"
    ] = "",
    value: str = "",
    calls: typing.Optional[typing.List[dict]] = None,
    steps: str = "",
    routine: str = "",
    after: str = "",
    before: str = "",
    days: str = "",
    for_minutes: int = 0,
    once: bool = False,
    id_or_text: str = "",
) -> str:
    """
    [AUTOMATION JOB] Does something by itself when something happens: "when the
    washer is done after 22:00, turn off the kitchen light", "when mail from the
    landlord arrives, add it to my tasks", "when I get home, run my evening
    routine". To only be told, use watch_for; for a set time, add_reminder.

    Args:
        action (str): "list" (the default), "add", "remove", "on", "off" or "run"
            (do it now).
        kind (str): What sets it off: "home_device" (a smart home device or
            sensor), "person" (someone getting home or leaving), "new_mail",
            "event_soon", "battery" or "disk_space" (this computer),
            "temperature" or "rain" (weather), or "web_page". (required for add)
        target (str): The device's or person's name, part of the sender
            (new_mail) or of the title (event_soon), the city, the page's address.
        condition (str): As in watch_for: "is", "is_not", "above", "below",
            "changes", "contains", "missing"; for a person "arrives" or "leaves".
        value (str): The state, number or text to compare with; for new_mail part
            of the subject; for event_soon minutes before.
        calls (list): What to do, as exact calls, when it can be written out now:
            [{"job": "control_home_device", "args": {"target": "kitchen light",
            "action": "off"}}]. They run as written, instantly, without you.
        steps (str): Instead of calls, when it needs judgment each time: what to
            do, in plain words.
        routine (str): Instead of calls or steps: the routine to run.
        after (str): Only after this time of day, e.g. "22:00".
        before (str): Only before this time of day.
        days (str): Only on these days, e.g. "mon,fri", "weekdays", "weekends".
        for_minutes (int): Only once the condition has held this long.
        once (bool): Do it one time and forget it. Otherwise every time.
        id_or_text (str): For remove, on, off and run: its id or part of its wording.

    Returns:
        str: The automations, or confirmation of the change.
    """
    from helpers.automation import automations, watches
    from helpers.safety import undo

    wanted = (action or "list").strip().lower()
    if wanted == "list":
        current = automations.all_automations()
        if not current:
            return "You have no automations."
        return "\n".join(["Automations:"] + [
            f"  [{w['id']}] {automations.describe(w)}" + ("" if w.get("enabled", True) else " — switched off")
            for w in current
        ])

    if wanted == "add":
        try:
            made = automations.add(
                kind, target, condition, value, for_minutes, once, after, before, days, calls, steps, routine,
            )
        except watches.Problem as e:
            return str(e)

        def forget() -> str:
            automations.remove(made["id"])
            return ""

        undo.push(f"the automation {automations.describe(made)}", forget)
        return f"Done: {automations.describe(made)} (id: {made['id']})."

    needle = (id_or_text or target).strip().lower()
    if wanted == "remove":
        removed = automations.remove(needle)
        if not removed:
            return f"No automation matches '{needle}'."

        def restore() -> str:
            automations.put_back(removed)
            return ""

        said = "; ".join(automations.describe(w) for w in removed)
        undo.push(f"removing the automation {said}", restore)
        return f"Removed: {said}."

    if wanted not in ("on", "off", "run"):
        return f"Unknown action '{action}'."
    found = [w for w in automations.all_automations() if w["id"] == needle] or [
        w for w in automations.all_automations() if needle and needle in automations.describe(w).lower()
    ]
    if not found:
        return f"No automation matches '{needle}'."
    if len(found) > 1:
        return "Which one? " + "; ".join(f"[{w['id']}] {automations.describe(w)}" for w in found)
    if wanted == "run":
        return automations.run_now(found[0]["id"])
    try:
        automations.set_enabled(found[0]["id"], wanted == "on")
    except watches.Problem as e:
        return str(e)
    return f"Switched {wanted}: {automations.describe(found[0])}."


def _trigger_list() -> str:
    from helpers.automation import triggers

    lines = ["Things I can watch for on my own:"]
    for trigger in triggers.all_triggers():
        state = "on" if triggers.is_on(trigger.name) else "off"
        lines.append(f"  - {trigger.name} ({state}): {trigger.watches}")
    from helpers.automation import watches

    lines += [f"  - your watch: {watches.describe(w)}" for w in watches.telling()]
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
