"""PC controls: what a spoken level means, and the two switches that must not be
thrown from a phone. Nothing here touches the machine."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class TestLevels(unittest.TestCase):
    def test_what_people_say(self) -> None:
        from modules.pc import level_from

        for said, expected in (
            ("30", 30), ("30%", 30), ("up", 60), ("louder", 60), ("down", 40), ("+15", 65),
            ("-20", 30), ("max", 100), ("min", 0), (" 45 % ", 45),
        ):
            with self.subTest(said=said):
                self.assertEqual(level_from(said, 50, 10), expected)

    def test_the_level_stays_on_the_scale(self) -> None:
        from modules.pc import level_from

        self.assertEqual(level_from("+80", 50, 10), 100)
        self.assertEqual(level_from("-80", 50, 10), 0)
        self.assertEqual(level_from("250", 50, 10), 100)


class TestSwitches(unittest.TestCase):
    def test_on_and_off_in_the_ways_they_are_said(self) -> None:
        from modules.pc import _on_off

        self.assertIs(_on_off("on"), True)
        self.assertIs(_on_off("Enable"), True)
        self.assertIs(_on_off("off"), False)
        self.assertIsNone(_on_off(""))
        self.assertIsNone(_on_off("maybe"))

    def test_the_network_is_not_switched_off_from_a_chat(self) -> None:
        """Turning Wi-Fi off from a phone would cut the phone off."""
        from modules import pc

        with mock.patch("helpers.turn_context.user_present", return_value=True), \
                mock.patch("helpers.turn_context.at_machine", return_value=False), \
                mock.patch.object(pc.asyncio, "run") as run:
            self.assertIn("at this computer", pc._radio("wifi", "off"))
        run.assert_not_called()



class TestPanel(unittest.TestCase):
    def test_the_panel_reads_what_the_job_would_report(self) -> None:
        from modules import pc

        endpoint = mock.Mock()
        endpoint.GetMasterVolumeLevelScalar.return_value = 0.42
        endpoint.GetMute.return_value = 1
        with mock.patch.object(pc.sys, "platform", "win32"), \
                mock.patch.object(pc, "_endpoint", return_value=endpoint), \
                mock.patch.object(pc, "_focus_on", return_value=True), \
                mock.patch.object(pc, "_brightness_now", return_value=None):
            self.assertEqual(pc.snapshot(), {
                "volume": 42, "muted": True, "focus": True, "brightness": None, "error": None,
            })

    def test_a_pc_that_cannot_be_read_says_so_instead_of_failing(self) -> None:
        from modules import pc

        with mock.patch.object(pc.sys, "platform", "win32"), \
                mock.patch.object(pc, "_endpoint", side_effect=ImportError("pycaw")):
            self.assertIn("pycaw", pc.snapshot()["error"])
        with mock.patch.object(pc.sys, "platform", "linux"):
            self.assertIn("Windows", pc.snapshot()["error"])


if __name__ == "__main__":
    unittest.main()
