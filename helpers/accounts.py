"""The account list (Google and Microsoft side by side) and what both sign-in
modules share: the "needs the user" error, one lock per account, and the
one-time "signed out" notice. Tokens and scopes live in helpers/google_auth.py
and helpers/microsoft_auth.py.
"""
import json
import os
import threading
import typing

from helpers import edition
from helpers.paths import repo_path

_ACCOUNTS_FILE = repo_path("credentials", "accounts.json")

# One OAuth client covers every Google account; accounts differ by token, not client.
CREDENTIALS_FILE = repo_path("credentials", "google_credentials.json")

# What a module that needs Google says is missing.
GOOGLE_SETUP_HINT = edition.pick(
    "Open Settings → Accounts and sign in with Google.",
    "Run: ./wony.sh setup configure — it sets up Google sign-in.",
)

# Consent happens in a browser at human speed: long enough for a password and a
# phone code, short enough that an abandoned sign-in does not hang forever.
CONSENT_TIMEOUT_SECONDS = 180

PROVIDERS = ("google", "microsoft")
PROVIDER_LABEL = {"google": "Google", "microsoft": "Microsoft"}

# Before one token per account, each Google service kept its own file.
_LEGACY_KEYS = ("gmail_token", "calendar_token")


class SignInNeeded(RuntimeError):
    """An account needs the user before it can be used. Fit to say aloud."""


def _abs(path: str) -> str:
    """Token paths are stored repo-relative so accounts.json stays portable;
    resolve them before any filesystem access."""
    return repo_path(path) if path and not os.path.isabs(path) else path


def _token_rel(provider: str, name: str) -> str:
    return f"credentials/{provider}_token_{name}.json"


def _remove_file(path: str) -> None:
    path = _abs(path)
    if path and os.path.exists(path):
        try:
            os.remove(path)
        except OSError:
            pass


def _safe(name: str) -> str:
    return name.strip().replace(" ", "_").lower()


