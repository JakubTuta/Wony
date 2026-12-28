"""Microsoft Graph, one call at a time, for every Microsoft module.

Sign-in and tokens are helpers/providers/microsoft_auth.py; this is the HTTP: the headers
every call needs, paging, batching, and the two failures worth retrying.
"""
import time
import typing

from helpers.core import net
from helpers.providers import microsoft_auth

_BASE = "https://graph.microsoft.com/v1.0"
# A throttled call waits what Microsoft asks, up to this, once.
_MAX_RETRY_WAIT_SECONDS = 30
# $batch takes at most this many requests.
_BATCH_LIMIT = 20
# Graph calls can be slower than the default read timeout (mail search, uploads).
_TIMEOUT = (3.0, 30.0)


class GraphError(RuntimeError):
    """Microsoft refused or failed a call. Fit to say aloud."""


def _message(response: typing.Any) -> str:
    try:
        error = response.json().get("error", {})
        return error.get("message") or error.get("code") or f"error {response.status_code}"
    except ValueError:
        return f"error {response.status_code}"


def call(
    account: str,
    method: str,
    path: str,
    params: typing.Optional[typing.Dict[str, typing.Any]] = None,
    json: typing.Any = None,
    data: typing.Optional[bytes] = None,
    headers: typing.Optional[typing.Dict[str, str]] = None,
    prefer: typing.Sequence[str] = (),
    raw: bool = False,
) -> typing.Any:
    """One Graph request. Returns the parsed JSON ({} for an empty answer), or
    the bytes with raw=True. `path` is relative to v1.0, or a full URL such as
    an @odata.nextLink."""
    url = path if path.startswith("https://") else _BASE + path
    # Immutable ids stay put when mail moves between folders; without them every
    # watermark and draft id would break the first time a message was filed.
    prefer_header = ", ".join(['IdType="ImmutableId"', *prefer])
    refreshed = False
    waited = False
    while True:
        sent = {
            "Authorization": f"Bearer {microsoft_auth.token(account, force_refresh=refreshed)}",
            "Prefer": prefer_header,
            **(headers or {}),
        }
        response = net.request(
            method, url, params=params, json=json, data=data, headers=sent, timeout=_TIMEOUT,
        )
        if response.status_code == 401 and not refreshed:
            refreshed = True
            continue
        if response.status_code in (429, 503) and not waited:
            waited = True
            try:
                wait = float(response.headers.get("Retry-After", "2"))
            except ValueError:
                wait = 2.0
            time.sleep(min(wait, _MAX_RETRY_WAIT_SECONDS))
            continue
        break
    if response.status_code >= 400:
        raise GraphError(f"Microsoft said: {_message(response)}")
    if raw:
        return response.content
    if not response.content:
        return {}
    return response.json()


def pages(
    account: str, path: str, params: typing.Optional[typing.Dict[str, typing.Any]] = None,
    limit: int = 100, prefer: typing.Sequence[str] = (),
) -> typing.List[dict]:
    """Up to `limit` items of a collection, following @odata.nextLink."""
    found: typing.List[dict] = []
    next_url: typing.Optional[str] = path
    first = True
    while next_url and len(found) < limit:
        reply = call(account, "GET", next_url, params=params if first else None, prefer=prefer)
        found.extend(reply.get("value", []))
        next_url = reply.get("@odata.nextLink")
        first = False
    return found[:limit]


def batch(account: str, requests: typing.List[dict]) -> typing.List[dict]:
    """Run requests together, 20 to a call. Each request is {"method", "url"
    (relative to v1.0), and optionally "body"}. Returns one {"status", "body"}
    per request, in order."""
    results: typing.List[dict] = []
    for start in range(0, len(requests), _BATCH_LIMIT):
        chunk = requests[start:start + _BATCH_LIMIT]
        payload = {"requests": [
            {"id": str(i), **({"headers": {"Content-Type": "application/json"}} if "body" in req else {}), **req}
            for i, req in enumerate(chunk)
        ]}
        reply = call(account, "POST", "/$batch", json=payload)
        by_id = {item["id"]: item for item in reply.get("responses", [])}
        results.extend(by_id.get(str(i), {"status": 500, "body": {}}) for i in range(len(chunk)))
    return results


def quote(text: str) -> str:
    """A string for an OData filter or a search(q='…') path: single quotes doubled."""
    return text.replace("'", "''")
