"""Files on this computer that leave it — attached to mail, uploaded to a drive.

A path can come from an email or a web page the model read, so only the user's
own folders qualify: never Wony's keys or the rest of the disk. One picker for
every outgoing door, so none of them can forget the check.
"""
import mimetypes
import os
import typing


class OutFile(typing.NamedTuple):
    filename: str
    mime: str
    data: bytes


def resolve_one(item: str, verb: str = "attach") -> typing.Tuple[typing.Optional[str], str]:
    """(absolute path, "") for a file the user may send out, else (None, why)."""
    from modules.desktop import _is_wony_secret, _resolve_file, _within_known_dirs

    resolved, matches = _resolve_file(item)
    if resolved is None:
        return None, f"Several files match '{item}'." if matches else f"No file called '{item}' on this computer."
    if os.path.isdir(resolved):
        return None, f"'{item}' is a folder — {verb} files one at a time."
    if _is_wony_secret(resolved) or not _within_known_dirs(resolved):
        return None, f"I only {verb} files from your Desktop, Documents or Downloads folder, not '{item}'."
    return resolved, ""


def read_many(wanted: str, max_total: int, verb: str = "attach") -> typing.Tuple[typing.List[OutFile], str]:
    """The comma-separated files in `wanted`, read and ready to send, or the
    sentence saying what is wrong."""
    files: typing.List[OutFile] = []
    total = 0
    for item in (part.strip() for part in wanted.split(",")):
        if not item:
            continue
        resolved, problem = resolve_one(item, verb)
        if resolved is None:
            return [], problem
        total += os.path.getsize(resolved)
        if total > max_total:
            return [], "Those files are too big to email together."
        with open(resolved, "rb") as handle:
            files.append(OutFile(
                os.path.basename(resolved),
                mimetypes.guess_type(resolved)[0] or "application/octet-stream",
                handle.read(),
            ))
    return files, ""
