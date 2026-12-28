"""Kiosk home-screen tile storage."""
import unittest


class TestKioskTileStorage(unittest.TestCase):
    """Tiles live in the kiosk's own kv row, not config.yaml — arranged by
    touch, so a hand-crafted request is the only thing that could smuggle
    arbitrary text into it."""

    def setUp(self) -> None:
        from helpers.memory.memory_db import set_kv
        from helpers.panel import kiosk

        self.kiosk = kiosk
        set_kv(kiosk._TILES_KV_KEY, "")

    def test_nothing_saved_yet_reads_as_none(self) -> None:
        """None (not an empty list) is what tells the UI to show its starter
        layout instead of a blank grid."""
        self.assertIsNone(self.kiosk.load_tiles())

    def test_saved_tiles_come_back(self) -> None:
        ids = ["routine:briefing", "device:light.lamp", "timer:10", "music", "sleep"]
        self.kiosk.save_tiles(ids)
        self.assertEqual(self.kiosk.load_tiles(), ids)

        self.kiosk.save_tiles(["watch:event_soon", "watch:new_email"])
        self.assertEqual(self.kiosk.load_tiles(), ["watch:event_soon", "watch:new_email"])

        self.kiosk.save_tiles(["music", "sleep"])
        self.assertEqual(self.kiosk.load_tiles(), ["music", "sleep"])

    def test_unknown_kinds_and_too_many_tiles_are_refused(self) -> None:
        with self.assertRaises(ValueError):
            self.kiosk.save_tiles(["chat:hello"])

        with self.assertRaises(ValueError):
            self.kiosk.save_tiles([f"device:light.l{i}" for i in range(33)])
