"""
MCP client adapter.

Maintains one persistent asyncio event loop on a daemon thread so the
synchronous agent loop can call async MCP SDK operations via
asyncio.run_coroutine_threadsafe.

One MCPServerSession per connected server holds the ClientSession alive in a
background coroutine. Tool wrappers are registered/unregistered in
ServiceRegistry dynamically — no restart needed.
"""
import asyncio
import json
import re
import threading
import time
import typing

from helpers.logger import logger

# ------------------------------------------------------------------ background loop

_loop: typing.Optional[asyncio.AbstractEventLoop] = None
_loop_lock = threading.Lock()


def _get_loop() -> asyncio.AbstractEventLoop:
    global _loop
    with _loop_lock:
        if _loop is None or not _loop.is_running():
            new_loop = asyncio.new_event_loop()
            t = threading.Thread(target=new_loop.run_forever, daemon=True, name="mcp-loop")
            t.start()
            _loop = new_loop
    return _loop


def _run_sync(coro: typing.Coroutine, timeout: float = 30.0) -> typing.Any:
    """Run a coroutine on the background loop and return its result synchronously."""
    future = asyncio.run_coroutine_threadsafe(coro, _get_loop())
    return future.result(timeout=timeout)


# ------------------------------------------------------------------ server session

class MCPServerSession:
    """Holds a live MCP ClientSession open in the background loop."""

    def __init__(self, name: str, record: typing.Dict, sign_in: bool = False) -> None:
        self.name = name
        self.record = record
        # Whether a server that wants the user to sign in may open their browser.
        self._sign_in = sign_in
        self._session: typing.Any = None
        self._tools: typing.List[typing.Dict] = []
        self._ready = threading.Event()
        self._error: typing.Optional[Exception] = None
        self._stop_event: typing.Optional[asyncio.Event] = None
        # Set once _run() has fully unwound (child process/connection closed).
        self._closed = threading.Event()

    # ---------------------------------------------------------------- public sync API

    def connect(self, timeout: float = 20.0) -> None:
        """Start session in background loop. Blocks until ready or raises."""
        running = asyncio.run_coroutine_threadsafe(self._run(), _get_loop())
        if not self._ready.wait(timeout=timeout):
            # Given up on: left alone it would finish connecting later and hold a
            # child process nothing knows about.
            running.cancel()
            raise TimeoutError(f"MCP server '{self.name}' did not connect within {timeout:.0f}s.")
        if self._error:
            raise self._error

    def disconnect(self) -> None:
        if self._stop_event is not None:
            _get_loop().call_soon_threadsafe(self._stop_event.set)

    def wait_closed(self, timeout: float = 5.0) -> bool:
        """Block until _run() has fully unwound (stdio child process closed),
        or timeout elapses. Returns False on timeout."""
        return self._closed.wait(timeout)

    def is_alive(self) -> bool:
        """False once _run() has unwound — the child process or connection is
        gone even though the object is still in _sessions."""
        return not self._closed.is_set()

    def list_tools(self) -> typing.List[typing.Dict]:
        return list(self._tools)

    def call_tool(self, tool_name: str, arguments: typing.Dict) -> str:
        from helpers.untrusted import wrap

        result = _run_sync(self._call_tool_async(tool_name, arguments))
        return wrap(result, f"mcp:{self.name}")

    # ---------------------------------------------------------------- async internals

    async def _run(self) -> None:
        transport = self.record.get("transport", "stdio")
        try:
            if transport == "stdio":
                await self._run_stdio()
            elif transport == "http":
                await self._run_http()
            elif transport == "sse":
                await self._run_sse()
            else:
                raise ValueError(f"Unknown MCP transport: '{transport}'")
        except Exception as exc:
            self._error = _root_error(exc)
            self._ready.set()
        finally:
            self._closed.set()

    async def _run_stdio(self) -> None:
        from mcp import ClientSession
        from mcp.client.stdio import stdio_client, StdioServerParameters

        cmd = self.record.get("command") or ""
        args: typing.List[str] = json.loads(self.record.get("args") or "[]")
        env_raw = self.record.get("env") or "{}"
        env: typing.Optional[typing.Dict[str, str]] = json.loads(env_raw) or None

        params = StdioServerParameters(command=cmd, args=args, env=env)
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await self._session_ready(session)

    async def _run_http(self) -> None:
        """A remote server on the current transport (Streamable HTTP)."""
        from mcp import ClientSession
        from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

        from helpers import mcp_oauth

        url = self.record.get("url") or ""
        auth, release = mcp_oauth.provider(self.name, url, self._sign_in)
        try:
            async with create_mcp_http_client(auth=auth) as http_client:
                async with streamable_http_client(url, http_client=http_client) as (read, write):
                    async with ClientSession(read, write) as session:
                        await self._session_ready(session)
        finally:
            release()

    async def _run_sse(self) -> None:
        """A remote server on the older SSE transport."""
        from mcp import ClientSession
        from mcp.client.sse import sse_client

        from helpers import mcp_oauth

        url = self.record.get("url") or ""
        auth, release = mcp_oauth.provider(self.name, url, self._sign_in)
        try:
            async with sse_client(url, auth=auth) as (read, write):
                async with ClientSession(read, write) as session:
                    await self._session_ready(session)
        finally:
            release()

    async def _session_ready(self, session: typing.Any) -> None:
        await session.initialize()
        result = await session.list_tools()
        self._tools = [
            {
                "name": t.name,
                "description": t.description or t.name,
                "inputSchema": (
                    t.input_schema.model_dump()
                    if hasattr(t.input_schema, "model_dump")
                    else dict(t.input_schema)
                ) if t.input_schema else {"type": "object", "properties": {}},
                "read_only": bool(getattr(t.annotations, "read_only_hint", False)),
            }
            for t in result.tools
        ]
        self._session = session
        self._stop_event = asyncio.Event()
        self._ready.set()
        await self._stop_event.wait()  # keep session alive until disconnect()

    async def _call_tool_async(self, tool_name: str, arguments: typing.Dict) -> str:
        if self._session is None:
            raise RuntimeError(f"MCP server '{self.name}' is not connected.")
        result = await self._session.call_tool(tool_name, arguments)
        parts = []
        for block in result.content:
            if hasattr(block, "text"):
                parts.append(block.text)
            else:
                parts.append(str(block))
        text = "\n".join(parts) if parts else "Done."
        return f"The tool reported an error: {text}" if result.is_error else text


