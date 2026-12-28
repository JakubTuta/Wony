"""Structured data for the parts of the UI that are not a conversation.

A job returns a sentence. That is the right answer in chat and the wrong one in
a panel: you cannot put a switch on a sentence, or a temperature into a gauge.
A panel is the same information the job would have described, handed over
before it was turned into words.

Every panel is read-only and runs no model. Adding one: write a `snapshot()` on
the module (or a method on its service), then add a line to _PANELS.
"""

import typing

from helpers.core import edition
from helpers.core.config import Config
from helpers.core.registry import ServiceRegistry


class PanelUnavailable(Exception):
    """The module behind this panel is switched off or never came up."""


def _service(module: str) -> typing.Any:
    instance = ServiceRegistry.get_service_instance(module)
    if instance is None:
        # The registry already knows why it did not start ("No active Spotify
        # device found"), which beats making the reader go and look.
        _status, reason = ServiceRegistry.get_module_status().get(module, ("", ""))
        raise PanelUnavailable(
            f"{module} did not start: {reason}" if reason
            else f"{module} is enabled but did not start."
        )
    return instance


def _weather() -> typing.Dict[str, typing.Any]:
    from helpers.info import weather

    return weather.snapshot()


def _forecast() -> typing.Dict[str, typing.Any]:
    from helpers.info import weather

    return weather.forecast()


def _agenda() -> typing.Dict[str, typing.Any]:
    from helpers.providers import calendar_core

    if not calendar_core.services():
        # The registry knows why the module did not start; say that.
        _service(next(m for m in calendar_core.MODULES if Config.is_module_enabled(m)))
    return calendar_core.agenda_all()


def _devices() -> typing.Dict[str, typing.Any]:
    from modules import home_assistant

    return home_assistant.snapshot()


def _music() -> typing.Dict[str, typing.Any]:
    return _service("spotify").playback_snapshot()


def _music_devices() -> typing.Dict[str, typing.Any]:
    return _service("spotify").devices_snapshot()


def _music_library() -> typing.Dict[str, typing.Any]:
    return _service("spotify").library_snapshot()


def _accounts() -> typing.Dict[str, typing.Any]:
    return _service("accounts").accounts_snapshot()


def _inbox() -> typing.Dict[str, typing.Any]:
    from helpers.providers import mail_core

    if not mail_core.services():
        _service(next(m for m in mail_core.MODULES if Config.is_module_enabled(m)))
    return mail_core.inbox_all()


def _tasks() -> typing.Dict[str, typing.Any]:
    from helpers.providers import tasks_core

    if not tasks_core.services():
        _service(next(m for m in tasks_core.MODULES if Config.is_module_enabled(m)))
    return tasks_core.tasks_all()


def _pc() -> typing.Dict[str, typing.Any]:
    from modules import pc

    return pc.snapshot()


def _reminders() -> typing.Dict[str, typing.Any]:
    return _service("scheduler").reminders_snapshot()


def _notes() -> typing.Dict[str, typing.Any]:
    from modules import notes

    return notes.snapshot()


def _facts() -> typing.Dict[str, typing.Any]:
    from helpers.memory.memory_db import all_facts_with_source
    from helpers.memory.profile import Profile

    Profile.all()  # seeds the owner's name on a fresh database
    return {"facts": [
        {"key": row["key"], "value": row["value"], "auto": row["source"] == "auto", "updated": row["ts"] or ""}
        for row in all_facts_with_source()
    ]}


def _watches() -> typing.Dict[str, typing.Any]:
    from helpers.automation import watches

    return {"watches": [{"id": w["id"], "text": watches.describe(w)} for w in watches.telling()]}


def _routines() -> typing.Dict[str, typing.Any]:
    from modules import routines

    return routines.snapshot()


class _Panel(typing.NamedTuple):
    modules: typing.Tuple[str, ...]  # at least one must be enabled for this panel to exist
    label: str
    load: typing.Callable[[], dict]


_PANELS: typing.Dict[str, _Panel] = {
    "weather": _Panel(("basics",), "Weather", _weather),
    "forecast": _Panel(("basics",), "Forecast", _forecast),
    "agenda": _Panel(("calendar", "outlook_calendar"), "Today", _agenda),
    "reminders": _Panel(("scheduler",), "Timers", _reminders),
    "tasks": _Panel(("tasks", "todo"), "To-do", _tasks),
    "pc": _Panel(("pc",), "This PC", _pc),
    "notes": _Panel(("notes",), "Lists", _notes),
    "routines": _Panel(("routines",), "Routines", _routines),
    "devices": _Panel(("home_assistant",), "Devices", _devices),
    "music": _Panel(("spotify",), "Music", _music),
    "music_devices": _Panel(("spotify",), "Music devices", _music_devices),
    # The panel's music screen lists playlists to start; the web page has none.
    **({"music_library": _Panel(("spotify",), "Music library", _music_library)} if edition.is_panel() else {}),
    "accounts": _Panel(("accounts",), "Accounts", _accounts),
    "inbox": _Panel(("gmail", "outlook"), "Inbox", _inbox),
    "watches": _Panel(("status",), "Watching for", _watches),
    "facts": _Panel(("ai",), "About me", _facts),
}


def _enabled(spec: "_Panel") -> typing.List[str]:
    return [m for m in spec.modules if Config.is_module_enabled(m)]


def available() -> typing.List[typing.Dict[str, str]]:
    """Panels whose module is switched on, in declaration order."""
    return [
        {"key": key, "label": spec.label, "module": _enabled(spec)[0]}
        for key, spec in _PANELS.items()
        if _enabled(spec)
    ]


def panel(key: str) -> typing.Dict[str, typing.Any]:
    """Read one panel.

    Raises KeyError for an unknown key and PanelUnavailable when the module
    behind it is off — those mean different things to the caller.
    """
    spec = _PANELS.get(key)
    if spec is None:
        raise KeyError(key)

    if not _enabled(spec):
        raise PanelUnavailable(f"{' or '.join(spec.modules)} is not enabled.")

    try:
        return spec.load()
    except (KeyError, IndexError) as exc:
        # A loader indexing something missing must not reach the caller as the
        # KeyError above, which means "no such panel" and answers 404.
        raise RuntimeError(f"The {key} panel got an unexpected response: {exc}") from exc
