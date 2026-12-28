"""The forecast and the units it is told in."""
import os
import typing
import unittest


class TestUnits(unittest.TestCase):
    """Units follow the country, and a remembered preference beats it. There is
    no setting: a wrong guess here reads as Wony not knowing where it is."""

    def test_country_table(self) -> None:
        from helpers.info.units import Units, for_country

        self.assertEqual(for_country("US"), Units(fahrenheit=True, miles=True))
        self.assertEqual(for_country("GB"), Units(fahrenheit=False, miles=True))
        self.assertEqual(for_country("PL"), Units(fahrenheit=False, miles=False))
        self.assertEqual(for_country(""), Units(fahrenheit=False, miles=False))

    def test_preference_beats_region(self) -> None:
        from unittest import mock

        from helpers.info import units, weather

        def situation(country: str, preference: typing.Optional[str]):
            return (
                mock.patch.object(units, "region_country", return_value=country),
                mock.patch("helpers.memory.profile.Profile.get", return_value=preference),
            )

        region, fact = situation("PL", "I prefer Fahrenheit")
        with region, fact:
            self.assertTrue(units.current().fahrenheit)
            self.assertFalse(units.current().miles)
            self.assertTrue(weather.fahrenheit())
            self.assertEqual(weather.temperature_symbol(), "°F")

        region, fact = situation("US", None)
        with region, fact:
            self.assertTrue(weather.fahrenheit())

        region, fact = situation("US", "metric")
        with region, fact:
            self.assertFalse(weather.fahrenheit())


class TestWeatherForecast(unittest.TestCase):
    ANSWER = {
        "utc_offset_seconds": 9 * 3600,
        "current": {"time": "2026-05-01T23:00", "temperature_2m": 21.4, "apparent_temperature": 19.6,
                    "relative_humidity_2m": 60, "wind_speed_10m": 3.0, "weather_code": 63},
        "daily": {"time": ["2026-05-01", "2026-05-02"], "weather_code": [63, 0],
                  "temperature_2m_max": [22.6, 25.0], "temperature_2m_min": [15.2, 16.0],
                  "sunrise": ["2026-05-01T04:50", "2026-05-02T04:49"],
                  "sunset": ["2026-05-01T18:30", "2026-05-02T18:31"],
                  "precipitation_probability_max": [80, 5]},
    }

    def _ask(self, *args: str) -> str:
        from unittest import mock

        from helpers.info import weather

        with mock.patch.object(weather, "_coordinates", return_value=(35.6, 139.7)), \
                mock.patch.object(weather, "_fetch", return_value=self.ANSWER), \
                mock.patch.object(weather, "fahrenheit", return_value=False), \
                mock.patch.dict(weather._cache, clear=True):
            return weather.report(*args)

    def test_the_report_uses_the_places_own_days_and_clock(self) -> None:
        # Rendered against the machine's timezone, Tokyo's sunrise came back as 22:15 — a plausible-
        # looking time, which is why nobody noticed.
        out = self._ask("Tokyo")
        self.assertIn("The weather in Tokyo is rain with 21°C, feeling like 20°C.", out)
        self.assertIn("Sunrise 04:50, sunset 18:30.", out)

        self.assertEqual(self._ask("Tokyo", "tomorrow"), "Tomorrow in Tokyo: clear sky, 16 to 25°C.")

        self.assertIn("80% chance of rain", self._ask("Tokyo", "today"))

        from unittest import mock

        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertNotIn("Error", self._ask("Tokyo"))

    def test_an_unknown_place_is_said_so(self) -> None:
        from unittest import mock

        from helpers.info import weather

        with mock.patch.object(weather, "_fetch", return_value={}):
            self.assertEqual(weather.report("Nowhere, at all"), "Error: I couldn't find a place called Nowhere, at all.")