class Accounts:
    """The accounts list in credentials/accounts.json. Each record knows its
    provider, and each provider has its own default account."""

    _data: typing.Optional[dict] = None

    @classmethod
    def _load(cls) -> dict:
        if cls._data is not None:
            return cls._data
        if os.path.exists(_ACCOUNTS_FILE):
            # Be tolerant of BOM-prefixed UTF-8 written by some editors/shell tools.
            with open(_ACCOUNTS_FILE, "r", encoding="utf-8-sig") as f:
                cls._data = json.load(f)
        else:
            cls._data = {"primary": {}, "accounts": {}}
            cls._migrate_single_token_files()
        changed = cls._migrate_per_service_tokens()
        changed = cls._migrate_providers() or changed
        if changed:
            cls._save()
        return cls._data

    @classmethod
    def _save(cls) -> None:
        os.makedirs(os.path.dirname(_ACCOUNTS_FILE), exist_ok=True)
        with open(_ACCOUNTS_FILE, "w", encoding="utf-8") as f:
            json.dump(cls._data, f, indent=2)

    @classmethod
    def _migrate_single_token_files(cls) -> None:
        """Oldest installs kept one gmail_token.json / calendar_token.json."""
        legacy = [p for p in ("credentials/gmail_token.json", "credentials/calendar_token.json")
                  if os.path.exists(_abs(p))]
        if legacy:
            cls._data["accounts"]["primary"] = {"gmail_token": legacy[0], "email": ""}
            cls._data["primary"] = {"google": "primary"}

    @classmethod
    def _migrate_per_service_tokens(cls) -> bool:
        """One token per account replaced one per service. The old files only
        cover part of what is needed now, so the account signs in once more and
        they are deleted after that sign-in succeeds."""
        changed = False
        for name, rec in cls._data["accounts"].items():
            if "token" in rec:
                continue
            rec["legacy_tokens"] = [rec.pop(key) for key in _LEGACY_KEYS if rec.get(key)]
            rec["token"] = _token_rel("google", name)
            rec["needs_sign_in"] = True
            changed = True
        return changed

    @classmethod
    def _migrate_providers(cls) -> bool:
        """Every account used to be Google's, with a single default."""
        changed = False
        for rec in cls._data["accounts"].values():
            if "provider" not in rec:
                rec["provider"] = "google"
                changed = True
        if not isinstance(cls._data.get("primary"), dict):
            old = cls._data.get("primary")
            cls._data["primary"] = {"google": old} if old else {}
            changed = True
        return changed

    @classmethod
    def names(cls, provider: str = "") -> typing.List[str]:
        accounts = cls._load()["accounts"]
        return [n for n, rec in accounts.items() if not provider or rec["provider"] == provider]

    @classmethod
    def provider_of(cls, name: str) -> str:
        return cls.record(name)["provider"]

    @classmethod
    def primary(cls, provider: str) -> typing.Optional[str]:
        data = cls._load()
        name = data["primary"].get(provider)
        return name if name in data["accounts"] else None

    @classmethod
    def set_primary(cls, name: str) -> None:
        data = cls._load()
        if name not in data["accounts"]:
            raise ValueError(f"Account '{name}' not found.")
        data["primary"][data["accounts"][name]["provider"]] = name
        cls._save()

    @classmethod
    def resolve(cls, name: typing.Optional[str], provider: str) -> str:
        """The account to use for `provider`: `name` if it is one of that
        provider's, else its default. Raises a sentence when there is none, or
        when the name belongs to the other provider — never a quiet switch to a
        different mailbox."""
        data = cls._load()
        label = PROVIDER_LABEL[provider]
        if name and name in data["accounts"]:
            owner = data["accounts"][name]["provider"]
            if owner != provider:
                raise RuntimeError(
                    f"'{name}' is a {PROVIDER_LABEL[owner]} account, not a {label} one."
                )
            return name
        primary = cls.primary(provider)
        if primary:
            return primary
        raise RuntimeError(
            f"No {label} account configured. Add one in Settings, under Accounts."
        )

    @classmethod
    def targets(cls, provider: str, account: typing.Optional[str] = "") -> typing.List[str]:
        """The accounts a read should cover: the one asked for, else all of the
        provider's."""
        if account:
            return [cls.resolve(account, provider)]
        return cls.names(provider) or [cls.resolve(None, provider)]

    @classmethod
    def record(cls, name: str) -> dict:
        """Account record with the token path resolved to absolute."""
        data = cls._load()
        if name not in data["accounts"]:
            raise ValueError(f"Account '{name}' not found.")
        rec = dict(data["accounts"][name])
        rec["token"] = _abs(rec["token"])
        return rec

    @classmethod
    def update(cls, name: str, **fields: typing.Any) -> None:
        data = cls._load()
        if name in data["accounts"]:
            data["accounts"][name].update(fields)
            cls._save()

    @classmethod
    def drop_legacy_tokens(cls, name: str) -> None:
        data = cls._load()
        rec = data["accounts"].get(name, {})
        if rec.get("legacy_tokens"):
            for path in rec.pop("legacy_tokens"):
                _remove_file(path)
            cls._save()

    @classmethod
    def add_account(cls, name: str, provider: str = "google") -> str:
        """Add a new account entry. Returns the normalized name."""
        if provider not in PROVIDERS:
            raise ValueError(f"Unknown provider '{provider}'. Use google or microsoft.")
        data = cls._load()
        safe = _safe(name)
        if safe in data["accounts"]:
            raise ValueError(f"Account '{safe}' already exists.")
        data["accounts"][safe] = {"provider": provider, "token": _token_rel(provider, safe), "email": ""}
        data["primary"].setdefault(provider, safe)
        cls._save()
        return safe

    @classmethod
    def remove_account(cls, name: str) -> None:
        data = cls._load()
        if name not in data["accounts"]:
            raise ValueError(f"Account '{name}' not found.")
        rec = data["accounts"].pop(name)
        for path in [rec.get("token", "")] + rec.get("legacy_tokens", []):
            _remove_file(path)
        if data["primary"].get(rec["provider"]) == name:
            data["primary"].pop(rec["provider"])
            rest = cls.names(rec["provider"])
            if rest:
                data["primary"][rec["provider"]] = rest[0]
        cls._save()

    @classmethod
    def rename_account(cls, old_name: str, new_name: str) -> str:
        """Rename an account, moving its token file. Returns the normalized new name."""
        data = cls._load()
        if old_name not in data["accounts"]:
            raise ValueError(f"Account '{old_name}' not found.")
        safe = _safe(new_name)
        if safe == old_name:
            return old_name
        if safe in data["accounts"]:
            raise ValueError(f"Account '{safe}' already exists.")

        rec = data["accounts"].pop(old_name)
        new_rel = _token_rel(rec["provider"], safe)
        if os.path.exists(_abs(rec["token"])):
            try:
                os.replace(_abs(rec["token"]), _abs(new_rel))
            except OSError:
                pass
        rec["token"] = new_rel
        data["accounts"][safe] = rec
        if data["primary"].get(rec["provider"]) == old_name:
            data["primary"][rec["provider"]] = safe
        cls._save()
        return safe