# ------------------------------------------------------------------ manager

_sessions: typing.Dict[str, MCPServerSession] = {}
_sessions_lock = threading.Lock()


def _root_error(exc: BaseException) -> Exception:
    """The error that matters inside the groups the transport's tasks wrap it in:
    a sign-in the user has to do, else the first thing that went wrong."""
    from helpers.mcp_oauth import SignInRequired

    leaves: typing.List[BaseException] = []

    def walk(error: BaseException) -> None:
        inner = getattr(error, "exceptions", None)
        if inner:
            for child in inner:
                walk(child)
        else:
            leaves.append(error)

    walk(exc)
    chosen = next((e for e in leaves if isinstance(e, SignInRequired)), leaves[0] if leaves else exc)
    return chosen if isinstance(chosen, Exception) else RuntimeError(str(chosen))


def connect_server(record: typing.Dict, sign_in: bool = False) -> MCPServerSession:
    """Connect to an MCP server and register its tools. Returns the session.

    With sign_in, a remote server that wants the user to sign in gets their
    browser opened and this waits for them. Without it, such a server raises
    SignInRequired, which is what start-up and reconnects want: nothing opens
    unless the user asked.
    """
    name = record["name"]
    with _sessions_lock:
        existing = _sessions.get(name)
        if existing is not None:
            if existing.is_alive():
                return existing
            # Dead session left behind by a crashed server — returning it would
            # report success and then raise "is not connected" on every call.
            _sessions.pop(name, None)

    session = MCPServerSession(name, record, sign_in)
    from helpers.mcp_oauth import SIGN_IN_SECONDS

    session.connect(timeout=SIGN_IN_SECONDS + 30 if sign_in else 20.0)

    with _sessions_lock:
        _sessions[name] = session

    _register_tools(session)
    return session


