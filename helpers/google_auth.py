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
import typing

from helpers import accounts
from helpers.accounts import CREDENTIALS_FILE, Accounts, SignInNeeded  # noqa: F401  (re-exported)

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

# Consent happens in a browser at human speed: long enough for a password and a
# phone code, short enough that an abandoned sign-in does not hang forever.
_CONSENT_TIMEOUT_SECONDS = 180

_services: typing.Dict[typing.Tuple[str, str, str], typing.Any] = {}


def unavailable() -> str:
    """Why no Google account can sign in right now, or "" when one can."""
    from helpers.config import Config

    if not any(Config.is_module_enabled(m) for m in MODULES):
        return "No Google feature (Gmail, Calendar, Drive, Contacts) is switched on, so there is nothing to sign in to."
    if not os.path.exists(CREDENTIALS_FILE):
        return (
            "credentials/google_credentials.json is missing — run "
            "'python setup.py configure' to add Google first."
        )
    return ""


def scopes_wanted() -> typing.List[str]:
    """Every scope the switched-on Google modules need right now."""
    return accounts.scopes_wanted(_MODULE_SCOPES, _IDENTITY)


def _token_path(name: str) -> str:
    return Accounts.record(name)["token"]


def _load(name: str) -> typing.Any:
    from google.oauth2.credentials import Credentials

    path = _token_path(name)
    if not os.path.exists(path):
        return None
    try:
        # No scopes argument: keep what Google actually granted.
        return Credentials.from_authorized_user_file(path)
    except (ValueError, KeyError):
        return None


def _save(name: str, creds: typing.Any) -> None:
    path = _token_path(name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(creds.to_json())


def credentials(account: str = "") -> typing.Any:
    """Working credentials for `account` (default: primary).

    Raises SignInNeeded when Google needs the user and nobody is there to ask —
    a trigger, a scheduled action or a background poll never opens a browser.
    """
    from helpers.turn_context import at_machine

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
        raise SignInNeeded(
            "credentials/google_credentials.json is missing — run 'python setup.py "
            "configure' to add Google."
        )
    # Google answers with every scope ever granted when include_granted_scopes is
    # set; oauthlib treats that difference as an error unless told otherwise.
    os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")
    flow = InstalledAppFlow.from_client_secrets_file(CREDENTIALS_FILE, scopes=sorted(scopes))
    hint = Accounts.record(name).get("email") or None
    creds = flow.run_local_server(
        port=0,
        timeout_seconds=_CONSENT_TIMEOUT_SECONDS,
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
    Accounts.drop_legacy_tokens(name)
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
    from helpers import net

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


def service(api: str, version: str, account: str = "") -> typing.Any:
    """A googleapiclient resource for `api` on `account`."""
    from googleapiclient.discovery import build

    name = Accounts.resolve(account or None, "google")
    creds = credentials(name)
    key = (name, api, version)
    cached = _services.get(key)
    if cached is not None and cached[0] is creds:
        return cached[1]
    resource = build(api, version, credentials=creds, cache_discovery=False)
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
