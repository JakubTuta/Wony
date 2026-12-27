"""Ollama runs on this Pi or on another machine, and setup and the doctor have to
tell the two apart: a server that is down looks like the AI failing every time.

Run directly: python tests/test_ollama.py
"""
import importlib.util
import os
import sys
import unittest
from unittest import mock

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _REPO_ROOT)

from helpers import edition  # noqa: E402


def _load_setup():
    spec = importlib.util.spec_from_file_location("setup_under_test", os.path.join(_REPO_ROOT, "setup.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestSetupAddress(unittest.TestCase):
    def setUp(self) -> None:
        self.setup = _load_setup()

    def test_nothing_typed_means_this_device(self) -> None:
        self.assertEqual(self.setup._ollama_url(""), "http://127.0.0.1:11434")

    def test_a_bare_address_gets_ollamas_port_and_a_scheme(self) -> None:
        self.assertEqual(self.setup._ollama_url("192.168.1.20"), "http://192.168.1.20:11434")
        self.assertEqual(self.setup._ollama_url("[::1]"), "http://[::1]:11434")

    def test_a_port_or_scheme_that_was_typed_is_kept(self) -> None:
        self.assertEqual(self.setup._ollama_url("pi.local:9000"), "http://pi.local:9000")
        # With a scheme and no port the Ollama client uses the scheme's own port.
        self.assertEqual(self.setup._ollama_url("https://ollama.example/"), "https://ollama.example")


@unittest.skipUnless(edition.is_panel(), "only the panel asks where Ollama runs")
class TestPanelSetup(unittest.TestCase):
    def setUp(self) -> None:
        self.setup = _load_setup()

    def _run(self, address, models, chosen="llama3.2:3b"):
        env_written, config_written, pending = {}, {}, []
        with mock.patch.object(self.setup, "ask", side_effect=lambda q, d="": address if "Where" in q else chosen), \
                mock.patch.object(self.setup, "choose", return_value=chosen), \
                mock.patch.object(self.setup, "_ollama_models", return_value=models) as asked, \
                mock.patch.object(self.setup, "env_set", side_effect=env_written.update), \
                mock.patch.object(self.setup, "write_config", side_effect=config_written.update), \
                mock.patch.object(self.setup, "config_value", return_value="llama3.1"), \
                mock.patch.object(self.setup, "warn"), mock.patch.object(self.setup, "note"), \
                mock.patch.object(self.setup, "ok"):
            self.setup._setup_ollama({}, pending)
        return asked.call_args.args[0], env_written, config_written, pending

    def test_a_server_on_the_network_is_asked_there_and_remembered(self) -> None:
        url, env, config, pending = self._run("192.168.1.20", ["llama3.2:3b"])
        self.assertEqual(url, "http://192.168.1.20:11434")
        self.assertEqual(env, {"OLLAMA_HOST": "192.168.1.20"})
        self.assertEqual(config, {"ai.provider": "ollama", "ai.ollama_model": "llama3.2:3b"})
        self.assertEqual(pending, [])

    def test_ollama_on_this_pi_that_is_not_installed_says_how(self) -> None:
        url, env, config, pending = self._run("", None)
        self.assertEqual(url, "http://127.0.0.1:11434")
        self.assertEqual(env, {"OLLAMA_HOST": ""})
        self.assertIn("not running", pending[0])

    def test_a_server_with_no_model_says_to_pull_one(self) -> None:
        _, _, _, pending = self._run("", [])
        self.assertIn("ollama pull", pending[0])


class TestDoctor(unittest.TestCase):
    def _line(self, provider, listed=None, error=None, context=131072):
        from helpers.config import Config
        from modules import doctor

        values = {"ai.provider": provider, "ai.ollama_model": "llama3.2"}
        client = mock.Mock()
        if error:
            client.list.side_effect = error
        else:
            client.list.return_value = mock.Mock(models=[mock.Mock(model=name) for name in listed])
        client.show.return_value = mock.Mock(modelinfo={"llama.context_length": context})
        with mock.patch.object(Config, "get", side_effect=lambda key, default=None: values.get(key, default)), \
                mock.patch("ollama.Client", return_value=client):
            return doctor._ollama_line()

    def test_it_says_nothing_unless_ollama_is_chosen(self) -> None:
        self.assertEqual(self._line("anthropic", []), "")

    def test_a_server_that_is_down_is_named_as_the_problem(self) -> None:
        self.assertIn("not answering", self._line("ollama", error=ConnectionError("refused")))

    def test_a_missing_model_says_what_to_pull(self) -> None:
        self.assertIn("ollama pull llama3.2", self._line("ollama", ["mistral:latest"]))

    def test_a_model_too_small_for_the_prompt_is_named(self) -> None:
        self.assertIn("holds only 4096", self._line("ollama", ["llama3.2:latest"], context=4096))

    def test_latest_is_the_same_model_as_the_bare_name(self) -> None:
        self.assertIn("✓", self._line("ollama", ["llama3.2:latest"]))


if __name__ == "__main__":
    sys.exit(0 if unittest.main(exit=False).result.wasSuccessful() else 1)
