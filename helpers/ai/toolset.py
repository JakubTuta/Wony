"""Which tools the model gets this turn.

Every tool sent costs tokens on every request and is one more wrong thing to
pick. With few features on, all of them go. With many, the model gets the ones
any turn may need, the features the request is about, and whatever the last
turns used — "yes" and "read it to me" are about those. When that misses, the
model asks for a feature by name (use_feature, modules/status.py).

Ranked by meaning when the embedding model is loaded (helpers/memory/semantic.py), by
words until then, so the first request never waits for a model to load.
"""
import typing

from helpers.core import edition

# Below this many tools, sending all of them beats any risk of leaving one out.
_SELECT_ABOVE = 25
# Features picked by what the request says, on top of the ones always sent.
_TOP_FEATURES = 3
# Any turn may need these. "" is a job registered outside any feature.
_ALWAYS = {
    "", "employer", "status", "ai", "routines", "scheduler", "notes", "web", "basics", "telegram", "errands",
}

# How people talk about a feature, where neither its description nor its jobs use
# the word. Matching by words has nothing else to go on.
_WORDS: typing.Dict[str, str] = {
    "accounts": "account sign login google microsoft",
    "gmail": "email mail inbox message letter reply write wrote send sent news heard unread sender attachment draft",
    "outlook": "email mail inbox message letter reply write wrote send sent news heard unread sender attachment draft",
    "calendar": "calendar meeting appointment event schedule busy free available book invite move reschedule cancel "
                "lunch dinner standup today tomorrow week morning afternoon",
    "outlook_calendar": "calendar meeting appointment event schedule busy free available book invite move reschedule "
                        "cancel lunch dinner standup today tomorrow week morning afternoon",
    "tasks": "task todo to-do due deadline tick finish renew chore",
    "todo": "task todo to-do due deadline tick finish renew chore",
    "drive": "file document spreadsheet sheet budget folder cloud upload",
    "onedrive": "file document spreadsheet sheet budget folder cloud upload",
    "contacts": "contact number address someone person birthday save",
    "vault": "journal diary daily note wrote write markdown",
    "phone": "call ring phone dial mum mom dad",
    # The panel has no PC controls, so the volume is Spotify's.
    "spotify": "music song track album artist playlist listen play pause skip next previous queue tune relaxing radio"
               + edition.pick("", " volume loud quiet louder quieter mute turn down up"),
    "shazam": "song music tune playing name identify radio",
    "pc": "volume loud quiet louder quieter mute sound brightness screen dim dimmer brighter wifi wi-fi bluetooth "
          "focus notifications speakers",
    "system": edition.pick(
        "computer laptop battery charging disk space storage memory ram slow fast processor network internet online",
        "device pi computer disk space storage memory ram slow hot temperature processor load network internet online",
    ),
    "screen": "screen looking see window error shown displayed",
    "desktop": "open launch start run app application program game window close clipboard copy paste file folder "
               "document type click",
    "meetings": "meeting call notes take notes record recording transcript minutes discussed decided action items",
    "maps": "near nearby around here where far distance travel drive walk commute route directions airport station get",
    "home_assistant": "home house smart lamp light dark bright cosy cozy warm cold heating thermostat temperature "
                      "blinds curtains door window garage lock vacuum robot fan plug socket switch scene bedroom "
                      "kitchen living room porch",
}

# How a result of use_feature starts; loaded() reads the job names back from it.
_LOADED = "Tools now available: "

_vectors: typing.Dict[str, typing.Any] = {}  # feature text -> its embedding


def pick(text: str, recent_jobs: typing.Iterable[str] = ()) -> typing.Dict[str, typing.Callable]:
    """The jobs to send for a request saying `text`, after turns that used `recent_jobs`.

    The ones every turn gets come first, in a fixed order: they stay the same
    from turn to turn, so the provider can keep them cached (helpers/ai/model.py).
    """
    from helpers.core.registry import ServiceRegistry

    jobs = ServiceRegistry.get_all_jobs()
    modules = ServiceRegistry.get_job_modules()
    if len(jobs) <= _SELECT_ABOVE:
        # Nothing is left out, so there is nothing to ask for.
        return _ordered({name: func for name, func in jobs.items() if name != "use_feature"}, modules)
    wanted = set(_ALWAYS) | {modules.get(name, "") for name in recent_jobs}
    # While a meeting is being recorded, "stop the notes" must be able to.
    if edition.is_pc() and _recording():
        wanted.add("meetings")
    candidates = sorted(set(modules.values()) - wanted)
    wanted |= set(_rank(text, candidates, jobs, modules)[:_TOP_FEATURES])
    wanted |= _siblings(wanted)
    return _ordered({name: func for name, func in jobs.items() if modules.get(name, "") in wanted}, modules)


def _recording() -> bool:
    from helpers.voice import meetings

    return meetings.recording() is not None


def stable_prefix(names: typing.Sequence[str]) -> int:
    """How many of these job names, from the start, every turn is sent."""
    from helpers.core.registry import ServiceRegistry

    modules = ServiceRegistry.get_job_modules()
    count = 0
    for name in names:
        if modules.get(name) not in _ALWAYS:
            break
        count += 1
    return count


