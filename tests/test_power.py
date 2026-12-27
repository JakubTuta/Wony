"""Shutting down waits in Wony, so Windows is never told to force apps closed."""
import os
import sys
import unittest
from unittest import mock
from tests import pc_only

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@unittest.skipUnless(sys.platform == "win32", "power control is Windows only")
class TestShutdown(unittest.TestCase):
    def setUp(self) -> None:
        from modules import basics

        self.basics = basics
        self.addCleanup(basics._cancel_shutdown)

    def test_no_delay_is_handed_to_windows_and_nothing_is_forced(self) -> None:
        done = mock.Mock(returncode=0)
        with mock.patch.object(self.basics.subprocess, "run", return_value=done) as run:
            self.basics._shutdown_now("/s")
        self.assertEqual(run.call_args.args[0], ["shutdown", "/s", "/t", "0"])

    @pc_only
    def test_it_can_be_called_off_while_counting_down(self) -> None:
        with mock.patch.object(self.basics, "_shutdown_now") as now:
            self.assertIn("seconds", self.basics.power("restart"))
            self.assertEqual(self.basics.power("cancel"), "Cancelled.")
            self.assertEqual(
                self.basics.power("cancel"), "Nothing is waiting to shut down or restart.")
        now.assert_not_called()


if __name__ == "__main__":
    unittest.main()
