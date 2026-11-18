"""TEST DOUBLES for the offline tests of the M8 tools (``scripts/m8_*.py``).

Nothing here is the deployed instance, Cloud Logging, Secret Manager, Cloud Storage or
gcloud. ``FakeInstance`` is a loopback HTTP server on 127.0.0.1 that imitates the
interface relayed from the M7 design (``/``, ``/health``, ``/v1/chat/completions``,
``/operator/run-now``); ``FakeGcloud`` answers the gcloud command lines the tools build,
from an in-memory state, and writes the log lines a real instance would; ``FakeClock``
moves only when told to and never sleeps. A test that passes against these doubles shows
what the tools compute from such answers, never that the deployed instance behaves so.
Key-like values are assembled at run time.
"""

from __future__ import annotations

import json
import re
import secrets
import subprocess
import sys
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

DEPENDENCIES = (
    "local_model",
    "tailscale",
    "cloud_signin",
    "cloud_model",
    "cloud_fallback",
    "google",
    "telegram",
    "bucket",
    "snapshot",
    "secrets",
)
GEMMA_TAG = "gemma4-a3:e2b-mlx"
CLOUD_MODEL = "cloud-model-double"


def sentinel_key(label: str) -> str:
    """A key-shaped value for one test, assembled at run time."""
    return "m8" + "-" + label + "-" + secrets.token_hex(12)


class FakeClock:
    """A clock that never sleeps: ``sleep`` only moves it forward and is counted."""

    def __init__(self, start: datetime | None = None) -> None:
        self.base = start or datetime(2026, 11, 16, 1, 0, 0, tzinfo=UTC)
        self.offset = 0.0
        self.sleeps: list[float] = []

    def now(self) -> datetime:
        return self.base + timedelta(seconds=self.offset)

    def monotonic(self) -> float:
        return self.offset

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.offset += max(0.0, seconds)

    def advance(self, seconds: float) -> None:
        self.offset += seconds


@dataclass
class InstanceState:
    """What the doubles report. Mutated by ``FakeGcloud`` and by the tests."""

    api_key: str
    operator_key: str
    statuses: dict[str, str] = field(default_factory=lambda: dict.fromkeys(DEPENDENCIES, "ok"))
    boot: int = 1
    running: bool = True
    generation: int = 3
    server_key_present: bool = True
    word: str = ""
    local_up: bool = True
    requests: list[tuple[str, str, bool]] = field(default_factory=list)
    run_now_jobs: list[str] = field(default_factory=list)
    chat_messages: list[list[dict[str, Any]]] = field(default_factory=list)
    chat_hook: Callable[[str], None] | None = None

    @property
    def boot_id(self) -> str:
        return f"boot-{self.boot:04d}"

    def health(self) -> dict[str, Any]:
        return {
            "status": "ok" if all(v == "ok" for v in self.statuses.values()) else "degraded",
            "chat": {"available": self.server_key_present},
            "dependencies": {name: {"status": value} for name, value in self.statuses.items()},
            "processes": {},
            "restartSwitch": {"enabled": False},
            "hermesVersion": "v0.22.7",
            "buildId": "test-double",
            "imageDigest": "sha256:" + "0" * 64,
            "bootId": self.boot_id,
        }


class FakeInstance:
    """Loopback HTTP double of the instance's public interface."""

    def __init__(self, state: InstanceState) -> None:
        self.state = state
        handler = self._handler()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        host, port = self.server.server_address[:2]
        return f"http://{host!s}:{port}"

    def __enter__(self) -> FakeInstance:
        self.thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        state = self.state

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return None

            def _send(self, status: int, body: Any, content_type: str = "application/json") -> None:
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _authorized(self, key: str) -> bool:
                return self.headers.get("Authorization", "") == f"Bearer {key}"

            def do_GET(self) -> None:
                state.requests.append(("GET", self.path, "Authorization" in self.headers))
                if self.path == "/":
                    self._send(200, b"<html>chat page double</html>", "text/html")
                elif self.path == "/health":
                    self._send(200, state.health())
                else:
                    self._send(404, {"error": "not found"})

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
                state.requests.append(("POST", self.path, "Authorization" in self.headers))
                if self.path == "/v1/chat/completions":
                    if not state.server_key_present:
                        self._send(503, {"error": "chat unavailable: no server key"})
                        return
                    if not self._authorized(state.api_key):
                        self._send(401, {"error": "invalid API key"})
                        return
                    state.chat_messages.append(list(body["messages"]))
                    prompt = str(body["messages"][-1]["content"])
                    self._send(200, _completion(state, prompt))
                elif self.path == "/operator/run-now":
                    if not self._authorized(state.operator_key):
                        self._send(401, {"error": "invalid operator key"})
                        return
                    state.run_now_jobs.append(str(body.get("job")))
                    self._send(202, {"accepted": True, "job": body.get("job")})
                else:
                    self._send(404, {"error": "not found"})

        return Handler


def _completion(state: InstanceState, prompt: str) -> dict[str, Any]:
    if "code word is" in prompt:
        match = re.search(r"code word is (\S+?)\.?$", prompt)
        state.word = match.group(1) if match else ""
        text = "Noted."
    elif "drill code word" in prompt:
        text = state.word or "I do not know."
    elif "12 times 9" in prompt:
        text = "12 times 9 is 108."
    else:
        text = "Sunlight scatters off air molecules; blue light scatters most."
    if state.chat_hook is not None:
        state.chat_hook("local" if "12 times 9" in prompt else "cloud")
    return {
        "model": "hermes-agent",
        "choices": [{"message": {"role": "assistant", "content": text}}],
    }


