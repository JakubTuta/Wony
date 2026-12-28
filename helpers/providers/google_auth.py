"""One Google sign-in per account, shared by every Google module, asking only
for what the safety switches allow.

Gmail stays read-and-draft until "Change my mailbox" is on, Drive stays
read-only until "Change my Drive files" is on, and so on. Turning a switch on
asks Google once more; turning it off gives the extra permission back the next
time the user is around to sign in.

The OAuth app is published ("In production", unverified), so a sign-in lasts
until the user revokes it or Google retires it. When one does end it is a
normal event: one notification and a "Sign in again" button.
"""
import os
import threading
import time
import typing

from helpers.ai import browser
from helpers.core import edition
from helpers.providers import accounts
from helpers.providers.accounts import CREDENTIALS_FILE, Accounts, SignInNeeded

_API = "https://www.googleapis.com/auth/"
_IDENTITY = ["openid", _API + "userinfo.email"]

# Google module -> (scopes it always needs, extra scopes when its write switch
# is on, that switch). The one place permissions are decided.
_MODULE_SCOPES: typing.Dict[str, typing.Tuple[typing.List[str], typing.List[str], str]] = {
    "gmail": ([_API + "gmail.readonly", _API + "gmail.compose"], [_API + "gmail.modify"],
              "modules.gmail.allow_write"),
    "calendar": ([_API + "calendar.readonly"], [_API + "calendar.events"],
                 "modules.calendar.allow_write"),
    "drive": ([_API + "drive.readonly"],
              [_API + "documents", _API + "spreadsheets", _API + "drive.file"],
              "modules.drive.allow_write"),
    "contacts": ([_API + "contacts.readonly", _API + "contacts.other.readonly"], [_API + "contacts"],
                 "modules.contacts.allow_write"),
    "tasks": ([_API + "tasks.readonly"], [_API + "tasks"], "modules.tasks.allow_write"),
}
MODULES = tuple(_MODULE_SCOPES)
_WRITE_SCOPES = {scope for _, extra, _ in _MODULE_SCOPES.values() for scope in extra}

_services: typing.Dict[typing.Tuple[str, str, str], typing.Any] = {}
# Token files as last read: path -> (file stamp, credentials). One object per
# version of the file, so the API client built for it can be told apart and kept.
_loaded: typing.Dict[str, typing.Tuple[typing.Tuple[int, int], typing.Any]] = {}
# A connection left alone longer than this is not trusted again: after the PC
# slept, a request down a dead one hangs for a minute.
_CONNECTION_IDLE_SECONDS = 60.0


_MISSING_CREDENTIALS = edition.pick(
    "The Google sign-in file (credentials/google_credentials.json) is missing. "
    "The README's Google section shows how to get it; install.bat then files it away.",
    "credentials/google_credentials.json is missing — run './wony.sh setup configure' to add Google.",
)


def unavailable() -> str:
    """Why no Google account can sign in right now, or "" when one can."""
    from helpers.core.config import Config

    if not any(Config.is_module_enabled(m) for m in MODULES):
        return "No Google feature (Gmail, Calendar, Drive, Contacts) is switched on, so there is nothing to sign in to."
    if not os.path.exists(CREDENTIALS_FILE):
        return _MISSING_CREDENTIALS
    return ""


def scopes_wanted() -> typing.List[str]:
    """Every scope the switched-on Google modules need right now."""
    return accounts.scopes_wanted(_MODULE_SCOPES, _IDENTITY)


def _token_path(name: str) -> str:
    return Accounts.record(name)["token"]


def _stamp(path: str) -> typing.Tuple[int, int]:
    info = os.stat(path)
    return info.st_mtime_ns, info.st_size


def _load(name: str) -> typing.Any:
    from google.oauth2.credentials import Credentials

    path = _token_path(name)
    try:
        stamp = _stamp(path)
    except OSError:
        return None
    cached = _loaded.get(path)
    if cached is not None and cached[0] == stamp:
        return cached[1]
    try:
        # No scopes argument: keep what Google actually granted.
        creds = Credentials.from_authorized_user_file(path)
    except (ValueError, KeyError):
        return None
    _loaded[path] = (stamp, creds)
    return creds


