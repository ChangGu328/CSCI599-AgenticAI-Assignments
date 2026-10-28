"""Review finding B11 (faf028b review): every X-Forwarded-For field line counts.

The per-client turn rate keys on the rightmost X-Forwarded-For hop on Cloud Run (ADR
0045). At faf028b the address was read with `Headers.get`, which returns only the
first field line of a repeated header, so a request carrying its own extra line
before the front end's line was keyed on a value the client chose, and each such
request got a fresh bucket. A repeated header is one comma-joined list in order
(RFC 9110, Section 5.3); now the hops come from every line, and the rightmost hop is
the last value of the last line. Labeled doubles only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest
from starlette.datastructures import Headers
from test_api_doubles import api_world, corpus_scenario
from test_graph_doubles import fake_settings

from src.api.limits import client_address

CLOUD = {"K_SERVICE": "csci599-a2"}


def raw(*lines: str) -> Headers:
    return Headers(raw=[(b"x-forwarded-for", line.encode()) for line in lines])


def test_the_rightmost_hop_is_the_last_value_of_the_last_line() -> None:
    headers = raw("100.64.0.1", "198.51.100.7, 203.0.113.9")
    assert client_address(headers, "10.0.0.2", CLOUD) == "203.0.113.9"
    assert client_address(headers, "10.0.0.2", CLOUD, "2") == "198.51.100.7"
    assert client_address(headers, "10.0.0.2", CLOUD, "3") == "100.64.0.1"
    assert client_address(headers, "10.0.0.2", CLOUD, "4") == "10.0.0.2"
    assert client_address(raw("203.0.113.9"), "10.0.0.2", CLOUD) == "203.0.113.9"
    assert client_address({"x-forwarded-for": "a, b"}, "10.0.0.2", CLOUD) == "b"


@pytest.mark.asyncio
async def test_a_client_line_in_front_of_the_real_one_does_not_reset_the_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("K_SERVICE", "csci599-a2")
    api = api_world(
        tmp_path, corpus_scenario(), settings=fake_settings(rate_limit_turns_per_hour=1)
    )
    real = "203.0.113.9"
    transport = httpx.ASGITransport(app=api.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://api.test") as client:

        async def ask(session: str, *lines: str) -> httpx.Response:
            headers: Any = [("x-forwarded-for", line) for line in lines]
            return await client.post(
                "/api/chat",
                json={"query": "How are functions named?", "session_id": session},
                headers=headers,
            )

        first = await ask("lines-session-a", real)
        # The same client adds its own line before the one the front end appends.
        spoofed = await ask("lines-session-b", "198.51.100.7", real)
        rotated = await ask("lines-session-c", "198.51.100.8", real)
    assert (first.status_code, spoofed.status_code, rotated.status_code) == (200, 429, 429)
