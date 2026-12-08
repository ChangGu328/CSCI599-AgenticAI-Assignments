"""The status-page legibility check (evals/release/legibility.py) with a fake page session that records its calls.

No browser starts here; the live measurement on the release candidate is a later run (ADR 0040, item 5).

Checks: T-GATE-82
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from collections.abc import Mapping
from pathlib import Path
from typing import Any

ASSIGNMENT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT))

from evals.release import legibility  # noqa: E402


def metrics(path: str = "/status", **overrides: Any) -> dict[str, Any]:
    found = {
        "path": path,
        "viewport": [1280, 720],
        "text_elements": 40,
        "min_font_px": 13.0,
        "smallest_text_at": "span.digest",
        "clipped": 0,
        "clipped_at": [],
        "outside_viewport_x": 0,
        "outside_at": [],
        "horizontal_scroll": False,
        "scroll_width": 1280,
        "page_height": 900,
    }
    found.update(overrides)
    return found


class FakeBrowser:
    def __init__(self, answers: Mapping[str, Any], *, fail_open: str | None = None, fail_override: bool = False):
        self.answers = answers
        self.fail_open = fail_open
        self.fail_override = fail_override
        self.calls: list[tuple[str, Any]] = []
        self.current = ""

    def open(self, url: str, settle_seconds: float = 0.5) -> int | None:
        self.calls.append(("open", url))
        if url == self.fail_open:
            raise RuntimeError("the page did not load")
        self.current = url
        return 200

    def evaluate(self, expression: str) -> Any:
        self.calls.append(("evaluate", expression == legibility.METRICS))
        return self.answers[self.current]

    def screenshot(self, path: Path) -> None:
        self.calls.append(("screenshot", path.name))
        path.write_bytes(b"png")

    def send(self, method: str, params: Mapping[str, Any] | None = None, timeout: float = 60.0) -> dict[str, Any]:
        self.calls.append(("send", (method, dict(params or {}))))
        if method == legibility.OVERRIDE and self.fail_override:
            raise RuntimeError("the override was refused")
        return {}


DESK = "http://127.0.0.1:18080/status"
GATE = "http://127.0.0.1:18081/status"


class LegibilityTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.shots = Path(self.tmp.name) / "report-shots"
        self.pages = [legibility.Page("desk", DESK), legibility.Page("gate", GATE)]

    def test_the_viewport_is_overridden_first_and_cleared_last(self) -> None:
        browser = FakeBrowser({DESK: metrics(), GATE: metrics()})
        report = legibility.check_pages(browser, self.pages, self.shots)
        sends = [call[1] for call in browser.calls if call[0] == "send"]
        self.assertEqual(
            sends[0],
            (
                "Emulation.setDeviceMetricsOverride",
                {"width": 1280, "height": 720, "deviceScaleFactor": 1, "mobile": False},
            ),
        )
        self.assertEqual(sends[-1], ("Emulation.clearDeviceMetricsOverride", {}))
        self.assertEqual(browser.calls[0][0], "send")
        self.assertEqual(browser.calls[-1], ("send", sends[-1]))
        self.assertTrue(report["pass"], report["pages"])
        self.assertEqual(report["schema"], legibility.SCHEMA)
        self.assertEqual(report["pages"][0]["screenshot"], "report-shots/desk.png")
        self.assertTrue((self.shots / "gate.png").is_file())
        self.assertIn(("evaluate", True), browser.calls)
        self.assertNotIn("127.0.0.1", json.dumps(report))

    def test_the_override_is_cleared_when_a_page_fails_or_the_override_raises(self) -> None:
        browser = FakeBrowser({GATE: metrics()}, fail_open=DESK)
        report = legibility.check_pages(browser, self.pages, self.shots)
        self.assertFalse(report["pass"])
        self.assertEqual(report["pages"][0]["error"], "RuntimeError")
        self.assertTrue(report["pages"][1]["passed"])
        self.assertEqual(browser.calls[-1][1][0], legibility.CLEAR)
        refused = FakeBrowser({}, fail_override=True)
        with self.assertRaises(RuntimeError):
            legibility.check_pages(refused, self.pages, self.shots)
        self.assertEqual(refused.calls[-1][1][0], legibility.CLEAR)

    def test_thresholds_decide_the_judgment(self) -> None:
        size = (1280, 720)
        default = legibility.Thresholds()

        def passed(found: Mapping[str, Any], thresholds: legibility.Thresholds = default) -> bool:
            return all(item["pass"] for item in legibility.judge(found, 200, "/status", size, thresholds))

        self.assertTrue(passed(metrics()))
        self.assertFalse(passed(metrics(min_font_px=11.0)))
        self.assertTrue(passed(metrics(min_font_px=11.0), legibility.Thresholds(min_font_px=11.0)))
        self.assertFalse(passed(metrics(clipped=1, clipped_at=["td.digest"])))
        self.assertTrue(passed(metrics(clipped=1), legibility.Thresholds(max_clipped=1)))
        self.assertFalse(passed(metrics(outside_viewport_x=2)))
        self.assertFalse(passed(metrics(horizontal_scroll=True)))
        self.assertTrue(passed(metrics(horizontal_scroll=True), legibility.Thresholds(allow_horizontal_scroll=True)))
        self.assertFalse(passed(metrics(path="/login")))
        self.assertFalse(passed(metrics(viewport=[1280, 1800])))
        self.assertFalse(passed(metrics(text_elements=0, min_font_px=None)))
        self.assertFalse(all(item["pass"] for item in legibility.judge(metrics(), 503, "/status", size, default)))

    def test_a_tiled_part_of_the_frame_is_measured_at_its_own_size(self) -> None:
        browser = FakeBrowser({DESK: metrics(viewport=[640, 720])})
        report = legibility.check_pages(browser, self.pages[:1], self.shots, width=640, height=720)
        self.assertEqual(report["viewport"]["width"], 640)
        self.assertTrue(report["pass"], report["pages"])

    def test_pages_are_labelled_once_with_web_addresses(self) -> None:
        self.assertEqual(legibility.parse_pages([f"desk={DESK}"]), [legibility.Page("desk", DESK)])
        for bad in ([f"Desk={DESK}"], ["desk=file:///etc/x"], [f"desk={DESK}", f"desk={GATE}"], ["desk"]):
            with self.assertRaises(legibility.LegibilityError):
                legibility.parse_pages(bad)
        with self.assertRaises(legibility.LegibilityError):
            legibility.check_pages(FakeBrowser({}), [], self.shots)


if __name__ == "__main__":
    unittest.main()
