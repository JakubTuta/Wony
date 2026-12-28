"""Logs stay on disk indefinitely, so API keys and query-string tokens must never reach
them.
"""
import os
import unittest
from unittest import mock


class TestRedact(unittest.TestCase):
    def test_a_query_param_that_commonly_carries_a_key_is_redacted(self) -> None:
        from helpers.core.logger import _redact

        for param in ("appid", "key", "token"):
            with self.subTest(param=param):
                text = f"GET https://example.com/x?{param}=abc123&other=1 failed"
                self.assertNotIn("abc123", _redact(text))
                self.assertIn(f"{param}=[REDACTED]", _redact(text))

    def test_a_configured_secrets_live_value_is_redacted_wherever_it_appears(self) -> None:
        from helpers.core.logger import _redact

        with mock.patch("helpers.core.settings.secret_env_keys", return_value=["FAKE_API_KEY"]), \
                mock.patch.dict(os.environ, {"FAKE_API_KEY": "sk-super-secret-value"}):
            text = "request to provider failed: bearer sk-super-secret-value rejected"
            self.assertNotIn("sk-super-secret-value", _redact(text))

    def test_log_error_and_log_function_call_both_redact(self) -> None:
        from helpers.core.logger import Logger

        log = Logger()
        with mock.patch.object(log, "logger") as inner, \
                mock.patch.object(log, "_log_csv") as csv_log:
            log.log_error("fetch failed: https://x.example/?appid=abcd1234")
            logged = inner.error.call_args[0][0]
            self.assertNotIn("abcd1234", logged)

            log.log_function_call("get_weather", "", {"url": "https://x.example/?key=zzz999"})
            logged = inner.info.call_args[0][0]
            self.assertNotIn("zzz999", logged)
        self.assertTrue(csv_log.called)

    def test_a_secret_environment_value_is_redacted_wherever_it_appears(self) -> None:
        from helpers.core.logger import _redact

        with mock.patch.dict(os.environ, {"SOME_SERVICE_API_KEY": "sk-super-secret-value"}):
            text = "request to provider failed: bearer sk-super-secret-value rejected"
            self.assertNotIn("sk-super-secret-value", _redact(text))

    def test_an_ordinary_environment_value_is_left_alone(self) -> None:
        from helpers.core.logger import _redact

        with mock.patch.dict(os.environ, {"SOME_SERVICE_HOST": "homeassistant.local"}):
            self.assertEqual(_redact("calling homeassistant.local"), "calling homeassistant.local")


class TestLogRedaction(unittest.TestCase):
    def test_a_key_the_user_typed_is_not_written(self) -> None:
        from helpers.core.logger import logger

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
