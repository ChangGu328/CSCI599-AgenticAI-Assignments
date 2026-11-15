# Adapted from https://open-meteo.com/en/docs - request parameters follow the public API documentation.
# ruff: noqa: E501 - only the attribution line above is long; its wording is fixed.
"""Weather skill: a short forecast from Open-Meteo, which needs no API key."""

from __future__ import annotations

import os
import urllib.parse
from typing import Any

from .common import (
    SkillInfo,
    ToolSpec,
    Transport,
    UpstreamError,
    fail,
    fail_from,
    int_arg,
    ok,
    request_json,
    string_arg,
    urllib_transport,
)

SERVICE = "Weather service"
GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
DEFAULT_LOCATION_ENV = "A3_DEFAULT_LOCATION"
FALLBACK_LOCATION = "Los Angeles"
DAILY_FIELDS = (
    "temperature_2m_max,temperature_2m_min,precipitation_probability_max,weathercode,"
    "windspeed_10m_max"
)
# Open-Meteo gives wind speeds in km/h unless asked for another unit; the profile's rule
# (wind above 30 km/h is worth a mention in the briefing) is written in km/h.
WIND_UNIT = "km/h"
MIN_DAYS = 1
MAX_DAYS = 7
DEFAULT_DAYS = 2

# WMO weather interpretation codes, as listed in the Open-Meteo documentation.
WMO_CONDITIONS: dict[int, str] = {
    0: "clear sky",
    1: "mainly clear",
    2: "partly cloudy",
    3: "overcast",
    45: "fog",
    48: "depositing rime fog",
    51: "light drizzle",
    53: "moderate drizzle",
    55: "dense drizzle",
    56: "light freezing drizzle",
    57: "dense freezing drizzle",
    61: "slight rain",
    63: "moderate rain",
    65: "heavy rain",
    66: "light freezing rain",
    67: "heavy freezing rain",
    71: "slight snow",
    73: "moderate snow",
    75: "heavy snow",
    77: "snow grains",
    80: "slight rain showers",
    81: "moderate rain showers",
    82: "violent rain showers",
    85: "slight snow showers",
    86: "heavy snow showers",
    95: "thunderstorm",
    96: "thunderstorm with slight hail",
    99: "thunderstorm with heavy hail",
}

_transport: Transport = urllib_transport


def set_transport(transport: Transport) -> None:
    """Replace the HTTP transport (tests pass a fake)."""
    global _transport
    _transport = transport


def condition_text(code: Any) -> str:
    if isinstance(code, bool) or not isinstance(code, int | float):
        return "unknown conditions"
    return WMO_CONDITIONS.get(int(code), "unknown conditions")


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _at(values: Any, index: int) -> Any:
    if isinstance(values, list) and index < len(values):
        return values[index]
    return None


def _default_location() -> str:
    return os.environ.get(DEFAULT_LOCATION_ENV, "").strip() or FALLBACK_LOCATION


def _place_name(match: dict[str, Any], fallback: str) -> str:
    parts: list[str] = []
    for key in ("name", "admin1", "country"):
        value = match.get(key)
        if isinstance(value, str) and value.strip() and value.strip() not in parts:
            parts.append(value.strip())
    return ", ".join(parts) or fallback


def _temp(value: float | None, unit: str) -> str:
    return "unknown" if value is None else f"{value:.0f}{unit}"


def _summary(place: str, current: float | None, unit: str, days: list[dict[str, Any]]) -> str:
    text = f"{place}:"
    if current is not None:
        text += f" now {_temp(current, unit)};"
    if days:
        today = days[0]
        text += (
            f" today {today['condition']}, high {_temp(today['high'], unit)},"
            f" low {_temp(today['low'], unit)}"
        )
        if today["rain_chance_percent"] is not None:
            text += f", rain chance {today['rain_chance_percent']:.0f}%"
    return text.rstrip(";:") + "."


