"""Tell the routing proxy which platform a session belongs to.

ADR 0034 item D8, source option S1. The proxy sees a Hermes ``session_id``
header and nothing that separates a cron job from a command-line turn. Hermes
calls two observer hooks immediately before a model request, with keyword
arguments:

- ``pre_api_request`` (main agent calls): ``session_id`` and ``platform``;
- ``pre_auxiliary_call`` (title, compression and other helper calls):
  ``aux_task``.

Each hook posts one small JSON report to a loopback endpoint of the proxy. The
proxy keeps the reports for a bounded time and labels its log lines with them.

A hook must never delay or fail a model request:

- the address comes from ``A3_ROUTER_SOURCE_URL``; without it nothing is sent;
- only a plain ``http`` address on this host is used, and a name is connected
  to only where it resolves to a loopback address;
- one report has ``A3_ROUTER_SOURCE_TIMEOUT_SECONDS`` in all (default 0.25 s):
  one deadline covers connecting, sending and waiting for the reply head, and
  it is checked again before every read, so a proxy that answers slowly but
  steadily is cut off like one that does not answer;
- the reply body is not read: the proxy stores a report before it writes the
  first byte of its reply, so the head is enough;
- after a report that ran out of time, no report is tried for a pause, so a
  proxy that hangs or crawls costs one time limit and then nothing;
- a proxy that is down refuses the connection at once;
- every error is swallowed; the hook returns None.

Only the session id, the platform name and the helper task name are sent. No
message text, no header and no credential is read or sent. Nothing is logged.
Standard library only; ``http.client`` is used directly because it ignores
proxy environment variables and follows no redirect.
"""

from __future__ import annotations

import http.client
import ipaddress
import json
import math
import os
import re
import socket
import threading
import time
from collections.abc import Callable, Mapping
from typing import Any
from urllib.parse import urlsplit

ENV_URL = "A3_ROUTER_SOURCE_URL"
ENV_TIMEOUT = "A3_ROUTER_SOURCE_TIMEOUT_SECONDS"
# The path of the proxy endpoint, used when the address names none.
DOCUMENTED_PATH = "/admin/source"
DEFAULT_TIMEOUT_SECONDS = 0.25
MIN_TIMEOUT_SECONDS = 0.05
MAX_TIMEOUT_SECONDS = 2.0
PAUSE_AFTER_TIMEOUT_SECONDS = 5.0
MAX_SESSION_ID_CHARS = 256
# The reply head of the proxy is under 200 bytes; reading stops here at the latest.
MAX_REPLY_HEAD_BYTES = 8192

HOOK_PRE_API_REQUEST = "pre_api_request"
HOOK_PRE_AUXILIARY_CALL = "pre_auxiliary_call"

# The same shapes the proxy accepts; anything else is not worth a request.
_PLATFORM_RE = re.compile(r"[a-z][a-z0-9_]{0,31}")
_TASK_RE = re.compile(r"[a-z][a-z0-9_]{0,63}")

Address = tuple[str, int, str]


def parse_address(raw: str | None) -> Address | None:
    """(host, port, path) of a plain loopback ``http`` URL with a port, else None."""
    text = (raw or "").strip()
    if not text:
        return None
    try:
        parts = urlsplit(text)
        port = parts.port
        host = parts.hostname or ""
    except ValueError:
        return None
    if parts.scheme != "http" or not port or parts.username or parts.password:
        return None
    if parts.query or parts.fragment:
        return None
    if host != "localhost":
        try:
            if not ipaddress.ip_address(host).is_loopback:
                return None
        except ValueError:
            return None
    path = parts.path if parts.path not in ("", "/") else DOCUMENTED_PATH
    return host, port, path


def parse_timeout(raw: str | None) -> float:
    """The time one report may take, inside fixed bounds; the default when unusable."""
    try:
        value = float((raw or "").strip())
    except ValueError:
        return DEFAULT_TIMEOUT_SECONDS
    if not math.isfinite(value) or value <= 0:
        return DEFAULT_TIMEOUT_SECONDS
    return min(MAX_TIMEOUT_SECONDS, max(MIN_TIMEOUT_SECONDS, value))


