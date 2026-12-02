"""A crash while the tray starts must reach the user: Wony.bat has no console."""
import os
import tempfile
import unittest
from unittest import mock

import tray_app


class TestStartupCrash(unittest.TestCase):
    def test_a_crash_is_shown_and_written_down_not_swallowed(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            log = os.path.join(folder, "logs", "startup_error.txt")
            with (
                mock.patch.object(tray_app, "_run_tray", side_effect=ValueError("bad config line 3")),
                mock.patch.object(tray_app, "_message_box") as box,
                mock.patch("helpers.paths.repo_path", return_value=log),
            ):
                with self.assertRaises(ValueError):
                    tray_app.run_tray()

            shown = box.call_args.args[1]
            self.assertIn("bad config line 3", shown)
            self.assertIn(log, shown)
            self.assertTrue(box.call_args.kwargs["error"])
            with open(log, encoding="utf-8") as fh:
                self.assertIn("ValueError", fh.read())


if __name__ == "__main__":
    unittest.main()
