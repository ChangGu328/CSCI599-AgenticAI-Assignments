# Adapted from Assignment3_local_Gemma_scripts.zip, Hermes/web_ui.py (CSCI 599 Assignment 3 local-Gemma handout, Part 1, 2026-11-06) - the instructor's threaded reverse proxy, narrowed to /v1/* with a key check and a local /health.
# ruff: noqa: E501 - only the attribution line above is long; its wording is fixed.
"""HTTP server of the web UI.

Routes:

- ``GET /`` and ``GET /index.html``: the chat page.
- ``GET /health``: the supervisor's status, always HTTP 200 while this server runs.
- ``/v1/*`` (GET and POST): the bearer key is checked here first, in constant time over
  SHA-256 digests; no key or a wrong key gets HTTP 401 even while Hermes is down, and a
  missing or short server key gets HTTP 503 with "chat unavailable". A request with the
  right key is forwarded to the Hermes API server on loopback (Authorization,
  Content-Type and Accept headers only; body at most ``MAX_CHAT_BODY`` bytes).
- ``POST /operator/run-now``: forwarded to the run-now operator endpoint on loopback,
  with Authorization, Content-Type and Origin, body at most 1024 bytes. The operator
  checks its own key and rules.
- Anything else: HTTP 404.

Other Hermes routes (``/api/*``, for example job creation) are not forwarded. One JSON log
line per request except ``/health``, with no body, query or header value.
"""

from __future__ import annotations

import hashlib
import hmac
import http.client
import json
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from a3_web import COMPONENT
from a3_web.page import CHAT_HTML

MIN_API_KEY_LENGTH = 16
MAX_CHAT_BODY = 2 * 1024 * 1024
MAX_OPERATOR_BODY = 1024
REQUEST_SOCKET_TIMEOUT = 30.0
FORWARDED_CHAT_HEADERS = ("Authorization", "Content-Type", "Accept")
FORWARDED_OPERATOR_HEADERS = ("Authorization", "Content-Type", "Origin")
HOP_HEADERS = frozenset(
    {"connection", "keep-alive", "transfer-encoding", "te", "trailer", "upgrade", "content-length"}
)
OPERATOR_PATH = "/operator/run-now"


def usable_api_key(key: str | None) -> bool:
    return isinstance(key, str) and len(key.strip()) >= MIN_API_KEY_LENGTH


def key_matches(header: str | None, key: str) -> bool:
    """True when ``header`` is ``Bearer <key>``; the scheme name is case-insensitive."""
    if not isinstance(header, str):
        return False
    scheme, _, presented = header.strip().partition(" ")
    if scheme.lower() != "bearer":
        return False
    left = hashlib.sha256(presented.strip().encode("utf-8", "surrogatepass")).digest()
    right = hashlib.sha256(key.strip().encode("utf-8", "surrogatepass")).digest()
    return hmac.compare_digest(left, right)


@dataclass
class WebConfig:
    host: str
    port: int
    hermes_port: int
    operator_port: int
    proxy_timeout: float
    api_key: Callable[[], str | None]
    health: Callable[[], dict[str, Any]]
    log: Callable[..., None]

    def __repr__(self) -> str:
        return f"WebConfig(host={self.host!r}, port={self.port})"


def _error_body(status: int, message: str, code: str) -> bytes:
    return json.dumps(
        {"error": {"message": message, "code": code, "status": status}}, ensure_ascii=True
    ).encode("ascii")