class SourceReporter:
    """The two hook callbacks and the state of the pause after a timeout."""

    def __init__(
        self,
        env: Mapping[str, str] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._env = env
        self._clock = clock
        self._lock = threading.Lock()
        # Value of the clock before which no report is tried.
        self.pause_until = 0.0

    def on_pre_api_request(self, **kwargs: Any) -> None:
        """Hermes hook ``pre_api_request``: report session id and platform."""
        try:
            session_id = kwargs.get("session_id")
            platform = kwargs.get("platform")
            if not isinstance(session_id, str) or not isinstance(platform, str):
                return
            label = platform.strip().lower()
            if not 0 < len(session_id) <= MAX_SESSION_ID_CHARS or not _PLATFORM_RE.fullmatch(label):
                return
            self._post({"kind": "session", "session_id": session_id, "platform": label})
        except Exception:  # noqa: BLE001 - a hook never raises into Hermes
            return

    def on_pre_auxiliary_call(self, **kwargs: Any) -> None:
        """Hermes hook ``pre_auxiliary_call``: report the helper task name."""
        try:
            task = kwargs.get("aux_task")
            if not isinstance(task, str):
                return
            name = task.strip().lower()
            if not _TASK_RE.fullmatch(name):
                return
            self._post({"kind": "helper", "task": name})
        except Exception:  # noqa: BLE001 - a hook never raises into Hermes
            return

    def _post(self, payload: dict[str, str]) -> None:
        env = os.environ if self._env is None else self._env
        address = parse_address(env.get(ENV_URL))
        if address is None:
            return
        with self._lock:
            if self._clock() < self.pause_until:
                return
        timeout = parse_timeout(env.get(ENV_TIMEOUT))
        try:
            _send(address, json.dumps(payload, ensure_ascii=True).encode("ascii"), timeout)
        except TimeoutError:
            with self._lock:
                self.pause_until = self._clock() + PAUSE_AFTER_TIMEOUT_SECONDS
        except (OSError, http.client.HTTPException):
            # Refused or broken at once: nothing was waited for, so no pause.
            return


def _send(address: Address, body: bytes, timeout: float) -> None:
    """One POST with ``timeout`` seconds in all. The reply status is not used.

    Raises ``TimeoutError`` when the deadline passes at any step.
    """
    host, port, path = address
    deadline = time.monotonic() + timeout
    connection = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        # With a socket in place ``http.client`` does not connect by itself.
        sock = _connect(host, port, deadline)
        connection.sock = sock
        sock.settimeout(_remaining(deadline))
        headers = {"Content-Type": "application/json", "Connection": "close"}
        # Head and body leave in one ``sendall``, whose timeout covers the whole send.
        connection.request("POST", path, body=body, headers=headers)
        _read_reply_head(sock, deadline)
    finally:
        connection.close()


def _remaining(deadline: float) -> float:
    """Seconds left until ``deadline``; ``TimeoutError`` when none are."""
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError
    return remaining


def _connect(host: str, port: int, deadline: float) -> socket.socket:
    """Connect to the first loopback address of ``host`` that accepts, inside the deadline."""
    last_error: OSError | None = None
    for family, kind, proto, _, sockaddr in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM):
        try:
            if not ipaddress.ip_address(str(sockaddr[0]).split("%", 1)[0]).is_loopback:
                continue
        except ValueError:
            continue
        remaining = _remaining(deadline)
        sock = socket.socket(family, kind, proto)
        try:
            sock.settimeout(remaining)
            sock.connect(sockaddr)
        except OSError as error:
            sock.close()
            last_error = error
            continue
        return sock
    raise last_error or OSError("no loopback address")


def _read_reply_head(sock: socket.socket, deadline: float) -> None:
    """Read until the end of the reply head, the end of the stream, or the deadline.

    The time left is worked out again before every read, so many small pieces
    cannot add up to more than the deadline.
    """
    seen = b""
    while b"\r\n\r\n" not in seen and len(seen) < MAX_REPLY_HEAD_BYTES:
        sock.settimeout(_remaining(deadline))
        piece = sock.recv(1024)
        if not piece:
            return
        seen += piece


_REPORTER = SourceReporter()


def register_hooks(ctx: Any) -> bool:
    """Register both hooks with the Hermes plugin context.

    Returns False, and leaves the rest of the plugin untouched, when the
    context has no ``register_hook`` or refuses a registration.
    """
    register_hook = getattr(ctx, "register_hook", None)
    if not callable(register_hook):
        return False
    try:
        register_hook(HOOK_PRE_API_REQUEST, _REPORTER.on_pre_api_request)
        register_hook(HOOK_PRE_AUXILIARY_CALL, _REPORTER.on_pre_auxiliary_call)
    except Exception:  # noqa: BLE001 - the tools must load without the hooks
        return False
    return True
