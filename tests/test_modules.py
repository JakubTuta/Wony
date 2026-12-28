"""Which modules exist, which are offered, and what doctor says about them."""
import os
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestModuleRetry(unittest.TestCase):
    def test_a_missing_pip_package_is_retryable(self) -> None:
        """A module unavailable for a missing package is retried, so `pip install` takes
        effect without a restart."""
        from helpers.core.registry import ModuleStatus, ServiceRegistry

        original_pending = dict(ServiceRegistry._reinit_pending)
        original_status = dict(ServiceRegistry._module_status)
        try:
            ServiceRegistry._reinit_pending["fake_mod"] = {"kind": "jobs", "items": []}
            ServiceRegistry._module_status["fake_mod"] = (
                ModuleStatus.UNAVAILABLE, "pip module not installed: nope"
            )
            self.assertIn("fake_mod", ServiceRegistry.get_retryable_modules())
        finally:
            ServiceRegistry._reinit_pending.clear()
            ServiceRegistry._reinit_pending.update(original_pending)
            ServiceRegistry._module_status.clear()
            ServiceRegistry._module_status.update(original_status)

    def test_requirement_check_drops_stale_import_caches(self) -> None:
        """A package installed into the running process must be found despite
        find_spec's directory cache."""
        import inspect

        from helpers.core import requirements

        self.assertIn("invalidate_caches", inspect.getsource(requirements.evaluate))


class TestModuleNameDrift(unittest.TestCase):

    def test_every_offered_or_used_module_is_real_and_listed(self) -> None:
        from helpers.core.config import ALWAYS_ON
        from helpers.core.settings import MODULES

        for name in {key for key, _, _, _ in MODULES} | set(ALWAYS_ON):
            with self.subTest(module=name):
                self.assertTrue(
                    os.path.exists(os.path.join(_REPO_ROOT, "modules", f"{name}.py")),
                    f"'{name}' is offered but has no modules/{name}.py.",
                )

        # Every module file needs an entry in settings.MODULES, or its jobs have no
        # badge in 'what can you do' and the web UI.
        import modules  # noqa: F401  (import triggers discover_services)
        from helpers.core.registry import ServiceRegistry

        known = {row[0] for row in MODULES} | set(ALWAYS_ON)

        used = {
            module for module in ServiceRegistry.get_job_modules().values()
            # MCP tools are namespaced per server, not per modules/ file.
            if module and not module.startswith("mcp:")
        }
        self.assertFalse(
            used - known,
            "Jobs name modules nothing offers: " + ", ".join(sorted(used - known)),
        )

    def test_always_on_modules_are_enabled_whatever_the_config_says(self) -> None:
        from helpers.core.config import ALWAYS_ON, Config

        Config.load(os.path.join(_REPO_ROOT, "config.example.yaml"))
        assert Config._settings is not None
        original = list(Config._settings.enabled_modules)
        try:
            Config._settings.enabled_modules = []
            for name in ALWAYS_ON:
                with self.subTest(module=name):
                    self.assertTrue(Config.is_module_enabled(name))
        finally:
            Config._settings.enabled_modules = original


class TestDoctorChecksOnlyWhatIsOn(unittest.TestCase):
    def test_a_feature_the_user_never_switched_on_is_not_reported_broken(self) -> None:
        """Doctor listed every module with a requirement, so a fresh install
        showed a wall of red crosses for features nobody had asked for."""
        from unittest import mock

        from helpers.core.requirements import Requirement
        from modules.doctor import _module_checks

        reqs = {"spotify": Requirement(pip_modules=["x"]), "weather": Requirement(pip_modules=["y"])}
        with mock.patch("helpers.core.registry.ServiceRegistry.get_module_requirements", return_value=reqs), \
                mock.patch("helpers.core.config.Config.is_module_enabled", side_effect=lambda n: n == "weather"), \
                mock.patch("helpers.core.config.Config.get", return_value=False):
            labels = [label for label, _ in _module_checks(voice_mode=True)]
        self.assertIn("weather", labels)
        self.assertNotIn("spotify", labels)
        self.assertNotIn("Wake word", labels)


class TestJobSummary(unittest.TestCase):
    def test_a_wrapped_docstring_is_cut_at_a_sentence_not_at_a_column(self) -> None:
        """Docstrings are wrapped by hand, so a job's summary is its first sentence, not
        its first line."""
        from helpers.core.registry import ServiceRegistry

        def job() -> None:
            """
            [SYSTEM CONTROL JOB] Lists what is running in the background or stops all of
            it. Not timers and reminders.
            """

        self.assertEqual(
            ServiceRegistry._extract_summary(job),
            "Lists what is running in the background or stops all of it.",
        )
