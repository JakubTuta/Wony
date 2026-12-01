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

    def test_nonsense_is_not_a_level(self) -> None:
        from modules.pc import level_from

        self.assertIsNone(level_from("a bit", 50, 10))
        self.assertIsNone(level_from("", 50, 10))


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

    def test_a_radio_needs_to_be_told_on_or_off(self) -> None:
        from modules import pc

        self.assertEqual(pc._radio("bluetooth", ""), "Should bluetooth be on or off?")


if __name__ == "__main__":
    unittest.main()
