"""The marker stream filter on long whitespace and on Unicode whitespace (M4 inputs,
ADR 0040 P4). Non-ASCII inputs are escapes, so the file stays ASCII."""

from __future__ import annotations

import time

import pytest

from src.agents.sources import MarkerStreamFilter, SourceRegistry, check_markers


def stream(text: str, *, by_char: bool) -> str:
    stream_filter = MarkerStreamFilter(SourceRegistry())
    pieces = list(text) if by_char else [text]
    return "".join(stream_filter.feed(piece) for piece in pieces) + stream_filter.flush()


def test_a_long_whitespace_run_streams_in_linear_time() -> None:
    stream_filter = MarkerStreamFilter(SourceRegistry())
    started = time.perf_counter()
    stream_filter.feed("Start.")
    for _ in range(200_000):
        stream_filter.feed(" ")
    stream_filter.feed("end")
    stream_filter.flush()
    # d528e58 took 1.6 s for 80,000 spaces and grew with the square of the run.
    assert time.perf_counter() - started < 1.0
    assert stream_filter.text == "Start." + " " * 200_000 + "end"


@pytest.mark.parametrize(
    "text",
    [
        "See the page [W2\u00a0",
        "See the page [W2\u3000",
        "See [S1\u00a0",
        "x [W2\u00a0\u00a0",
        "x [W2 ",
        "See [W2\u00a0more text",
        "Plain text\u00a0",
    ],
)
@pytest.mark.parametrize("by_char", [False, True])
def test_the_streamed_answer_matches_the_stored_answer(text: str, by_char: bool) -> None:
    assert stream(text, by_char=by_char) == check_markers(text, SourceRegistry()).answer
