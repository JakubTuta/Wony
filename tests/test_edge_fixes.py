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


class TestPause(unittest.TestCase):
    def test_the_health_watcher_stops_and_comes_back(self) -> None:
        from helpers import health_watcher
        from helpers.assistant_controller import AssistantController

        controller = AssistantController(mock.Mock(), mock.Mock())
        with mock.patch("helpers.jobs.BackgroundJobs.suspend_all"), \
                mock.patch("helpers.jobs.BackgroundJobs.resume_suspended"):
            controller.start()
            self.assertFalse(health_watcher._stop_event.is_set())
            controller.stop()
            self.assertTrue(health_watcher._stop_event.is_set())
        self.assertFalse(health_watcher._thread.is_alive())


class TestMemoryModelUnloads(unittest.TestCase):
    def test_it_goes_when_idle_and_loads_again_when_asked(self) -> None:
        import time

        from helpers import semantic

        engine = mock.Mock()
        with mock.patch.object(semantic, "_engine", engine), \
                mock.patch.object(semantic, "_last_used", time.monotonic()):
            semantic.unload_if_idle(60)
            self.assertIs(semantic._engine, engine)
            semantic._last_used -= 120
            semantic.unload_if_idle(60)
            self.assertIsNone(semantic._engine)

            with mock.patch.object(semantic, "is_available", return_value=True), \
                    mock.patch.object(semantic, "_get_engine", side_effect=lambda: None) as load:
                for _ in range(2):
                    semantic.warm()
                    deadline = time.monotonic() + 5
                    while semantic._warming.locked() and time.monotonic() < deadline:
                        time.sleep(0.01)
                self.assertEqual(load.call_count, 2)

    def test_the_minute_loop_asks_for_it_back(self) -> None:
        from helpers import bootstrap, semantic

        with mock.patch.object(semantic, "unload_if_idle") as unload:
            bootstrap._unload_idle_models(15 * 60)
        unload.assert_called_once_with(15 * 60)


class TestScreenText(unittest.TestCase):
    """Windows reads a whole row as one line; buttons on it must stay apart."""

    def test_a_row_of_buttons_is_read_as_separate_buttons(self) -> None:
        try:
            from helpers import screenReader

            screenReader._windows_engine()
        except ImportError:
            self.skipTest("Windows text recognition is not available here")
        from PIL import Image, ImageDraw, ImageFont
        import numpy as np

        image = Image.new("RGB", (900, 120), (255, 255, 255))
        draw = ImageDraw.Draw(image)
        font = ImageFont.truetype("segoeui.ttf", 16)
        for x, label in ((40, "Accept all cookies"), (320, "Cancel"), (500, "Settings")):
            draw.text((x, 40), label, font=font, fill=(0, 0, 0))

        matches = screenReader.ScreenReader.find_text_matches(np.asarray(image), "Cancel")

        self.assertEqual([m["caption"] for m in matches], ["Cancel"])
        # Where it is on the screenshot, not on the enlarged copy that was read.
        left, top = matches[0]["box"]["top_left"]
        self.assertTrue(310 <= left <= 340 and 35 <= top <= 55, (left, top))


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


class TestOldDataAndLogs(unittest.TestCase):
    def setUp(self) -> None:
        import tempfile

        from helpers import memory_db

        self.db = memory_db
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for patch in (mock.patch.object(memory_db, "_DB_FILE", os.path.join(folder.name, "t.db")),
                      mock.patch.object(memory_db, "_conn", None)):
            patch.start()
            self.addCleanup(patch.stop)
        # Before the folder goes: an open database cannot be deleted on Windows.
        self.addCleanup(memory_db.close)

    def test_old_notices_and_tool_results_go_and_the_words_stay(self) -> None:
        conn = self.db._get_conn()
        old = self.db.insert_turn("what is in my inbox", "Two emails.", calls=[{"name": "find_emails"}])
        new = self.db.insert_turn("and today", "One.", calls=[{"name": "find_emails"}])
        conn.execute("UPDATE turns SET ts = '2020-01-01T00:00:00' WHERE id = ?", (old,))
        conn.execute("INSERT INTO notifications (ts, text) VALUES ('2020-01-01T00:00:00', 'old')")
        self.db.insert_notification("new")

        self.db.prune_old(90)

        rows = {r["id"]: r for r in conn.execute("SELECT * FROM turns")}
        self.assertEqual((rows[old]["user_text"], rows[old]["calls"]), ("what is in my inbox", None))
        self.assertIsNotNone(rows[new]["calls"])
        self.assertEqual([n["text"] for n in self.db.all_notifications()], ["new"])
        self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0], "wal")

    def test_what_is_wiped_does_not_linger_in_the_side_log(self) -> None:
        self.db.insert_turn("my secret is zanzibar", "Noted.")
        self.db.wipe_all()

        left = b""
        for name in (self.db._DB_FILE, self.db._DB_FILE + "-wal"):
            if os.path.exists(name):
                with open(name, "rb") as handle:
                    left += handle.read()
        self.assertNotIn(b"zanzibar", left)

    def test_a_search_still_says_what_it_found(self) -> None:
        import numpy as np

        from helpers import semantic

        for key, vector in (("near", [1.0, 0.0]), ("far", [0.0, 1.0])):
            self.db.upsert_embedding("fact", None, key, f"about {key}", semantic._pack(vector))
        with mock.patch.object(semantic, "embed", return_value=list(np.float32([1.0, 0.1]))):
            found = semantic.retrieve("x", k=1)
        self.assertEqual([(h["ref_key"], h["text"]) for h in found], [("near", "about near")])

    def test_the_side_files_are_as_private_as_the_database(self) -> None:
        from helpers.paths import repo_path
        from modules.desktop import _is_wony_secret

        for name in ("wony.db", "wony.db-wal", "wony.db-shm"):
            self.assertTrue(_is_wony_secret(repo_path(name)), name)

    def test_logs_start_afresh_on_a_new_day(self) -> None:
        import datetime
        import pathlib
        import tempfile

        from helpers.logger import logger

        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(logger, "get_logs_directory", return_value=pathlib.Path(folder)):
            today = logger._day
            logger.roll_over()
            self.assertEqual(os.listdir(folder), [])
            logger._day = today - datetime.timedelta(days=1)
            logger.roll_over()
            self.assertEqual(len(os.listdir(folder)), 2)
            self.assertEqual(logger._day, today)
            for log in (logger.logger, logger.csv_logger):
                for handler in list(log.handlers):
                    log.removeHandler(handler)
                    handler.close()
        logger._setup_logging()


if __name__ == "__main__":
    unittest.main()
