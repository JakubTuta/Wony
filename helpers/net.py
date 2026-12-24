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
