"""Review finding B12 (faf028b review): frames a turn already produced are sent
before a shutdown ends the stream.

At faf028b the stream checked the shutdown notice before taking the next queued
frame, so a SIGTERM that arrived just after a turn finished dropped its last frames
(citations and its own `done`) and reported the finished, saved turn as stopped. Now
the frames already queued are sent first; a turn whose `done` is among them ends
normally, and only an unfinished turn gets `server_shutting_down`. Labeled doubles:
a scripted frame source and a shutdown notice set by the test.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

import pytest

from src.api.chat import Frame, event_stream
from src.api.shutdown import SHUTDOWN_CODE, ShutdownNotice
from src.telemetry.redaction import Redactor


def decode(chunks: list[bytes]) -> list[tuple[str, dict[str, Any]]]:
    frames = []
    for block in b"".join(chunks).decode().split("\n\n"):
        event = data = ""
        for line in block.splitlines():
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                data += line[5:].strip()
        if event and data:
            frames.append((event, json.loads(data)))
    return frames


async def run(source: AsyncIterator[Frame], notice: ShutdownNotice) -> list[tuple[str, Any]]:
    chunks = [
        chunk
        async for chunk in event_stream(
            source, Redactor(), turn_id="t1", session_id="s1", shutdown=notice
        )
    ]
    return decode(chunks)


@pytest.mark.asyncio
async def test_a_finished_turn_is_not_reported_as_stopped() -> None:
    notice = ShutdownNotice(cancel_seconds=0.5)

    async def finished_turn() -> AsyncIterator[Frame]:
        yield "token", {"turn_id": "t1", "text": "Use snake_case [S1]."}
        yield "citation", {"turn_id": "t1", "marker": "S1", "source_kind": "chunk"}
        yield "done", {"turn_id": "t1", "session_id": "s1", "status": "completed"}
        notice.begin("SIGTERM")  # the signal arrives as the last frames are queued
        await asyncio.sleep(0)

    frames = await run(finished_turn(), notice)
    names = [event for event, _ in frames]
    assert names == ["token", "citation", "done"], frames
    assert frames[-1][1]["status"] == "completed"
    assert SHUTDOWN_CODE not in json.dumps(frames)


@pytest.mark.asyncio
async def test_an_unfinished_turn_still_ends_with_the_shutdown_error() -> None:
    notice = ShutdownNotice(cancel_seconds=0.5)

    async def running_turn() -> AsyncIterator[Frame]:
        yield "token", {"turn_id": "t1", "text": "Use"}
        notice.begin("SIGTERM")
        await asyncio.sleep(30)  # still running when the notice comes
        yield "done", {"turn_id": "t1", "session_id": "s1", "status": "completed"}

    frames = await run(running_turn(), notice)
    assert [event for event, _ in frames] == ["token", "error", "done"]
    assert frames[1][1]["code"] == SHUTDOWN_CODE
    assert frames[-1][1]["status"] == "error"
