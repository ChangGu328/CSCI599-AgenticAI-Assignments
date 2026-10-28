"""T-UI-06 offline, as defined by ADR 0043 (owner decision R24 option B): an answer of
200 or more characters arrives in at least 5 token frames; the first token frame
comes before the final-answer `llm_call` trace frame (emitted when the provider
stream ends); trace frames come first. Through the production API and SSE layer over
labeled doubles (the scripted finalize model streams word by word); the live part is
M8's.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from test_api_doubles import api_world, corpus_scenario, post_chat


@pytest.mark.asyncio
async def test_a_long_answer_streams_while_the_final_answer_is_generated(tmp_path: Path) -> None:
    answer = "Functions use snake_case names [S1]. " + " ".join(
        f"Detail {n} about naming conventions." for n in range(12)
    )
    assert len(answer) >= 200
    api = api_world(tmp_path, corpus_scenario(answer))
    async with api.running():
        _, frames = await post_chat(api.app, {"query": "How are functions named?"})
    events = [event for event, _ in frames]
    tokens = [i for i, (event, _) in enumerate(frames) if event == "token"]
    assert len(tokens) >= 5
    final_call = next(
        i
        for i, (event, data) in enumerate(frames)
        if event == "trace"
        and data.get("type") == "llm_call"
        and data.get("call_site") == "finalize"
    )
    assert tokens[0] < final_call  # streamed while the provider was still generating
    assert events[0] == "trace" and events[-1] == "done"
