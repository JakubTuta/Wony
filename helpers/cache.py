import json
import os
import threading
import typing

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Process state, never persisted: in cache.json, `wony.py doctor` could silence
# the running tray.
_audio_enabled: bool = False


class Cache:
    # Anchored to the repo, not the CWD. WONY_CACHE_FILE moves it, for the tests.
    _filename = os.environ.get("WONY_CACHE_FILE") or os.path.join(_REPO_ROOT, "cache.json")
    _values = {}
    _loaded = False
    _lock = threading.Lock()

    @staticmethod
    def load_values() -> None:
        # Explicit utf-8: the Windows default is the ANSI code page.
        try:
            with open(Cache._filename, "r", encoding="utf-8") as file:
                Cache._values = json.load(file)
        except (FileNotFoundError, json.JSONDecodeError, UnicodeDecodeError):
            with open(Cache._filename, "w", encoding="utf-8") as file:
                json.dump({}, file, indent=4)
                Cache._values = {}
        Cache._loaded = True

    @staticmethod
    def set_value(key: str, value: typing.Any) -> None:
        with Cache._lock:
            Cache._values[key] = value
            tmp = Cache._filename + ".tmp"
            with open(tmp, "w", encoding="utf-8") as file:
                json.dump(Cache._values, file, indent=4)
            os.replace(tmp, Cache._filename)

    @staticmethod
    def get_value(key: str, default=None) -> typing.Any:
        if not Cache._loaded:
            Cache.load_values()

        return Cache._values.get(key, default)

    @staticmethod
    def wipe() -> None:
        """Clear every cached value, in memory and on disk. cache.json holds Spotify's
        tokens, so Wipe must clear both or a live module keeps using them."""
        with Cache._lock:
            Cache._values = {}
            Cache._loaded = True
            try:
                os.remove(Cache._filename)
            except FileNotFoundError:
                pass

    @staticmethod
    def set_audio(value: bool) -> None:
        global _audio_enabled
        _audio_enabled = bool(value)

    @staticmethod
    def get_audio() -> bool:
        return _audio_enabled
