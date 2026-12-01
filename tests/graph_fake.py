"""A stand-in for Microsoft Graph: routes answered from a table, every call recorded.

Patches helpers.net.request (where graph.call sends everything) and the token,
so no test needs the network or a sign-in.
"""
import json as jsonlib
import os
import sys
import tempfile
import typing
import unittest
from unittest import mock

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _REPO_ROOT)


class FakeResponse:
    def __init__(self, body: typing.Any = None, status: int = 200, headers: typing.Optional[dict] = None, content: typing.Optional[bytes] = None):
        self.status_code = status
        self.headers = headers or {}
        self._body = body
        self.content = content if content is not None else (b"" if body is None else jsonlib.dumps(body).encode())

    def json(self) -> typing.Any:
        if self._body is None:
            raise ValueError("no json")
        return self._body


class Call(typing.NamedTuple):
    method: str
    url: str
    params: dict
    json: typing.Any
    data: typing.Any
    headers: dict


class FakeGraph:
    """Routes are tried in the order added; the first whose method matches and
    whose text is in the URL answers. A route may be a function of the call."""

    def __init__(self) -> None:
        self.routes: list = []
        self.calls: typing.List[Call] = []

    def on(self, method: str, contains: str, body: typing.Any = None, status: int = 200, **extra: typing.Any) -> "FakeGraph":
        self.routes.append((method, contains, body, status, extra))
        return self

    def __call__(self, method: str, url: str, **kwargs: typing.Any) -> FakeResponse:
        call = Call(method, url, kwargs.get("params") or {}, kwargs.get("json"), kwargs.get("data"), kwargs.get("headers") or {})
        self.calls.append(call)
        for route_method, contains, body, status, extra in self.routes:
            if route_method == method and contains in url:
                answer = body(call) if callable(body) else body
                return FakeResponse(answer, status, extra.get("headers"), extra.get("content"))
        return FakeResponse({"error": {"message": f"no route for {method} {url}"}}, 404)

    def to(self, method: str, contains: str) -> typing.List[Call]:
        return [c for c in self.calls if c.method == method and contains in c.url]

    def urls(self) -> typing.List[str]:
        return [f"{c.method} {c.url}" for c in self.calls]


class GraphCase(unittest.TestCase):
    """A Microsoft account called "me" (me@outlook.com) and a FakeGraph."""

    def setUp(self) -> None:
        from helpers import accounts

        self.dir = tempfile.mkdtemp()
        for patch in (
            mock.patch.object(accounts, "_ACCOUNTS_FILE", os.path.join(self.dir, "accounts.json")),
            mock.patch.object(accounts, "repo_path", side_effect=lambda *p: os.path.join(self.dir, *p)),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        accounts.Accounts._data = None
        self.addCleanup(setattr, accounts.Accounts, "_data", None)
        accounts.Accounts.add_account("me", "microsoft")
        accounts.Accounts.update("me", email="me@outlook.com")

        self.graph = FakeGraph()
        self.token = mock.Mock(return_value="tok")
        for patch in (
            mock.patch("helpers.net.request", side_effect=self.graph),
            mock.patch("helpers.net.put", side_effect=lambda url, **kw: self.graph("PUT", url, **kw)),
            mock.patch("helpers.microsoft_auth.token", self.token),
            mock.patch("helpers.config.Config.module_settings", side_effect=lambda m: {"allow_write": self.write}),
            mock.patch("helpers.config.Config.get", side_effect=lambda key, default=None: self.write if key.endswith("allow_write") else default),
            mock.patch("helpers.cache.Cache.get_audio", return_value=False),
            mock.patch("helpers.private_data.covers", return_value=False),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    write = True
