"""A date the calendar cannot read is refused, never taken as today, and times are read
in their common spellings.
"""
import unittest
from datetime import datetime
from unittest import mock

# A Wednesday, so "friday" and "next monday" both have one obvious answer.
_NOW = datetime(2026, 9, 30, 10, 0).astimezone()


class TestCalendarDates(unittest.TestCase):
    def setUp(self) -> None:
        from helpers.providers import calendar_core

        self.cal = calendar_core
        for target in ("helpers.core.timeutil.now_local", "helpers.providers.calendar_core.now_local"):
            patcher = mock.patch(target, return_value=_NOW)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_weekdays_land_on_the_right_day(self) -> None:
        self.assertEqual(self.cal.parse_date("friday").date().isoformat(), "2026-10-02")
        self.assertEqual(self.cal.parse_date("next monday").date().isoformat(), "2026-10-05")
        self.assertEqual(self.cal.parse_date("tomorrow").date().isoformat(), "2026-10-01")
        self.assertEqual(self.cal.parse_date("2026-12-24").date().isoformat(), "2026-12-24")
        self.assertEqual(self.cal.parse_date("").date().isoformat(), "2026-09-30")

    def test_unreadable_dates_are_refused_not_turned_into_today(self) -> None:
        with self.assertRaises(ValueError):
            self.cal.parse_date("the day after the meeting with bob")

    def test_times_in_common_spellings(self) -> None:
        base = self.cal.parse_date("friday")
        for spoken, expected in (("14.30", "14:30"), ("2pm", "14:00"), ("9:30am", "09:30"), ("9", "09:00")):
            with self.subTest(spoken=spoken):
                self.assertEqual(self.cal.parse_time(spoken, base).strftime("%H:%M"), expected)
        with self.assertRaises(ValueError):
            self.cal.parse_time("lunchish", base)
