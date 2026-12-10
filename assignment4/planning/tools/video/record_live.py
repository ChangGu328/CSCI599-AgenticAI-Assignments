#!/usr/bin/env python3
"""Live recording wrapper for the demo video (Assignment 4, M12 planning tool; not part of the archive).

Runs the headless demo driver's normal `run` command (evals.release.demo_driver, the same arguments as the M10
runner) once, and while it plays, captures frames of the page it drives. Nothing under evals/ or deploy/ is
edited: this module patches deploy.headless.Session at run time.

- Session.__enter__: after the browser has started and the driver's own DevTools connection is open, a second
  DevTools connection to the same page target is opened by a frame capturer in a background thread. It takes a
  full-page screenshot (Page.captureScreenshot, png, captureBeyondViewport true) about every 2 seconds and shortly
  after each main-frame Page.frameNavigated and each Page.loadEventFired, and writes timestamped PNG files and an
  index (index.jsonl, one JSON object per capture) into the frames folder.
- Session.close: stops the capturer and writes frames/summary.json before the browser is stopped.
- Session.send: the driver's Emulation commands and its own screenshots wait while a capture is in flight, and
  while the driver's device-metrics override (the phone-width window of beat 8) is active the capturer takes
  viewport screenshots only, so a capture never resets the driver's emulation.

Safety: a sign-in page (an input of type password, or a path ending in /login) is never captured; the index
records the page's path and a service label (matched against the --service arguments), never a host or a URL;
no cookie, credential or page text is written. A capturer that fails is reported and the run goes on: the
driver's end-of-beat screenshots remain, and assemble.py uses them for a beat without frames.

Usage, from the assignment directory:

  uv run --no-sync python planning/tools/video/record_live.py --frames <folder> -- <driver run arguments>
  uv run --no-sync python planning/tools/video/record_live.py selftest --browser <chrome> --out <folder>

The driver arguments are those after `run` in the M10 runner (--content, --out, --run-id, --rc, --browser and
the --service pairs). `selftest` checks the capturer offline against local file:// pages in headless Chrome
through deploy.headless.Session (no credentials, no network).
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import datetime as dt
import hashlib
import json
import sys
import threading
import time
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

ASSIGNMENT = Path(__file__).resolve().parents[3]
if str(ASSIGNMENT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT))

DEFAULT_INTERVAL = 2.0
NAVIGATED_SETTLE = 0.5  # a main-frame navigation: the page is still loading
LOADED_SETTLE = 0.15  # the load event: the page is complete
COMMAND_TIMEOUT = 20.0
PROBE = (
    "(function () { return {path: location.pathname, host: location.host, protocol: location.protocol,"
    " password: !!document.querySelector('input[type=password]'), width: window.innerWidth,"
    " height: window.innerHeight, ready: document.readyState}; })()"
)


def utc_now() -> str:
    return dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")[:-4] + "Z"


class FrameCapturer:
    """A second DevTools client of the driver's page that writes timestamped full-page screenshots."""

    def __init__(self, socket_url: str, folder: Path, services: Mapping[str, str], interval: float) -> None:
        self.socket_url = socket_url
        self.folder = folder
        self.hosts = {urlsplit(url).netloc: label for label, url in services.items() if urlsplit(url).netloc}
        self.interval = interval
        self.emulated: dict[str, Any] | None = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="a4-frame-capturer", daemon=True)
        self._socket: Any = None
        self._connection = contextlib.ExitStack()
        self._next = 0
        self._pending: list[tuple[float, str]] = []
        self._last_digest = ""
        self._last_file = ""
        self._sequence = 0
        self.counts = {"captures": 0, "written": 0, "duplicates": 0, "skipped": 0, "errors": 0}
        self.started_at = utc_now()
        self.problem: str | None = None

    # The driver's side

    @contextlib.contextmanager
    def exclusive(self, method: str, params: Mapping[str, Any] | None) -> Iterator[None]:
        """Holds captures back while the driver changes the emulation or takes its own screenshot."""
        with self._lock:
            yield
            if method == "Emulation.setDeviceMetricsOverride":
                self.emulated = dict(params or {})
            elif method == "Emulation.clearDeviceMetricsOverride":
                self.emulated = None

    def start(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=30)
        summary = {
            "schema": "a4-live-frames/1",
            "started_at_utc": self.started_at,
            "stopped_at_utc": utc_now(),
            "interval_seconds": self.interval,
            "problem": self.problem,
            **self.counts,
        }
        (self.folder / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

    # The capturer's thread

    def _record(self, entry: Mapping[str, Any]) -> None:
        with (self.folder / "index.jsonl").open("a", encoding="utf-8") as index:
            index.write(json.dumps(entry, sort_keys=True) + "\n")

    def _command(self, method: str, params: Mapping[str, Any] | None = None) -> dict[str, Any]:
        self._next += 1
        number = self._next
        self._socket.send(json.dumps({"id": number, "method": method, "params": dict(params or {})}))
        deadline = time.monotonic() + COMMAND_TIMEOUT
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError(f"{method} got no answer")
            message = json.loads(self._socket.recv(timeout=left))
            if message.get("id") == number:
                if "error" in message:
                    raise RuntimeError(f"{method} failed: {message['error'].get('message')}")
                result: dict[str, Any] = message.get("result") or {}
                return result
            self._event(message)

    def _event(self, message: Mapping[str, Any]) -> None:
        method = message.get("method")
        if method == "Page.frameNavigated":
            frame = (message.get("params") or {}).get("frame") or {}
            if not frame.get("parentId"):
                self._pending.append((time.monotonic() + NAVIGATED_SETTLE, "frameNavigated"))
        elif method == "Page.loadEventFired":
            self._pending.append((time.monotonic() + LOADED_SETTLE, "loadEventFired"))
        elif method in {"Inspector.detached", "Inspector.targetCrashed"}:
            self._stop.set()

    def _run(self) -> None:
        from websockets.exceptions import ConnectionClosed
        from websockets.sync.client import connect

        try:
            self._socket = self._connection.enter_context(
                connect(self.socket_url, max_size=None, open_timeout=15, ping_interval=None)
            )
            self._command("Page.enable")
        except Exception as error:
            self.problem = f"the capturer could not attach: {type(error).__name__}"
            print(f"record_live: {self.problem}; the run goes on without frames", file=sys.stderr)
            return
        next_tick = time.monotonic()
        last_capture = 0.0
        try:
            while not self._stop.is_set():
                now = time.monotonic()
                self._pending.sort()
                due_event = self._pending[0][0] if self._pending else None
                if due_event is not None and now >= due_event:
                    trigger = self._pending[0][1]
                    self._pending = [item for item in self._pending if item[0] > now]
                    self._capture(trigger)
                    last_capture = time.monotonic()
                    continue
                if now >= next_tick:
                    next_tick = now + self.interval
                    if now - last_capture >= 0.5 * self.interval:
                        self._capture("timer")
                        last_capture = time.monotonic()
                    continue
                wait = min(next_tick, due_event if due_event is not None else next_tick) - now
                try:
                    self._event(json.loads(self._socket.recv(timeout=max(0.05, min(wait, 0.5)))))
                except TimeoutError:
                    continue
        except ConnectionClosed:
            self.problem = self.problem or "the page connection closed"
        finally:
            with contextlib.suppress(Exception):
                self._connection.close()

    def _capture(self, trigger: str) -> None:
        self.counts["captures"] += 1
        requested = utc_now()
        entry: dict[str, Any] = {"trigger": trigger, "requested_at_utc": requested}
        try:
            with self._lock:
                answer = self._command("Runtime.evaluate", {"expression": PROBE, "returnByValue": True})
                page = (answer.get("result") or {}).get("value") or {}
                entry["path"] = str(page.get("path") or "")
                entry["service"] = self.hosts.get(
                    str(page.get("host") or ""), "file" if page.get("protocol") == "file:" else "other"
                )
                entry["viewport"] = [page.get("width"), page.get("height")]
                if page.get("protocol") == "about:":
                    entry["skipped"] = "blank page"
                elif page.get("password") or entry["path"].rstrip("/").endswith("/login"):
                    entry["skipped"] = "sign-in page (never captured)"
                elif page.get("ready") != "complete":
                    entry["skipped"] = "page still loading"
                else:
                    beyond = self.emulated is None
                    entry["beyond_viewport"] = beyond
                    shot = self._command("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": beyond})
            entry["captured_at_utc"] = utc_now()
        except Exception as error:
            self.counts["errors"] += 1
            entry["error"] = type(error).__name__
            self._record(entry)
            return
        if "skipped" in entry:
            self.counts["skipped"] += 1
            self._record(entry)
            return
        data = base64.b64decode(str(shot.get("data") or ""))
        digest = hashlib.sha256(data).hexdigest()
        entry["sha256"] = digest
        if digest == self._last_digest:
            self.counts["duplicates"] += 1
            entry["duplicate_of"] = self._last_file
        else:
            self._sequence += 1
            stamp = requested.replace("-", "").replace(":", "")
            name = f"{self._sequence:05d}-{stamp}.png"
            (self.folder / name).write_bytes(data)
            self.counts["written"] += 1
            self._last_digest, self._last_file = digest, name
            entry["file"] = name
            entry["bytes"] = len(data)
        self._record(entry)


