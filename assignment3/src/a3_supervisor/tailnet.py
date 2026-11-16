"""Tailscale status and the bounded recovery of the local path (T-REL-09).

The supervisor reads the status of ``tailscaled`` from its local API over the Unix socket
(no command is spawned for a probe). When the router reports the local model down, the
recovery policy decides what to do:

- the local model is up, or the daemon is not ready yet: nothing;
- the laptop node is offline in the tailnet: nothing (an offline laptop is expected);
- the node needs a login: ``tailscale up`` again, bounded;
- the laptop is online and the daemon runs: a fresh request through the SOCKS path
  confirms the failure first; a transport failure restarts ``tailscaled`` alone, at most
  ``limit`` times per hour; a reachable Ollama that lacks the model is a missing model and
  gets nothing.

The container is never restarted for the local path. Standard library only.
"""

from __future__ import annotations

import http.client
import json
import socket
import struct
import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

HOUR = 3600.0


class _UnixConnection(http.client.HTTPConnection):
    def __init__(self, path: str, timeout: float) -> None:
        super().__init__("local-tailscaled.sock", timeout=timeout)
        self._path = path

    def connect(self) -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        sock.connect(self._path)
        self.sock = sock


def local_api_status(socket_path: str, timeout: float = 3.0) -> dict[str, Any] | None:
    """The ``/localapi/v0/status`` document, or None when the daemon does not answer."""
    connection = _UnixConnection(socket_path, timeout)
    try:
        connection.request("GET", "/localapi/v0/status", headers={"Host": "local-tailscaled.sock"})
        response = connection.getresponse()
        if response.status != 200:
            return None
        data = json.loads(response.read(4 * 1024 * 1024))
    except (OSError, http.client.HTTPException, ValueError):
        return None
    finally:
        connection.close()
    return data if isinstance(data, dict) else None


def laptop_host(local_base_url: str) -> str:
    return (urlsplit(local_base_url).hostname or "").lower()


def summarize(status: Mapping[str, Any] | None, laptop: str) -> dict[str, Any]:
    """Backend state, own node name and whether the laptop node is online. No addresses."""
    if not isinstance(status, Mapping):
        return {"backend": None, "selfName": None, "laptopOnline": None}
    own = status.get("Self")
    self_name = own.get("HostName") if isinstance(own, Mapping) else None
    online: bool | None = None
    peers = status.get("Peer")
    if isinstance(peers, Mapping) and laptop:
        for peer in peers.values():
            if not isinstance(peer, Mapping):
                continue
            names = {
                str(peer.get("DNSName", "")).rstrip(".").lower(),
                str(peer.get("DNSName", "")).split(".", 1)[0].lower(),
                str(peer.get("HostName", "")).lower(),
            }
            addresses = {str(item) for item in peer.get("TailscaleIPs") or [] if item}
            if laptop in names or laptop in addresses:
                online = bool(peer.get("Online"))
                break
    backend = status.get("BackendState")
    return {
        "backend": backend if isinstance(backend, str) else None,
        "selfName": self_name if isinstance(self_name, str) else None,
        "laptopOnline": online,
    }


def socks_probe(
    socks: str, target_host: str, target_port: int, model: str, timeout: float = 5.0
) -> str:
    """One fresh request to Ollama through the SOCKS5 path.

    Returns ``ok``, ``model_missing``, ``http_error`` or ``unreachable``.
    """
    host, _, port_text = socks.rpartition(":")
    try:
        port = int(port_text)
        sock = socket.create_connection((host or "127.0.0.1", port), timeout=timeout)
    except (OSError, ValueError):
        return "unreachable"
    try:
        sock.settimeout(timeout)
        sock.sendall(b"\x05\x01\x00")
        if sock.recv(2) != b"\x05\x00":
            return "unreachable"
        name = target_host.encode("idna")
        sock.sendall(
            b"\x05\x01\x00\x03" + bytes([len(name)]) + name + struct.pack(">H", target_port)
        )
        reply = sock.recv(4)
        if len(reply) < 2 or reply[1] != 0:
            return "unreachable"
        kind = reply[3] if len(reply) > 3 else 1
        rest = {1: 4 + 2, 4: 16 + 2}.get(kind)
        if rest is None:
            size = sock.recv(1)
            rest = (size[0] if size else 0) + 2
        sock.recv(rest)
        request = (
            f"GET /api/tags HTTP/1.1\r\nHost: {target_host}:{target_port}\r\n"
            "Accept: application/json\r\nConnection: close\r\n\r\n"
        ).encode("ascii")
        sock.sendall(request)
        chunks: list[bytes] = []
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            chunk = sock.recv(65536)
            if not chunk:
                break
            chunks.append(chunk)
            if sum(len(item) for item in chunks) > 4 * 1024 * 1024:
                break
    except (OSError, UnicodeError):
        return "unreachable"
    finally:
        sock.close()
    raw = b"".join(chunks)
    head, _, body = raw.partition(b"\r\n\r\n")
    if not head.startswith(b"HTTP/1.") or b" 200 " not in head.split(b"\r\n", 1)[0] + b" ":
        return "http_error" if head else "unreachable"
    try:
        data = json.loads(body.decode("utf-8", errors="replace") or "{}")
    except ValueError:
        return "http_error"
    names = {str(item.get("name", "")) for item in data.get("models", []) if isinstance(item, dict)}
    return "ok" if model in names else "model_missing"


@dataclass(frozen=True)
class Observation:
    local_available: bool | None
    backend: str | None
    laptop_online: bool | None


@dataclass(frozen=True)
class Decision:
    action: str
    reason: str


class RecoveryPolicy:
    """Decides the recovery action for the local path; at most ``limit`` actions per hour."""

    def __init__(self, limit: int, clock: Callable[[], float] = time.monotonic) -> None:
        self._limit = limit
        self._clock = clock
        self._actions: deque[float] = deque()

    def actions_in_last_hour(self) -> int:
        now = self._clock()
        while self._actions and now - self._actions[0] > HOUR:
            self._actions.popleft()
        return len(self._actions)

    def decide(self, seen: Observation, confirm: Callable[[], str]) -> Decision:
        if seen.local_available is not False:
            return Decision("none", "local_up_or_unknown")
        if seen.backend is None:
            return Decision("none", "daemon_not_ready")
        if seen.backend in ("NeedsLogin", "NeedsMachineAuth", "Stopped"):
            if self.actions_in_last_hour() >= self._limit:
                return Decision("none", "hourly_limit_reached")
            self._actions.append(self._clock())
            return Decision("tailscale_up", f"backend_{seen.backend}")
        if seen.backend != "Running":
            return Decision("none", f"backend_{seen.backend}")
        if seen.laptop_online is not True:
            # Offline, or not in the tailnet status at all: an offline laptop is expected
            # and is never a reason to restart anything.
            return Decision("none", "laptop_offline_or_not_seen")
        if self.actions_in_last_hour() >= self._limit:
            return Decision("none", "hourly_limit_reached")
        outcome = confirm()
        if outcome == "ok":
            return Decision("none", "fresh_request_succeeded")
        if outcome == "model_missing":
            return Decision("none", "model_missing")
        if outcome == "http_error":
            return Decision("none", "ollama_http_error")
        self._actions.append(self._clock())
        return Decision("restart_tailscaled", "transport_failure_confirmed")
