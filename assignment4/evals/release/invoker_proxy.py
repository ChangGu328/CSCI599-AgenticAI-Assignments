"""A local read-only proxy that shows the private counterparty's pages to the demo driver's browser (ADR 0169).

    python3 -m evals.release.invoker_proxy --target URL [--port 58599]

counterparty is deployed private (it needs invoker authentication), so a browser cannot open its status page. Beat 1
of the storyboard shows that page; the first T-GATE-82 run found it empty. This proxy listens on 127.0.0.1 only,
answers GET and HEAD by forwarding them to the target with the caller's identity token
(deploy.cloud.live_web.identity_token, `gcloud auth print-identity-token`), and refuses every other method with 405.
The token stays in memory and is fetched again after TOKEN_SECONDS (identity tokens last an hour). The service sees
an ordinary authenticated request: the page it serves, its revision and its process start are its own.
"""

from __future__ import annotations

import argparse
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from deploy.cloud.live_web import identity_token
from deploy.cloud.runner import SubprocessRunner

LISTEN_HOST = "127.0.0.1"
DEFAULT_PORT = 58599
TOKEN_SECONDS = 1800.0
FORWARDED_HEADERS = ("Accept", "Accept-Language", "User-Agent")
RETURNED_HEADERS = ("Content-Type", "Cache-Control")
TIMEOUT_SECONDS = 60.0


class TokenCache:
    """One token at a time, fetched again once it is TOKEN_SECONDS old."""

    def __init__(self, fetch: Callable[[], str | None], clock: Callable[[], float] = time.monotonic) -> None:
        self._fetch = fetch
        self._clock = clock
        self._token: str | None = None
        self._at = 0.0
        self._lock = threading.Lock()

    def get(self) -> str | None:
        with self._lock:
            if self._token is None or self._clock() - self._at >= TOKEN_SECONDS:
                self._token = self._fetch()
                self._at = self._clock()
            return self._token


def target_url(target: str, path: str) -> str:
    """The target's URL for a request path; the target must be https and the path must start with '/'."""
    parts = urlsplit(target)
    if parts.scheme != "https" or not parts.netloc or parts.path not in ("", "/"):
        raise ValueError("the target must be an https origin without a path")
    if not path.startswith("/") or path.startswith("//"):
        raise ValueError("the request path must start with a single '/'")
    return f"https://{parts.netloc}{path}"


def make_handler(target: str, tokens: TokenCache) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def _forward(self, send_body: bool) -> None:
            try:
                url = target_url(target, self.path)
            except ValueError:
                self.send_error(400)
                return
            token = tokens.get()
            if token is None:
                self.send_error(502, "no identity token")
                return
            headers = {name: self.headers[name] for name in FORWARDED_HEADERS if self.headers.get(name)}
            headers["Authorization"] = f"Bearer {token}"
            request = urllib.request.Request(url, headers=headers, method=self.command)
            try:
                with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as answer:
                    status, returned, body = answer.status, answer.headers, answer.read()
            except urllib.error.HTTPError as error:
                status, returned, body = error.code, error.headers, error.read()
            except OSError:
                self.send_error(502, "the target did not answer")
                return
            self.send_response(status)
            for name in RETURNED_HEADERS:
                if returned.get(name):
                    self.send_header(name, returned[name])
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if send_body:
                self.wfile.write(body)

        def do_GET(self) -> None:
            self._forward(True)

        def do_HEAD(self) -> None:
            self._forward(False)

        def _refuse(self) -> None:
            self.send_error(405)

        do_POST = do_PUT = do_PATCH = do_DELETE = _refuse  # noqa: N815

        def log_message(self, format: str, *args: object) -> None:
            sys.stderr.write(
                f"invoker_proxy: {self.command} {self.path.split('?', 1)[0]} {args[1] if len(args) > 1 else ''}\n"
            )

    return Handler


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m evals.release.invoker_proxy")
    parser.add_argument("--target", required=True, help="the private service's https URL")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = parser.parse_args(argv)
    try:
        target_url(args.target, "/")
    except ValueError as error:
        parser.error(str(error))
    runner = SubprocessRunner()
    tokens = TokenCache(lambda: identity_token(runner, "", account=None, audience=None))
    server = ThreadingHTTPServer((LISTEN_HOST, args.port), make_handler(args.target, tokens))
    print(f"invoker_proxy: listening on http://{LISTEN_HOST}:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