class FakeGcloud:
    """Answers the gcloud command lines of the M8 tools from memory (TEST DOUBLE).

    Log lines are written with the fake clock's time. ``on_command`` lets a test change
    the state when a given command runs (for example a drill injection).
    """

    def __init__(self, state: InstanceState, clock: FakeClock) -> None:
        self.state = state
        self.clock = clock
        self.calls: list[tuple[str, ...]] = []
        self.logs: list[dict[str, Any]] = []
        self.boot_seconds = 70.0
        self.register_jobs: Sequence[str] = ("a3-briefing", "a3-recap", "a3-watcher")
        self.served_model_local = GEMMA_TAG
        self.on_command: list[Callable[[tuple[str, ...]], None]] = []
        self.detection_lines = True
        # The number of next start commands the double refuses, as the platform did once
        # after each stop on 2026-11-17 ("could not be started: Instance stopped").
        self.refuse_starts = 0

    def log(self, kind: str, seconds_ahead: float = 0.0, **fields: Any) -> None:
        moment = self.clock.now() + timedelta(seconds=seconds_ahead)
        self.logs.append(
            {
                "timestamp": moment.strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
                "jsonPayload": {"kind": kind, "bootId": self.state.boot_id, **fields},
            }
        )

    def set_status(self, dependency: str, status: str) -> None:
        if self.state.statuses.get(dependency) != status and self.detection_lines:
            self.log("dependency_state", dependency=dependency, status=status)
        self.state.statuses[dependency] = status

    def __call__(self, argv: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
        command = tuple(argv)
        self.calls.append(command)
        for hook in self.on_command:
            hook(command)
        if self.refuse_starts > 0 and " ".join(command).startswith(
            "gcloud beta run instances start"
        ):
            self.refuse_starts -= 1
            refusal = "ERROR: Instance [csci599-a3] could not be started: Instance stopped.\n"
            return subprocess.CompletedProcess(list(command), 1, "", refusal)
        stdout = self._answer(command)
        return subprocess.CompletedProcess(list(command), 0, stdout, "")

    def _answer(self, command: tuple[str, ...]) -> str:
        joined = " ".join(command)
        if joined.startswith("gcloud beta run instances stop"):
            self.log("shutdown_complete", seconds_ahead=8.0)
            self.state.running = False
            return ""
        if joined.startswith("gcloud beta run instances start"):
            self.state.running = True
            self.state.boot += 1
            self.log("restore", seconds_ahead=20.0, snapshot="20261116T005900Z-abc123")
            for name in self.register_jobs:
                self.log(
                    "registration", seconds_ahead=40.0, event="job", job=name, action="unchanged"
                )
            self.log("registration", seconds_ahead=41.0, event="summary", errors=0)
            self.log("boot_complete", seconds_ahead=self.boot_seconds)
            self.log("heartbeat", seconds_ahead=self.boot_seconds + 5)
            return ""
        if joined.startswith("gcloud beta run instances describe"):
            state = "RUNNING" if self.state.running else "STOPPED"
            return json.dumps(
                {
                    "metadata": {"name": "csci599-a3", "generation": self.state.generation},
                    "status": {"state": state},
                }
            )
        if joined.startswith("gcloud logging read"):
            return json.dumps(self._read(command[3]))
        if joined.startswith("gcloud secrets versions list"):
            return "projects/1/secrets/x/versions/7\n"
        return ""

    def _read(self, log_filter: str) -> list[dict[str, Any]]:
        kinds = re.findall(r'jsonPayload\.kind="([^"]+)"', log_filter)
        since_match = re.search(r'timestamp>="([^"]+)"', log_filter)
        source_match = re.search(r'jsonPayload\.source="([^"]+)"', log_filter)
        since = since_match.group(1) if since_match else ""
        found = []
        for entry in self.logs:
            payload = entry["jsonPayload"]
            if kinds and payload.get("kind") not in kinds:
                continue
            if since and entry["timestamp"][:19] + "Z" < since:
                continue
            if source_match and payload.get("source") != source_match.group(1):
                continue
            found.append(entry)
        return found

    def route(self, prompt_kind: str) -> None:
        """Write the route_result line a real router would write for one chat turn."""
        if prompt_kind == "local" and self.state.statuses["local_model"] == "ok":
            self.log(
                "route_result",
                source="api_server",
                reason="simple_task",
                servedModel=self.served_model_local,
                succeeded=True,
                target="local",
            )
        elif prompt_kind == "local":
            self.log(
                "route_result",
                source="api_server",
                reason="simple_task_local_unavailable",
                servedModel=CLOUD_MODEL,
                succeeded=True,
                target="cloud",
            )
        else:
            self.log(
                "route_result",
                source="api_server",
                reason="reasoning_heavy",
                servedModel=CLOUD_MODEL,
                succeeded=True,
                target="cloud",
            )


def read_all_text(folder: Path) -> str:
    """Every file under ``folder`` as one string (for key-leak assertions)."""
    return "\n".join(
        path.read_text(encoding="utf-8", errors="replace")
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    )