def install(folder: Path, services: Mapping[str, str], interval: float) -> None:
    """Patches deploy.headless.Session so that every session the driver opens is recorded."""
    from deploy import headless

    session_class: Any = headless.Session
    original_enter = session_class.__enter__
    original_close = session_class.close
    original_send = session_class.send

    def patched_enter(self: Any) -> Any:
        session = original_enter(self)
        try:
            url = headless.page_socket(headless.devtools_port(self.profile))
            capturer = FrameCapturer(url, folder, services, interval)
            capturer.start()
            self._a4_capturer = capturer
        except Exception as error:  # degrade: the run goes on without frames
            print(f"record_live: the frame capturer did not start ({type(error).__name__})", file=sys.stderr)
        return session

    def patched_close(self: Any) -> None:
        capturer = getattr(self, "_a4_capturer", None)
        if capturer is not None:
            self._a4_capturer = None
            capturer.stop()
        original_close(self)

    def patched_send(
        self: Any, method: str, params: Mapping[str, Any] | None = None, timeout: float = 60.0
    ) -> dict[str, Any]:
        capturer = getattr(self, "_a4_capturer", None)
        if capturer is not None and (method.startswith("Emulation.") or method == "Page.captureScreenshot"):
            with capturer.exclusive(method, params):
                return dict(original_send(self, method, params, timeout))
        return dict(original_send(self, method, params, timeout))

    session_class.__enter__ = patched_enter
    session_class.close = patched_close
    session_class.send = patched_send