def _save(name: str, creds: typing.Any) -> None:
    path = _token_path(name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(creds.to_json())
    _loaded[path] = (_stamp(path), creds)


def credentials(account: str = "") -> typing.Any:
    """Working credentials for `account` (default: primary).

    Raises SignInNeeded when Google needs the user and nobody is there to ask —
    a trigger, a scheduled action or a background poll never opens a browser.
    """
    from helpers.safety.turn_context import at_machine

    name = Accounts.resolve(account or None, "google")
    with accounts.lock_for(name):
        need = set(scopes_wanted())
        creds = _load(name)
        if creds is not None:
            granted = set(creds.scopes or [])
            missing = need - granted
            surplus_write = (granted - need) & _WRITE_SCOPES
            if not missing and not (surplus_write and at_machine()):
                return _fresh(name, creds)
            if surplus_write and at_machine():
                # A write switch was turned off: give the permission back.
                _revoke(creds)
        accounts.need_user(name, "google", signed_in=creds is not None)
        return _consent(name, need)


def _fresh(name: str, creds: typing.Any) -> typing.Any:
    from google.auth.exceptions import RefreshError
    from google.auth.transport.requests import Request

    if creds.valid:
        return creds
    if not creds.refresh_token:
        accounts.mark_signed_out(name)
        raise accounts.signed_out_error(name)
    try:
        creds.refresh(Request())
    except RefreshError as exc:
        accounts.mark_signed_out(name)
        raise accounts.signed_out_error(name) from exc
    _save(name, creds)
    return creds


def _consent(name: str, scopes: typing.Set[str]) -> typing.Any:
    """Open the browser for Google's consent screen and keep the result."""
    from google_auth_oauthlib.flow import InstalledAppFlow

    if not os.path.exists(CREDENTIALS_FILE):
        raise SignInNeeded(_MISSING_CREDENTIALS)
    # Google answers with every scope ever granted when include_granted_scopes is
    # set; oauthlib treats that difference as an error unless told otherwise.
    os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")
    flow = InstalledAppFlow.from_client_secrets_file(CREDENTIALS_FILE, scopes=sorted(scopes))
    hint = Accounts.record(name).get("email") or None
    with browser.sign_in() as browser_name:
        creds = flow.run_local_server(
            port=0,
            timeout_seconds=accounts.CONSENT_TIMEOUT_SECONDS,
            browser=browser_name,
            # Ask again even when Google remembers an earlier grant, or no refresh
            # token comes back and the sign-in dies within the hour.
            prompt="consent",
            login_hint=hint,
        )
    _save(name, creds)
    forget(name)
    email = _email_for(creds) or hint or ""
    Accounts.update(
        name,
        email=email,
        needs_sign_in=False,
    )
    return creds


def _email_for(creds: typing.Any) -> str:
    from google.auth.transport.requests import AuthorizedSession

    try:
        response = AuthorizedSession(creds).get(
            "https://openidconnect.googleapis.com/v1/userinfo", timeout=10
        )
        return response.json().get("email", "")
    except Exception:
        return ""


def _revoke(creds: typing.Any) -> None:
    from helpers.core import net

    token = creds.refresh_token or creds.token
    if token:
        try:
            net.post("https://oauth2.googleapis.com/revoke", params={"token": token})
        except Exception:
            pass  # deleting the file below is what matters locally


def sign_in(account: str) -> str:
    """Ask Google for consent now, for everything the switches allow. Returns the
    address signed in. Only for a request the user made."""
    name = Accounts.resolve(account or None, "google")
    with accounts.lock_for(name):
        need = set(scopes_wanted())
        creds = _load(name)
        # Revoking ends the whole grant, so it can only come before a consent,
        # and only when a write switch went off since the last one.
        if creds is not None and (set(creds.scopes or []) - need) & _WRITE_SCOPES:
            _revoke(creds)
        _consent(name, need)
    return Accounts.record(name).get("email", "")


def sign_out(account: str) -> None:
    """Give the permission back to Google and forget the token."""
    name = Accounts.resolve(account or None, "google")
    with accounts.lock_for(name):
        creds = _load(name)
        if creds is not None:
            _revoke(creds)
        path = _token_path(name)
        if os.path.exists(path):
            os.remove(path)
        forget(name)


def forget(name: str) -> None:
    """Drop cached API clients for an account whose token changed."""
    for key in [k for k in _services if k[0] == name]:
        _services.pop(key, None)


def _build(api: str, version: str, creds: typing.Any) -> typing.Any:
    """A client that may be shared between threads: each gets its own connection,
    as Google's thread-safety notes ask (httplib2 is not safe to share)."""
    import google_auth_httplib2
    from googleapiclient.discovery import build
    from googleapiclient.http import HttpRequest, build_http

    local = threading.local()

    def own_http() -> typing.Any:
        now = time.monotonic()
        if getattr(local, "http", None) is None or now - local.used > _CONNECTION_IDLE_SECONDS:
            local.http = google_auth_httplib2.AuthorizedHttp(creds, http=build_http())
        local.used = now
        return local.http

    def request(_shared: typing.Any, *args: typing.Any, **kwargs: typing.Any) -> typing.Any:
        return HttpRequest(own_http(), *args, **kwargs)

    return build(api, version, http=own_http(), requestBuilder=request, cache_discovery=False)


def service(api: str, version: str, account: str = "") -> typing.Any:
    """A googleapiclient resource for `api` on `account`."""
    name = Accounts.resolve(account or None, "google")
    creds = credentials(name)
    key = (name, api, version)
    cached = _services.get(key)
    if cached is not None and cached[0] is creds:
        return cached[1]
    resource = _build(api, version, creds)
    _services[key] = (creds, resource)
    return resource


def status(account: str) -> typing.Dict[str, typing.Any]:
    """Sign-in state for the accounts page. Local only: never prompts."""
    record = Accounts.record(account)
    creds = _load(account)
    granted = set(creds.scopes or []) if creds is not None else set()
    missing = set(scopes_wanted()) - granted
    return {
        "signed_in": creds is not None and not record.get("needs_sign_in"),
        "needs_sign_in": creds is None or bool(record.get("needs_sign_in")) or bool(missing),
        "modules": {
            module: bool(base) and set(base) <= granted
            for module, (base, _, _) in _MODULE_SCOPES.items()
        },
    }
