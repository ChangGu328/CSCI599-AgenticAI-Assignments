"""The DevTools socket of deploy/headless.py sends no keepalive pings (ADR 0169).

The first T-GATE-82 run on the deployed release candidate lost its browser session in beat 9: while the driver waited
minutes for the redeploy of every service, a missed pong closed the socket with 1011 (keepalive ping timeout). The
socket is local, so the session opens it without pings; each command keeps its own timeout.

Checks: T-GATE-82, T-GATE-81
"""

from __future__ import annotations

import contextlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from deploy import headless


class FakeSocket:
    def __init__(self) -> None:
        self.sent: list[str] = []

    def send(self, text: str) -> None:
        self.sent.append(text)

    def recv(self, timeout: float | None = None) -> str:
        del timeout
        return json.dumps({"id": len(self.sent), "result": {}})

    def close(self) -> None:
        pass


class KeepaliveTest(unittest.TestCase):
    """The session's connect call.

    Targets: deploy.headless:Session.__enter__
    """

    def test_the_session_opens_its_socket_without_pings(self) -> None:
        websockets = __import__("importlib").util.find_spec("websockets")
        if websockets is None:
            self.skipTest("the websockets package of the locked environment is not installed")
        calls: list[dict[str, Any]] = []

        def connect(url: str, **kwargs: Any) -> FakeSocket:
            calls.append({"url": url, **kwargs})
            return FakeSocket()

        process = mock.Mock()
        process.poll.return_value = None
        with (
            tempfile.TemporaryDirectory() as folder,
            mock.patch("websockets.sync.client.connect", connect),
            mock.patch.object(subprocess, "Popen", return_value=process),
            mock.patch.object(headless, "devtools_port", return_value=9222),
            mock.patch.object(headless, "page_socket", return_value="ws://127.0.0.1:9222/devtools/page/x"),
        ):
            session = headless.Session("chrome", Path(folder) / "profile")
            # A fake reply the session reads differently still leaves the connect call to check.
            with contextlib.suppress(Exception):
                session.__enter__()
        self.assertEqual(len(calls), 1)
        self.assertIsNone(calls[0]["ping_interval"])
        self.assertEqual(calls[0]["open_timeout"], 15)


if __name__ == "__main__":
    unittest.main()
