"""A headless Chrome driven over the DevTools protocol, for the interface checks on Docker Compose (checks
T-GATE-13 and T-GATE-95, run by deploy/m3_checks.py).

The drills read pages with `chrome --headless=new --dump-dom` (deploy/drills.py, check T-GATE-92), which
cannot carry a session. These checks open pages behind sign-in and need a screenshot, so this module starts
the same headless Chrome with a DevTools port on 127.0.0.1, gives the page the session cookie that the
harness's own sign-in obtained (evals/harness/web.py), opens a URL, and keeps the DOM as the browser built
it (document.documentElement.outerHTML, after the page's scripts ran) and a PNG screenshot.

Chrome runs with a profile in the result folder, no extensions, no sync, no background networking and no
first-run pages; it is stopped when the session ends. The DevTools socket is opened with the websockets
package of the locked environment, imported only when a session starts. Nothing here reads or writes a
secret other than the session cookie it is given, which it never writes to a file.
"""

from __future__ import annotations

import base64
import contextlib
import json
import subprocess
import time
import urllib.request
from collections.abc import Mapping
from pathlib import Path
from types import TracebackType
from typing import Any

CHROME_FLAGS = (
    "--headless=new",
    "--disable-gpu",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-background-networking",
    "--disable-component-update",
    "--disable-sync",
    "--disable-extensions",
    "--remote-debugging-address=127.0.0.1",
    "--remote-debugging-port=0",
    "--window-size=1280,1800",
)
DOM_EXPRESSION = "document.documentElement.outerHTML"


class BrowserError(RuntimeError):
    """The browser did not start, did not answer or could not open the page."""


def chrome_command(browser: str, profile: Path) -> list[str]:
    return [browser, *CHROME_FLAGS, f"--user-data-dir={profile}", "about:blank"]


def devtools_port(profile: Path, timeout: float = 30.0) -> int:
    """The port Chrome chose, read from the DevToolsActivePort file it writes into its profile."""
    marker = profile / "DevToolsActivePort"
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if marker.is_file():
            first = marker.read_text(encoding="ascii", errors="replace").splitlines()[:1]
            if first and first[0].strip().isdigit():
                return int(first[0].strip())
        time.sleep(0.2)
    raise BrowserError("Chrome wrote no DevTools port")


