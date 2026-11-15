"""TEST DOUBLES of the supervisor's helper programs, one program per first argument.

``python fake_children.py <role> [...]`` where role is:

- ``hermes``: ``--version`` prints a version line; ``gateway run`` serves a fake Hermes API
  server on ``API_SERVER_PORT`` when ``API_SERVER_KEY`` has at least 16 characters (like
  Hermes), else stays up without a listener. Routes: ``/health``, ``/health/detailed``
  (bearer; Telegram state from ``FAKE_TELEGRAM_STATE``), ``/v1/chat/completions``
  (bearer) and ``POST /api/jobs/<id>/run`` (bearer).
- ``router``: ``/health`` of the routing proxy on ``A3_ROUTER_PORT``. ``FAKE_LOCAL=down``
  reports the local model down, ``FAKE_COOLDOWN=1`` a cloud cooldown, and
  ``FAKE_FAILOVERS=1`` a failover counter that grows on every call.
- ``tailscaled``: answers ``/localapi/v0/status`` on the socket under ``A3_TAILSCALE_DIR``
  with ``FAKE_TS_BACKEND`` (default ``Running``).
- ``tailscale``: ``up`` exits 1 when the key file holds ``invalid``, else 0.
- ``register``: prints the run-now line of two fake job ids.

Never part of the deployment. Standard library only.
"""

from __future__ import annotations

import json
import os
import signal
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from pathlib import Path
from typing import Any

STOP = threading.Event()


def _on_term(_signum: int, _frame: object) -> None:
    STOP.set()


def _serve(server: HTTPServer) -> int:
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    STOP.wait()
    server.shutdown()
    return 0


class _Json(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        return

    def reply(self, status: int, body: object) -> None:
        data = json.dumps(body).encode("ascii")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def hermes(args: list[str]) -> int:
    if "--version" in args:
        print("Hermes Agent v0.22.7 (test double)")
        return 0
    key = os.environ.get("API_SERVER_KEY", "")
    port = int(os.environ.get("API_SERVER_PORT", "0") or 0)
    print(json.dumps({"component": "fake-hermes", "kind": "start", "apiServer": len(key) >= 16}))
    sys.stdout.flush()
    if len(key) < 16 or not port:
        STOP.wait()
        return 0

    class Handler(_Json):
        def authorized(self) -> bool:
            return self.headers.get("Authorization") == f"Bearer {key}"

        def do_GET(self) -> None:
            if self.path == "/health":
                self.reply(200, {"status": "ok", "platform": "hermes-agent"})
            elif self.path == "/health/detailed" and self.authorized():
                platforms = {}
                if os.environ.get("TELEGRAM_BOT_TOKEN"):
                    platforms["telegram"] = {
                        "state": os.environ.get("FAKE_TELEGRAM_STATE", "connected")
                    }
                self.reply(200, {"status": "ok", "platforms": platforms})
            else:
                self.reply(401 if self.path.startswith("/health") else 404, {"error": "no"})

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            self.rfile.read(length)
            if not self.authorized():
                self.reply(401, {"error": "invalid key"})
            elif self.path == "/v1/chat/completions":
                print(json.dumps({"component": "fake-hermes", "kind": "chat_turn"}))
                sys.stdout.flush()
                message = {"role": "assistant", "content": "fake reply"}
                self.reply(200, {"choices": [{"message": message}]})
            elif self.path.startswith("/api/jobs/") and self.path.endswith("/run"):
                job_id = self.path.split("/")[3]
                print(json.dumps({"component": "fake-hermes", "kind": "job_triggered"}))
                sys.stdout.flush()
                self.reply(200, {"job": {"id": job_id, "enabled": True}})
            else:
                self.reply(404, {"error": "not found"})

    return _serve(ThreadingHTTPServer(("127.0.0.1", port), Handler))


def router(_args: list[str]) -> int:
    port = int(os.environ.get("A3_ROUTER_PORT", "8791"))
    calls = {"n": 0}

    class Handler(_Json):
        def do_GET(self) -> None:
            if self.path != "/health":
                self.reply(404, {})
                return
            calls["n"] += 1
            grow = os.environ.get("FAKE_FAILOVERS") == "1"
            self.reply(
                200,
                {
                    "status": "ok",
                    "local": {
                        "available": os.environ.get("FAKE_LOCAL", "up") != "down",
                        "lastChangeTs": "2026-11-15T00:00:00Z",
                        "lastChangeCause": "probe",
                    },
                    "cloud": {
                        "cooldownActive": os.environ.get("FAKE_COOLDOWN") == "1",
                        "cooldownRemainingSeconds": 60.0,
                    },
                    "simulate429": {"on": False, "sources": []},
                    "counters": {"failovers_total": calls["n"] if grow else 0},
                },
            )

    return _serve(ThreadingHTTPServer(("127.0.0.1", port), Handler))


def tailscaled(_args: list[str]) -> int:
    path = Path(os.environ["A3_TAILSCALE_DIR"]) / "tailscaled.sock"
    if path.exists():
        path.unlink()
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(str(path))
    listener.listen(8)
    listener.settimeout(0.2)
    body = json.dumps(
        {
            "BackendState": os.environ.get("FAKE_TS_BACKEND", "Running"),
            "Self": {"HostName": "csci599-a3"},
            "Peer": {},
        }
    ).encode("ascii")
    reply = (
        b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: "
        + str(len(body)).encode("ascii")
        + b"\r\nConnection: close\r\n\r\n"
        + body
    )
    while not STOP.is_set():
        try:
            connection, _ = listener.accept()
        except TimeoutError:
            continue
        except OSError:
            break
        with connection:
            try:
                connection.settimeout(2.0)
                connection.recv(4096)
                connection.sendall(reply)
            except OSError:
                pass
    listener.close()
    return 0


def tailscale(args: list[str]) -> int:
    key_file = ""
    for arg in args:
        if arg.startswith("--authkey=file:"):
            key_file = arg[len("--authkey=file:") :]
    try:
        key = Path(key_file).read_text(encoding="utf-8") if key_file else ""
    except OSError:
        key = ""
    if "up" in args and "invalid" in key:
        print("backend error: invalid key", file=sys.stderr)
        return 1
    return 0


def register(_args: list[str]) -> int:
    print(json.dumps({"component": "a3-state", "event": "register", "jobs": 3}))
    print("A3_RUN_NOW_JOBS=a3-briefing=0123456789ab,a3-recap=ba9876543210")
    return 0


ROLES = {
    "hermes": hermes,
    "router": router,
    "tailscaled": tailscaled,
    "tailscale": tailscale,
    "register": register,
}


def main() -> int:
    signal.signal(signal.SIGTERM, _on_term)
    signal.signal(signal.SIGINT, _on_term)
    role = sys.argv[1] if len(sys.argv) > 1 else ""
    return ROLES[role](sys.argv[2:])


if __name__ == "__main__":
    sys.exit(main())
