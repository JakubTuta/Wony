"""Asking for one key or one setting, and the questions every install gets.
`core` is setup.py, as in installer/pc.py and panel.py.
"""

import textwrap

from helpers.core import edition


def keep_existing(core, variable, current):
    """True when there is a saved value and the user wants to keep it."""
    if not current:
        return False
    print(f"  {variable} is already set ({core.mask(current)}).")
    return not core.confirm("Replace it?", default=False)


def ask_secret(core, label, variable, current):
    """Ask for a secret, offering the saved one without printing it back."""
    if keep_existing(core, variable, current):
        return current
    return core.ask(f"{label} (Enter to skip)")


def ask_key(core, variable, where, current, check, rejected_note=""):
    """Ask for one API key and check it against the service before saving it.

    Returns the key to use, or "" when the user skipped. A key the service
    rejects is never saved silently — the user decides what to do about it.
    """
    if keep_existing(core, variable, current):
        return current
    core.note(f"Get one at {where}")
    while True:
        key = core.ask(f"{variable} (Enter to skip)")
        if not key:
            return ""
        status = check(key)
        if status == 200:
            core.ok("Checked — the key works.")
            return key
        if status == 0:
            core.warn("Could not reach the service — saving the key unchecked.")
            return key
        core.warn(f"The service rejected this key (HTTP {status}).")
        if rejected_note:
            core.note(rejected_note)
        answer = core.choose(
            "What now?",
            [
                ("Type it again", "retry"),
                ("Save it anyway", "keep"),
                ("Skip for now", "skip"),
            ],
        )
        if answer == "keep":
            return key
        if answer == "skip":
            return ""


def gate(core, question, key, default=None):
    """Ask a yes/no setting. Safety gates ship off; the answer is written either
    way, so answering "no" on a re-run turns one back off. Returns the answer."""
    if default is None:
        default = bool(core.config_value(key, False))
    answer = core.confirm(question, default=default)
    core.write_config({key: answer})
    return answer


def _show_help(core, field):
    print()
    print(core.c(textwrap.fill(field["help"], 76, initial_indent="  . ", subsequent_indent="    "), "90"))
    if field["link"]:
        print(core.c(f"    {field['link']['text']}: {field['link']['url']}", "36"))


def _ask_value(core, field):
    label, value = field["label"], field["value"]
    if field["kind"] == "choice":
        names = field["choices"]
        options = [(field["choice_labels"].get(name, name), name) for name in names]
        current = names.index(str(value)) + 1 if str(value) in names else 1
        return core.choose(label, options, default=current)
    if field["kind"] == "number":
        low, high = field["min"], field["max"]
        if low is not None and high is not None:
            label += f" ({low:g} to {high:g})"
        return core.ask(label, f"{value:g}")
    return core.ask(label, "" if value is None else str(value))


def ask_setting(core, key, default=None):
    """Ask about one setting the Settings page also has, in that page's own
    words, and save the answer through the same validation. Enter keeps the
    current value; `default` replaces it for a yes/no. Returns the answer.

    The label, help and limits come from helpers/core/settings.py, so the two
    cannot describe one setting differently.
    """
    core.repo_on_path()
    from helpers.core import settings
    from helpers.core.config import Config

    Config.load()  # an earlier step may have written the file behind its back
    field = settings.describe_field(key)
    if field["help"]:
        _show_help(core, field)
    if field["kind"] == "toggle":
        return gate(core, f"{field['label']}?", key, default)
    while True:
        answer = _ask_value(core, field)
        try:
            settings.apply({key: answer})
            return answer
        except settings.SettingsError as e:
            core.warn(str(e))


def step_assistant(core):
    core.section("About you")
    core.write_config(
        {
            "assistant.name": core.ask(
                "What should the assistant be called?",
                core.config_value("assistant.name", "Wony"),
            ),
            "assistant.owner_name": core.ask(
                "What should it call you?", core.config_value("assistant.owner_name", "User")
            ),
        }
    )
    ask_setting(core, "assistant.personality")
    ask_setting(core, "assistant.proactive.enabled")
    # The panel says nothing out loud: quiet hours matter only for Telegram,
    # and are asked with it.
    if edition.is_pc():
        ask_setting(core, "assistant.quiet.hours")
        ask_setting(core, "assistant.quiet.during_focus")
        ask_setting(core, "assistant.dnd.during_meetings")
    ask_setting(core, "assistant.memory.learn_from_my_data")


def step_working_day(core):
    core.section("Your working day")
    ask_setting(core, "modules.calendar.work_start_hour")
    ask_setting(core, "modules.calendar.work_end_hour")
