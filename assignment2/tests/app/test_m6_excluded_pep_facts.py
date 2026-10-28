"""Review finding F1 (review of 52d0e8f): a corpus search filtered to a license-excluded
PEP shows that PEP's header facts.

The license gate (ADR 0012) keeps 34 PEPs out of the text index; their metadata, such
as the Python version, is still in the metadata database, and the tool notice says
"Its header facts are available locally". At 52d0e8f search_corpus reported header
facts only for the PEPs of the chunks it returned, and an excluded PEP has none, so
the Research Agent (whose tools are search_corpus and Tavily) could not state the
version of, for example, PEP 578. Now the facts of every PEP the call names come
first. The sample corpus's PEP 4 is excluded and has Python-Version 2.7. Labeled
doubles only.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from langchain_core.messages import AIMessage
from test_graph_doubles import Scenario, make_world, route, tool_call


@pytest.mark.asyncio
async def test_an_excluded_pep_named_in_a_search_shows_its_header_facts(tmp_path: Path) -> None:
    scenario = Scenario(
        scripts={
            "supervisor": [route("research", "PEP 4 version"), route("finish")],
            "research": [
                AIMessage(
                    content="",
                    tool_calls=[
                        tool_call("search_corpus", "s1", query="python version", pep_numbers=[4])
                    ],
                ),
                "PEP 4 exists; the local corpus has only its header facts.",
            ],
            "finalize": ["PEP 4 exists; the local corpus has only its header facts."],
        }
    )
    world = make_world(tmp_path, scenario)
    await world.turn("Which Python version does PEP 4 target?")
    seen = "\n".join(str(m.content) for call in scenario.seen["research"] for m in call)
    assert "is not in the local licensed corpus" in seen, "the license notice is shown"
    assert "Header facts of these PEPs (metadata database)" in seen
    assert "PEP 4 (Restricted Document): status" in seen
    assert "Python-Version 2.7" in seen
