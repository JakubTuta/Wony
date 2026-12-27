"""Centralized HTTP client with baked-in timeouts.

Modules must call get/post/put/delete/request from here instead of `requests`
directly. A bare `requests.get(...)` with no timeout blocks forever if the
target hangs.

(connect, read) timeouts, not a total-duration timeout — a slow-but-alive
server keeps going as long as each individual read arrives within
_READ_TIMEOUT. Override per-call with timeout=... if a specific endpoint
needs something different.

Each thread keeps its connections, so a second request to the same host skips
the TLS handshake.
"""

import http.cookiejar
import threading
import time
import typing

import requests

_CONNECT_TIMEOUT = 3.0
_READ_TIMEOUT = 8.0
_DEFAULT_TIMEOUT = (_CONNECT_TIMEOUT, _READ_TIMEOUT)
# Connections left alone longer than this are dropped, not reused: one may have
# been cut on the way, and a request down a dead one only waits out its timeout.
_IDLE_SECONDS = 60.0

_local = threading.local()


def _session() -> requests.Session:
    session = getattr(_local, "session", None)
    if session is None or time.monotonic() - _local.used > _IDLE_SECONDS:
        if session is not None:
            session.close()
        session = _local.session = requests.Session()
        # One-off requests never carried cookies from one call to the next, and
        # kept connections are no reason to start: web pages are fetched here too.
        session.cookies.set_policy(http.cookiejar.DefaultCookiePolicy(allowed_domains=[]))
    _local.used = time.monotonic()
    return session


def is_public_url(url: str) -> bool:
    """True when `url` is http(s) and every address its host resolves to is on
    the public internet.

    Pages and emails can carry links, and the model follows them. Without this
    a link could reach Wony's own password-less API, the router's admin page or
    Home Assistant on the local network.
    """
    import ipaddress
    import socket
    from urllib.parse import urlsplit

    parts = urlsplit(url)
    host = parts.hostname
    if parts.scheme not in ("http", "https") or not host:
        return False
    if host == "localhost" or host.endswith((".local", ".localhost", ".internal", ".lan", ".home.arpa")):
        return False
    try:
        infos = socket.getaddrinfo(host, parts.port or (443 if parts.scheme == "https" else 80))
    except (socket.gaierror, UnicodeError, ValueError):
        return False
    for info in infos:
        address = ipaddress.ip_address(info[4][0].split("%")[0])
        if not address.is_global:
            return False
    return bool(infos)


def request(method: str, url: str, **kwargs: typing.Any) -> requests.Response:
    kwargs.setdefault("timeout", _DEFAULT_TIMEOUT)
    return _session().request(method, url, **kwargs)


def get(url: str, **kwargs: typing.Any) -> requests.Response:
    return request("GET", url, **kwargs)


def post(url: str, **kwargs: typing.Any) -> requests.Response:
    return request("POST", url, **kwargs)


def put(url: str, **kwargs: typing.Any) -> requests.Response:
    return request("PUT", url, **kwargs)


def delete(url: str, **kwargs: typing.Any) -> requests.Response:
    return request("DELETE", url, **kwargs)
