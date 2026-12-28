"""
Background health watcher — periodically retries failed/misconfigured modules.

When a module fails at startup (e.g. Spotify with no active device, a service
not yet running), the watcher re-attempts initialization every N minutes.
On success the module's jobs become available without an app restart.

Interval comes from _HEALTH_CHECK_INTERVAL_MINUTES in helpers/system/bootstrap.py.
"""
import threading
import typing

_stop_event = threading.Event()
_thread: typing.Optional[threading.Thread] = None


def start(interval_minutes: float = 5.0) -> None:
    global _thread
    # Cleared first: a thread still finishing a check after stop() carries on.
    _stop_event.clear()
    if _thread and _thread.is_alive():
        return
    _thread = threading.Thread(
        target=_loop,
        args=(interval_minutes,),
        daemon=True,
        name="health-watcher",
    )
    _thread.start()


def stop() -> None:
    _stop_event.set()
    if _thread is not None and _thread is not threading.current_thread():
        _thread.join(timeout=2.0)


def _loop(interval_minutes: float) -> None:
    # Wait first so we don't retry immediately after a fresh startup failure.
    while not _stop_event.wait(interval_minutes * 60):
        _check_all()


def _check_mcp() -> None:
    import helpers.core.diagnostics
    from helpers.core.config import Config

    if not Config.is_module_enabled("mcp"):
        return
    try:
        from helpers.ai.mcp_client import retry_failed

        for name in retry_failed():
            helpers.core.diagnostics.add("info", "Health", f"MCP server '{name}' connected.")
    except Exception as exc:
        helpers.core.diagnostics.add("warning", "Health", f"MCP retry failed: {exc}")


def _check_all() -> None:
    _check_mcp()
    try:
        from helpers.core.registry import ServiceRegistry
        retryable = ServiceRegistry.get_retryable_modules()
    except Exception:
        return

    import helpers.core.diagnostics

    for module_name in retryable:
        try:
            if ServiceRegistry.reinitialize_module(module_name, interactive=False):
                helpers.core.diagnostics.add("info", "Health", f"'{module_name}' recovered — now enabled.")
        except Exception as exc:
            # Keep trying next cycle; don't crash the watcher thread.
            helpers.core.diagnostics.add("warning", "Health", f"Reinit '{module_name}' failed: {exc}")
