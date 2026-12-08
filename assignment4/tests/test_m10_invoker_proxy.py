"""The local invoker proxy that shows the private counterparty's status page to the demo browser (ADR 0169).

Checks: T-GATE-82, T-GATE-81
"""

from __future__ import annotations

import sys
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from evals.release import invoker_proxy as ip


class TargetUrlTest(unittest.TestCase):
    """The target URL rule.

    Targets: evals.release.invoker_proxy:target_url
    """

    def test_an_https_origin_and_a_path_make_the_url(self) -> None:
        self.assertEqual(ip.target_url("https://cp.example", "/status?x=1"), "https://cp.example/status?x=1")
        self.assertEqual(ip.target_url("https://cp.example/", "/status"), "https://cp.example/status")

    def test_other_targets_and_paths_are_refused(self) -> None:
        for target, path in (
            ("http://cp.example", "/status"),
            ("https://cp.example/base", "/status"),
            ("https://cp.example", "status"),
            ("https://cp.example", "//other.example/status"),
        ):
            with self.subTest(target=target, path=path), self.assertRaises(ValueError):
                ip.target_url(target, path)


class TokenCacheTest(unittest.TestCase):
    """The token cache.

    Targets: evals.release.invoker_proxy:TokenCache.get
    """

    def test_the_token_is_fetched_again_once_it_is_old(self) -> None:
        now = [0.0]
        fetched: list[int] = []

        def fetch() -> str:
            fetched.append(1)
            return f"t{len(fetched)}"

        cache = ip.TokenCache(fetch, clock=lambda: now[0])
        self.assertEqual(cache.get(), "t1")
        now[0] = ip.TOKEN_SECONDS - 1
        self.assertEqual(cache.get(), "t1")
        now[0] = ip.TOKEN_SECONDS
        self.assertEqual(cache.get(), "t2")


class HandlerTest(unittest.TestCase):
    """The proxy's handler on a local port.

    Targets: evals.release.invoker_proxy:make_handler
    """

    def setUp(self) -> None:
        handler = ip.make_handler("https://cp.invalid", ip.TokenCache(lambda: None))
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def status(self, method: str) -> int:
        request = urllib.request.Request(f"{self.base}/status", method=method, data=b"" if method == "POST" else None)
        try:
            with urllib.request.urlopen(request, timeout=10) as answer:
                return int(answer.status)
        except urllib.error.HTTPError as error:
            return int(error.code)

    def test_writes_are_refused(self) -> None:
        for method in ("POST", "PUT", "PATCH", "DELETE"):
            with self.subTest(method=method):
                self.assertEqual(self.status(method), 405)

    def test_a_read_without_a_token_fails_closed(self) -> None:
        self.assertEqual(self.status("GET"), 502)


if __name__ == "__main__":
    unittest.main()
