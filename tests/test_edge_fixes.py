"""Small things that went wrong at the edges: a stop pressed early, a job name
typed bare, a button sending a made-up action, a key typed into the chat.

Run directly: python tests/test_edge_fixes.py
"""
import os
import sys
import threading
import time
import unittest
from unittest import mock

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _REPO_ROOT)


class TestStopWhileQueued(unittest.TestCase):
    def test_a_turn_waiting_for_another_is_stopped_too(self) -> None:
        from helpers import events
        from helpers.decorators import agent_lock
        from helpers.turn import run_turn

        results = []
        with mock.patch("helpers.agent.run_agent") as model:
            with agent_lock:
                waiting = threading.Thread(target=lambda: results.append(run_turn("hello")))
                waiting.start()
                time.sleep(0.5)
                events.request_cancel()
            waiting.join(10)
        events.clear_cancel()

        self.assertEqual(results[0].text, "Stopped.")
        model.assert_not_called()


class TestBareJobName(unittest.TestCase):
    def test_a_job_that_needs_arguments_goes_to_the_model(self) -> None:
        from modules.employer import Employer

        def add_reminder(message: str, when: str) -> str:
            return ""

        def get_datetime(zone: str = "") -> str:
            return ""

        fake = mock.Mock(available_functions=[add_reminder, get_datetime])
        check = Employer._check_if_user_input_is_command
        self.assertIsNone(check(fake, "add reminder"))
        self.assertIs(check(fake, "get datetime"), get_datetime)


class TestInvokeChecksArguments(unittest.TestCase):
    def test_an_action_that_does_not_exist_is_refused(self) -> None:
        from tests.test_api_contract import _load_app

        client = _load_app()
        answer = client.post(
            "/api/invoke", json={"name": "background_jobs", "args": {"action": "explode"}}
        ).json()
        self.assertFalse(answer["ok"])
        self.assertIn("must be one of", answer["error"])


class TestLogRedaction(unittest.TestCase):
    def test_a_key_the_user_typed_is_not_written(self) -> None:
        from helpers.logger import logger

        secret = "sk-ant-test-0123456789"
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": secret}), \
                mock.patch.object(logger.logger, "info") as line, \
                mock.patch.object(logger.csv_logger, "handle") as row:
            logger.log_user_input(f"my key is {secret}")
            logger.log_function_response("web_search", f"found {secret}", f"search {secret}")
        written = [c.args[0] for c in line.call_args_list]
        for call in row.call_args_list:
            written += [call.args[0].user_input, call.args[0].function_response]
        self.assertTrue(written)
        self.assertNotIn(secret, " ".join(written))


class TestOnlyTheChosenServiceLoads(unittest.TestCase):
    def test_starting_up_imports_no_ai_library(self) -> None:
        import subprocess

        code = (
            "import sys\n"
            "from helpers.config import Config\n"
            "Config.load('config.example.yaml')\n"
            "import modules, helpers.agent, helpers.turn, helpers.web_app\n"
            "print([m for m in ('anthropic', 'google.genai', 'ollama') if m in sys.modules])\n"
        )
        done = subprocess.run([sys.executable, "-c", code], cwd=_REPO_ROOT, capture_output=True,
                              text=True, timeout=90, stdin=subprocess.DEVNULL)
        self.assertEqual(done.stdout.strip().splitlines()[-1:], ["[]"], done.stderr[-2000:])


class TestKeptConnections(unittest.TestCase):
    def test_one_session_per_thread_that_keeps_no_cookies(self) -> None:
        import threading

        import requests

        from helpers import net

        mine = net._session()
        theirs: list = []
        worker = threading.Thread(target=lambda: theirs.append(net._session()))
        worker.start()
        worker.join()
        self.assertIs(net._session(), mine)
        self.assertIsNot(theirs[0], mine)

        cookie = requests.cookies.create_cookie("tracker", "1", domain="example.com")
        request = requests.Request("GET", "https://example.com/").prepare()
        self.assertFalse(mine.cookies.get_policy().set_ok(cookie, requests.cookies.MockRequest(request)))

        net._local.used -= net._IDLE_SECONDS + 1
        self.assertIsNot(net._session(), mine)


if __name__ == "__main__":
    unittest.main()
