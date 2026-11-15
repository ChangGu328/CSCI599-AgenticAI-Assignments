"""Offline tests for the weather skill. No network: a fake transport answers."""

from __future__ import annotations

import json
import os
import sys
import unittest
import urllib.parse
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from a3_assistant import weather_tools  # noqa: E402
from a3_assistant.common import HttpResponse, UpstreamError, urllib_transport  # noqa: E402

GEO_OK: dict[str, Any] = {
    "results": [
        {
            "name": "Los Angeles",
            "admin1": "California",
            "country": "United States",
            "latitude": 34.05,
            "longitude": -118.24,
        }
    ]
}


def forecast_body(days: int = 2) -> dict[str, Any]:
    return {
        "current": {"time": "2026-01-05T08:00", "temperature_2m": 15.4},
        "daily_units": {"temperature_2m_max": chr(176) + "C", "windspeed_10m_max": "km/h"},
        "daily": {
            "time": [f"2026-01-{5 + i:02d}" for i in range(days)],
            "temperature_2m_max": [21.6 + i for i in range(days)],
            "temperature_2m_min": [11.2 + i for i in range(days)],
            "precipitation_probability_max": [10 * i for i in range(days)],
            "weathercode": [(2, 61, 0, 95, 3, 45, 71)[i] for i in range(days)],
            "windspeed_10m_max": [12.5 + 20 * i for i in range(days)],
        },
    }


class FakeTransport:
    """Records every request and answers from a queue of canned replies."""

    def __init__(self, *replies: Any) -> None:
        self.replies = list(replies)
        self.requests: list[dict[str, Any]] = []

    def __call__(
        self, method: str, url: str, headers: Mapping[str, str], body: bytes | None, timeout: float
    ) -> HttpResponse:
        self.requests.append({"method": method, "url": url, "headers": dict(headers), "body": body})
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, HttpResponse):
            return reply
        return HttpResponse(200, json.dumps(reply).encode("utf-8"))

    def query(self, index: int) -> dict[str, list[str]]:
        return urllib.parse.parse_qs(urllib.parse.urlsplit(self.requests[index]["url"]).query)


