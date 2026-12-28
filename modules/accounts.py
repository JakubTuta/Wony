import importlib
import threading
import typing

from helpers.core import edition
from helpers.core.config import Config
from helpers.core.decorators import capture_response
from helpers.core.logger import logger
from helpers.core.registry import method_job, register_service
from helpers.providers import accounts
from helpers.providers.accounts import PROVIDER_LABEL, PROVIDERS, Accounts

# Consent happens in a browser; the agent turn waits this long for it, and a
# little longer than the consent flow's own timeout so that one reports first.
_AUTH_WAIT_SECONDS = 200


def _auth(provider: str) -> typing.Any:
    return importlib.import_module(f"helpers.providers.{provider}_auth")


@register_service(module_name="accounts")
class AccountsService:
    """Google and Microsoft accounts together — add, remove, list, authorize, set default."""

    def __init__(self):
        pass

    def _authorize(self, name: str) -> str:
        """Run the provider's consent for this account. Returns "" on success, else why not.

        The flow runs on a worker thread because it blocks on a person, and the
        caller is an agent turn.
        """
        if edition.is_panel():
            from helpers.safety.turn_context import at_machine, user_present

            # From a phone the consent page would open on an empty room's screen
            # and hold every other request until it timed out.
            if user_present() and not at_machine():
                return "Signing in opens the provider's page on Wony's screen, so it has to be done there."
        auth = accounts.auth_for(name)
        if problem := auth.unavailable():
            return problem

        problem_text: typing.List[str] = []

        def work() -> None:
            try:
                logger.log_system_event("account_auth", f"Signing in '{name}'...")
                auth.sign_in(name)
            except Exception as e:
                problem_text.append(str(e))
                logger.log_error(str(e), f"account_auth.{name}")

        worker = threading.Thread(target=work, name=f"oauth-{name}", daemon=True)
        worker.start()
        worker.join(_AUTH_WAIT_SECONDS)
        if worker.is_alive():
            return "Sign-in wasn't finished in time. Finishing it in the browser window still works."
        return problem_text[0] if problem_text else ""

    def accounts_snapshot(self) -> typing.Dict[str, typing.Any]:
        """Accounts as data, for the accounts panel.

        Not a job: manage_accounts returns a sentence, and a row with a default
        marker and sign-in state cannot be parsed out of one. Reads only local
        files, so it never opens a consent prompt.
        """
        rows = []
        for name in Accounts.names():
            record = Accounts.record(name)
            provider = record["provider"]
            rows.append({
                "name": name,
                "provider": provider,
                "email": (record.get("email", "") or "").strip(),
                "primary": name == Accounts.primary(provider),
                **accounts.auth_for(name).status(name),
            })

        providers = {}
        for provider in PROVIDERS:
            auth = _auth(provider)
            providers[provider] = {
                "label": PROVIDER_LABEL[provider],
                "modules": {module: Config.is_module_enabled(module) for module in auth.MODULES},
                # Empty when an account can be added; otherwise why not.
                "problem": auth.unavailable(),
            }
        return {"accounts": rows, "providers": providers}

    @capture_response
    @method_job(confirms={"add", "remove", "rename", "set_primary"})
    def manage_accounts(
        self,
        action: typing.Literal[
            "list", "add", "authorize", "remove", "rename", "set_primary"
        ] = "list",
        name: str = "",
        new_name: str = "",
        provider: typing.Literal["", "google", "microsoft"] = "",
    ) -> str:
        """
        [ACCOUNTS JOB] Lists, adds, signs in to, renames or removes the Google and
        Microsoft accounts Wony uses for mail, calendar, files, contacts and tasks,
        and picks which one is the default for each. "Authorize" signs an account in
        again, for example after it was signed out. Adding and authorizing open a
        browser for consent.

        Args:
            action (str): "list" (the default), "add", "authorize", "remove", "rename"
                or "set_primary".
            name (str): Short label for the account, e.g. "work", "personal".
                (required for everything except "list")
            new_name (str): The new label. (required for "rename")
            provider (str): "google" or "microsoft". (required for "add")

        Returns:
            str: The account list, or confirmation of what changed.
        """
        wanted = (action or "list").strip().lower()

        if wanted == "list":
            return self._list_accounts()

        if not name:
            return f"Please say which account to {wanted}."

        if wanted == "add":
            return self._add_account(name, provider)
        if wanted == "authorize":
            return self._authorize_account(name)
        if wanted == "remove":
            return self._remove_account(name)
        if wanted == "rename":
            if not new_name:
                return "Error: 'new_name' is required to rename an account."
            return self._rename_account(name, new_name)
        if wanted == "set_primary":
            try:
                Accounts.set_primary(name)
            except ValueError as e:
                return str(e)
            return f"Default {PROVIDER_LABEL[Accounts.provider_of(name)]} account set to '{name}'."

        return (
            f"Unknown action '{action}'. Use list, add, authorize, remove, "
            "rename or set_primary."
        )

    def _list_accounts(self) -> str:
        names = Accounts.names()
        if not names:
            return "No accounts configured. Say 'add a Google account' or 'add a Microsoft account' to set one up."

        lines = []
        for name in names:
            record = Accounts.record(name)
            email = (record.get("email", "") or "").strip()
            marker = " [default]" if name == Accounts.primary(record["provider"]) else ""
            state = " — needs signing in" if accounts.auth_for(name).status(name)["needs_sign_in"] else ""
            lines.append(
                f"  {name} — {PROVIDER_LABEL[record['provider']]}{marker}"
                + (f" ({email})" if email else "") + state
            )
        return f"Accounts ({len(names)}):\n" + "\n".join(lines)

    def _add_account(self, name: str, provider: str) -> str:
        if provider not in PROVIDERS:
            return "Which kind of account is it, Google or Microsoft?"
        try:
            safe_name = Accounts.add_account(name, provider)
        except ValueError as e:
            return str(e)
        problem = self._authorize(safe_name)
        if not problem:
            return f"{PROVIDER_LABEL[provider]} account '{safe_name}' added and signed in."
        return (
            f"Account '{safe_name}' was added, but sign-in didn't complete. "
            f"{problem} Say 'authorize {safe_name}' to try again."
        )

    def _authorize_account(self, name: str) -> str:
        if name not in Accounts.names():
            return f"Account '{name}' not found."
        problem = self._authorize(name)
        if problem:
            return f"Couldn't sign in to '{name}'. {problem}"
        email = Accounts.record(name).get("email", "")
        return f"'{name}' is signed in" + (f" as {email}." if email else ".")

    def _remove_account(self, name: str) -> str:
        if name not in Accounts.names():
            return f"Account '{name}' not found."
        accounts.auth_for(name).sign_out(name)
        Accounts.remove_account(name)
        return f"Account '{name}' removed."

    def _rename_account(self, name: str, new_name: str) -> str:
        if new_name.strip() == name:
            return "No changes made."
        if name not in Accounts.names():
            return f"Account '{name}' not found."
        auth = accounts.auth_for(name)
        try:
            safe = Accounts.rename_account(name, new_name)
        except ValueError as e:
            return str(e)
        auth.forget(name)
        return f"Account renamed: '{name}' → '{safe}'."