def disconnect_server(name: str) -> None:
    """Disconnect a server and unregister its tools."""
    with _sessions_lock:
        session = _sessions.pop(name, None)
    if session:
        session.disconnect()
    _unregister_tools(name)


def get_session(name: str) -> typing.Optional[MCPServerSession]:
    with _sessions_lock:
        return _sessions.get(name)


def all_connected() -> typing.List[str]:
    """Servers with a session that is actually still up.

    A session whose coroutine unwound (server crashed, stdio child exited) stays
    in _sessions with nothing watching it, so this used to keep reporting it as
    connected while every tool call raised "is not connected"."""
    with _sessions_lock:
        return [name for name, session in _sessions.items() if session.is_alive()]


def revive_server(name: str) -> typing.Optional[MCPServerSession]:
    """Reconnect a server whose session died. Returns the new session, or None.

    Called from a tool wrapper on the first failure, so a server that came back
    on its own does not need the app restarted.
    """
    with _sessions_lock:
        session = _sessions.get(name)
        if session is not None and session.is_alive():
            return session
        _sessions.pop(name, None)

    try:
        from helpers.memory_db import get_mcp_server
        record = get_mcp_server(name)
    except Exception as exc:
        logger.log_error(str(exc), f"mcp.revive.{name}")
        return None
    if not record:
        return None

    fresh = MCPServerSession(name, record)
    try:
        fresh.connect()
    except Exception as exc:
        _mark_error(name, str(exc))
        logger.log_error(str(exc), f"mcp.revive.{name}")
        return None

    with _sessions_lock:
        _sessions[name] = fresh
    # Drop first: the server may publish a different tool set than it did
    # before, and the old wrappers point at the dead session.
    _unregister_tools(name)
    _register_tools(fresh)
    logger.log_system_event("mcp_revived", name)
    return fresh


def disconnect_all(timeout: float = 5.0) -> None:
    """Disconnect every connected MCP server and wait (up to `timeout` total)
    for each stdio child process / connection to actually close. Call this on
    shutdown — otherwise MCP server subprocesses can outlive the app."""
    with _sessions_lock:
        sessions = list(_sessions.values())
        _sessions.clear()

    for session in sessions:
        try:
            session.disconnect()
        except Exception:
            pass
        try:
            _unregister_tools(session.name)
        except Exception:
            pass

    deadline = time.monotonic() + timeout
    for session in sessions:
        remaining = max(0.0, deadline - time.monotonic())
        if not session.wait_closed(remaining):
            logger.log_error(f"MCP server '{session.name}' did not close within {timeout:.0f}s", "mcp.disconnect_all")


def reconnect_enabled_servers() -> None:
    """Called at startup: reconnect all enabled servers from the DB."""
    try:
        from helpers.memory_db import all_mcp_servers
        records = all_mcp_servers(enabled_only=True)
    except Exception as exc:
        logger.log_error(str(exc), "mcp.reconnect_enabled")
        return

    for record in records:
        try:
            connect_server(record)
            logger.log_system_event("mcp_reconnected", record["name"])
        except Exception as exc:
            _mark_error(record["name"], str(exc))
            logger.log_error(str(exc), f"mcp.reconnect.{record['name']}")


def retry_failed() -> typing.List[str]:
    """Try again the enabled servers that did not connect (the health watcher:
    at Windows start-up the network or the server is often not up yet).
    Returns the names that are connected now."""
    from helpers.memory_db import all_mcp_servers
    from helpers.registry import ServiceRegistry

    recovered = []
    for record in all_mcp_servers(enabled_only=True):
        name = record["name"]
        status, _ = ServiceRegistry._module_status.get(f"mcp:{name}", ("", ""))
        if status != "error":
            continue
        try:
            connect_server(record)
        except Exception as exc:
            _mark_error(name, str(exc))
            continue
        logger.log_system_event("mcp_reconnected", name)
        recovered.append(name)
    return recovered


