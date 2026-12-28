"""One Microsoft sign-in per account, shared by every Microsoft module, asking
only for what the safety switches allow — the same shape as helpers/providers/google_auth.py.

Microsoft cannot take a permission back from an app that is already signed in
(there is no revoke call for a desktop app), so the module's `allow_write`
switch is the only thing that stops a write once its scope was granted. The
accounts page must not call an account "read-only" because of its scopes.
"""

import importlib.util
import os
import typing

from helpers.ai import browser
from helpers.core import edition
from helpers.providers import accounts
from helpers.providers.accounts import Accounts, SignInNeeded

# Wony's own app registration (Microsoft Entra, "Accounts in any organizational
# directory and personal Microsoft accounts", public client, redirect
# http://localhost). A company that blocks unverified apps can register its own
# and put the ID in .env as MICROSOFT_CLIENT_ID.
_WONY_CLIENT_ID = "4a2f10c2-1485-43ce-9207-d2d526747691"
_AUTHORITY = "https://login.microsoftonline.com/common"

# Module -> (scopes it always needs, extra scopes when its write switch is on,
# that switch). Never list openid, profile or offline_access: MSAL adds them
# itself and refuses them when they are passed. Mail.ReadWrite is the base
# because drafts need it; sending is what Mail.Send adds.
_IDENTITY = ["User.Read"]
_MODULE_SCOPES: typing.Dict[
    str, typing.Tuple[typing.List[str], typing.List[str], str]
] = {
    "outlook": (
        ["Mail.ReadWrite", "MailboxSettings.Read"],
        ["Mail.Send"],
        "modules.outlook.allow_write",
    ),
    # MailboxSettings.Read is how a repeating event learns the mailbox's time zone.
    "outlook_calendar": (
        ["Calendars.Read", "MailboxSettings.Read"],
        ["Calendars.ReadWrite"],
        "modules.outlook_calendar.allow_write",
    ),
    "todo": (["Tasks.Read"], ["Tasks.ReadWrite"], "modules.todo.allow_write"),
    "onedrive": (["Files.Read"], ["Files.ReadWrite"], "modules.onedrive.allow_write"),
}
MODULES = tuple(_MODULE_SCOPES)

_apps: typing.Dict[str, typing.Tuple[typing.Any, typing.Any]] = {}


def client_id() -> str:
    return os.environ.get("MICROSOFT_CLIENT_ID", "").strip() or _WONY_CLIENT_ID


def unavailable() -> str:
    """Why no Microsoft account can sign in right now, or "" when one can."""
    from helpers.core.config import Config

    if not any(Config.is_module_enabled(m) for m in MODULES):
        return "No Microsoft feature (Outlook, Calendar, To Do, OneDrive) is switched on, so there is nothing to sign in to."
    if importlib.util.find_spec("msal") is None:
        fix = edition.add_feature("Outlook mail")
        return f"A piece Microsoft sign-in needs is missing. {fix} (Outlook mail adds it for the other Microsoft features too.)"
    if not client_id():
        how = edition.pick("the README's", "docs/panel.md's")
        return f"Wony has no Microsoft app ID. Put MICROSOFT_CLIENT_ID in .env ({how} Microsoft section says how)."
    return ""


def scopes_wanted() -> typing.List[str]:
    """Every scope the switched-on Microsoft modules need right now."""
    return accounts.scopes_wanted(_MODULE_SCOPES, _IDENTITY)


def _covers(granted: typing.Iterable[str], scope: str) -> bool:
    """Microsoft reports Files.ReadWrite alone when both were asked for."""
    have = {g.lower() for g in granted}
    return scope.lower() in have or scope.lower().replace(".read", ".readwrite") in have


def _missing(
    need: typing.Iterable[str], granted: typing.Iterable[str]
) -> typing.List[str]:
    return [scope for scope in need if not _covers(granted, scope)]


def _load_cache(name: str) -> typing.Any:
    import msal

    cache = msal.SerializableTokenCache()
    path = Accounts.record(name)["token"]
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                cache.deserialize(fh.read())
        except (OSError, ValueError):
            pass  # an unreadable cache is a sign-in needed, not a crash
    return cache


def _save_cache(name: str, cache: typing.Any) -> None:
    if not cache.has_state_changed:
        return
    path = Accounts.record(name)["token"]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(cache.serialize())


