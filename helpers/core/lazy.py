"""Libraries imported on first use.

Wony talks to one AI service, and each library costs tens of megabytes to load,
so naming one must not load it.
"""
import importlib
import sys
import typing


class LazyModule:
    """Stands for a module, and imports it the first time something is asked of it."""

    def __init__(self, name: str) -> None:
        self.__dict__["_name"] = name

    def __getattr__(self, attribute: str) -> typing.Any:
        return getattr(importlib.import_module(self._name), attribute)


def is_instance(value: typing.Any, module: str, name: str) -> bool:
    """isinstance(value, module.name) without importing the module: nothing is an
    instance of a class that was never loaded."""
    loaded = sys.modules.get(module)
    return loaded is not None and isinstance(value, getattr(loaded, name))
