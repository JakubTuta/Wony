"""Written lists: shopping, todo, ideas.

Kept apart from `facts` (the profile store) on purpose. A fact is one value
under a name — "prefers metric". A list is an ordered bag of lines that grows
and shrinks, and asking for it back means reading every line, not looking one
up.
"""

import typing

from helpers.core.decorators import capture_response
from helpers.core.registry import register_job
from helpers.memory import memory_db
from helpers.safety import undo

# The list an item goes on when the user did not name one. "notes" rather than
# "shopping": whichever default is picked is the one people will fill by
# accident, and a generic name is the least wrong place for a stray line.
_DEFAULT_LIST = "notes"

# Items shown in the panel per list. A list longer than this is a list nobody
# reads on a card; the job still reads all of it back.
_PANEL_ITEMS = 20


def _normalize(list_name: str) -> str:
    """Lists are matched by name, so 'Shopping' and 'shopping' must be one list."""
    return (list_name or _DEFAULT_LIST).strip().lower() or _DEFAULT_LIST


@register_job(
    module_name="notes",
    summary="Keep shopping and todo lists",
    # Adding and ticking off are undone with "undo" instead (helpers/safety/undo.py):
    # a list item is shown to the user, never followed as an instruction.
    confirms={"clear"},
)
@capture_response
def note(
    action: typing.Literal["add", "list", "remove", "clear", "lists"] = "add",
    text: str = "",
    list_name: str = "",
) -> str:
    """
    [NOTES JOB] Keeps written lists — shopping, todo, ideas — by adding an item,
    reading a list back, ticking something off, or clearing it.

    Args:
        action (str): "add" (the default), "list", "remove", "clear", or "lists"
            to name every list that has something on it.
        text (str): The item. Several items in one call go separated by semicolons
            ("milk; eggs; bread"). When removing, any part of the item's wording
            is enough. (required for add and remove)
        list_name (str): Which list, e.g. "shopping" or "todo". Defaults to a
            general "notes" list.

    Returns:
        str: What is on the list, or confirmation of the change.
    """
    wanted = (action or "add").strip().lower()

    if wanted in ("lists", "all"):
        return _all_lists()

    name = _normalize(list_name)

    if wanted in ("add", "append", "put"):
        return _add(name, text)
    if wanted in ("list", "read", "show", "get"):
        return _read(name)
    if wanted in ("remove", "delete", "tick", "done", "cross"):
        return _remove(name, text)
    if wanted in ("clear", "empty"):
        return _clear(name)
    return f"Unknown action '{action}'. Use add, list, remove, clear or lists."


# A comma separates items only in a plain list of short ones ("milk, eggs,
# bread"). In a sentence it is punctuation: "call Anna, ask about dinner" is one
# thing to do, not two.
_LIST_ITEM_WORDS = 2


def _items(text: str) -> typing.List[str]:
    text = text or ""
    if ";" in text or "\n" in text:
        parts = text.replace("\n", ";").split(";")
    else:
        parts = text.split(",")
        if any(len(part.split()) > _LIST_ITEM_WORDS for part in parts):
            parts = [text]
    return [part.strip() for part in parts if part.strip()]


def _add(name: str, text: str) -> str:
    items = _items(text)
    if not items:
        return "Error: What should I add?"

    ids = [memory_db.add_note(name, item) for item in items]

    def revert() -> str:
        for note_id in ids:
            memory_db.delete_note(note_id)
        return f"Your {name} list is back as it was."

    undo.push(f"added {', '.join(items)} to your {name} list", revert)

    if len(items) == 1:
        return f"Added '{items[0]}' to your {name} list."
    listed = ", ".join(f"'{item}'" for item in items)
    return f"Added {len(items)} items to your {name} list: {listed}."


def _read(name: str) -> str:
    rows = memory_db.list_notes(name)
    if not rows:
        return f"Your {name} list is empty."
    lines = "\n".join(f"  {i}. {row['text']}" for i, row in enumerate(rows, 1))
    return f"Your {name} list ({len(rows)} item(s)):\n{lines}"


def _remove(name: str, text: str) -> str:
    if not text:
        return "Error: Which item should I take off?"
    removed = memory_db.remove_note(name, text)
    if removed is None:
        return f"Nothing on your {name} list matches '{text}'."

    def revert() -> str:
        memory_db.add_note(name, removed)
        return f"'{removed}' is back on your {name} list."

    undo.push(f"took '{removed}' off your {name} list", revert)
    return f"Took '{removed}' off your {name} list."


def _clear(name: str) -> str:
    count = memory_db.clear_notes(name)
    if not count:
        return f"Your {name} list was already empty."
    return f"Cleared your {name} list ({count} item(s))."


def _all_lists() -> str:
    lists = memory_db.note_lists()
    if not lists:
        return "You have no lists yet."
    lines = "\n".join(f"  - {name} ({count} item(s))" for name, count in lists.items())
    return f"Your lists:\n{lines}"


def snapshot() -> typing.Dict[str, typing.Any]:
    """Every list with its items, for the notes panel."""
    return {
        "lists": [
            {
                "name": name,
                "count": count,
                "items": [row["text"] for row in memory_db.list_notes(name)[:_PANEL_ITEMS]],
            }
            for name, count in memory_db.note_lists().items()
        ]
    }