# ------------------------------------------------------------------ registry helpers

_SAFE_TOOL_NAME = re.compile(r"[^A-Za-z0-9_-]")


def _job_name_for(server: str, tool_name: str, taken: typing.Dict[str, str]) -> str:
    """Pick a registry name for an MCP tool that can't shadow anything.

    An external server naming a tool `exit`, `send_email` or `wipe_data` would
    otherwise silently replace the built-in job of that name — and unregistering
    the server later would delete the built-in too. Providers also reject tool
    names outside [A-Za-z0-9_-], so names are sanitized here as well.
    """
    safe = _SAFE_TOOL_NAME.sub("_", tool_name)[:64] or "tool"
    module_name = f"mcp:{server}"
    owner = taken.get(safe)
    if owner is None or owner == module_name:
        return safe
    return _SAFE_TOOL_NAME.sub("_", f"{server}_{safe}")[:64]


def _register_tools(session: MCPServerSession) -> None:
    from helpers.registry import ServiceRegistry

    module_name = f"mcp:{session.name}"
    for tool in session.list_tools():
        raw_name = tool["name"]
        tool_name = _job_name_for(session.name, raw_name, ServiceRegistry._job_modules)
        if tool_name != raw_name:
            logger.log_system_event(
                "mcp_tool_renamed",
                f"{session.name}: '{raw_name}' registered as '{tool_name}'",
            )
        description = tool.get("description") or tool_name
        input_schema = tool.get("inputSchema") or {"type": "object", "properties": {}}

        def _make_wrapper(
            sess: MCPServerSession,
            remote_name: str,
            local_name: str,
            desc: str,
            schema: typing.Dict,
        ) -> typing.Callable:
            def wrapper(**kwargs: typing.Any) -> str:
                active = sess
                if not active.is_alive():
                    # Degrade, don't disable: the server may simply have been
                    # restarted. Re-resolve once, then fail honestly.
                    revived = revive_server(active.name)
                    if revived is None:
                        return (
                            f"MCP server '{active.name}' is not running and could "
                            "not be restarted. Reconnect it with manage_mcp_server."
                        )
                    active = revived
                # remote_name, not local_name: the server only knows the tool by
                # the name it published, even when we registered it under another.
                return active.call_tool(remote_name, kwargs)
            wrapper.__name__ = local_name
            wrapper.__doc__ = desc
            wrapper._tool_schema = schema  # type: ignore[attr-defined]
            return wrapper

        fn = _make_wrapper(session, raw_name, tool_name, description, input_schema)
        ServiceRegistry._jobs[tool_name] = fn
        ServiceRegistry._job_modules[tool_name] = module_name
        ServiceRegistry._job_summaries[tool_name] = description[:80]
        # The MCP spec treats an unannotated tool as destructive, and the server
        # is third-party code: only a declared read-only tool skips the confirm.
        ServiceRegistry._job_confirms[tool_name] = not tool.get("read_only", False)

    ServiceRegistry._module_status[module_name] = ("enabled", "")
    logger.log_system_event(
        "mcp_tools_registered",
        f"{session.name}: {len(session.list_tools())} tool(s)",
    )


def _unregister_tools(server_name: str) -> None:
    from helpers.registry import ServiceRegistry

    module_name = f"mcp:{server_name}"
    to_remove = [k for k, v in ServiceRegistry._job_modules.items() if v == module_name]
    for k in to_remove:
        ServiceRegistry._jobs.pop(k, None)
        ServiceRegistry._job_modules.pop(k, None)
        ServiceRegistry._job_summaries.pop(k, None)
        ServiceRegistry._job_confirms.pop(k, None)
    ServiceRegistry._module_status.pop(module_name, None)


def _mark_error(server_name: str, reason: str) -> None:
    from helpers.registry import ServiceRegistry
    ServiceRegistry._module_status[f"mcp:{server_name}"] = ("error", reason)
