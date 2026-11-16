"""Test harness: run the real start supervisor as a process against test doubles.

``World`` holds one temporary directory, the fake Cloud Storage and metadata server of
``tests/state/fakes.py`` (optionally a second one for storage only), a fake Secret Manager,
and wrapper scripts that start the test doubles of ``fake_children.py`` in place of
Hermes, the router, tailscaled and tailscale. The broker, the operator endpoint and the
``a3_state`` restore, seed and sync commands are the real ones. Every value below is a
test value; none is a real credential.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from state.fakes import TOKEN_SENTINEL, FakeGcsServer

ROOT = Path(__file__).resolve().parents[2]
FAKES = Path(__file__).resolve().parent / "fake_children.py"
PROJECT = "test-project"
# Test values, derived from a label so that no literal reads like a credential to the
# secret scanners. They open nothing: every service they reach is a test double.
API_KEY = hashlib.sha256(b"a3 test api server value").hexdigest()[:32]
OPERATOR_KEY = hashlib.sha256(b"a3 test operator value").hexdigest()

HEALTHY_SECRETS: dict[str, str] = {
    "csci599-a3-api-server-key": API_KEY,
    "csci599-a3-operator-key": OPERATOR_KEY,
    "csci599-a3-telegram-bot-token": "TEST-TELEGRAM-TOKEN-NOT-REAL",
    "csci599-a3-tavily-api-key": "TEST-SEARCH-KEY-NOT-REAL",
    "csci599-a3-google-oauth-client": json.dumps({"installed": {"client_id": "test-client"}}),
    "csci599-a3-google-token": json.dumps({"token": "test-access", "scopes": []}),
    "csci599-a3-chatgpt-auth": json.dumps({"providers": {"openai-codex": {"test": True}}}),
    "csci599-a3-tailscale-authkey": "TEST-TS-KEY-NOT-REAL",
    "csci599-a3-owner-settings": json.dumps(
        {"A3_LOCAL_BASE_URL": "http://127.0.0.1:9", "TELEGRAM_ALLOWED_USERS": "1000"}
    ),
}


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class FakeSecretManager:
    """TEST DOUBLE of the Secret Manager REST API on loopback (latest-version access)."""

    def __init__(self, secrets: Mapping[str, str]) -> None:
        self.secrets = dict(secrets)
        self.reads = 0
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def do_GET(self) -> None:
                fake.reads += 1
                parts = self.path.split("/")
                status: int = 404
                body: dict[str, Any] = {"error": {"code": 404}}
                if self.headers.get("Authorization") != f"Bearer {TOKEN_SENTINEL}":
                    status, body = 401, {"error": {"code": 401}}
                elif len(parts) >= 8 and parts[3] == PROJECT and parts[4] == "secrets":
                    name, version = parts[5], parts[7]
                    value = fake.secrets.get(name)
                    if value is not None and version == "latest:access":
                        data = base64.b64encode(value.encode("utf-8")).decode("ascii")
                        status, body = (
                            200,
                            {
                                "name": f"projects/{PROJECT}/secrets/{name}/versions/1",
                                "payload": {"data": data},
                            },
                        )
                    elif value is not None and version == "1":
                        status, body = 200, {"createTime": "2026-11-15T00:00:00Z"}
                raw = json.dumps(body).encode("ascii")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()


class World:
    def __init__(
        self,
        tmp: Path,
        *,
        secrets: Mapping[str, str] | None = None,
        separate_storage: bool = False,
        extra_env: Mapping[str, str] | None = None,
    ) -> None:
        self.tmp = tmp
        self.gcs = FakeGcsServer(persist_dir=tmp / "bucket").start()
        self.storage = (
            FakeGcsServer(bucket=self.gcs.bucket).start() if separate_storage else self.gcs
        )
        self.secret_manager = FakeSecretManager(HEALTHY_SECRETS if secrets is None else secrets)
        self.extra_env = dict(extra_env or {})
        self.ports = {name: free_port() for name in ("web", "api", "router", "broker", "operator")}
        self.process: subprocess.Popen[bytes] | None = None
        self.log_path = tmp / "supervisor.log"
        bins = tmp / "bin"
        bins.mkdir()
        self.bins = {
            name: self._wrapper(bins, name) for name in ("hermes", "tailscaled", "tailscale")
        }
        skills = tmp / "image-skills" / "deadline-radar"
        skills.mkdir(parents=True)
        (skills / "SKILL.md").write_text("---\nname: deadline-radar\n---\n", encoding="utf-8")

    def _wrapper(self, folder: Path, role: str) -> str:
        path = folder / role
        path.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" "{FAKES}" {role} "$@"\n', encoding="utf-8"
        )
        path.chmod(0o755)
        return str(path)

    def env(self) -> dict[str, str]:
        t = self.tmp
        python = sys.executable
        commands = {
            "router": [python, str(FAKES), "router"],
            "state_register": [python, str(FAKES), "register"],
        }
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(t / "user-home"),
            "PYTHONPATH": os.pathsep.join([str(ROOT / "src"), str(ROOT)]),
            "PORT": str(self.ports["web"]),
            "A3_WEB_HOST": "127.0.0.1",
            "A3_HERMES_API_PORT": str(self.ports["api"]),
            "A3_ROUTER_PORT": str(self.ports["router"]),
            "A3_BROKER_PORT": str(self.ports["broker"]),
            "A3_OPERATOR_PORT": str(self.ports["operator"]),
            "HERMES_HOME": str(t / "hermes-home"),
            "A3_STATE_RUNTIME_DIR": str(t / "state-run"),
            "A3_SUP_RUNTIME_DIR": str(t / "sup-run"),
            "A3_TAILSCALE_DIR": str(t / "tailscale"),
            "A3_APP_DIR": str(ROOT),
            "A3_SKILL_SOURCE_DIR": str(t / "image-skills"),
            "A3_PYTHON": python,
            "A3_HERMES_BIN": self.bins["hermes"],
            "A3_TAILSCALED_BIN": self.bins["tailscaled"],
            "A3_TAILSCALE_BIN": self.bins["tailscale"],
            "A3_CHILD_COMMANDS_JSON": json.dumps(commands),
            "A3_GCP_PROJECT": PROJECT,
            "A3_SECRET_MANAGER_ENDPOINT": self.secret_manager.url,
            "A3_STATE_METADATA_ENDPOINT": self.gcs.url,
            "A3_STATE_GCS_ENDPOINT": self.storage.url,
            "A3_STATE_BUCKET": self.gcs.bucket,
            "A3_STATE_RESTORE_WAIT_SECONDS": "0",
            "A3_STATE_POLL_SECONDS": "0.2",
            "A3_STATE_MIN_INTERVAL_SECONDS": "0",
            "A3_STATE_SHUTDOWN_TIMEOUT_SECONDS": "5",
            "A3_STATE_HTTP_TIMEOUT_SECONDS": "2",
            "A3_HTTP_TIMEOUT_SECONDS": "2",
            "A3_HEALTH_POLL_SECONDS": "0.3",
            "A3_CONTROL_POLL_SECONDS": "0.3",
            "A3_SECRET_REFRESH_SECONDS": "1",
            "A3_ALIGN_GATEWAY_START": "0",
            "A3_RESTART_FIRST_BACKOFF_SECONDS": "0.2",
            "A3_RESTART_MIN_UPTIME_SECONDS": "0",
            "A3_SHUTDOWN_GATEWAY_SECONDS": "3",
            "A3_SHUTDOWN_HELPER_SECONDS": "3",
            "A3_BUILD_ID": "test-build",
        }
        env.update(self.extra_env)
        return env

    def start(self) -> None:
        stream = self.log_path.open("wb")
        self.process = subprocess.Popen(
            [sys.executable, "-m", "a3_supervisor"],
            env=self.env(),
            cwd=str(self.tmp),
            stdout=stream,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        stream.close()

    # --- reading ---

    def lines(self) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        try:
            text = self.log_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return records
        for line in text.splitlines():
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict):
                records.append(record)
        return records

    def kinds(self, kind: str) -> list[dict[str, Any]]:
        return [line for line in self.lines() if line.get("kind") == kind]

    def wait_for(self, predicate: Callable[[], bool], timeout: float = 30.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return True
            time.sleep(0.1)
        return predicate()

    def request(
        self,
        method: str,
        path: str,
        body: bytes | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float = 15.0,
    ) -> tuple[int, bytes]:
        url = f"http://127.0.0.1:{self.ports['web']}{path}"
        request = urllib.request.Request(url, data=body, method=method, headers=dict(headers or {}))
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return int(response.status), response.read()
        except urllib.error.HTTPError as error:
            return int(error.code), error.read()
        except OSError:
            return 0, b""

    def health(self) -> dict[str, Any]:
        status, body = self.request("GET", "/health", timeout=5.0)
        if status != 200:
            return {}
        data = json.loads(body)
        return data if isinstance(data, dict) else {}

    def chat(self, key: str = API_KEY) -> tuple[int, bytes]:
        body = json.dumps(
            {"model": "hermes-agent", "messages": [{"role": "user", "content": "hi"}]}
        )
        headers = {"Content-Type": "application/json"}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        return self.request("POST", "/v1/chat/completions", body.encode("ascii"), headers)

    def run_now(self, job: str = "a3-briefing") -> tuple[int, bytes]:
        return self.request(
            "POST",
            "/operator/run-now",
            json.dumps({"job": job}).encode("ascii"),
            {"Content-Type": "application/json", "Authorization": f"Bearer {OPERATOR_KEY}"},
        )

    def alive(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def stop(self, timeout: float = 40.0) -> int | None:
        if self.process is None:
            return None
        if self.process.poll() is None:
            self.process.send_signal(signal.SIGTERM)
        try:
            return self.process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(self.process.pid, signal.SIGKILL)
            self.process.wait(timeout=5)
            return None

    def close(self) -> None:
        if self.process is not None and self.process.poll() is None:
            # SIGTERM first: the supervisor then stops its helpers, which run in sessions of
            # their own and would outlive a SIGKILL of its process group.
            self.stop(timeout=40.0)
        self.secret_manager.stop()
        self.gcs.stop()
        if self.storage is not self.gcs:
            self.storage.stop()


@contextmanager
def world(**options: Any) -> Iterator[World]:
    with tempfile.TemporaryDirectory(prefix="a3-sup-") as name:
        instance = World(Path(name), **options)
        try:
            yield instance
        finally:
            instance.close()
