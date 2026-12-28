"""The weather, from Open-Meteo: free for personal (non-commercial) use, no key.

The data is CC BY 4.0, so ATTRIBUTION goes wherever the numbers are shown (the
dashboard card and the README). The job itself is in modules/basics.py; the
panels and the watches read snapshot() and forecast() here.
"""
import threading
import time
import typing
from datetime import datetime, timedelta, timezone

from helpers.core.logger import logger

ATTRIBUTION = "Weather data by Open-Meteo.com"

_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
_GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
_FORECAST_DAYS = 5
# The model updates every 15 minutes at best, and one dashboard refresh asks
# for the current conditions and the forecast at once.
_CACHE_SECONDS = 600.0
# A chance of rain below this is not worth saying.
_RAIN_WORTH_SAYING = 20

# WMO weather interpretation codes, as Open-Meteo reports them.
_CODES = {
    0: "clear sky", 1: "mainly clear", 2: "partly cloudy", 3: "overcast",
    45: "fog", 48: "freezing fog",
    51: "light drizzle", 53: "drizzle", 55: "heavy drizzle",
    56: "freezing drizzle", 57: "freezing drizzle",
    61: "light rain", 63: "rain", 65: "heavy rain",
    66: "freezing rain", 67: "heavy freezing rain",
    71: "light snow", 73: "snow", 75: "heavy snow", 77: "snow grains",
    80: "light rain showers", 81: "rain showers", 82: "violent rain showers",
    85: "snow showers", 86: "heavy snow showers",
    95: "a thunderstorm", 96: "a thunderstorm with hail", 99: "a thunderstorm with heavy hail",
}

_cache: typing.Dict[typing.Tuple, typing.Tuple[float, typing.Dict]] = {}
_cache_lock = threading.Lock()


class _Unavailable(Exception):
    """No answer to give; the message is fit to show."""


def report(city: str = "", when: str = "now") -> str:
    """The weather as a sentence, for the job."""
    wanted = (when or "now").strip().lower()
    if wanted in ("now", "current", "today's weather", ""):
        return _now_report(city)
    if wanted in ("today", "tomorrow", "week", "forecast"):
        return _forecast_report(city, "week" if wanted == "forecast" else wanted)
    return f"Unknown option '{when}'. Use now, today, tomorrow or week."


def fahrenheit() -> bool:
    """The country's convention, or what the user said they prefer."""
    from helpers.info import units

    return units.current().fahrenheit


def temperature_symbol() -> str:
    return "°F" if fahrenheit() else "°C"


def snapshot(city: str = "") -> typing.Dict[str, typing.Any]:
    """Current conditions as data, for the weather panel. Errors come back in
    "error" because every caller wants to show them, not handle them."""
    empty: typing.Dict[str, typing.Any] = {
        "city": city or "your location",
        "description": "",
        "temperature": None,
        "feels_like": None,
        "unit": temperature_symbol(),
        "humidity": None,
        "wind": None,
        "wind_unit": "mph" if fahrenheit() else "m/s",
        "icon": "",
        "condition": 0,
        "sunrise": None,
        "sunset": None,
        # Seconds from UTC at the place reported on, so sunrise for a city on
        # the other side of the world reads in that city's clock and not this
        # machine's.
        "utc_offset": 0,
        "error": None,
    }
    try:
        name, data = _read(city)
    except _Unavailable as e:
        return {**empty, "error": str(e)}

    now, daily = data.get("current") or {}, data.get("daily") or {}
    offset = int(data.get("utc_offset_seconds", 0) or 0)
    code = int(now.get("weather_code", 0) or 0)
    return {
        **empty,
        "city": name,
        "description": _CODES.get(code, ""),
        "temperature": now.get("temperature_2m"),
        "feels_like": now.get("apparent_temperature"),
        "humidity": now.get("relative_humidity_2m"),
        "wind": now.get("wind_speed_10m"),
        "condition": code,
        "sunrise": _epoch(_first(daily, "sunrise"), offset),
        "sunset": _epoch(_first(daily, "sunset"), offset),
        "utc_offset": offset,
    }


def forecast(city: str = "") -> typing.Dict[str, typing.Any]:
    """The next few days, dated by the place's own calendar.

    {"city": str, "today": str, "unit": str, "error": str|None,
     "days": [{"date", "label", "low", "high", "description", "rain"}]}
    "rain" is the chance of it in percent.
    """
    empty: typing.Dict[str, typing.Any] = {
        "city": city or "your location",
        "days": [],
        # What day it is where the forecast is for. "Tomorrow in Tokyo" is
        # tomorrow in Tokyo, which is not always tomorrow at this desk.
        "today": "",
        "unit": temperature_symbol(),
        "error": None,
    }
    try:
        name, data = _read(city)
    except _Unavailable as e:
        return {**empty, "error": str(e)}

    daily = data.get("daily") or {}
    days = []
    for i, date in enumerate(daily.get("time") or []):
        try:
            days.append({
                "date": date,
                "label": datetime.fromisoformat(date).strftime("%A"),
                "low": round(daily["temperature_2m_min"][i]),
                "high": round(daily["temperature_2m_max"][i]),
                "description": _CODES.get(daily["weather_code"][i], ""),
                "rain": int((daily.get("precipitation_probability_max") or [])[i] or 0),
            })
        except (IndexError, KeyError, TypeError, ValueError):
            continue
    today = str((data.get("current") or {}).get("time", ""))[:10]
    return {**empty, "city": name, "today": today, "days": days}