class Handler(BaseHTTPRequestHandler):
    server_version = "a3-web"
    sys_version = ""
    protocol_version = "HTTP/1.1"

    @property
    def config(self) -> WebConfig:
        config: WebConfig = self.server.config  # type: ignore[attr-defined]
        return config

    def setup(self) -> None:
        super().setup()
        self.connection.settimeout(REQUEST_SOCKET_TIMEOUT)

    def log_message(self, format: str, *args: Any) -> None:
        """The default access log is replaced by one JSON line per request."""

    def _send(
        self,
        status: int,
        body: bytes,
        content_type: str = "application/json",
        extra: Mapping[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for name, value in (extra or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _record(self, status: int, started: float) -> None:
        path = self.path.partition("?")[0]
        if path == "/health":
            return
        self.config.log(
            "web_request",
            method=self.command,
            path=path if path.startswith(("/v1/", OPERATOR_PATH)) or path == "/" else "other",
            status=status,
            latencyMs=int((time.monotonic() - started) * 1000),
        )

    def _read_body(self, limit: int) -> bytes | None:
        """The request body, or None after an error reply was sent."""
        if self.headers.get("Transfer-Encoding"):
            self._send(411, _error_body(411, "Content-Length is required.", "length_required"))
            return None
        raw = self.headers.get("Content-Length", "0") or "0"
        if not raw.isascii() or not raw.isdigit():
            self._send(400, _error_body(400, "Invalid Content-Length.", "invalid_request"))
            return None
        length = int(raw)
        if length > limit:
            self._send(413, _error_body(413, "Request body too large.", "too_large"))
            self.close_connection = True
            return None
        try:
            body = self.rfile.read(length) if length else b""
        except OSError:
            self.close_connection = True
            return None
        if len(body) != length:
            self.close_connection = True
            return None
        return body

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        started = time.monotonic()
        path = self.path.partition("?")[0]
        if path in ("/", "/index.html"):
            self._send(200, CHAT_HTML.encode("ascii"), "text/html; charset=utf-8")
            self._record(200, started)
        elif path == "/health":
            try:
                payload = self.config.health()
            except Exception as error:  # noqa: BLE001 - /health must answer whatever happens
                payload = {"status": "degraded", "error": type(error).__name__}
            self._send(200, json.dumps(payload, ensure_ascii=True, default=str).encode("ascii"))
        elif path.startswith("/v1/"):
            self._chat(started, b"")
        else:
            self._send(404, _error_body(404, "Not found.", "not_found"))
            self._record(404, started)

    def do_POST(self) -> None:
        started = time.monotonic()
        path = self.path.partition("?")[0]
        if path.startswith("/v1/"):
            body = self._read_body(MAX_CHAT_BODY)
            if body is None:
                self._record(400, started)
                return
            self._chat(started, body)
        elif path == OPERATOR_PATH:
            body = self._read_body(MAX_OPERATOR_BODY)
            if body is None:
                self._record(400, started)
                return
            status = self._forward(
                self.config.operator_port, OPERATOR_PATH, body, FORWARDED_OPERATOR_HEADERS, 15.0
            )
            self._record(status, started)
        else:
            self._send(404, _error_body(404, "Not found.", "not_found"))
            self._record(404, started)

    def do_PUT(self) -> None:
        self._method_not_allowed()

    def do_DELETE(self) -> None:
        self._method_not_allowed()

    def do_PATCH(self) -> None:
        self._method_not_allowed()

    def do_OPTIONS(self) -> None:
        self._method_not_allowed()

    def _method_not_allowed(self) -> None:
        started = time.monotonic()
        self._send(405, _error_body(405, "Method not allowed.", "method_not_allowed"))
        self._record(405, started)

    def _chat(self, started: float, body: bytes) -> None:
        key = self.config.api_key()
        if not usable_api_key(key):
            self._send(
                503,
                _error_body(
                    503,
                    "Chat is unavailable: the API server key is not configured on the instance.",
                    "chat_unavailable",
                ),
            )
            self._record(503, started)
            return
        assert key is not None
        if not key_matches(self.headers.get("Authorization"), key):
            self._send(
                401,
                _error_body(401, "Missing or wrong API key.", "invalid_api_key"),
                extra={"WWW-Authenticate": "Bearer"},
            )
            self._record(401, started)
            return
        status = self._forward(
            self.config.hermes_port,
            self.path,
            body if self.command == "POST" else None,
            FORWARDED_CHAT_HEADERS,
            self.config.proxy_timeout,
        )
        self._record(status, started)

    def _forward(
        self,
        port: int,
        path: str,
        body: bytes | None,
        headers: tuple[str, ...],
        timeout: float,
    ) -> int:
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
        forwarded = {name: value for name in headers if (value := self.headers.get(name))}
        try:
            connection.request(self.command, path, body=body, headers=forwarded)
            response = connection.getresponse()
            payload = response.read()
        except (OSError, http.client.HTTPException) as error:
            connection.close()
            reason = "timeout" if isinstance(error, TimeoutError) else "unavailable"
            status = 504 if reason == "timeout" else 503
            self._send(
                status,
                _error_body(
                    status,
                    "The agent is starting or unavailable; try again in a minute."
                    if reason == "unavailable"
                    else "The agent did not answer in time.",
                    f"upstream_{reason}",
                ),
            )
            return status
        connection.close()
        extra = {
            name: value
            for name, value in response.getheaders()
            if name.lower() not in HOP_HEADERS and name.lower() != "content-type"
        }
        content_type = response.getheader("Content-Type") or "application/json"
        self._send(response.status, payload, content_type, extra)
        return int(response.status)


class WebServer:
    """The web UI server, run on a daemon thread inside the supervisor."""

    def __init__(self, config: WebConfig) -> None:
        self.config = config
        self._server = ThreadingHTTPServer((config.host, config.port), Handler)
        self._server.daemon_threads = True
        self._server.config = config  # type: ignore[attr-defined]
        self._thread: threading.Thread | None = None

    @property
    def port(self) -> int:
        return int(self._server.server_address[1])

    def start(self) -> None:
        self._thread = threading.Thread(target=self._server.serve_forever, name=COMPONENT)
        self._thread.daemon = True
        self._thread.start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