def _app(name: str) -> typing.Tuple[typing.Any, typing.Any]:
    cached = _apps.get(name)
    if cached is not None:
        return cached
    import msal

    cache = _load_cache(name)
    app = msal.PublicClientApplication(
        client_id(), authority=_AUTHORITY, token_cache=cache
    )
    _apps[name] = (app, cache)
    return app, cache


def _has_token(name: str) -> bool:
    return os.path.exists(Accounts.record(name)["token"])


def _granted(name: str) -> typing.List[str]:
    return list(Accounts.record(name).get("granted", []))


def _consent(name: str, scopes: typing.List[str]) -> typing.Dict[str, typing.Any]:
    """Open the browser for Microsoft's consent page and keep the result."""
    app, cache = _app(name)
    hint = Accounts.record(name).get("email") or None
    # MSAL takes no browser name and opens the page with a bare webbrowser.open().
    with browser.sign_in(default=True):
        result = app.acquire_token_interactive(
            scopes=scopes,
            login_hint=hint,
            prompt="select_account",
            timeout=accounts.CONSENT_TIMEOUT_SECONDS,
        )
    if "access_token" not in result:
        raise SignInNeeded(
            "Microsoft sign-in didn't finish: "
            + (
                result.get("error_description") or result.get("error") or "no answer"
            ).split("\r\n")[0]
        )
    _save_cache(name, cache)
    claims = result.get("id_token_claims") or {}
    Accounts.update(
        name,
        email=claims.get("preferred_username") or claims.get("email") or hint or "",
        granted=sorted((result.get("scope") or "").split())
        if isinstance(result.get("scope"), str)
        else sorted(result.get("scope") or []),
        needs_sign_in=False,
    )
    return result


def _silent(
    name: str, scopes: typing.List[str], force_refresh: bool
) -> typing.Optional[typing.Dict[str, typing.Any]]:
    """None when nothing is cached; a dict with "error" when the refresh failed."""
    app, cache = _app(name)
    known = app.get_accounts()
    if not known:
        return None
    email = (Accounts.record(name).get("email") or "").lower()
    who = next((a for a in known if a.get("username", "").lower() == email), known[0])
    result = app.acquire_token_silent_with_error(
        scopes, account=who, force_refresh=force_refresh
    )
    _save_cache(name, cache)
    return result


def token(account: str = "", force_refresh: bool = False) -> str:
    """A working access token for `account` (default: the default account).

    Raises SignInNeeded when Microsoft needs the user and nobody is there to ask —
    a trigger, a scheduled action or a background poll never opens a browser.
    """
    name = Accounts.resolve(account or None, "microsoft")
    with accounts.lock_for(name):
        need = scopes_wanted()
        if _has_token(name) and not _missing(need, _granted(name)):
            result = _silent(name, need, force_refresh)
            if result is not None and "access_token" in result:
                return result["access_token"]
            if result is not None:
                accounts.mark_signed_out(name)
                raise accounts.signed_out_error(name)
        accounts.need_user(name, "microsoft", signed_in=_has_token(name))
        return _consent(name, need)["access_token"]


def sign_in(account: str) -> str:
    """Ask Microsoft for consent now, for everything the switches allow. Returns
    the address signed in. Only for a request the user made."""
    name = Accounts.resolve(account or None, "microsoft")
    with accounts.lock_for(name):
        _consent(name, scopes_wanted())
    return Accounts.record(name).get("email", "")


def sign_out(account: str) -> None:
    """Forget the token. Microsoft has no revoke call for a desktop app; the
    user removes Wony at account.microsoft.com → Privacy → Apps."""
    name = Accounts.resolve(account or None, "microsoft")
    with accounts.lock_for(name):
        path = Accounts.record(name)["token"]
        if os.path.exists(path):
            os.remove(path)
        forget(name)


def forget(name: str) -> None:
    """Drop the cached client for an account whose token changed."""
    _apps.pop(name, None)


def status(account: str) -> typing.Dict[str, typing.Any]:
    """Sign-in state for the accounts page. Local only: never prompts."""
    record = Accounts.record(account)
    has_token = os.path.exists(record["token"])
    granted = record.get("granted", [])
    missing = _missing(scopes_wanted(), granted)
    return {
        "signed_in": has_token and not record.get("needs_sign_in"),
        "needs_sign_in": not has_token
        or bool(record.get("needs_sign_in"))
        or bool(missing),
        "modules": {
            module: has_token and not _missing(base, granted)
            for module, (base, _, _) in _MODULE_SCOPES.items()
        },
    }
