"""A whole-number tool argument that is not finite is refused as ``bad_argument``.

Python's JSON reader accepts ``Infinity``, ``-Infinity`` and ``NaN``, and ``int()`` raises
``OverflowError`` for an infinite float, which the tool handlers answered as an internal
error (a shared defect found by the review of the calendar intelligence, M6). Every tool
that reads a whole number through ``common.int_arg`` now answers ``bad_argument`` without
calling its upstream. The transports and the Google client here are test doubles; nothing
is live evidence.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from a3_assistant import (  # noqa: E402
    calendar_tools,
    deadline_tools,
    email_tools,
    google_client,
    search_tools,
    weather_tools,
)
from a3_assistant.common import (  # noqa: E402
    BadArgument,
    HttpResponse,
    UpstreamError,
    int_arg,
    urllib_transport,
)

NOT_FINITE = ('{"n": Infinity}', '{"n": -Infinity}', '{"n": NaN}')


def due_soon_handler() -> Callable[..., str]:
    (tool,) = [tool for tool in deadline_tools.SKILL.tools if tool.name == "deadline_due_soon"]
    return tool.handler


class RecordingTransport:
    """Test double of the HTTP transport of a tool: records calls and answers 500."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def __call__(
        self, method: str, url: str, headers: Mapping[str, str], body: bytes | None, timeout: float
    ) -> HttpResponse:
        self.calls.append(url)
        return HttpResponse(500, b"{}")


class IntArgTests(unittest.TestCase):
    def test_numbers_that_are_not_finite_are_refused(self) -> None:
        for text in NOT_FINITE:
            with self.subTest(value=text):
                args = json.loads(text)
                with self.assertRaises(BadArgument) as caught:
                    int_arg(args, "n", default=3, low=1, high=7)
                self.assertEqual(caught.exception.code, "bad_argument")
                self.assertIn("n must be a finite number", caught.exception.message)
                self.assertIsInstance(caught.exception, UpstreamError)

    def test_finite_and_unreadable_values_keep_their_rules(self) -> None:
        cases: list[tuple[object, int]] = [
            (5, 5),
            (5.9, 5),
            ("4", 4),
            (100, 7),
            (-3, 1),
            (10**400, 7),
            ("Infinity", 3),
            ("many", 3),
            (None, 3),
            ([1], 3),
        ]
        for value, expected in cases:
            with self.subTest(value=str(value)[:20]):
                self.assertEqual(int_arg({"n": value}, "n", default=3, low=1, high=7), expected)
        self.assertEqual(int_arg({}, "n", default=3, low=1, high=7), 3)


class ToolTests(unittest.TestCase):
    """Each tool that reads a whole number answers ``bad_argument`` and asks no upstream."""

    def setUp(self) -> None:
        self.transport = RecordingTransport()
        weather_tools.set_transport(self.transport)
        search_tools.set_transport(self.transport)
        self.addCleanup(weather_tools.set_transport, urllib_transport)
        self.addCleanup(search_tools.set_transport, urllib_transport)
        google_client.configure(
            google_client.GoogleClient(transport=self.transport, token_provider=lambda: "token")
        )
        self.addCleanup(google_client.configure, None)
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        environment = {
            search_tools.API_KEY_ENV: "test-search-key",
            "DEADLINE_RADAR_FILE": str(folder / "deadlines.json"),
            "A3_TIMEZONE": "America/Los_Angeles",
        }
        self.enterContext(mock.patch.dict(os.environ, environment))

    def answer(self, handler: Callable[..., str], args: dict[str, Any]) -> dict[str, Any]:
        result = json.loads(handler(args))
        self.assertIsInstance(result, dict)
        return dict(result)

    def test_every_whole_number_argument_refuses_a_number_that_is_not_finite(self) -> None:
        tools: list[tuple[str, Callable[..., str], dict[str, Any], str]] = [
            ("weather_forecast", weather_tools.weather_forecast, {"location": "Quillmere"}, "days"),
            ("search_web", search_tools.search_web, {"query": "kelp"}, "max_results"),
            (
                "calendar_list_events",
                calendar_tools.calendar_list_events,
                {"start_date": "2026-11-16", "end_date": "2026-11-17"},
                "max_results",
            ),
            (
                "calendar_find_free_slots",
                calendar_tools.calendar_find_free_slots,
                {"date": "2026-11-16"},
                "duration_minutes",
            ),
            ("email_list_unread", email_tools.email_list_unread, {}, "max_results"),
            ("deadline_due_soon", due_soon_handler(), {}, "days"),
        ]
        for name, handler, base, key in tools:
            for text in NOT_FINITE:
                with self.subTest(tool=name, value=text):
                    value = json.loads(text)["n"]
                    result = self.answer(handler, {**base, key: value})
                    self.assertIs(result["ok"], False)
                    self.assertEqual(result["error"]["code"], "bad_argument")
                    self.assertIn(f"{key} must be a finite number", result["error"]["message"])
        self.assertEqual(self.transport.calls, [])


if __name__ == "__main__":
    unittest.main()
