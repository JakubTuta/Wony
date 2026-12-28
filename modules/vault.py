"""A folder of Markdown notes — an Obsidian vault, or any folder of .md files.

Stays on this computer: reading, searching and adding are plain file work, and the
notes are searched by meaning through the same local index as other documents
(`recall` with scope "documents").
"""
import json
import os
import re
import typing
from datetime import datetime

from helpers.core.config import Config
from helpers.core.decorators import capture_response
from helpers.core.registry import register_job
from helpers.core.requirements import Requirement
from helpers.safety.untrusted import wrap

# Folders that hold the app's own files and the bin, not notes.
_SKIP_DIRS = {".obsidian", ".trash", ".git", "node_modules"}
# Notes read into the search index by one sync. A vault past this is a library.
_MAX_NOTES = 1000
# What a read-out of one note keeps.
_READ_CHARS = 4000
_FIND_LIMIT = 5

# Obsidian's date format words that mean something outside Obsidian.
_MOMENT_TO_STRFTIME = (("YYYY", "%Y"), ("YY", "%y"), ("MMMM", "%B"), ("MMM", "%b"), ("MM", "%m"),
                       ("DD", "%d"), ("dddd", "%A"), ("ddd", "%a"))

_VAULT_REQ = Requirement(
    check=lambda: bool(_root()),
    setup_hint="Open Settings and give the folder your notes are in.",
)


def _root() -> str:
    """The notes folder, or "" when none is set or it is not there."""
    path = os.path.expanduser(str(Config.get("modules.vault.path", "") or "").strip())
    return os.path.abspath(path) if path and os.path.isdir(path) else ""


def _notes(root: str) -> typing.List[str]:
    found: typing.List[str] = []
    for folder, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in _SKIP_DIRS and not d.startswith(".")]
        found += [os.path.join(folder, f) for f in files if f.lower().endswith(".md")]
    return sorted(found)


def _inside(root: str, path: str) -> bool:
    root, path = os.path.normcase(os.path.abspath(root)), os.path.normcase(os.path.abspath(path))
    return path == root or path.startswith(root + os.sep)


def _daily_note(root: str, today: datetime) -> str:
    """Today's daily note, where Obsidian's Daily notes setting says it lives."""
    folder, pattern = "", "%Y-%m-%d"
    try:
        with open(os.path.join(root, ".obsidian", "daily-notes.json"), encoding="utf-8") as handle:
            settings = json.load(handle)
        folder = str(settings.get("folder") or "")
        pattern = str(settings.get("format") or "YYYY-MM-DD")
        for moment, strftime in _MOMENT_TO_STRFTIME:
            pattern = pattern.replace(moment, strftime)
        if re.search(r"(?<!%)[A-Za-z\[\]]", pattern):
            pattern = "%Y-%m-%d"  # a format with words only Obsidian knows
    except (OSError, ValueError):
        pass
    path = os.path.join(root, folder, today.strftime(pattern) + ".md")
    return path if _inside(root, path) else os.path.join(root, today.strftime("%Y-%m-%d") + ".md")


def _find_note(root: str, name: str) -> typing.Tuple[typing.Optional[str], str]:
    """(path, problem) of the one note called `name`, matched by wording."""
    wanted = re.sub(r"\.md$", "", name.strip(), flags=re.I).lower()
    notes = _notes(root)
    exact = [p for p in notes if os.path.splitext(os.path.basename(p))[0].lower() == wanted]
    matches = exact or [p for p in notes if wanted in os.path.splitext(os.path.basename(p))[0].lower()]
    if len(matches) == 1:
        return matches[0], ""
    if not matches:
        return None, f"I couldn't find a note called '{name}'."
    names = ", ".join(os.path.splitext(os.path.basename(p))[0] for p in matches[:5])
    return None, f"Several notes match '{name}': {wrap(names, 'notes')}. Which one?"