def _forecast(location: str, days: int) -> str:
    geo_query = urllib.parse.urlencode(
        {"name": location, "count": 1, "language": "en", "format": "json"}
    )
    geo = request_json(_transport, "GET", f"{GEOCODING_URL}?{geo_query}")
    results = geo.get("results") if isinstance(geo, dict) else None
    if not isinstance(results, list) or not results or not isinstance(results[0], dict):
        return fail("not_found", f"No place matching '{location}' was found.")
    match = results[0]
    latitude = _number(match.get("latitude"))
    longitude = _number(match.get("longitude"))
    if latitude is None or longitude is None:
        raise UpstreamError("bad_response", "The service returned a place without coordinates.")

    forecast_query = urllib.parse.urlencode(
        {
            "latitude": latitude,
            "longitude": longitude,
            "current": "temperature_2m",
            "daily": DAILY_FIELDS,
            "timezone": "auto",
            "forecast_days": days,
        }
    )
    data = request_json(_transport, "GET", f"{FORECAST_URL}?{forecast_query}")
    daily = data.get("daily") if isinstance(data, dict) else None
    if not isinstance(daily, dict) or not isinstance(daily.get("time"), list) or not daily["time"]:
        raise UpstreamError("bad_response", "The service returned no daily forecast.")

    codes = daily.get("weathercode", daily.get("weather_code"))
    winds = daily.get("windspeed_10m_max", daily.get("wind_speed_10m_max"))
    units = data.get("daily_units")
    wind_unit = None
    if isinstance(units, dict):
        wind_unit = units.get("windspeed_10m_max", units.get("wind_speed_10m_max"))
    # A wind in another unit than km/h is left out rather than misread.
    wind_known = wind_unit is None or wind_unit == WIND_UNIT
    forecast: list[dict[str, Any]] = []
    for index, date in enumerate(daily["time"][:days]):
        forecast.append(
            {
                "date": str(date),
                "high": _number(_at(daily.get("temperature_2m_max"), index)),
                "low": _number(_at(daily.get("temperature_2m_min"), index)),
                "rain_chance_percent": _number(
                    _at(daily.get("precipitation_probability_max"), index)
                ),
                "condition": condition_text(_at(codes, index)),
                "wind_max_kmh": _number(_at(winds, index)) if wind_known else None,
            }
        )

    current_block = data.get("current")
    current = (
        _number(current_block.get("temperature_2m")) if isinstance(current_block, dict) else None
    )
    unit = units.get("temperature_2m_max") if isinstance(units, dict) else None
    unit_text = unit if isinstance(unit, str) and unit.isascii() else "C"
    unit_text = unit_text.lstrip() or "C"
    place = _place_name(match, location)
    return ok(
        place=place,
        temperature_unit=unit_text,
        current_temperature=current,
        days=forecast,
        summary=_summary(place, current, unit_text, forecast),
    )


def weather_forecast(args: dict[str, Any], **kwargs: Any) -> str:
    """Tool handler: forecast for a place. Never raises."""
    try:
        location = string_arg(args, "location", max_length=100) or _default_location()
        days = int_arg(args, "days", default=DEFAULT_DAYS, low=MIN_DAYS, high=MAX_DAYS)
        return _forecast(location, days)
    except UpstreamError as exc:
        return fail_from(exc, SERVICE)
    except Exception:
        return fail("internal_error", f"{SERVICE}: the forecast could not be prepared.")


WEATHER_FORECAST = ToolSpec(
    name="weather_forecast",
    description=(
        "Get the current temperature and a daily forecast (high, low, rain chance, conditions, "
        "highest wind speed) for a place. Temperatures are in degrees Celsius, wind in km/h."
    ),
    parameters={
        "type": "object",
        "properties": {
            "location": {
                "type": "string",
                "description": "City or place name. Omit to use the owner's default location.",
            },
            "days": {
                "type": "integer",
                "description": "Number of forecast days, 1 to 7. Default 2.",
                "minimum": MIN_DAYS,
                "maximum": MAX_DAYS,
            },
        },
        "required": [],
    },
    handler=weather_forecast,
)

SKILL = SkillInfo(
    name="weather",
    summary="Current temperature and a daily forecast for a place, from Open-Meteo.",
    tools=(WEATHER_FORECAST,),
)