# What every sign-in module shares ------------------------------------------

_locks: typing.Dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def lock_for(name: str) -> threading.Lock:
    """One lock per account: two jobs must not both refresh or ask for consent."""
    with _locks_guard:
        return _locks.setdefault(name, threading.Lock())


def auth_for(name: str) -> typing.Any:
    """The sign-in module (sign_in, sign_out, status, forget) that owns this
    account's provider."""
    import importlib

    return importlib.import_module(f"helpers.{Accounts.provider_of(name)}_auth")


def sign_in_line(name: str) -> str:
    return f"Say 'authorize {name}' or press Sign in again on the Accounts page."


def need_user(name: str, provider: str, signed_in: bool) -> None:
    """Return when a browser may open; raise SignInNeeded when nobody is at the
    PC. A trigger, a scheduled action or a background poll never opens one.
    A chat from a phone is the user, but the consent page would open on an
    empty desk, so it is told to come to the PC instead."""
    from helpers.turn_context import at_machine, user_present

    if at_machine():
        return
    hint = sign_in_line(name)
    if user_present():
        hint = f"Do this at {edition.pick('your PC', 'Wony\'s screen')}: {hint}"
    label = PROVIDER_LABEL[provider]
    if not signed_in:
        raise SignInNeeded(f"{label} account '{name}' isn't signed in. {hint}")
    raise SignInNeeded(f"{label} needs your OK for something new on '{name}'. {hint}")


def mark_signed_out(name: str) -> None:
    """Record it once and tell the user once — not an error on every call."""
    if Accounts.record(name).get("needs_sign_in"):
        return
    Accounts.update(name, needs_sign_in=True)
    from helpers.notify import notify

    provider = Accounts.provider_of(name)
    notify(
        f"{PROVIDER_LABEL[provider]} signed me out of '{name}'. {sign_in_line(name)}",
        kind="alert", source=provider,
    )


def signed_out_error(name: str) -> SignInNeeded:
    provider = Accounts.provider_of(name)
    return SignInNeeded(f"{PROVIDER_LABEL[provider]} signed me out of '{name}'. {sign_in_line(name)}")


def scopes_wanted(table: typing.Mapping[str, tuple], identity: typing.Iterable[str]) -> typing.List[str]:
    """Every scope the switched-on modules in `table` need right now.

    table: module -> (scopes it always needs, extra scopes when its write
    switch is on, that switch's config key)."""
    from helpers.config import Config

    wanted = set(identity)
    for module, (base, extra, switch) in table.items():
        if not Config.is_module_enabled(module):
            continue
        wanted.update(base)
        if switch and Config.get(switch, False):
            wanted.update(extra)
    return sorted(wanted)
