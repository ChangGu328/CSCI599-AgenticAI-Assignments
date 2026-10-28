"""The labeled UI doubles harness (`tests/app/serve_ui_doubles.py`) reports the truth in
/health (audit G73): its keyword-embedding double is the configured query embedder, so
the corpus index is not shown as degraded on the no-credential page."""

from __future__ import annotations

import re
import time

import httpx
import pytest
import serve_ui_doubles
from fastapi.testclient import TestClient

from src.api.chat import SUMMARY_FIELDS
from src.api.sse import parse
from src.config import ASSIGNMENT_ROOT


def test_the_doubles_health_reports_the_index_as_working() -> None:
    app, _server = serve_ui_doubles.build(word_delay=0.0)
    with TestClient(app) as client:
        index: dict[str, object] = {}
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            body = client.get("/health").json()
            index = body["components"]["vector_index"]
            if index.get("opened") == "ok":
                break
            time.sleep(0.1)
    assert index["opened"] == "ok"
    assert index["query_embeddings_configured"] is True
    assert index["status"] == "ok", index


EXAMPLES_CITED = {
    # planning/evidence/m4-live-20261027T080108Z.json, turn "multi-agent": data, research.
    "How many Standards Track PEPs are currently Accepted, and what problem does PEP 701 solve?": (
        {"data", "research"},
        None,
    ),
    # planning/evidence/m5-live-browser-run3-20261027.json, turn 5: the Summary Agent's own
    # tavily_search.
    "Summarize recent news coverage about the Python programming language from the past month.": (
        {"summary"},
        ("summary", "tavily_search"),
    ),
}


def page_examples() -> list[str]:
    html = (ASSIGNMENT_ROOT / "static" / "index.html").read_text(encoding="utf-8")
    return re.findall(r'<button type="button" class="example">([^<]+)</button>', html)


def test_the_page_examples_include_a_two_agent_turn_and_the_summary_web_search() -> None:
    """G2, G55, G76, G41: the examples hold queries that recorded live evidence shows
    producing two agents in one turn and the Summary Agent's own tavily_search, and the
    single-agent 'compound' example is gone."""
    examples = page_examples()
    for query in EXAMPLES_CITED:
        assert query in examples, query
    assert not any("pattern matching" in example for example in examples)
    assert "What is new in the latest Python release?" in examples  # the Research web use


@pytest.mark.asyncio
async def test_the_doubles_route_the_cited_examples_as_the_live_runs_did() -> None:
    """The labeled doubles harness routes the two cited examples the way the live runs
    did, so the browser check over the doubles shows them."""
    app, server = serve_ui_doubles.build(word_delay=0.0)
    async with server.running():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://doubles.test") as client:
            for query, (agents, web_call) in EXAMPLES_CITED.items():
                response = await client.post("/api/chat", json={"query": query})
                assert response.status_code == 200
                frames = parse(response.text)
                events = [data for name, data in frames if name == "trace"]
                started = {e["node"] for e in events if e["type"] == "node_start"}
                assert agents <= started, (query, started)
                calls = {
                    (e.get("agent"), e.get("tool")) for e in events if e["type"] == "mcp_tool_call"
                }
                if web_call:
                    assert web_call in calls, (query, calls)
                assert frames[-1][0] == "done" and frames[-1][1]["status"] == "completed"


@pytest.mark.asyncio
async def test_the_history_double_answers_as_the_m6_contract() -> None:
    """E (G60): the labeled history double returns a completed turn's question, answer,
    and citations, and the contract's 422 and 503 answers, so the page's restore can be
    checked in a browser."""
    app, server = serve_ui_doubles.build(word_delay=0.0)
    session = "sess-harness-0001"
    async with server.running():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://doubles.test") as client:
            empty = (await client.get(f"/api/sessions/{session}/messages")).json()
            chat = await client.post(
                "/api/chat",
                json={"query": "What does PEP 1 say about line length?", "session_id": session},
            )
            assert chat.status_code == 200
            saved = await client.get(f"/api/sessions/{session}/messages")
            invalid = await client.get("/api/sessions/x/messages")
            down = await client.get("/api/sessions/memoryfail-0001/messages")
            svc = await client.get("/api/sessions/svcfail-00001/messages")
    assert empty["status"] == "empty" and empty["messages"] == []
    body = saved.json()
    assert saved.headers["cache-control"] == "no-store"
    assert body["status"] == "ok" and body["busy"] is False and body["stored_messages"] == 2
    user, assistant = body["messages"]
    assert user == {
        "role": "user",
        "turn_id": assistant["turn_id"],
        "text": "What does PEP 1 say about line length?",
    }
    assert "[S1]" in assistant["text"]
    assert [c["marker"] for c in assistant["citations"]] == ["S1", "S3"]
    assert all("turn_id" not in c and "seq" not in c for c in assistant["citations"])
    assert invalid.status_code == 422 and invalid.json()["error"] == "invalid_request"
    assert down.status_code == 503 and down.json()["error"] == "memory_unavailable"
    assert svc.status_code == 503 and svc.json()["error"] == "service_unavailable"


