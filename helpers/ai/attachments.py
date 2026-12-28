"""Files handed to Wony in a chat: pictures to look at, documents to read.

A picture goes to the AI as a picture. A document is read here, on this computer,
and its text goes as fenced data — what it says is someone else's writing, never an
instruction (helpers/safety/untrusted.py). Nothing is kept: the files exist for the one turn.
"""
import base64
import typing

MAX_FILES = 4
# Per file. A phone photo is a few MB; a book is not something to put in a chat.
MAX_BYTES = 10 * 1024 * 1024
# What of one document's text goes to the AI. Past this a read-out is a wall of text.
MAX_TEXT_CHARS = 12_000


class Attached(typing.NamedTuple):
    name: str
    mime: str
    data: bytes


class Reading(typing.NamedTuple):
    text: str  # what the documents say, to go with the request as data
    images: typing.List[typing.Dict[str, str]]  # {"mime", "data" (base64)}
    notes: typing.List[str]  # what could not be read, in words
    names: typing.List[str]


def image_type(data: bytes) -> str:
    """The image type by the file's own first bytes, "" when it is not one. What
    a sender says a file is is not what decides how it is handled."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:4] == b"GIF8":
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return ""


def decode(items: typing.Any) -> typing.Tuple[typing.List[Attached], str]:
    """Files from what a page sent: [{"name", "mime", "data": base64}]. Returns
    (files, the sentence saying what is wrong, or "")."""
    if not items:
        return [], ""
    if not isinstance(items, list) or len(items) > MAX_FILES:
        return [], f"Attach at most {MAX_FILES} files at a time."
    files: typing.List[Attached] = []
    for item in items:
        try:
            data = base64.b64decode(str(item.get("data", "")), validate=False)
        except (ValueError, AttributeError):
            return [], "One of the attached files could not be read."
        name = str(item.get("name") or "file").replace("\\", "/").rsplit("/", 1)[-1][:120] or "file"
        if len(data) > MAX_BYTES:
            return [], f"'{name}' is too big to attach (the limit is {MAX_BYTES // (1024 * 1024)} MB)."
        files.append(Attached(name, str(item.get("mime") or ""), data))
    return files, ""


def tag(names: typing.Sequence[str]) -> str:
    """What the history says of attached files, since the files are not kept."""
    return f" [attached: {', '.join(names)}]" if names else ""


def read(files: typing.Sequence[Attached]) -> Reading:
    """Split files into pictures for the AI and text from the documents."""
    from helpers.memory.text_extract import extract_bytes

    images: typing.List[typing.Dict[str, str]] = []
    blocks: typing.List[str] = []
    notes: typing.List[str] = []
    for file in files:
        mime = image_type(file.data)
        if mime:
            images.append({"mime": mime, "data": base64.b64encode(file.data).decode("ascii")})
            continue
        text = extract_bytes(file.data, file.name, file.mime).strip()
        if not text:
            notes.append(
                f"I couldn't read any text in '{file.name}'. A scan or a photo of a page "
                "works better sent as a picture."
            )
            continue
        cut = text[:MAX_TEXT_CHARS] + (" […cut]" if len(text) > MAX_TEXT_CHARS else "")
        blocks.append(f"{file.name}:\n{cut}")
    return Reading("\n\n".join(blocks), images, notes, [f.name for f in files])
