"""Folders whose documents are searchable: found, indexed in the background, and
kept in step with what is in them.

A file added on its own stays as the user left it. A file inside a watched
folder follows the folder: new ones are picked up, deleted ones dropped.
Folders kept in sync by the OneDrive or Drive desktop apps are plain folders
on this computer, so they are covered too.
"""
import json
import os
import threading
import time
import typing

_KEY = "documents.folders"
# What one folder may hold, and the biggest file read: a folder of photos or a
# code checkout must not turn into a thousand-chunk index.
_MAX_FILES = 300
_MAX_FILE_BYTES = 20 * 1024 * 1024
_EXTENSIONS = {".txt", ".md", ".pdf", ".docx", ".pptx", ".xlsx", ".csv", ".html", ".htm"}
# Folders that hold a program's own files, not the user's documents.
_SKIP_DIRS = {"node_modules", "__pycache__", "venv", "site-packages"}
# A search checks the watched folders at most this often.
_SYNC_EVERY_SECONDS = 60.0

_lock = threading.Lock()
# Not 0: monotonic() may count from boot, and would look recently synced.
_last_sync = float("-inf")


def watched() -> typing.List[str]:
    from helpers.memory.memory_db import get_kv

    raw = get_kv(_KEY, "")
    return list(json.loads(raw)) if raw else []


def _save(folders: typing.List[str]) -> None:
    from helpers.memory.memory_db import set_kv

    set_kv(_KEY, json.dumps(folders))


def _same(a: str, b: str) -> bool:
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def _inside(path: str, folder: str) -> bool:
    folder = os.path.normcase(os.path.abspath(folder))
    return os.path.normcase(os.path.abspath(path)).startswith(folder + os.sep)


def indexed_files() -> typing.Dict[str, int]:
    """{file path: chunk count} for everything in the document index."""
    from helpers.memory.memory_db import embedding_keys

    counts: typing.Dict[str, int] = {}
    for key in embedding_keys("doc"):
        source = key.rsplit("#", 1)[0]
        if source:
            counts[source] = counts.get(source, 0) + 1
    return counts


def files_in(folder: str) -> typing.Tuple[typing.List[str], bool]:
    """(the readable documents under `folder`, whether there were more than
    would be indexed). Wony's own keys and settings are never among them."""
    from modules.desktop import _is_wony_secret

    found: typing.List[str] = []
    for root, dirs, names in os.walk(folder):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d.lower() not in _SKIP_DIRS]
        for name in sorted(names):
            path = os.path.join(root, name)
            if os.path.splitext(name)[1].lower() not in _EXTENSIONS or _is_wony_secret(path):
                continue
            try:
                if os.path.getsize(path) > _MAX_FILE_BYTES:
                    continue
            except OSError:
                continue
            if len(found) >= _MAX_FILES:
                return found, True
            found.append(path)
    return found, False


def _index(paths: typing.Iterable[str]) -> int:
    """Read and index each file, one after another. Returns how many were indexed."""
    from helpers.core.logger import logger
    from helpers.memory import semantic
    from helpers.memory.text_extract import extract_file

    done = 0
    with _lock:
        for path in semantic.changed_documents(paths):
            try:
                text = extract_file(path)
                if text:
                    semantic.store_doc(path, text, block=True)
                    done += 1
            except Exception as e:
                logger.log_error(str(e), "doc_folders.index")
    return done


def _index_in_background(folder: str, paths: typing.List[str]) -> None:
    from helpers.core.jobs import BackgroundJobs

    BackgroundJobs.start(f"index_folder:{os.path.normcase(folder)}", lambda: _index(paths))


def add(folder: str) -> str:
    """Start watching `folder` and index what is in it. Returns what to say."""
    from modules.desktop import _is_wony_secret

    folder = os.path.abspath(os.path.expanduser(folder))
    if not os.path.isdir(folder):
        return f"Error: Folder not found: '{folder}'"
    if _is_wony_secret(folder):
        return "That folder holds Wony's own keys and settings, so I won't index it."
    files, truncated = files_in(folder)
    if not files:
        return f"There are no documents I can read in '{folder}' (I read text, Markdown, PDF, Word, PowerPoint and Excel files)."

    folders = watched()
    if not any(_same(folder, known) for known in folders):
        _save(folders + [folder])
    _index_in_background(folder, files)
    more = f" That is as many as I take from one folder ({_MAX_FILES}); the rest are left out." if truncated else ""
    return (
        f"Indexing {len(files)} document(s) in '{folder}' in the background, and I'll keep it up to date "
        f"as files come and go. Ask about them with recall.{more}"
    )


def forget(folder: str) -> typing.Optional[str]:
    """Stop watching `folder` and forget every document under it. None when it
    was not being watched."""
    from helpers.memory.memory_db import delete_embeddings_by_key_prefix

    folders = watched()
    match = next((known for known in folders if _same(folder, known)), None)
    if match is None:
        return None
    _save([known for known in folders if known != match])
    gone = [path for path in indexed_files() if _inside(path, match)]
    for path in gone:
        delete_embeddings_by_key_prefix("doc", f"{path}#")
    return f"Stopped watching '{match}' and forgot {len(gone)} document(s) from it."


def sync(force: bool = False) -> None:
    """Bring the index in step with the watched folders: drop what was deleted,
    and start indexing what is new. What changed in a file already indexed is
    read again by the search itself."""
    global _last_sync
    from helpers.memory.memory_db import delete_embeddings_by_key_prefix

    folders = watched()
    if not folders or (not force and time.monotonic() - _last_sync < _SYNC_EVERY_SECONDS):
        return
    _last_sync = time.monotonic()
    indexed = indexed_files()
    for folder in folders:
        for path in indexed:
            if _inside(path, folder) and not os.path.isfile(path):
                delete_embeddings_by_key_prefix("doc", f"{path}#")
        files, _ = files_in(folder)
        fresh = [path for path in files if path not in indexed]
        if fresh:
            _index_in_background(folder, fresh)
