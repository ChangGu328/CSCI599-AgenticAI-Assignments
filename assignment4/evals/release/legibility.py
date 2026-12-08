"""The legibility of the tiled status pages at the video's upload resolution (plan 11.2, M10 row).

Prepares check T-GATE-82 (the pages the rehearsed runs show must read at the recording's size); the review of the
final MP4 at its native size is check T-VID-02 in M12. The live run on the release candidate has not been made yet.

    python -m evals.release.legibility --out FILE --browser PATH --page LABEL=URL [--page LABEL=URL ...]
        [--width 1280] [--height 720] [--min-font-px 12] [--max-clipped 0] [--allow-horizontal-scroll]

On a deploy.headless.Session it sets the viewport with the DevTools command Emulation.setDeviceMetricsOverride
(width 1280, height 720, device scale factor 1, not mobile, by default), opens each status page, takes a screenshot
and measures the page with one script (METRICS): the smallest computed font size of visible text, the elements whose
text overflows its box where the overflow is hidden, clipped, scrolled or cut with an ellipsis, the text that lies
outside the viewport's width, and whether the document needs horizontal scrolling. The override is cleared at the
end (Emulation.clearDeviceMetricsOverride), also when a page fails. A page passes when it answered 200 at the path
asked for, the viewport is the emulated size, it shows text, its smallest text is at least the minimum font size and
at most max-clipped elements clip; horizontal scrolling fails it unless allowed. The thresholds are parameters: the
default minimum of 12 CSS px at 1280x720 and scale 1 is 12 device pixels in a 720p frame, the size below which small
text blurs after the upload's compression; it is a working threshold for the owner to confirm, not a measured truth.
A tiled layout that gives each page part of the frame is measured by passing that part's size as width and height.

The report (schema a4-legibility/1) is written to a new file; screenshots go to the folder `<out stem>-shots/`
beside it, named by page label, and the report names each by its path relative to the report's folder. A page is
named by its label and path only: a deployed address carries the project number, so no host is kept. Pages behind
sign-in need a session that carries the cookie; this command signs in nowhere, so such a page fails on its path.
This module imports no src/ module. Exit status: 0 every page passes, 1 one fails, 2 bad input.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlsplit

ASSIGNMENT = Path(__file__).resolve().parents[2]
if str(ASSIGNMENT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT))

from deploy.cloud import records  # noqa: E402
from deploy.m8_live import criterion  # noqa: E402

SCHEMA = "a4-legibility/1"
WIDTH = 1280
HEIGHT = 720
DEVICE_SCALE_FACTOR = 1
DEFAULT_MIN_FONT_PX = 12.0
DEFAULT_MAX_CLIPPED = 0
OVERRIDE = "Emulation.setDeviceMetricsOverride"
CLEAR = "Emulation.clearDeviceMetricsOverride"
_LABEL = re.compile(r"[a-z][a-z0-9-]{0,31}", re.ASCII)

# One expression, evaluated in the page: no text content leaves the page, only sizes, counts and element shapes.
METRICS = r"""(function () {
  function shape(el) {
    var d = el.tagName.toLowerCase();
    if (el.id) { d += '#' + el.id; }
    if (typeof el.className === 'string' && el.className.trim()) {
      d += '.' + el.className.trim().split(/\s+/).join('.');
    }
    return d.slice(0, 80);
  }
  function ownText(el) {
    for (var n = el.firstChild; n; n = n.nextSibling) {
      if (n.nodeType === 3 && n.nodeValue.trim()) { return true; }
    }
    return false;
  }
  var hidden = {hidden: 1, clip: 1, scroll: 1, auto: 1};
  var all = document.body ? document.body.querySelectorAll('*') : [];
  var minFont = null, smallest = null, count = 0, clipped = [], outside = [];
  for (var i = 0; i < all.length; i++) {
    var el = all[i];
    if (!ownText(el)) { continue; }
    var style = getComputedStyle(el);
    if (style.display === 'none' || style.visibility !== 'visible' || parseFloat(style.opacity) === 0) { continue; }
    var box = el.getBoundingClientRect();
    if (box.width <= 0 || box.height <= 0) { continue; }
    count += 1;
    var size = parseFloat(style.fontSize);
    if (minFont === null || size < minFont) { minFont = size; smallest = shape(el); }
    var wide = el.clientWidth > 0 && el.scrollWidth > el.clientWidth + 1;
    var tall = el.clientHeight > 0 && el.scrollHeight > el.clientHeight + 1;
    if ((wide && (hidden[style.overflowX] || style.textOverflow === 'ellipsis')) || (tall && hidden[style.overflowY])) {
      clipped.push(shape(el));
    }
    if (box.right > window.innerWidth + 1 || box.left < -1) { outside.push(shape(el)); }
  }
  var doc = document.documentElement;
  return {
    path: location.pathname,
    viewport: [window.innerWidth, window.innerHeight],
    text_elements: count,
    min_font_px: minFont,
    smallest_text_at: smallest,
    clipped: clipped.length,
    clipped_at: clipped.slice(0, 10),
    outside_viewport_x: outside.length,
    outside_at: outside.slice(0, 10),
    horizontal_scroll: doc.scrollWidth > window.innerWidth + 1,
    scroll_width: doc.scrollWidth,
    page_height: doc.scrollHeight
  };
})()"""


class LegibilityError(RuntimeError):
    """An input is unusable."""


class Browser(Protocol):
    """What this check uses of deploy.headless.Session."""

    def open(self, url: str, settle_seconds: float = ...) -> int | None: ...
    def evaluate(self, expression: str) -> Any: ...
    def screenshot(self, path: Path) -> None: ...
    def send(self, method: str, params: Mapping[str, Any] | None = ..., timeout: float = ...) -> dict[str, Any]: ...


@dataclass(frozen=True)
class Page:
    label: str
    url: str


@dataclass(frozen=True)
class Thresholds:
    min_font_px: float = DEFAULT_MIN_FONT_PX
    max_clipped: int = DEFAULT_MAX_CLIPPED
    allow_horizontal_scroll: bool = False

    def as_json(self) -> dict[str, Any]:
        return {
            "min_font_px": self.min_font_px,
            "max_clipped": self.max_clipped,
            "allow_horizontal_scroll": self.allow_horizontal_scroll,
        }


def override_params(width: int = WIDTH, height: int = HEIGHT) -> dict[str, Any]:
    return {"width": width, "height": height, "deviceScaleFactor": DEVICE_SCALE_FACTOR, "mobile": False}


def judge(
    metrics: Mapping[str, Any], status: int | None, path: str, size: tuple[int, int], thresholds: Thresholds
) -> list[dict[str, Any]]:
    """The criteria of one page from its measurements."""
    smallest = metrics.get("min_font_px")
    clipped = int(metrics.get("clipped") or 0) + int(metrics.get("outside_viewport_x") or 0)
    return [
        criterion(
            "the page answered 200 at the path asked for",
            status == 200 and metrics.get("path") == path,
            http_status=status,
            landed_on=metrics.get("path"),
        ),
        criterion("the viewport is the emulated size", list(metrics.get("viewport") or []) == list(size)),
        criterion("the page shows text", int(metrics.get("text_elements") or 0) > 0),
        criterion(
            f"the smallest visible text is at least {thresholds.min_font_px:g} px",
            isinstance(smallest, int | float) and smallest >= thresholds.min_font_px,
            min_font_px=smallest,
            at=metrics.get("smallest_text_at"),
        ),
        criterion(
            f"at most {thresholds.max_clipped} text elements clip or leave the viewport",
            clipped <= thresholds.max_clipped,
            clipped=metrics.get("clipped"),
            outside_viewport_x=metrics.get("outside_viewport_x"),
            at=list(metrics.get("clipped_at") or []) + list(metrics.get("outside_at") or []),
        ),
        criterion(
            "the page needs no horizontal scrolling",
            thresholds.allow_horizontal_scroll or not metrics.get("horizontal_scroll"),
            scroll_width=metrics.get("scroll_width"),
        ),
    ]


def check_page(
    session: Browser, page: Page, shots: Path, base: Path, size: tuple[int, int], thresholds: Thresholds
) -> dict[str, Any]:
    """One page: open, screenshot, measure, judge. A browser failure is the page's failure, with its type."""
    path = urlsplit(page.url).path or "/"
    entry: dict[str, Any] = {"label": page.label, "path": path, "screenshot": None, "metrics": None}
    try:
        status = session.open(page.url)
        shots.mkdir(parents=True, exist_ok=True)
        shot = shots / f"{page.label}.png"
        session.screenshot(shot)
        entry["screenshot"] = shot.relative_to(base).as_posix()
        metrics = session.evaluate(METRICS)
        if not isinstance(metrics, Mapping):
            raise LegibilityError("the page gave no measurements")
    except Exception as error:
        entry.update(error=type(error).__name__, criteria=[], passed=False)
        return entry
    criteria = judge(metrics, status, path, size, thresholds)
    entry.update(metrics=dict(metrics), criteria=criteria, passed=all(item["pass"] for item in criteria))
    return entry


