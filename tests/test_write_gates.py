"""Every module that can change something has its own switch, off by default,
and every provider module of a kind has one: a new provider added without its
gate would write unasked, and test_config_keys cannot see keys built from a
module name.

Run directly: python tests/test_write_gates.py
"""
import os
import sys
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _REPO_ROOT)


class TestWriteGates(unittest.TestCase):
    def _modules(self):
        from helpers import calendar_core, files_core, mail_core, tasks_core

        return mail_core.MODULES + calendar_core.MODULES + tasks_core.MODULES + files_core.MODULES

    def test_every_provider_module_has_a_switch_that_ships_off(self) -> None:
        from helpers.config import ModulesSettings

        for module in self._modules():
            with self.subTest(module=module):
                settings = getattr(ModulesSettings(), module)
                self.assertIs(settings.allow_write, False)

    def test_every_switch_is_on_the_settings_page_for_its_module(self) -> None:
        from helpers import settings

        fields = {f.key: f for _, section in settings._FIELDS for f in section}
        for module in self._modules():
            with self.subTest(module=module):
                field = fields[f"modules.{module}.allow_write"]
                self.assertEqual(field.kind, "toggle")
                self.assertIn(module, field.module if isinstance(field.module, tuple) else (field.module,))

    def test_every_provider_module_is_listed_as_a_module_with_a_file(self) -> None:
        from helpers import settings

        offered = {key for key, _, _ in settings.MODULES}
        for module in self._modules():
            with self.subTest(module=module):
                self.assertIn(module, offered)
                self.assertTrue(os.path.exists(os.path.join(_REPO_ROOT, "modules", f"{module}.py")))

    def test_each_microsoft_switch_decides_what_microsoft_is_asked_for(self) -> None:
        from helpers import microsoft_auth

        for module, (_, extra, switch) in microsoft_auth._MODULE_SCOPES.items():
            with self.subTest(module=module):
                self.assertEqual(switch, f"modules.{module}.allow_write")
                self.assertTrue(extra)


if __name__ == "__main__":
    sys.exit(0 if unittest.main(exit=False).result.wasSuccessful() else 1)