@register_job(
    module_name="vault",
    requires=_VAULT_REQ,
    summary="Read, search and add to your folder of Markdown notes",
)
@capture_response
def manage_notes_folder(
    action: typing.Literal["add", "read", "find", "sync"] = "add",
    text: str = "",
    note: str = "",
) -> str:
    """
    [NOTES FOLDER JOB] The user's folder of Markdown notes (an Obsidian vault): adds
    a line to today's daily note or to a named note, reads a note, finds notes by
    wording, and reads new and changed notes into the search that `recall` uses
    (scope "documents"). Shopping and to-do lists are `note`.

    Args:
        action (str): "add" (the default), "read", "find" or "sync".
        text (str): What to add; or the words to look for with "find".
        note (str): Which note, e.g. "Project Alpha". Leave empty for today's daily note.

    Returns:
        str: The note, the matches, or confirmation of the change.
    """
    root = _root()
    if not root:
        return "No notes folder is set. Give its path in Settings."
    wanted = (action or "add").strip().lower()
    if wanted == "add":
        return _add(root, text, note)
    if wanted == "read":
        return _read(root, note)
    if wanted == "find":
        return _find(root, text or note)
    if wanted == "sync":
        return _sync(root)
    return f"Unknown action '{action}'. Use add, read, find or sync."


def _add(root: str, text: str, note: str) -> str:
    if not text.strip():
        return "Error: What should I add?"
    if not Config.get("modules.vault.allow_write", False):
        from helpers.core.settings import where

        return f"Adding to your notes is switched off. Turn on {where('modules.vault.allow_write')} to allow it."
    if note.strip():
        path, problem = _find_note(root, note)
        if path is None:
            # A new note, named as asked: only a plain name, never a path.
            title = re.sub(r"[\\/:*?\"<>|]", " ", re.sub(r"\.md$", "", note.strip(), flags=re.I)).strip()
            if not title or title.startswith("."):
                return problem or "That isn't a name I can give a note."
            path = os.path.join(root, f"{title}.md")
    else:
        path = _daily_note(root, datetime.now())
    if not _inside(root, path):
        return "That note would be outside your notes folder."

    existed = os.path.isfile(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    line = text.strip().replace("\r", "")
    with open(path, "a", encoding="utf-8", newline="\n") as handle:
        # A bullet on its own line, whether or not the note ended with a newline.
        if existed and os.path.getsize(path) > 0:
            handle.write("\n")
        handle.write(f"- {line}\n" if "\n" not in line else line + "\n")
    name = os.path.splitext(os.path.basename(path))[0]
    return f"Added to '{name}'." if existed else f"Started a new note '{name}'."


def _read(root: str, note: str) -> str:
    if note.strip():
        path, problem = _find_note(root, note)
    else:
        path = _daily_note(root, datetime.now())
        problem = "There is no daily note yet today."
        if not os.path.isfile(path):
            path = None
    if path is None:
        return problem
    with open(path, encoding="utf-8", errors="replace") as handle:
        body = handle.read(_READ_CHARS + 1)
    cut = "\n[Cut short.]" if len(body) > _READ_CHARS else ""
    name = os.path.splitext(os.path.basename(path))[0]
    return f"'{name}':\n" + wrap(body[:_READ_CHARS], "notes") + cut


def _find(root: str, words: str) -> str:
    needle = words.strip().lower()
    if not needle:
        return "Error: What should I look for?"
    hits: typing.List[str] = []
    for path in _notes(root):
        try:
            with open(path, encoding="utf-8", errors="replace") as handle:
                body = handle.read()
        except OSError:
            continue
        name = os.path.splitext(os.path.basename(path))[0]
        at = body.lower().find(needle)
        if needle in name.lower() or at >= 0:
            snippet = body[max(0, at - 40): at + 80].replace("\n", " ").strip() if at >= 0 else ""
            hits.append(f"{name}" + (f": …{snippet}…" if snippet else ""))
            if len(hits) == _FIND_LIMIT:
                break
    if not hits:
        return f"No note mentions '{words}'. Reading new notes in with sync lets me search by meaning."
    return f"Notes mentioning '{words}':\n" + wrap("\n".join(f"  • {h}" for h in hits), "notes")


def _sync(root: str) -> str:
    from helpers.core.jobs import BackgroundJobs
    from helpers.memory import semantic

    if not semantic.is_available():
        return "Searching notes by meaning needs Better memory. Run install.bat again and tick Better memory."
    todo = semantic.changed_documents(_notes(root)[:_MAX_NOTES])
    if not todo:
        return "Every note is already read in."

    def work() -> None:
        from helpers.automation.notify import notify
        from helpers.memory.text_extract import extract_file

        for path in todo:
            text = extract_file(path)
            if text:
                semantic.store_doc(path, text, block=True)
        notify(f"Read {len(todo)} note(s) in. Ask me about them.", kind="info", source="notes")

    if not BackgroundJobs.start("vault-sync", work):
        return "Already reading your notes in."
    return f"Reading {len(todo)} note(s) in the background; I'll say when it's done."
