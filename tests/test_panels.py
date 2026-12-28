"""The panels: what a screen reads and runs without asking the model."""
import os
import threading
import unittest

from helpers.core import edition

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestPanels(unittest.TestCase):

    def test_every_panel_loader_resolves(self) -> None:
        """A panel whose snapshot was renamed fails only when clicked, which is
        exactly where nobody is looking for it."""
        import inspect

        from helpers.web.panels import _PANELS

        # What each panel actually calls. Checked against the module rather
        # than the registry, which is only populated once modules have loaded.
        free_functions = {
            "home_assistant": "snapshot",
            "notes": "snapshot",
            "routines": "snapshot",
            "pc": "snapshot",
        }
        methods = {
            "spotify": "playback_snapshot",
            "accounts": "accounts_snapshot",
            "scheduler": "reminders_snapshot",
        }
        # Panels that read every provider of a kind call a function in its core.
        core_functions = {
            "weather": ("helpers.info.weather", "snapshot"),
            "forecast": ("helpers.info.weather", "forecast"),
            "inbox": ("helpers.providers.mail_core", "inbox_all"),
            "agenda": ("helpers.providers.calendar_core", "agenda_all"),
            "tasks": ("helpers.providers.tasks_core", "tasks_all"),
            "watches": ("helpers.automation.watches", "all_watches"),
            "facts": ("helpers.memory.memory_db", "all_facts_with_source"),
        }

        checked = 0
        for key, spec in _PANELS.items():
            module_name = spec.modules[0]
            if key in core_functions:
                path, name = core_functions[key]
                with self.subTest(panel=key):
                    self.assertTrue(
                        callable(getattr(__import__(path, fromlist=["*"]), name, None)),
                        f"panel '{key}' calls {path}.{name}(), which is gone.",
                    )
                checked += 1
                continue
            try:
                module = __import__(f"modules.{module_name}", fromlist=["*"])
            except Exception:
                continue  # optional dependency missing; same as CI
            with self.subTest(panel=key):
                if module_name in free_functions:
                    name = free_functions[module_name]
                    self.assertTrue(
                        callable(getattr(module, name, None)),
                        f"panel '{key}' calls {module_name}.{name}(), which is gone.",
                    )
                else:
                    name = methods[module_name]
                    owners = [
                        cls
                        for _, cls in inspect.getmembers(module, inspect.isclass)
                        if cls.__module__ == module.__name__ and hasattr(cls, name)
                    ]
                    self.assertTrue(
                        owners,
                        f"panel '{key}' calls {module_name}.{name}(), "
                        "which no class in that module defines.",
                    )
            checked += 1

        self.assertGreater(checked, 0, "No panels could be checked at all.")

    def test_a_loaders_keyerror_is_not_mistaken_for_an_unknown_panel(self) -> None:
        """A panel that does not exist is a 404. A KeyError from inside a loader must
        not be reported as one."""
        def explode() -> dict:
            raise KeyError("main")

        from helpers.core.config import Config
        from helpers.web import panels

        Config.load(os.path.join(_REPO_ROOT, "config.example.yaml"))
        assert Config._settings is not None
        original_modules = list(Config._settings.enabled_modules)
        # _Panel is a NamedTuple, so the entry is replaced rather than patched.
        original_panel = panels._PANELS["weather"]
        try:
            Config._settings.enabled_modules = ["weather"]
            panels._PANELS["weather"] = original_panel._replace(load=explode)
            with self.assertRaises(RuntimeError):
                panels.panel("weather")

            # And a genuinely unknown key still raises KeyError.
            with self.assertRaises(KeyError):
                panels.panel("nonsense")
        finally:
            panels._PANELS["weather"] = original_panel
            Config._settings.enabled_modules = original_modules

    def test_available_follows_enabled_modules(self) -> None:
        """The tile row is built from this; a panel for a module that is off is
        a button that only ever 503s."""
        from helpers.core.config import Config
        from helpers.web.panels import available

        Config.load(os.path.join(_REPO_ROOT, "config.example.yaml"))
        assert Config._settings is not None
        original = list(Config._settings.enabled_modules)
        try:
            Config._settings.enabled_modules = ["spotify"]
            keys = [p["key"] for p in available()]
            library = ["music_library"] if edition.is_panel() else []
            self.assertEqual(keys, ["weather", "forecast", "music", "music_devices", *library, "accounts", "watches", "facts"])

            # Weather comes with the always-on basics, so it stays.
            Config._settings.enabled_modules = []
            self.assertEqual(
                [p["key"] for p in available()], ["weather", "forecast", "accounts", "watches", "facts"])
        finally:
            Config._settings.enabled_modules = original


class TestKioskManifests(unittest.TestCase):
    def test_panels_name_the_module_that_gates_them(self) -> None:
        """A panel gated on the wrong module either 503s while its module is
        on, or runs while its module is off."""
        from helpers.web.panels import _PANELS

        for key, spec in _PANELS.items():
            with self.subTest(panel=key):
                self.assertTrue(spec.modules)
                # modules/<name>.py is the whole contract for a module name.
                for module in spec.modules:
                    self.assertTrue(
                        os.path.exists(os.path.join(_REPO_ROOT, "modules", f"{module}.py")),
                        f"panel '{key}' is gated on module '{module}', which has no modules/ file.",
                    )


class TestKioskJobsShareTheAgentLock(unittest.TestCase):
    """A tile runs a job on the request thread. Both of these fail silently:
    the flag one makes a running turn narrate every tool call, and the idle one
    only shows up as a screen that stopped refreshing."""

    def test_a_tile_waits_for_a_turn_in_progress(self) -> None:
        from helpers.core.decorators import agent_lock
        from helpers.core.registry import ServiceRegistry
        from helpers.panel import kiosk

        started = threading.Event()
        ServiceRegistry._jobs["_probe"] = lambda: started.set() or "done"
        try:
            with agent_lock:
                worker = threading.Thread(
                    target=lambda: kiosk._run_job("_probe", {}, source="test")
                )
                worker.start()
                # The lock is held here, so the job must not have run yet.
                self.assertFalse(started.wait(0.3))
            worker.join(timeout=5)
            self.assertTrue(started.is_set())
        finally:
            ServiceRegistry._jobs.pop("_probe", None)

    def test_the_idle_screen_gives_up_instead_of_queueing(self) -> None:
        from helpers.core.decorators import agent_lock
        from helpers.core.registry import ServiceRegistry
        from helpers.panel import kiosk

        ServiceRegistry._jobs["_probe"] = lambda: "done"
        try:
            with agent_lock:
                result = kiosk._run_job("_probe", {}, source="ambient:x", wait=False)
            self.assertFalse(result.ok)
            self.assertEqual(result.text, "")
        finally:
            ServiceRegistry._jobs.pop("_probe", None)