def load_feature(feature: str) -> str:
    """The answer to use_feature: the jobs of the feature named, for loaded()."""
    from helpers.core.registry import ServiceRegistry

    jobs = ServiceRegistry.get_all_jobs()
    modules = ServiceRegistry.get_job_modules()
    present = sorted({module for module in modules.values() if module})
    wanted = (feature or "").strip().lower()
    found = {m for m in present if wanted in (m.lower(), _label(m).lower())}
    if not found and wanted:
        # "email" or "the calendar": the closest feature by what it says it does.
        found = set(_rank(wanted, present, jobs, modules)[:1])
    found |= _siblings(found)
    names = sorted(name for name in jobs if modules.get(name) in found)
    if not names:
        labels = ", ".join(sorted({_label(m) for m in present}))
        return f"No feature called '{feature}' is switched on and working. These are: {labels}."
    return f"{_LOADED}{', '.join(names)}\nNow call the one you need."


def loaded(result: str) -> typing.Dict[str, typing.Callable]:
    """The jobs a use_feature answer names, to add to the turn."""
    from helpers.core.registry import ServiceRegistry

    if not result.startswith(_LOADED):
        return {}
    jobs = ServiceRegistry.get_all_jobs()
    names = result[len(_LOADED):].split("\n", 1)[0].split(", ")
    return {name: jobs[name] for name in names if name in jobs}


def filtered() -> bool:
    """Whether turns are sent only some of the tools."""
    from helpers.core.registry import ServiceRegistry

    return len(ServiceRegistry.get_all_jobs()) > _SELECT_ABOVE


def _ordered(
    jobs: typing.Dict[str, typing.Callable], modules: typing.Dict[str, str]
) -> typing.Dict[str, typing.Callable]:
    def place(name: str) -> typing.Tuple[bool, str, str]:
        module = modules.get(name, "")
        return module not in _ALWAYS, module, name

    return {name: jobs[name] for name in sorted(jobs, key=place)}


def _siblings(wanted: typing.Set[str]) -> typing.Set[str]:
    """The other providers of a feature picked: "check my email" is about Gmail and
    Outlook alike, and sending one without the other would answer for half the inbox."""
    from helpers.providers import calendar_core, files_core, mail_core, tasks_core

    groups = (mail_core.MODULES, calendar_core.MODULES, tasks_core.MODULES, files_core.MODULES)
    return {module for group in groups if wanted & set(group) for module in group}


def _label(module: str) -> str:
    from helpers.core.settings import MODULES

    for key, name, _description, _example in MODULES:
        if key == module:
            return name
    return module.replace("_", " ").replace("mcp:", "")


def _describe(module: str, jobs: typing.Dict[str, typing.Callable], modules: typing.Dict[str, str]) -> typing.Tuple[str, str]:
    """(text, title) for one feature: what the user is told about it, how they
    talk about it, and what its jobs say about themselves."""
    from helpers.ai.tools import _parse_signature
    from helpers.core.settings import MODULES

    parts = [f"{description} {example}" for key, _, description, example in MODULES if key == module]
    parts.append(_WORDS.get(module, ""))
    for job_name, func in jobs.items():
        if modules.get(job_name, "") == module:
            try:
                parts.append(f"{job_name.replace('_', ' ')}: {_parse_signature(func)[0]}")
            except Exception:
                parts.append(job_name.replace("_", " "))
    return " ".join(parts).lower(), f"{_label(module)} {module}".lower()


def _rank(
    text: str,
    candidates: typing.List[str],
    jobs: typing.Dict[str, typing.Callable],
    modules: typing.Dict[str, str],
) -> typing.List[str]:
    """Candidate features, most relevant to `text` first."""
    entries = [_describe(module, jobs, modules) for module in candidates]
    by_meaning = _rank_by_meaning(text, entries)
    if by_meaning is not None:
        return [candidates[i] for i in by_meaning]

    from helpers.core import lookup

    return [candidates[i] for i in lookup.rank(lookup.keywords(text), entries)]


def _rank_by_meaning(text: str, entries: typing.List[typing.Tuple[str, str]]) -> typing.Optional[typing.List[int]]:
    """Indexes by embedding similarity, or None while the model is not loaded."""
    from helpers.memory import semantic

    if not semantic.ready():
        semantic.warm()
        return None
    import numpy as np

    try:
        query = np.asarray(semantic.embed(text), dtype=np.float32)
        scores = []
        for body, title in entries:
            key = f"{title}\n{body}"
            if key not in _vectors:
                _vectors[key] = np.asarray(semantic.embed(f"{title}. {body}"), dtype=np.float32)
            vec = _vectors[key]
            scores.append(float(vec @ query) / (float(np.linalg.norm(vec) * np.linalg.norm(query)) or 1.0))
    except Exception:
        return None
    return sorted(range(len(entries)), key=lambda i: scores[i], reverse=True)