def _first(daily: typing.Dict[str, typing.Any], key: str) -> str:
    values = daily.get(key) or []
    return str(values[0]) if values else ""


def _epoch(local: str, offset: int) -> typing.Optional[int]:
    """"2026-05-01T05:12" on a clock `offset` seconds from UTC, as a timestamp."""
    try:
        there = timezone(timedelta(seconds=offset))
        return int(datetime.fromisoformat(local).replace(tzinfo=there).timestamp())
    except ValueError:
        return None


def _now_report(city: str) -> str:
    data = snapshot(city)
    if data["error"]:
        return f"Error: {data['error']}"

    unit = data["unit"]
    line = (
        f"The weather in {data['city']} is {data['description']} "
        f"with {round(data['temperature'])}{unit}"
    )
    feels = data.get("feels_like")
    if feels is not None and round(feels) != round(data["temperature"]):
        line += f", feeling like {round(feels)}{unit}"
    line += "."

    if data.get("humidity") is not None:
        line += f" Humidity {data['humidity']}%"
        if data.get("wind") is not None:
            line += f", wind {data['wind']} {data['wind_unit']}"
        line += "."

    sun = _sun_line(data)
    if sun:
        line += f" {sun}"
    return line


def _sun_line(data: typing.Dict[str, typing.Any]) -> str:
    sunrise, sunset = data.get("sunrise"), data.get("sunset")
    if not sunrise or not sunset:
        return ""
    # In the reported city's clock, not this machine's — Tokyo's sunrise read
    # back as 22:15 when it was rendered against a European desktop.
    there = timezone(timedelta(seconds=int(data.get("utc_offset", 0) or 0)))
    try:
        up = datetime.fromtimestamp(sunrise, tz=there).strftime("%H:%M")
        down = datetime.fromtimestamp(sunset, tz=there).strftime("%H:%M")
    except (OverflowError, OSError, ValueError):
        return ""
    return f"Sunrise {up}, sunset {down}."


def _day_text(day: typing.Dict[str, typing.Any], unit: str) -> str:
    text = f"{day['description']}, {day['low']} to {day['high']}{unit}"
    if day.get("rain", 0) >= _RAIN_WORTH_SAYING:
        text += f", {day['rain']}% chance of rain"
    return text


def _forecast_report(city: str, when: str) -> str:
    data = forecast(city)
    if data["error"]:
        return f"Error: {data['error']}"
    if not data["days"]:
        return f"No forecast available for {data['city']}."

    unit = data["unit"]
    if when in ("today", "tomorrow"):
        try:
            there = datetime.fromisoformat(data["today"]).date()
        except ValueError:
            there = datetime.now().date()
        wanted = (there + timedelta(days=1 if when == "tomorrow" else 0)).isoformat()
        day = next((d for d in data["days"] if d["date"] == wanted), None)
        if day is None:
            return f"I don't have a forecast for {when} in {data['city']}."
        return f"{when.capitalize()} in {data['city']}: {_day_text(day, unit)}."

    lines = [f"Forecast for {data['city']}:"]
    lines += [f"  {day['label']}: {_day_text(day, unit)}" for day in data["days"]]
    return "\n".join(lines)


def _read(city: str) -> typing.Tuple[str, typing.Dict[str, typing.Any]]:
    """(name of the place, Open-Meteo's answer for it). No city means wherever
    this computer is."""
    city = (city or "").strip()
    if city:
        # The user's own words are echoed back: what a gazetteer calls the
        # nearest match can read as somewhere else.
        lat, lon = _coordinates(city)
        name = city
    else:
        from helpers.info.location import here

        place = here()
        if place is None:
            raise _Unavailable("Could not work out where this device is.")
        lat, lon, name = place.lat, place.lon, place.label or "your location"

    imperial = fahrenheit()
    key = (round(lat, 2), round(lon, 2), imperial)
    with _cache_lock:
        hit = _cache.get(key)
    if hit and time.time() - hit[0] < _CACHE_SECONDS:
        return name, hit[1]

    params = {
        "latitude": lat,
        "longitude": lon,
        "current": "temperature_2m,apparent_temperature,relative_humidity_2m,wind_speed_10m,weather_code",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,sunrise,sunset,precipitation_probability_max",
        "timezone": "auto",
        "forecast_days": _FORECAST_DAYS,
        "temperature_unit": "fahrenheit" if imperial else "celsius",
        "wind_speed_unit": "mph" if imperial else "ms",
    }
    data = _fetch(_FORECAST_URL, params)
    with _cache_lock:
        _cache[key] = (time.time(), data)
    return name, data


def _coordinates(city: str) -> typing.Tuple[float, float]:
    # The search knows place names, not addresses: "Paris, France" finds
    # nothing as it stands, so the part before the comma is tried too.
    names = [city] + ([city.split(",")[0].strip()] if "," in city else [])
    for name in names:
        found = _fetch(_GEOCODE_URL, {"name": name, "count": 1, "language": "en"}).get("results")
        if found:
            return float(found[0]["latitude"]), float(found[0]["longitude"])
    raise _Unavailable(f"I couldn't find a place called {city}.")


def _fetch(url: str, params: typing.Dict[str, typing.Any]) -> typing.Dict[str, typing.Any]:
    from helpers.core import net

    try:
        response = net.get(url, params=params)
        response.raise_for_status()
        return response.json()
    except Exception as e:
        logger.log_error(str(e), "weather")
        raise _Unavailable("The weather service did not answer. Try again in a moment.") from e