@pytest.mark.asyncio
async def test_the_doubles_serve_the_usage_limit_refusals() -> None:
    """F (G84): the labeled doubles answer the two limit refusals of the M6 contract, so
    the page's handling can be checked in a browser."""
    app, server = serve_ui_doubles.build(word_delay=0.0)
    async with server.running():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://doubles.test") as client:
            rate = await client.post("/api/chat", json={"query": "simulate rate limit please"})
            spend = await client.post("/api/chat", json={"query": "simulate spend limit please"})
    assert rate.status_code == 429 and rate.headers["retry-after"] == "720"
    assert rate.json()["error"] == "rate_limited"
    assert spend.status_code == 429 and spend.json()["error"] == "spend_limit_reached"


@pytest.mark.asyncio
async def test_the_doubles_serve_the_unknown_shapes_stream() -> None:
    """H (G70), generic: the labeled doubles serve a chat stream with an MCP tool, argument
    shapes, source kinds, and a marker letter the page does not know yet, ending in
    done(completed) and recorded for the history double, so the page's generic rendering
    and its restore can be checked in a browser."""
    app, server = serve_ui_doubles.build(word_delay=0.0)
    app.pause_seconds = 0.0
    session = "unknown-shapes-check"
    async with server.running():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://doubles.test") as client:
            chat = await client.post(
                "/api/chat", json={"query": "simulate unknown shapes", "session_id": session}
            )
            history = (await client.get(f"/api/sessions/{session}/messages")).json()
    assert chat.status_code == 200
    assert chat.headers["content-type"].startswith("text/event-stream")
    frames = parse(chat.text)
    tools = [d["tool"] for e, d in frames if e == "trace" and d["type"] == "mcp_tool_call"]
    assert tools == ["tavily_crawl", "tavily_extract"]
    kinds = [(d["marker"], d["source_kind"]) for e, d in frames if e == "citation"]
    assert kinds == [("U1", "user_text"), ("W1", "pasted_url")]
    end = next(d for e, d in frames if e == "trace" and d["type"] == "turn_end")
    assert frames[-1][0] == "done" and frames[-1][1]["status"] == "completed"
    summary = {k: v for k, v in end.items() if k in SUMMARY_FIELDS}
    assert frames[-1][1]["summary"] == summary and summary["answer_status"] == "complete"
    assert history["status"] == "ok" and len(history["messages"]) == 2
    assert [c["marker"] for c in history["messages"][1]["citations"]] == ["U1", "W1"]


@pytest.mark.parametrize(
    ("state", "component", "overall"),
    [("ok", "ok", "ok"), ("near_limit", "ok", "ok"), ("limit_reached", "degraded", "degraded")],
)
def test_the_doubles_serve_the_usage_limits_health_component(
    state: str, component: str, overall: str
) -> None:
    """F (G84), amended contract (sha256 19c8a736): with --usage-limits the labeled doubles
    add the usage_limits component in that state (status ok or degraded, a separate
    state), and a reached limit makes the overall status degraded; without it, /health
    has no such component."""
    app, _ = serve_ui_doubles.build(word_delay=0.0, usage_limits=state)
    plain, _ = serve_ui_doubles.build(word_delay=0.0)
    with TestClient(app) as client:
        body = client.get("/health").json()
    with TestClient(plain) as client:
        assert "usage_limits" not in client.get("/health").json()["components"]
    part = body["components"]["usage_limits"]
    assert (part["status"], part["state"], body["status"]) == (component, state, overall)
    assert {"spent_today_usd", "daily_spend_limit_usd", "refused", "scope"} <= set(part)