def page_socket(port: int, timeout: float = 15.0) -> str:
    """The DevTools socket URL of the first page target."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=5) as answer:
                targets = json.loads(answer.read().decode("utf-8"))
        except OSError:
            targets = []
        for target in targets:
            if isinstance(target, Mapping) and target.get("type") == "page" and target.get("webSocketDebuggerUrl"):
                return str(target["webSocketDebuggerUrl"])
        time.sleep(0.2)
    raise BrowserError("Chrome offers no page target")


class Session:
    """One headless Chrome with one page; use as a context manager."""

    def __init__(self, browser: str, profile: Path) -> None:
        self.browser = browser
        self.profile = profile
        self._process: subprocess.Popen[bytes] | None = None
        self._socket: Any = None
        self._next = 0
        self.events: list[dict[str, Any]] = []

    def __enter__(self) -> Session:
        from websockets.sync.client import connect

        self.profile.mkdir(parents=True, exist_ok=True)
        (self.profile / "DevToolsActivePort").unlink(missing_ok=True)
        self._process = subprocess.Popen(
            chrome_command(self.browser, self.profile), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        try:
            url = page_socket(devtools_port(self.profile))
            # No keepalive pings on this local socket: during a long wait of the caller (a redeploy of every service,
            # minutes) a missed pong closed the session with 1011 (ADR 0169); each command keeps its own timeout.
            self._socket = connect(url, max_size=None, open_timeout=15, ping_interval=None)
            self.send("Page.enable")
            self.send("Network.enable")
            self.send("Runtime.enable")
        except Exception:
            self.close()
            raise
        return self

    def __exit__(
        self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None
    ) -> None:
        self.close()

    def close(self) -> None:
        if self._socket is not None:
            with contextlib.suppress(Exception):  # the browser may already be gone
                self._socket.close()
            self._socket = None
        if self._process is not None:
            self._process.terminate()
            try:
                self._process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                self._process.kill()
                self._process.wait(timeout=15)
            self._process = None

    def send(self, method: str, params: Mapping[str, Any] | None = None, timeout: float = 60.0) -> dict[str, Any]:
        """One DevTools command; the events that arrive meanwhile are kept in self.events."""
        if self._socket is None:
            raise BrowserError("the session is not open")
        self._next += 1
        number = self._next
        self._socket.send(json.dumps({"id": number, "method": method, "params": dict(params or {})}))
        deadline = time.monotonic() + timeout
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise BrowserError(f"{method} got no answer")
            message = json.loads(self._socket.recv(timeout=left))
            if message.get("id") == number:
                if "error" in message:
                    raise BrowserError(f"{method} failed: {message['error'].get('message')}")
                result: dict[str, Any] = message.get("result") or {}
                return result
            self.events.append(message)

    def wait_event(self, method: str, timeout: float = 60.0) -> dict[str, Any]:
        """The next event of the given method (one that already arrived counts)."""
        for index, event in enumerate(self.events):
            if event.get("method") == method:
                return self.events.pop(index)
        if self._socket is None:
            raise BrowserError("the session is not open")
        deadline = time.monotonic() + timeout
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise BrowserError(f"no {method} event")
            message = json.loads(self._socket.recv(timeout=left))
            if message.get("method") == method:
                return dict(message)
            self.events.append(message)

    def set_cookie(self, url: str, name: str, value: str) -> None:
        answer = self.send("Network.setCookie", {"url": url, "name": name, "value": value, "httpOnly": True})
        if answer.get("success") is False:
            raise BrowserError(f"the cookie {name} was refused")

    def open(self, url: str, settle_seconds: float = 0.5) -> int | None:
        """Opens the URL and waits for its load event; returns the HTTP status of the document."""
        self.events = []
        self.send("Page.navigate", {"url": url})
        self.wait_event("Page.loadEventFired")
        status = None
        for event in self.events:
            if event.get("method") == "Network.responseReceived":
                params = event.get("params") or {}
                if params.get("type") == "Document":
                    status = (params.get("response") or {}).get("status")
        time.sleep(settle_seconds)
        return int(status) if isinstance(status, int | float) else None

    def submit(self, form_id: str, settle_seconds: float = 0.5) -> int | None:
        """Submits the form with this id as a click would, waits for the page it loads and returns its status."""
        self.events = []
        found = self.evaluate(
            f"(function () {{ const f = document.getElementById({json.dumps(form_id)});"
            " if (!f) { return false; } f.requestSubmit(); return true; })()"
        )
        if found is not True:
            raise BrowserError(f"the page has no form {form_id}")
        self.wait_event("Page.loadEventFired")
        status = None
        for event in self.events:
            if event.get("method") == "Network.responseReceived":
                params = event.get("params") or {}
                if params.get("type") == "Document":
                    status = (params.get("response") or {}).get("status")
        time.sleep(settle_seconds)
        return int(status) if isinstance(status, int | float) else None

    def click(self, selector: str, settle_seconds: float = 0.5) -> int | None:
        """Clicks the one link the selector names, waits for the page it loads and returns its status."""
        self.events = []
        found = self.evaluate(
            f"(function () {{ const a = document.querySelectorAll({json.dumps(selector)});"
            " if (a.length !== 1) { return a.length; } a[0].click(); return true; })()"
        )
        if found is not True:
            raise BrowserError(f"the page has {found} elements for {selector}, not one")
        self.wait_event("Page.loadEventFired")
        status = None
        for event in self.events:
            if event.get("method") == "Network.responseReceived":
                params = event.get("params") or {}
                if params.get("type") == "Document":
                    status = (params.get("response") or {}).get("status")
        time.sleep(settle_seconds)
        return int(status) if isinstance(status, int | float) else None

    def fetch(self, path: str, form: Mapping[str, str]) -> dict[str, Any]:
        """A POST of a form from the page's own script, with the page's cookies; the status and the body text."""
        expression = (
            f"fetch({json.dumps(path)}, {{method: 'POST', credentials: 'same-origin',"
            f" body: new URLSearchParams({json.dumps(dict(form))})}})"
            ".then(async function (r) { return {status: r.status, body: await r.text()}; })"
        )
        answer = self.send("Runtime.evaluate", {"expression": expression, "awaitPromise": True, "returnByValue": True})
        value = (answer.get("result") or {}).get("value")
        if not isinstance(value, dict):
            raise BrowserError(f"the page's fetch of {path} gave no answer")
        return value

    def dom(self) -> str:
        answer = self.send("Runtime.evaluate", {"expression": DOM_EXPRESSION, "returnByValue": True})
        value = (answer.get("result") or {}).get("value")
        if not isinstance(value, str):
            raise BrowserError("the page has no document")
        return "<!DOCTYPE html>\n" + value

    def evaluate(self, expression: str) -> Any:
        answer = self.send("Runtime.evaluate", {"expression": expression, "returnByValue": True})
        return (answer.get("result") or {}).get("value")

    def screenshot(self, path: Path) -> None:
        answer = self.send("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": True})
        data = answer.get("data")
        if not isinstance(data, str):
            raise BrowserError("the screenshot is empty")
        path.write_bytes(base64.b64decode(data))