def check_pages(
    session: Browser,
    pages: Sequence[Page],
    shots: Path,
    *,
    base: Path | None = None,
    width: int = WIDTH,
    height: int = HEIGHT,
    thresholds: Thresholds | None = None,
) -> dict[str, Any]:
    """Every page at the emulated size; the override is cleared at the end whatever happened."""
    if not pages:
        raise LegibilityError("no page to check")
    thresholds = thresholds or Thresholds()
    base = base or shots.parent
    results: list[dict[str, Any]] = []
    cleared = False
    try:
        session.send(OVERRIDE, override_params(width, height))
        for page in pages:
            results.append(check_page(session, page, shots, base, (width, height), thresholds))
    finally:
        try:
            session.send(CLEAR)
            cleared = True
        except Exception:
            cleared = False
    return {
        "schema": SCHEMA,
        "plan": "11.2: the legibility of the tiled status pages at the upload resolution",
        "checks_prepared": ["T-GATE-82"],
        "viewport": override_params(width, height),
        "thresholds": thresholds.as_json(),
        "pages": results,
        "override_cleared": cleared,
        "pass": cleared and all(result["passed"] for result in results),
    }


def parse_pages(pairs: Sequence[str]) -> list[Page]:
    pages: list[Page] = []
    for pair in pairs:
        label, sep, url = pair.partition("=")
        if not sep or not _LABEL.fullmatch(label) or urlsplit(url).scheme not in {"http", "https"}:
            raise LegibilityError("a page is LABEL=URL with a lower-case label and an http or https URL")
        if label in {page.label for page in pages}:
            raise LegibilityError(f"the label {label} is given twice")
        pages.append(Page(label, url))
    return pages


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--browser", required=True, help="the Chrome executable")
    parser.add_argument("--page", action="append", default=[], help="LABEL=URL of a status page")
    parser.add_argument("--width", type=int, default=WIDTH)
    parser.add_argument("--height", type=int, default=HEIGHT)
    parser.add_argument("--min-font-px", type=float, default=DEFAULT_MIN_FONT_PX)
    parser.add_argument("--max-clipped", type=int, default=DEFAULT_MAX_CLIPPED)
    parser.add_argument("--allow-horizontal-scroll", action="store_true")
    arguments = parser.parse_args(argv)
    shots = arguments.out.parent / f"{arguments.out.stem}-shots"
    try:
        pages = parse_pages(arguments.page)
        if not pages:
            raise LegibilityError("give at least one --page")
        if arguments.width < 320 or arguments.height < 240:
            raise LegibilityError("the viewport is at least 320x240")
        if arguments.out.exists() or shots.exists():
            raise LegibilityError("the report and its screenshot folder are new")
    except LegibilityError as error:
        print(f"legibility: {error}", file=sys.stderr)
        return 2
    from deploy import headless

    thresholds = Thresholds(arguments.min_font_px, arguments.max_clipped, arguments.allow_horizontal_scroll)
    profile = Path(tempfile.mkdtemp(prefix="a4-legibility-profile-"))
    try:
        with headless.Session(arguments.browser, profile) as session:
            report = check_pages(
                session, pages, shots, width=arguments.width, height=arguments.height, thresholds=thresholds
            )
    finally:
        shutil.rmtree(profile, ignore_errors=True)
    records.write_record(arguments.out, report, records.Redactor({}))
    print(json.dumps({"schema": SCHEMA, "pass": report["pass"]}))
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
