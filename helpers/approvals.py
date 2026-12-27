"""What an errand may do on its own, and the questions it puts to the user.

An errand (helpers/errands.py) runs while nobody is watching, so nobody can
catch it about to do the wrong thing. Three lists decide every call: a job that
only reads runs at once (READS); one an errand never gets is not offered to it
at all (NEVER); everything else is saved as a question and runs only after the
user says yes to that exact call. A job named on none of them, an MCP tool
included, asks. tests/test_errands.py fails when a new job is on neither side.
"""
import datetime
import typing


def _off(value: typing.Any) -> bool:
    """Whether a flag argument is off, however the model wrote it."""
    return str(value or "").strip().lower() in ("", "false", "0", "no", "none")


def _without(flag: str) -> typing.Callable[[typing.Dict[str, typing.Any]], bool]:
    return lambda args: _off(args.get(flag))


# job -> True (every call only reads), a set of the values of its `action`
# argument that only read, or a function of the arguments.
READS: typing.Dict[str, typing.Any] = {
    "automation": {"list"},
    "browse": True,  # its own rule still asks about a page nobody named
    "calculate": True,
    "check_free_time": True,
    "check_outlook_free_time": True,
    "computer_health": True,
    "contact": {"find"},
    "device_health": True,
    "directions": _without("open_map"),
    "find_emails": _without("save_attachments"),
    "find_events": True,
    "find_files": True,
    "find_onedrive_files": True,
    "find_outlook_emails": _without("save_attachments"),
    "find_outlook_events": True,
    "find_places": True,
    "get_datetime": True,
    "list_calendars": True,
    "list_home_devices": True,
    "list_labels": True,
    "list_outlook_calendars": True,
    "list_outlook_categories": True,
    "manage_documents": {"list"},
    "manage_drafts": {"list"},
    "manage_notes_folder": {"read", "find"},
    "manage_outlook_drafts": {"list"},
    "manage_reminders": {"list"},
    "manage_tasks": {"list", "lists"},
    "manage_todo": {"list", "lists"},
    "manage_triggers": {"list"},
    "note": {"list", "lists"},
    "recall": True,
    "routine": {"run", "list"},  # "run" hands back the steps, which pass here one by one
    "spotify_info": True,
    "system_status": lambda args: str(args.get("scope") or "").strip().lower() != "retry",
    "use_feature": True,
    "watch_for": {"list"},
    "weather": True,
    "web_search": True,
}

# Jobs whose every call changes something.
ASKS: typing.FrozenSet[str] = frozenset({
    "add_reminder", "add_to_queue", "control_home_device", "control_playback",
    "edit_file", "edit_onedrive_file", "manage_event", "manage_outlook_event",
    "manage_playlist", "modify_emails", "modify_outlook_emails", "play_songs",
    "remember", "send_email", "send_outlook_email", "send_to_phone", "set_volume",
})

# The computer itself, its screen and microphone, calls, accounts, and Wony's
# own controls: not something to leave running unwatched, even with a yes.
NEVER: typing.FrozenSet[str] = frozenset({
    "background_jobs", "call_person", "clear_conversation", "click", "clipboard",
    "errand", "exit", "file", "find_file", "identify_song", "look_at_screen",
    "manage_accounts", "manage_mcp_server", "manage_window", "meeting", "open", "pc_control",
    "power", "smarter_answer", "type_text", "undo",
})


def _default(job: str, argument: str) -> str:
    import inspect

    from helpers.registry import ServiceRegistry

    func = ServiceRegistry.get_all_jobs().get(job)
    try:
        value = inspect.signature(func).parameters[argument].default if func else ""
    except (KeyError, TypeError, ValueError):
        return ""
    return value if isinstance(value, str) else ""


def only_reads(job: str, args: typing.Dict[str, typing.Any]) -> bool:
    rule = READS.get(job)
    if rule is None:
        return False
    if rule is True:
        return True
    if callable(rule):
        return bool(rule(args))
    action = str(args.get("action") or _default(job, "action")).strip().lower()
    return action in rule


def needs_yes(job: str, args: typing.Dict[str, typing.Any]) -> bool:
    """Whether an errand has to ask before this call. A job that only reads can
    still have its own reason to ask (helpers/confirm.py)."""
    from helpers import confirm

    return not only_reads(job, args) or confirm.needed(job, args)


# ------------------------------------------------------------------ the question

_VALUE_CHARS = 300


def describe(job: str, args: typing.Dict[str, typing.Any]) -> str:
    """The call in words a person can check: the job and every argument."""
    from helpers import confirm

    parts = []
    for key, value in confirm.normalize(job, args).items():
        said = " ".join(str(value).split())
        if len(said) > _VALUE_CHARS:
            said = f"{said[:_VALUE_CHARS]}… ({len(str(value))} characters)"
        parts.append(f"{key.replace('_', ' ')}: {said}")
    name = job.replace("_", " ")
    return f"{name} ({'; '.join(parts)})" if parts else name


# Unanswered questions are dropped after this long.
EXPIRE_AFTER = datetime.timedelta(days=3)


def expired(created: str, now: typing.Optional[datetime.datetime] = None) -> bool:
    try:
        asked = datetime.datetime.fromisoformat(created)
    except (TypeError, ValueError):
        return True
    return (now or datetime.datetime.now()) - asked >= EXPIRE_AFTER
