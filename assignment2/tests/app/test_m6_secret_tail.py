"""A configured secret that a model streams across chunks is masked whole
(final-review C1, R3; ADR 0040 P4), and the hold-back that does it delays nothing in
ordinary text.

Test doubles: the scripted chat models of `test_graph_doubles`, with a labeled model
that streams in five-character chunks, so a key is cut inside itself. Synthetic keys
of production lengths are built at run time (never written out), with the shapes
the providers use: a long "sk-..." key, an "AIza..." key, and a "tvly-..." key.
"""

from __future__ import annotations

import random
import string
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessageChunk, BaseMessage
from langchain_core.outputs import ChatGenerationChunk
from test_graph_doubles import (
    SENTINEL,
    USAGE,
    Scenario,
    ScenarioChatModel,
    make_world,
    route,
)

from src.graph.finalize import SecretTail
from src.llm import LLMExecutor, Timeouts
from src.telemetry.redaction import PARTIAL_SECRET_CHARS, REDACTED, Redactor

CHUNK = 5


class FiveCharStream(ScenarioChatModel):
    """TEST DOUBLE: streams its scripted reply in five-character chunks."""

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> Any:
        text = str(self.scenario.next(self.provider, messages).content)
        for start in range(0, len(text), CHUNK):
            yield ChatGenerationChunk(message=AIMessageChunk(content=text[start : start + CHUNK]))
        yield ChatGenerationChunk(message=AIMessageChunk(content="", usage_metadata=USAGE))  # type: ignore[arg-type]


def synthetic_keys() -> list[str]:
    rng = random.Random(599)
    alphabet = string.ascii_letters + string.digits

    def body(size: int) -> str:
        return "".join(rng.choice(alphabet) for _ in range(size))

    return ["sk-" + "proj-" + body(156), "AI" + "za" + body(35), "tv" + "ly-" + body(36)]


def echo_world(tmp_path: Path, reply: str) -> Any:
    scenario = Scenario(
        scripts={"supervisor": [route("finish", reason="direct reply")], "finalize": [reply]}
    )
    world = make_world(tmp_path, scenario)
    models = {
        p: FiveCharStream(provider=p, scenario=scenario) for p in ("openai", "anthropic", "google")
    }
    world.deps.executor = LLMExecutor(
        world.settings,
        model_factory=lambda provider: models[provider],
        configured={"openai": True, "anthropic": True, "google": True},
        timeouts=Timeouts(first_output_seconds=5.0, call_seconds=10.0),
    )
    return world


@pytest.mark.asyncio
@pytest.mark.parametrize("offset", range(CHUNK))
async def test_a_key_split_across_chunks_never_reaches_the_stream(
    tmp_path: Path, offset: int
) -> None:
    reply = "x" * offset + f"The key is {SENTINEL} and nothing else."
    world = echo_world(tmp_path, reply)
    result = await world.turn("Hello")
    pieces = [i["text"] for i in result.items if i.get("kind") == "token"]
    assert len(pieces) > 3  # still streamed in several pieces
    assert SENTINEL not in result.tokens
    assert REDACTED in result.tokens
    # No piece shows a long start of the key either.
    assert SENTINEL[:PARTIAL_SECRET_CHARS] not in result.tokens


def test_the_tail_is_bounded_by_the_longest_secret_and_flushed() -> None:
    keys = synthetic_keys()
    tail = SecretTail(Redactor(keys))
    longest = max(len(k) for k in keys)
    out = ""
    for start in range(0, len(keys[0]), 7):  # a key arrives, then the answer ends
        out += tail.feed(keys[0][start : start + 7])
        assert len(tail._held) <= longest - 1
    out += tail.flush()
    assert tail._held == ""
    assert keys[0] not in out and keys[0][:PARTIAL_SECRET_CHARS] not in out
    assert out == REDACTED


def test_a_key_cut_short_at_the_end_is_masked() -> None:
    keys = synthetic_keys()
    redactor = Redactor(keys)
    tail = SecretTail(redactor)
    out = tail.feed("Here: " + keys[1][:20]) + tail.flush()
    assert keys[1][:PARTIAL_SECRET_CHARS] not in redactor.text(out)


def test_the_hold_back_delays_nothing_in_ordinary_text() -> None:
    """The measurement the coordinator asked for (it interacts with R24): with keys of
    production lengths configured, ordinary answer text streamed in small chunks
    loses no first frame and holds at most one character, for at most one chunk."""
    tail = SecretTail(Redactor(synthetic_keys()))
    answer = (
        "PEP 8 recommends lowercase names for functions and variables, with words "
        "separated by underscores. Class names use CapWords. Constants are written in "
        "all capital letters. See the style guide for the full list of conventions. "
    ) * 3
    chunks = [answer[i : i + 4] for i in range(0, len(answer), 4)]
    emitted = [tail.feed(chunk) for chunk in chunks]
    emitted.append(tail.flush())
    assert "".join(emitted) == answer
    assert emitted[0] == chunks[0]  # the first frame is not delayed
    held = [len(chunk) - len(out) for chunk, out in zip(chunks, emitted, strict=False)]
    assert max(held) <= 1
    empty = sum(1 for out in emitted[:-1] if not out)
    assert empty == 0  # no chunk was held back entirely
