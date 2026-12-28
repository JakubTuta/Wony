"""Every module that can change something has its own switch, off by default,
and every provider module of a kind has one: a new provider added without its
gate would write unasked, and test_config_keys cannot see keys built from a
module name.
"""
import os
import unittest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestWriteGates(unittest.TestCase):
    def _modules(self):
        from helpers.providers import calendar_core, files_core, mail_core, tasks_core

        return mail_core.MODULES + calendar_core.MODULES + tasks_core.MODULES + files_core.MODULES

    def test_every_provider_module_has_a_switch_that_ships_off(self) -> None:
        from helpers.core.config import ModulesSettings

        for module in self._modules():
            with self.subTest(module=module):
                settings = getattr(ModulesSettings(), module)
                self.assertIs(settings.allow_write, False)

    def test_every_switch_is_on_the_settings_page_for_its_module(self) -> None:
        from helpers.core import settings

        fields = {f.key: f for _, section in settings._FIELDS for f in section}
        for module in self._modules():
            with self.subTest(module=module):
                field = fields[f"modules.{module}.allow_write"]
                self.assertEqual(field.kind, "toggle")
                self.assertEqual(field.module, module)

    def test_every_provider_module_is_listed_as_a_module_with_a_file(self) -> None:
        from helpers.core import settings

        offered = {key for key, _, _, _ in settings.MODULES}
        for module in self._modules():
            with self.subTest(module=module):
                self.assertIn(module, offered)
                self.assertTrue(os.path.exists(os.path.join(_REPO_ROOT, "modules", f"{module}.py")))

    def test_each_microsoft_switch_decides_what_microsoft_is_asked_for(self) -> None:
        from helpers.providers import microsoft_auth

        for module, (_, extra, switch) in microsoft_auth._MODULE_SCOPES.items():
            with self.subTest(module=module):
                self.assertEqual(switch, f"modules.{module}.allow_write")
                self.assertTrue(extra)


class TestGmailWriteGate(unittest.TestCase):
    def test_every_mailbox_write_checks_the_gate(self) -> None:
        """Every change of mail state, marking read and deleting a draft included,
        passes modules.gmail.allow_write."""
        import inspect

        from helpers.providers.mail_core import MailCore

        # Every provider's mail jobs run through this one core. Sending (a new
        # message, a reply, a forward) all end in _deliver.
        for name in ("modify", "_deliver", "drafts"):
            with self.subTest(job=name):
                source = inspect.getsource(getattr(MailCore, name))
                self.assertIn("_write_allowed", source)
        for name in ("send", "_reply", "_forward"):
            with self.subTest(sends_through_deliver=name):
                self.assertIn("_deliver", inspect.getsource(getattr(MailCore, name)))