def services_of(driver_arguments: Sequence[str]) -> dict[str, str]:
    services: dict[str, str] = {}
    for index, item in enumerate(driver_arguments):
        pair = ""
        if item == "--service" and index + 1 < len(driver_arguments):
            pair = driver_arguments[index + 1]
        elif item.startswith("--service="):
            pair = item.split("=", 1)[1]
        label, sep, url = pair.partition("=")
        if sep:
            services[label] = url
    return services


def record(arguments: argparse.Namespace, driver_arguments: Sequence[str]) -> int:
    folder: Path = arguments.frames
    if (folder / "index.jsonl").exists():
        print(f"record_live: {folder} already holds an index; use a new folder", file=sys.stderr)
        return 2
    install(folder, services_of(driver_arguments), arguments.interval)
    from evals.release import demo_driver

    return int(demo_driver.main(["run", *driver_arguments]))


# ---------------------------------------------------------------------------------------------------------
# Offline self-test


PAGE = """<!DOCTYPE html><html><head><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title><style>body {{ font: 18px sans-serif; margin: 40px; }}
.block {{ height: {block}px; border-bottom: 4px solid #345; }}</style></head>
<body><h1>{title}</h1>{body}</body></html>"""


def selftest(arguments: argparse.Namespace) -> int:
    """Checks the capturer against local pages in headless Chrome, through deploy.headless.Session."""
    from deploy import headless

    out: Path = arguments.out
    pages = out / "pages"
    frames = out / "frames"
    if frames.exists():
        print(f"record_live: {frames} exists; use a new folder", file=sys.stderr)
        return 2
    pages.mkdir(parents=True, exist_ok=True)
    blocks = "".join(f'<div class="block">section {n}</div>' for n in range(1, 11))
    (pages / "tall.html").write_text(PAGE.format(title="Tall page", block=300, body=blocks), encoding="ascii")
    (pages / "login.html").write_text(
        PAGE.format(title="Sign in", block=10, body='<form><input name="u"><input type="password" name="p"></form>'),
        encoding="ascii",
    )
    (pages / "short.html").write_text(PAGE.format(title="Short page", block=100, body=blocks[:200]), encoding="ascii")
    install(frames, {"desk": "http://127.0.0.1:9"}, arguments.interval)
    phone = {"width": 390, "height": 844, "deviceScaleFactor": 2, "mobile": True}
    checks: dict[str, Any] = {}
    profile = out / "profile"
    with headless.Session(arguments.browser, profile) as session:
        session.open((pages / "tall.html").as_uri())
        time.sleep(3 * arguments.interval)
        session.open((pages / "login.html").as_uri())
        time.sleep(1.5 * arguments.interval)
        session.send("Emulation.setDeviceMetricsOverride", phone)
        session.open((pages / "short.html").as_uri())
        time.sleep(3 * arguments.interval)
        checks["driver_emulation_kept_during_captures"] = session.evaluate("window.innerWidth") == 390
        session.send("Emulation.clearDeviceMetricsOverride")
        session.screenshot(out / "driver-screenshot.png")
        time.sleep(1.5 * arguments.interval)
        checks["driver_viewport_back_to_1280"] = session.evaluate("window.innerWidth") == 1280
    entries = [json.loads(line) for line in (frames / "index.jsonl").read_text(encoding="utf-8").splitlines() if line]
    tall = [e for e in entries if e.get("path", "").endswith("/tall.html") and e.get("file")]
    short = [
        e for e in entries if e.get("path", "").endswith("/short.html") and (e.get("file") or e.get("duplicate_of"))
    ]
    login = [e for e in entries if e.get("path", "").endswith("/login.html")]

    def height(name: str) -> int:
        data = (frames / name).read_bytes()[16:24]
        return int.from_bytes(data[4:8], "big")

    checks["tall_page_captured_full_height"] = any(e.get("beyond_viewport") and height(e["file"]) > 1800 for e in tall)
    phone_frames = [e for e in short if (e.get("viewport") or [0])[0] == 390]
    checks["phone_width_captured_viewport_only"] = bool(phone_frames) and all(
        e.get("beyond_viewport") is False for e in phone_frames
    )
    checks["sign_in_page_never_captured"] = bool(login) and all("file" not in e and e.get("skipped") for e in login)
    checks["timer_and_load_triggers_seen"] = {"timer", "loadEventFired"} <= {e.get("trigger") for e in entries}
    checks["no_host_or_url_recorded"] = all("host" not in e and "://" not in json.dumps(e) for e in entries)
    checks["summary_written"] = (frames / "summary.json").is_file()
    checks["driver_screenshot_written"] = (out / "driver-screenshot.png").is_file()
    report = {
        "selftest": "record_live frame capturer",
        "pass": all(checks.values()),
        "checks": checks,
        "entries": len(entries),
        "summary": json.loads((frames / "summary.json").read_text(encoding="utf-8")),
    }
    print(json.dumps(report, indent=2))
    return 0 if report["pass"] else 1


def main(argv: Sequence[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["selftest"]:
        parser = argparse.ArgumentParser(prog="record_live.py selftest")
        parser.add_argument("--browser", required=True)
        parser.add_argument("--out", type=Path, required=True)
        parser.add_argument("--interval", type=float, default=DEFAULT_INTERVAL)
        return selftest(parser.parse_args(argv[1:]))
    if "--" not in argv:
        print("usage: record_live.py --frames <folder> [--interval S] -- <driver run arguments>", file=sys.stderr)
        return 2
    split = argv.index("--")
    parser = argparse.ArgumentParser(
        prog="record_live.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--frames", type=Path, required=True, help="the folder of frames and index.jsonl (new)")
    parser.add_argument("--interval", type=float, default=DEFAULT_INTERVAL, help="seconds between timer captures")
    return record(parser.parse_args(argv[:split]), argv[split + 1 :])


if __name__ == "__main__":
    sys.exit(main())
