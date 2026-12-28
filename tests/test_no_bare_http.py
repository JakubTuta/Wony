"""Every HTTP call in modules/ and helpers/ goes through helpers.core.net, which bounds it.
Covers requests and httpx.
"""

import glob
import os
import re
import threading
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# helpers/core/net.py is the one place allowed to call requests directly.
_SCANNED = [
    path
    for folder in ("modules", "helpers")
    for path in sorted(glob.glob(os.path.join(_REPO_ROOT, folder, "**", "*.py"), recursive=True))
    if os.path.basename(path) != "net.py"
]

_VERBS = "get|post|put|delete|patch|request|head|options"
_BARE_REQUESTS = re.compile(rf"\brequests\.({_VERBS})\s*\(")
# httpx.get(...) / httpx.post(...) — a bare module-level call with no client.
_BARE_HTTPX = re.compile(rf"\bhttpx\.({_VERBS})\s*\(")
# ...unless the very same call passes an explicit timeout.
_HAS_TIMEOUT = re.compile(r"\btimeout\s*=")


def _offenders(pattern: re.Pattern) -> list:
    found = []
    for path in _SCANNED:
        with open(path, "r", encoding="utf-8") as fh:
            source = fh.read()
        for match in pattern.finditer(source):
            # Look at the whole call expression, which may span lines.
            tail = source[match.end() : match.end() + 400]
            depth = 1
            end = 0
            for i, ch in enumerate(tail):
                if ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                    if depth == 0:
                        end = i
                        break
            call_args = tail[:end]
            if _HAS_TIMEOUT.search(call_args):
                continue
            lineno = source[: match.start()].count("\n") + 1
            rel = os.path.relpath(path, _REPO_ROOT)
            found.append(f"{rel}:{lineno}: {match.group(0)}...)")
    return found


class TestNoBareHttp(unittest.TestCase):
    def test_modules_use_helpers_net(self) -> None:
        self.assertFalse(
            _offenders(_BARE_REQUESTS),
            "Bare requests.* calls found — route through helpers.core.net instead:\n"
            + "\n".join(_offenders(_BARE_REQUESTS)),
        )

    def test_httpx_calls_pass_a_timeout(self) -> None:
        self.assertFalse(
            _offenders(_BARE_HTTPX),
            "httpx call without an explicit timeout — a hung endpoint blocks the "
            "whole turn:\n" + "\n".join(_offenders(_BARE_HTTPX)),
        )


class TestKeptConnections(unittest.TestCase):
    def test_one_session_per_thread_that_keeps_no_cookies(self) -> None:
        import requests

        from helpers.core import net

        mine = net._session()
        theirs: list = []
        worker = threading.Thread(target=lambda: theirs.append(net._session()))
        worker.start()
        worker.join()
        self.assertIs(net._session(), mine)
        self.assertIsNot(theirs[0], mine)

        cookie = requests.cookies.create_cookie("tracker", "1", domain="example.com")
        request = requests.Request("GET", "https://example.com/").prepare()
        self.assertFalse(mine.cookies.get_policy().set_ok(cookie, requests.cookies.MockRequest(request)))

        net._local.used -= net._IDLE_SECONDS + 1
        self.assertIsNot(net._session(), mine)
