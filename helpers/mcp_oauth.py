"""Signing in to remote MCP servers that ask for OAuth.

The MCP SDK does the protocol: discovery, registration, PKCE, refresh. This file
supplies the three things it leaves to the app: where the tokens live (the
server's row in wony.db), how the user gets to the sign-in page (their own
browser), and how the answer comes back (a loopback page that exists for that one
sign-in and nothing else).
"""
import asyncio
import concurrent.futures
import http.server
import threading
import typing
import webbrowser
from urllib.parse import parse_qs, urlsplit

# How long Wony waits for the user to finish in the browser.
SIGN_IN_SECONDS = 300

_DONE_PAGE = (
    b"<!doctype html><meta charset=utf-8><title>Wony</title>"
    b"<body style='font:16px system-ui;margin:3em'>You can close this tab and go back to Wony.</body>"
)


class SignInRequired(Exception):
    """A remote MCP server wants the user to sign in before it answers."""


class _Listener:
    """The page the sign-in provider sends the browser back to. It answers one
    request carrying a `state`, on a port picked for this sign-in only, so it
    claims no well-known number and is gone once the user has finished."""

    def __init__(self) -> None:
        self.query: "concurrent.futures.Future[typing.Dict[str, typing.List[str]]]" = concurrent.futures.Future()
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 (the name http.server looks for)
                parts = urlsplit(self.path)
                query = parse_qs(parts.query)
                local = self.headers.get("Host", "").rsplit(":", 1)[0] in ("127.0.0.1", "localhost")
                if parts.path != "/callback" or "state" not in query or not local:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(_DONE_PAGE)
                if not outer.query.done():
                    outer.query.set_result(query)

            def log_message(self, *args: typing.Any) -> None:
                pass

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}/callback"
        threading.Thread(target=self._server.serve_forever, daemon=True, name="mcp-oauth").start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


class DbTokenStorage:
    """The SDK's TokenStorage, kept in the server's row: {"tokens", "client"}."""

    def __init__(self, name: str, keep_client: bool = True) -> None:
        self._name = name
        # A silent attempt may register a client with an address that will never
        # answer; it is only worth keeping when the user is signing in.
        self._keep_client = keep_client

    def _read(self) -> typing.Dict[str, typing.Any]:
        import json

        from helpers.memory_db import get_mcp_server

        record = get_mcp_server(self._name)
        try:
            blob = json.loads((record or {}).get("oauth_tokens") or "{}")
        except ValueError:
            return {}
        return blob if isinstance(blob, dict) else {}

    def _write(self, blob: typing.Dict[str, typing.Any]) -> None:
        from helpers.memory_db import set_mcp_server_tokens

        set_mcp_server_tokens(self._name, blob)

    def clear(self) -> None:
        self._write({})

    async def get_tokens(self) -> typing.Any:
        from mcp.shared.auth import OAuthToken

        data = self._read().get("tokens")
        return OAuthToken.model_validate(data) if data else None

    async def set_tokens(self, tokens: typing.Any) -> None:
        blob = self._read()
        blob["tokens"] = tokens.model_dump(mode="json", exclude_none=True)
        self._write(blob)

    async def get_client_info(self) -> typing.Any:
        from mcp.shared.auth import OAuthClientInformationFull

        data = self._read().get("client")
        return OAuthClientInformationFull.model_validate(data) if data else None

    async def set_client_info(self, client_info: typing.Any) -> None:
        if not self._keep_client:
            return
        blob = self._read()
        blob["client"] = client_info.model_dump(mode="json", exclude_none=True)
        self._write(blob)


def provider(name: str, url: str, interactive: bool) -> typing.Tuple[typing.Any, typing.Callable[[], None]]:
    """(an httpx2 auth for the connection, a function that releases it).

    Silent unless `interactive`: a server that needs the user then raises
    SignInRequired instead of opening anything. Interactive sends the user's
    browser to the sign-in page and waits for them to come back.
    """
    from pydantic import AnyUrl

    from mcp.client.auth import OAuthClientProvider
    from mcp.shared.auth import AuthorizationCodeResult, OAuthClientMetadata

    storage = DbTokenStorage(name, keep_client=interactive)
    listener = _Listener() if interactive else None
    if interactive:
        # A client registered earlier may carry an address from another sign-in.
        storage.clear()

    async def redirect_handler(auth_url: str) -> None:
        if listener is None:
            raise SignInRequired(f"'{name}' needs you to sign in. Ask me to connect it.")
        webbrowser.open(auth_url)

    async def callback_handler() -> typing.Any:
        assert listener is not None
        try:
            query = await asyncio.wait_for(asyncio.wrap_future(listener.query), SIGN_IN_SECONDS)
        except asyncio.TimeoutError:
            raise TimeoutError("Nobody signed in to the server in time.") from None
        if "error" in query:
            raise PermissionError(f"The server did not let me in: {query['error'][0]}")
        return AuthorizationCodeResult(
            code=query["code"][0], state=query["state"][0], iss=(query.get("iss") or [None])[0],
        )

    metadata = OAuthClientMetadata(
        client_name="Wony",
        redirect_uris=[AnyUrl(listener.url if listener else "http://127.0.0.1/callback")],
        grant_types=["authorization_code", "refresh_token"],
        response_types=["code"],
        token_endpoint_auth_method="none",
    )
    auth = OAuthClientProvider(
        server_url=url,
        client_metadata=metadata,
        storage=storage,
        redirect_handler=redirect_handler,
        callback_handler=callback_handler,
    )
    return auth, (listener.close if listener else (lambda: None))
