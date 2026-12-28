"""What the provider-neutral cores (mail, calendar, tasks, files) have in common:
a backend, the write switch named after the core's module, which accounts a call
covers, and which cores are running."""
import typing

from helpers.core.config import Config
from helpers.providers.accounts import Accounts


def as_int(value: typing.Any, fallback: int = 0) -> int:
    """An int from whatever a model passed, or `fallback` when it is not one."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return fallback


def addresses_only(text: str) -> typing.Tuple[typing.List[str], str]:
    """The addresses in "a@x.com, b@y.com" and "", or [] and the sentence saying
    which name is not one: this device has no address book to look names up in."""
    wanted = [part.strip() for part in text.replace(";", ",").split(",") if part.strip()]
    for item in wanted:
        if "@" not in item:
            return [], f"I need an email address for {item}."
    return wanted, ""


class ProviderCore:
    """`backend` speaks one provider's API; `module` (gmail, outlook, todo, ...)
    names the write switch and the settings."""

    def __init__(self, backend: typing.Any, module: str) -> None:
        self.backend = backend
        self.module = module

    def _write_allowed(self) -> bool:
        return bool(Config.module_settings(self.module).get("allow_write", False))

    def _write_disabled_note(self, what: str) -> str:
        from helpers.core.settings import where

        return f"{what} is switched off. Turn on {where(f'modules.{self.module}.allow_write')} to allow it."

    def _names(self, account: str) -> typing.List[str]:
        """The named account, else every account of this provider. Raises when none is set up."""
        return Accounts.targets(self.backend.provider, account)

    def _account(self, account: str) -> str:
        """The named account, else this provider's default."""
        return Accounts.resolve(account or None, self.backend.provider)


def running_cores(modules: typing.Iterable[str]) -> list:
    """The cores of those modules that are switched on and running."""
    from helpers.core.registry import ServiceRegistry

    cores = []
    for module in modules:
        if not Config.is_module_enabled(module):
            continue
        service = ServiceRegistry.get_service_instance(module)
        if service is not None:
            cores.append(service.core)
    return cores
