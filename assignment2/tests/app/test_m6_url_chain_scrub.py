"""Review finding B6 (faf028b review): a long run of chained URLs is scrubbed in one
linear pass.

At faf028b, a URL whose host was followed directly by a fullwidth delimiter (such as
U+FF1A or U+FF1F, common in Chinese and Japanese text) was cut there and the rest of
the text was scanned again by a recursive call, one Python frame chain per URL. A
user message of about 4,500 characters of such URLs, well under the 8,000-character
limit, raised RecursionError in every trace payload, the stored state, and the turn.
Now the URL pattern itself ends the authority at those characters, so the whole text
is one regular-expression scan. Non-ASCII text is written with chr(), so this file
stays ASCII. Labeled doubles only.
"""

from __future__ import annotations

import sys
import time
import unicodedata
from pathlib import Path
from typing import Any

import pytest
from test_graph_doubles import Scenario, make_world, route

from src.api.runtime import build_saver
from src.api.sse import encode
from src.graph import build_graph
from src.telemetry import redaction
from src.telemetry.redaction import Redactor
from src.telemetry.trace import Tracer

FULLWIDTH_COLON = chr(0xFF1A)
FULLWIDTH_QUESTION = chr(0xFF1F)
WEBSITE = chr(0x7F51) + chr(0x5740)  # "website" in Chinese
SEE = chr(0x770B)
PLANTED = "sentinel-chain-value-7c41"


def chains() -> dict[str, str]:
    """Whitespace-free runs of chained URLs, each under MAX_QUERY_CHARS (8,000)."""
    return {
        "colon": WEBSITE + ("http://a" + FULLWIDTH_COLON) * 600,
        "question": ("http://a" + FULLWIDTH_QUESTION) * 800,
        "cjk-between": (SEE + "http://ex.cn" + FULLWIDTH_QUESTION) * 450,
        "long-host": ("http://example.com" + FULLWIDTH_COLON) * 400,
    }


def test_the_stop_characters_are_every_code_point_urlsplit_rejects_in_a_host() -> None:
    expected = {
        chr(code)
        for code in range(0x80, sys.maxunicode + 1)
        if set(unicodedata.normalize("NFKC", chr(code))) & redaction._AUTHORITY_DELIMITERS
    }
    assert set(redaction._AUTHORITY_STOPS) == expected


@pytest.mark.parametrize("name", sorted(chains()))
def test_a_chain_of_urls_is_kept_whole_without_recursion(name: str) -> None:
    text = chains()[name]
    assert len(text) <= 8_000
    redactor = Redactor([PLANTED])
    assert redactor.scrub(text) == text
    assert redactor.text(text) == text
    assert redactor.deep_scrub({"messages": [text], "subtask": text}) == {
        "messages": [text],
        "subtask": text,
    }
    event = Tracer("t1", redactor).emit("agent_route", subtask=text, routing_reason=text)
    assert event["subtask"] == text
    assert encode("token", {"text": text}, redactor)


def test_the_scan_is_linear() -> None:
    redactor = Redactor([PLANTED])
    unit = "http://a" + FULLWIDTH_COLON
    timings = []
    for count in (5_000, 20_000):
        text = unit * count
        started = time.perf_counter()
        assert redactor.scrub(text) == text
        timings.append(time.perf_counter() - started)
    # 180,000 characters take a fraction of a second; four times the input stays
    # far from sixteen times the time (the old cut-and-rescan was quadratic before it
    # hit the recursion limit).
    assert timings[1] < 2.0
    assert timings[1] < 10 * max(timings[0], 0.005)


def test_credentials_in_a_chain_are_still_removed() -> None:
    redactor = Redactor([PLANTED])
    text = ("http://a" + FULLWIDTH_COLON) * 300 + f"https://x.test/?api_key={PLANTED}&q=1"
    out = redactor.scrub(text)
    assert PLANTED not in out
    assert out.startswith(("http://a" + FULLWIDTH_COLON) * 300 + "https://x.test/")
    assert redactor.scrub(out) == out


@pytest.mark.asyncio
async def test_a_turn_with_a_pasted_chain_completes_and_is_stored(tmp_path: Path) -> None:
    query = chains()["colon"]
    scenario = Scenario(
        scripts={
            "supervisor": [route("finish", reason="direct reply")],
            "finalize": ["Those look like links; what would you like to know?"],
        }
    )
    world = make_world(tmp_path, scenario)
    guard, _ = build_saver(world.settings)
    world.graph = build_graph(world.deps, checkpointer=guard)
    result = await world.turn(query, session="chain-session")
    errors: list[dict[str, Any]] = [i for i in result.items if i.get("kind") == "error"]
    assert errors == []
    assert result.of_type("turn_end")[0]["status"] == "completed"
    assert result.of_type("state_save")[0]["status"] == "ok"
    second = await world.turn("Thanks!", session="chain-session")
    assert second.of_type("state_load")[0]["status"] == "ok"
    assert second.of_type("state_load")[0]["messages"] == 2
