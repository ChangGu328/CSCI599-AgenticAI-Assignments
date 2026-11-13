"""A small loopback HTTP server for the run-now endpoint.

It exists so the endpoint can be used and tested before the web UI is built.
It adds nothing to the rules of ``RunNowEndpoint.handle``; it reads a bounded
body, calls ``handle`` and writes the reply. A request it answers without
calling ``handle`` (body too large, not HTTP, unknown method) gets the same
JSON reply shape and its log line through ``RunNowEndpoint.refuse``.
"""

from __future__ import annotations

import json
import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from a3_operator.run_now import MAX_BODY_BYTES, Reply, RunNowEndpoint, Settings

READ_TIMEOUT_SECONDS = 10


class OperatorServer(ThreadingHTTPServer):
    """The listening server; owns the endpoint object."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, settings: Settings, endpoint: RunNowEndpoint) -> None:
        self.endpoint = endpoint
        if ":" in settings.host:
            self.address_family = socket.AF_INET6
        super().__init__((settings.host, settings.port), OperatorHandler)


class OperatorHandler(BaseHTTPRequestHandler):
    server: OperatorServer
    timeout = READ_TIMEOUT_SECONDS
    server_version = "a3-operator"
    sys_version = ""

    def log_message(self, format: str, *args: object) -> None:
        """Nothing: the endpoint writes its own log line, without request text."""

    def _serve(self) -> None:
        endpoint = self.server.endpoint
        raw_length = (self.headers.get("Content-Length") or "0").strip()
        if "Transfer-Encoding" in self.headers or not (
            raw_length.isascii() and raw_length.isdigit()
        ):
            self._write(endpoint.refuse(400, "invalid_request"))
            return
        if int(raw_length) > MAX_BODY_BYTES:
            # Refused without reading the body.
            self._write(endpoint.refuse(413, "invalid_request"))
            return
        try:
            body = self.rfile.read(int(raw_length)) if int(raw_length) else b""
        except OSError:
            body = None
        if body is None or len(body) != int(raw_length):
            # The body did not arrive in full inside the read time limit.
            self._write(endpoint.refuse(400, "invalid_request"))
            return
        headers: dict[str, str] = {}
        for name, value in self.headers.items():
            headers.setdefault(name.lower(), value)
        self._write(endpoint.handle(self.command, self.path, headers, body))

    def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
        """Replace the HTML error page of ``http.server`` by the JSON reply, with a log line.

        The base class calls this for a request it cannot parse and for a
        method this class does not define.
        """
        endpoint = self.server.endpoint
        if code == 501:
            self._write(endpoint.refuse(405, "method_not_allowed", (("Allow", "POST"),)))
        else:
            self._write(endpoint.refuse(400, "invalid_request"))

    def _write(self, reply: Reply) -> None:
        data = json.dumps(reply.body, separators=(",", ":"), ensure_ascii=True).encode("ascii")
        self.close_connection = True
        if getattr(self, "request_version", "HTTP/0.9") == "HTTP/0.9":
            # No version was read from the request line. The base class writes
            # no status line and no headers for HTTP/0.9; every reply here has both.
            self.request_version = "HTTP/1.0"
        try:
            self.send_response(reply.status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            for name, value in reply.headers:
                self.send_header(name, value)
            self.end_headers()
            if getattr(self, "command", None) != "HEAD":
                # A reply to HEAD has the headers of the reply and no body.
                self.wfile.write(data)
        except OSError:
            # The caller went away; there is nobody to answer.
            pass

    do_GET = _serve  # noqa: N815
    do_HEAD = _serve  # noqa: N815
    do_POST = _serve  # noqa: N815
    do_PUT = _serve  # noqa: N815
    do_PATCH = _serve  # noqa: N815
    do_DELETE = _serve  # noqa: N815
    do_OPTIONS = _serve  # noqa: N815


def build_server(settings: Settings, endpoint: RunNowEndpoint | None = None) -> OperatorServer:
    """Bind the server. Raises ``OSError`` when the address cannot be used."""
    return OperatorServer(settings, endpoint if endpoint is not None else RunNowEndpoint(settings))
