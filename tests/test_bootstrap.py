"""Starting up: without an AI key, and without loading what is not used."""
import os
import sys
import unittest

from tests import panel_only

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestNoAiKeyStartup(unittest.TestCase):
    """With no AI key Wony still starts, so the Settings page where the key goes is
    reachable, and a turn answers with something the person can act on."""

    def test_get_ai_client_picks_up_a_key_added_after_the_first_failed_attempt(self) -> None:
        from unittest import mock

        from helpers.system.bootstrap import get_ai_client

        fake_client = object()
        attempts = iter([None, mock.Mock(client=fake_client)])
        with mock.patch("helpers.core.registry.ServiceRegistry.get_service_instance", side_effect=lambda name: next(attempts)), \
                mock.patch("helpers.core.registry.ServiceRegistry.reinitialize_module"):
            self.assertIs(get_ai_client(), fake_client)

    def test_the_employer_builds_without_an_ai_key(self) -> None:
        """The Employer, built last, must not construct an AI client of its own."""
        from unittest import mock

        from modules.employer import Employer

        with mock.patch("helpers.ai.model.get_model", return_value=None):
            Employer()

    def test_a_missing_ai_service_reads_as_a_setup_nudge_not_an_error(self) -> None:
        from helpers.ai.turn import describe_failure
        from helpers.system.bootstrap import BootstrapError

        message = describe_failure(BootstrapError("No AI service is set up yet."))
        self.assertNotIn("Something went wrong", message)
        self.assertIn("No AI service is set up yet.", message)

    @panel_only
    def test_get_ai_client_retries_before_giving_up(self) -> None:
        from unittest import mock

        from helpers.system.bootstrap import get_ai_client

        with mock.patch("helpers.core.registry.ServiceRegistry.get_service_instance", return_value=None), \
                mock.patch("helpers.core.registry.ServiceRegistry.reinitialize_module") as retry, \
                mock.patch("dotenv.load_dotenv") as reload_env:
            with self.assertRaises(Exception) as ctx:
                get_ai_client()
            retry.assert_called_once_with("ai")
            reload_env.assert_called_once_with(override=True)
        self.assertIn("setup configure", str(ctx.exception))

    def test_the_screen_is_told_once_not_on_every_restart(self) -> None:
        from unittest import mock

        from helpers.system import bootstrap

        with mock.patch("helpers.memory.memory_db.all_notifications", return_value=[]), \
                mock.patch("helpers.automation.notify.notify") as notify:
            bootstrap._announce_missing_ai()
        notify.assert_called_once()
        self.assertEqual(notify.call_args.args[0], bootstrap.NO_AI_MESSAGE)

        unread = [{"text": bootstrap.NO_AI_MESSAGE}]
        with mock.patch("helpers.memory.memory_db.all_notifications", return_value=unread), \
                mock.patch("helpers.automation.notify.notify") as notify:
            bootstrap._announce_missing_ai()
        notify.assert_not_called()


class TestOnlyTheChosenServiceLoads(unittest.TestCase):
    def test_starting_up_imports_no_ai_library(self) -> None:
        import subprocess

        code = (
            "import sys\n"
            "from helpers.core.config import Config\n"
            "Config.load('config.example.yaml')\n"
            "import modules, helpers.ai.agent, helpers.ai.turn, helpers.web.web_app\n"
            "print([m for m in ('anthropic', 'google.genai', 'ollama') if m in sys.modules])\n"
        )
        done = subprocess.run([sys.executable, "-c", code], cwd=_REPO_ROOT, capture_output=True,
                              text=True, timeout=90, stdin=subprocess.DEVNULL)
        self.assertEqual(done.stdout.strip().splitlines()[-1:], ["[]"], done.stderr[-2000:])