class WeatherForecastTests(unittest.TestCase):
    def setUp(self) -> None:
        self.addCleanup(weather_tools.set_transport, urllib_transport)

    def call(self, transport: FakeTransport, args: dict[str, Any]) -> dict[str, Any]:
        weather_tools.set_transport(transport)
        raw = weather_tools.weather_forecast(args)
        self.assertIsInstance(raw, str)
        self.assertTrue(raw.isascii())
        result = json.loads(raw)
        self.assertIsInstance(result, dict)
        return dict(result)

    def assert_readable_failure(self, result: dict[str, Any], code: str) -> None:
        self.assertIs(result["ok"], False)
        self.assertEqual(result["error"]["code"], code)
        self.assertTrue(result["error"]["message"].startswith("Weather service: "))
        self.assertNotIn("Traceback", result["error"]["message"])

    def test_happy_path_returns_compact_forecast(self) -> None:
        transport = FakeTransport(GEO_OK, forecast_body(2))
        result = self.call(transport, {"location": "Los Angeles", "days": 2})
        self.assertIs(result["ok"], True)
        self.assertEqual(result["place"], "Los Angeles, California, United States")
        self.assertEqual(result["current_temperature"], 15.4)
        self.assertEqual(result["temperature_unit"], "C")
        self.assertEqual(
            result["days"],
            [
                {
                    "date": "2026-01-05",
                    "high": 21.6,
                    "low": 11.2,
                    "rain_chance_percent": 0.0,
                    "condition": "partly cloudy",
                    "wind_max_kmh": 12.5,
                },
                {
                    "date": "2026-01-06",
                    "high": 22.6,
                    "low": 12.2,
                    "rain_chance_percent": 10.0,
                    "condition": "slight rain",
                    "wind_max_kmh": 32.5,
                },
            ],
        )
        self.assertEqual(
            result["summary"],
            "Los Angeles, California, United States: now 15C; today partly cloudy, "
            "high 22C, low 11C, rain chance 0%.",
        )
        self.assertNotIn("\n", result["summary"])

    def test_the_wind_is_given_in_km_per_hour_or_not_at_all(self) -> None:
        """Coverage F6: the highest wind of the day, for the briefing's wind rule."""
        body = forecast_body(2)
        result = self.call(FakeTransport(GEO_OK, body), {"location": "Los Angeles"})
        self.assertEqual([day["wind_max_kmh"] for day in result["days"]], [12.5, 32.5])
        body["daily_units"]["windspeed_10m_max"] = "mp/h"
        result = self.call(FakeTransport(GEO_OK, body), {"location": "Los Angeles"})
        self.assertEqual([day["wind_max_kmh"] for day in result["days"]], [None, None])
        del body["daily"]["windspeed_10m_max"]
        del body["daily_units"]["windspeed_10m_max"]
        result = self.call(FakeTransport(GEO_OK, body), {"location": "Los Angeles"})
        self.assertEqual([day["wind_max_kmh"] for day in result["days"]], [None, None])

    def test_requests_use_documented_urls_and_parameters(self) -> None:
        transport = FakeTransport(GEO_OK, forecast_body(3))
        self.call(transport, {"location": "Santa Monica", "days": 3})
        self.assertEqual(len(transport.requests), 2)
        geo, forecast = transport.requests
        self.assertEqual(geo["method"], "GET")
        self.assertTrue(geo["url"].startswith("https://geocoding-api.open-meteo.com/v1/search?"))
        self.assertIsNone(geo["body"])
        self.assertNotIn("Authorization", geo["headers"])
        geo_query = transport.query(0)
        self.assertEqual(geo_query["name"], ["Santa Monica"])
        self.assertEqual(geo_query["count"], ["1"])
        self.assertEqual(forecast["method"], "GET")
        self.assertTrue(forecast["url"].startswith("https://api.open-meteo.com/v1/forecast?"))
        query = transport.query(1)
        self.assertEqual(query["latitude"], ["34.05"])
        self.assertEqual(query["longitude"], ["-118.24"])
        self.assertEqual(
            query["daily"],
            [
                "temperature_2m_max,temperature_2m_min,precipitation_probability_max,weathercode,"
                "windspeed_10m_max"
            ],
        )
        self.assertEqual(query["current"], ["temperature_2m"])
        self.assertEqual(query["timezone"], ["auto"])
        self.assertEqual(query["forecast_days"], ["3"])

    def test_default_location_falls_back_to_los_angeles(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("A3_DEFAULT_LOCATION", None)
            for args in ({}, {"location": "   "}):
                transport = FakeTransport(GEO_OK, forecast_body())
                self.call(transport, args)
                self.assertEqual(transport.query(0)["name"], ["Los Angeles"])
                self.assertEqual(transport.query(1)["forecast_days"], ["2"])

    def test_default_location_reads_environment(self) -> None:
        with mock.patch.dict(os.environ, {"A3_DEFAULT_LOCATION": "Pasadena"}):
            transport = FakeTransport(GEO_OK, forecast_body())
            self.call(transport, {})
            self.assertEqual(transport.query(0)["name"], ["Pasadena"])
            explicit = FakeTransport(GEO_OK, forecast_body())
            self.call(explicit, {"location": "Tokyo"})
            self.assertEqual(explicit.query(0)["name"], ["Tokyo"])

    def test_days_are_clamped_to_one_through_seven(self) -> None:
        for given, expected in ((0, 1), (-3, 1), (99, 7), ("4", 4), ("many", 2), (None, 2)):
            transport = FakeTransport(GEO_OK, forecast_body(7))
            result = self.call(transport, {"location": "Los Angeles", "days": given})
            self.assertEqual(transport.query(1)["forecast_days"], [str(expected)], given)
            self.assertEqual(len(result["days"]), expected, given)

    def test_no_geocoding_match_is_not_found(self) -> None:
        bodies: tuple[dict[str, Any], ...] = ({"generationtime_ms": 0.5}, {"results": []})
        for body in bodies:
            transport = FakeTransport(body)
            result = self.call(transport, {"location": "Nowhereville"})
            self.assertIs(result["ok"], False)
            self.assertEqual(result["error"]["code"], "not_found")
            self.assertIn("Nowhereville", result["error"]["message"])
            self.assertEqual(len(transport.requests), 1)

    def test_upstream_http_failures_return_readable_errors(self) -> None:
        cases = (
            (HttpResponse(429, b'{"reason": "limit"}'), "rate_limited"),
            (HttpResponse(500, b"oops"), "http_error"),
            (HttpResponse(401, b""), "unauthorized"),
        )
        for reply, code in cases:
            self.assert_readable_failure(self.call(FakeTransport(reply), {}), code)
            self.assert_readable_failure(self.call(FakeTransport(GEO_OK, reply), {}), code)

    def test_timeout_and_unexpected_errors_never_raise(self) -> None:
        timeout = UpstreamError("timeout", "The service did not answer in time.")
        result = self.call(FakeTransport(timeout), {})
        self.assert_readable_failure(result, "timeout")
        self.assertIn("did not answer in time", result["error"]["message"])
        self.assert_readable_failure(self.call(FakeTransport(GEO_OK, timeout), {}), "timeout")
        crash = self.call(FakeTransport(RuntimeError("secret detail")), {})
        self.assert_readable_failure(crash, "internal_error")
        self.assertNotIn("secret detail", crash["error"]["message"])

    def test_malformed_or_incomplete_json_returns_bad_response(self) -> None:
        not_json = HttpResponse(200, b"<html>not json</html>")
        self.assert_readable_failure(self.call(FakeTransport(not_json), {}), "bad_response")
        self.assert_readable_failure(self.call(FakeTransport(GEO_OK, not_json), {}), "bad_response")
        bodies: tuple[Any, ...] = ({}, {"daily": {"time": []}}, {"daily": "nope"}, [1, 2])
        for body in bodies:
            result = self.call(FakeTransport(GEO_OK, body), {})
            self.assert_readable_failure(result, "bad_response")
        no_coordinates = {"results": [{"name": "Somewhere"}]}
        result = self.call(FakeTransport(no_coordinates), {})
        self.assert_readable_failure(result, "bad_response")

    def test_missing_values_degrade_without_raising(self) -> None:
        body: dict[str, Any] = {"daily": {"time": ["2026-01-05"], "weathercode": [1234]}}
        result = self.call(FakeTransport(GEO_OK, body), {"days": 1})
        self.assertIs(result["ok"], True)
        self.assertIsNone(result["current_temperature"])
        self.assertEqual(result["days"][0]["condition"], "unknown conditions")
        self.assertIsNone(result["days"][0]["high"])
        self.assertIn("high unknown", result["summary"])

    def test_condition_text_maps_wmo_codes(self) -> None:
        self.assertEqual(weather_tools.condition_text(0), "clear sky")
        self.assertEqual(weather_tools.condition_text(95.0), "thunderstorm")
        self.assertEqual(weather_tools.condition_text(None), "unknown conditions")
        self.assertEqual(weather_tools.condition_text(True), "unknown conditions")

    def test_skill_exports_the_tool(self) -> None:
        skill = weather_tools.SKILL
        self.assertEqual(skill.name, "weather")
        self.assertEqual([tool.name for tool in skill.tools], ["weather_forecast"])
        tool = skill.tools[0]
        self.assertIs(tool.handler, weather_tools.weather_forecast)
        self.assertEqual(set(tool.parameters["properties"]), {"location", "days"})
        self.assertEqual(tool.parameters["required"], [])
        json.dumps(tool.schema())


if __name__ == "__main__":
    unittest.main()
