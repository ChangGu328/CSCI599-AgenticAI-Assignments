"""T-MCP-04 (M5 part, ADR 0029) and REL-01 at the real entry point: `uvicorn main:app`
starts with Tavily unreachable, `/health` answers HTTP 200 with Tavily degraded once
the warm-up's discovery has failed, the page loads, and SIGTERM shuts down cleanly.

The process runs offline. Tavily points at a closed port on 127.0.0.1 with a
sentinel key, and every provider key is a sentinel that would fail if anything
called a provider; this test sends no chat request, so nothing does. The sentinels
must not appear in the process output (T-SEC-03, logs).
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from typing import Any

import httpx
from test_api_doubles import (
    free_port,
)
from test_graph_doubles import SENTINEL

from src.config import ASSIGNMENT_ROOT

PROVIDER_SENTINEL = "sentinel-provider-credential-4d1e8b"


def wait_for(url: str, predicate: Any, timeout: float = 60.0) -> httpx.Response:
    deadline = time.monotonic() + timeout
    last: Exception | None = None
    while time.monotonic() < deadline:
        try:
            response = httpx.get(url, timeout=5)
            if predicate(response):
                return response
        except httpx.HTTPError as error:
            last = error
        time.sleep(0.25)
    raise AssertionError(f"{url} did not reach the expected state ({last!r})")


def test_uvicorn_main_app_starts_and_health_is_degraded_with_200_when_tavily_is_down() -> None:
    port = free_port()
    closed = free_port()  # nothing listens here
    env = {
        **os.environ,
        "TAVILY_API_KEY": SENTINEL,
        "TAVILY_MCP_URL": f"http://127.0.0.1:{closed}/mcp/",
        "TAVILY_DISCOVERY_TIMEOUT_SECONDS": "5",
        "OPENAI_API_KEY": PROVIDER_SENTINEL,
        "ANTHROPIC_API_KEY": PROVIDER_SENTINEL,
        "GOOGLE_API_KEY": PROVIDER_SENTINEL,
        "STATE_BACKEND": "memory",
        "PYTHONUNBUFFERED": "1",
    }
    command = [sys.executable, "-m", "uvicorn", "main:app", "--host", "127.0.0.1"]
    process = subprocess.Popen(
        [*command, "--port", str(port)],
        cwd=ASSIGNMENT_ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    base = f"http://127.0.0.1:{port}"
    try:
        first = wait_for(f"{base}/health", lambda r: r.status_code == 200)
        assert first.status_code == 200
        settled = wait_for(
            f"{base}/health", lambda r: r.json()["warmup"].get("state") == "finished"
        )
        body = settled.json()
        assert settled.status_code == 200
        assert body["status"] == "degraded"
        tavily = body["components"]["tavily_mcp"]
        assert tavily["status"] == "degraded"
        # A failed warm-up discovery degrades Tavily without a retry window (G40,
        # ADR 0044), so the first request discovers again.
        assert tavily["state"] == "degraded" and tavily["retry_in_seconds"] == 0
        assert tavily["endpoint"] == f"http://127.0.0.1:{closed}/mcp/"
        assert body["warmup"]["tavily_mcp"].startswith("failed")
        page = httpx.get(f"{base}/", timeout=5)
        assert page.status_code == 200 and "PEP Multi-Agent Assistant" in page.text
        assert SENTINEL not in settled.text and PROVIDER_SENTINEL not in settled.text
    finally:
        process.send_signal(signal.SIGTERM)
        try:
            output, _ = process.communicate(timeout=30)
        except subprocess.TimeoutExpired:
            process.kill()
            output, _ = process.communicate()
    # uvicorn re-raises SIGTERM after its graceful shutdown, so -SIGTERM is a clean exit.
    assert process.returncode in (0, -signal.SIGTERM), output
    assert "Application startup complete." in output
    assert "Application shutdown complete." in output
    assert "Finished server process" in output
    assert "Traceback" not in output
    assert SENTINEL not in output and PROVIDER_SENTINEL not in output
    assert "tavilyApiKey" not in output
