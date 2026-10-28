"""The labeled UI doubles harness (`tests/app/serve_ui_doubles.py`) reports the truth in
/health (audit G73): its keyword-embedding double is the configured query embedder, so
the corpus index is not shown as degraded on the no-credential page."""

from __future__ import annotations

import re
import time
from typing import Any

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
    # a2-m6 at da7021b (tests/app/test_m6_summary_inputs.py over its doubles; contract sha256
    # 396e4db6): the Summary Agent reads the page with tavily_extract. Live run 2 checks the
    # routing live (GT-16, GT-17); here the labeled doubles script a2-m6's path.
    "Summarize this page: https://docs.python.org/3/tutorial/venv.html": (
        {"summary"},
        ("summary", "tavily_extract"),
    ),
}


def page_examples() -> list[str]:
    html = (ASSIGNMENT_ROOT / "static" / "index.html").read_text(encoding="utf-8")
    return re.findall(r'<button type="button" class="example">([^<]+)</button>', html)


def test_the_page_examples_include_a_two_agent_turn_and_the_summary_web_search() -> None:
    """G2, G55, G76, G41, G70: the examples hold queries that recorded live evidence shows
    producing two agents in one turn and the Summary Agent's own tavily_search, and the
    Summary-URL example a2-m6 confirmed; the single-agent 'compound' example is gone."""
    examples = page_examples()
    for query in EXAMPLES_CITED:
        assert query in examples, query
    assert not any("pattern matching" in example for example in examples)
    assert "What is new in the latest Python release?" in examples  # the Research web use


@pytest.mark.asyncio
async def test_the_doubles_route_the_cited_examples_as_the_live_runs_did() -> None:
    """The labeled doubles harness routes the cited examples the way the live runs did
    (and the Summary-URL example the way a2-m6's doubles do), so the browser check over
    the doubles shows them."""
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
    put the usage_limits component in that state into /health (status ok or degraded, a
    separate state), replacing the app's own component, and a reached limit makes the
    overall status degraded. Without it, /health keeps the app's own: none on this
    branch's runner, M6's real component (status ok, state ok, this instance) once
    a2-m6's limits are merged."""
    app, _ = serve_ui_doubles.build(word_delay=0.0, usage_limits=state)
    plain, _ = serve_ui_doubles.build(word_delay=0.0)
    with TestClient(app) as client:
        body = client.get("/health").json()
    with TestClient(plain) as client:
        own = client.get("/health").json()["components"].get("usage_limits")
        # What the app inside the doubles reports, from the same running app: without
        # --usage-limits the doubles must pass it through unchanged, so a labeled double
        # (or a near-copy of one) served in its place fails here.
        inner = TestClient(plain.app).get("/health").json()["components"].get("usage_limits")
    assert own == inner
    if inner is not None:
        assert (inner["status"], inner["state"], inner["scope"]) == ("ok", "ok", "this instance")
    part = body["components"]["usage_limits"]
    assert part == serve_ui_doubles.USAGE_LIMITS[state]
    assert (part["status"], part["state"], body["status"]) == (component, state, overall)
    assert {"spent_today_usd", "daily_spend_limit_usd", "refused", "scope"} <= set(part)


@pytest.mark.asyncio
async def test_the_doubles_serve_a2_m6_g70_summary_turns() -> None:
    """H (G70, G78), a2-m6's shapes (contract sha256 396e4db6): the labeled doubles serve a
    page read (tavily_extract with its [W1] web citation), a page that could not be read
    (ok with 0 pages, no citation), a failed read (tool_timeout, Notes, partial), and a
    pasted-text summary (each point ends with '(your text)', no citation, no MCP call)."""
    app, server = serve_ui_doubles.build(word_delay=0.0)
    app.pause_seconds = 0.0
    url = "https://peps.python.org/pep-0020/"
    queries = {
        "read": f"Summarize this page: {url}",
        "unreadable": f"simulate unreadable page {url}",
        "failed": f"simulate page read failure {url}",
        "pasted": "Summarize this text: Readability counts. Errors should never pass silently.",
    }
    results: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    async with server.running():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://doubles.test") as client:
            for name, query in queries.items():
                response = await client.post("/api/chat", json={"query": query})
                assert response.status_code == 200
                results[name] = parse(response.text)

    def calls(frames: list[tuple[str, dict[str, Any]]]) -> list[dict[str, Any]]:
        return [d for e, d in frames if e == "trace" and d["type"] == "mcp_tool_call"]

    def cites(frames: list[tuple[str, dict[str, Any]]]) -> list[dict[str, Any]]:
        return [d for e, d in frames if e == "citation"]

    def answer(frames: list[tuple[str, dict[str, Any]]]) -> str:
        return "".join(d["text"] for e, d in frames if e == "token")

    read = calls(results["read"])
    assert [(c["tool"], c["arguments"], c["status"], c["result_count"]) for c in read] == [
        ("tavily_extract", {"urls": [url]}, "ok", 1)
    ]
    assert cites(results["read"]) == [
        {
            "marker": "W1",
            "source_kind": "web",
            "title": url,
            "url": url,
            "agent": "summary",
            "tool": "tavily_extract",
        }
    ]
    assert "[W1]" in answer(results["read"])
    unreadable = calls(results["unreadable"])
    assert [(c["status"], c["result_count"]) for c in unreadable] == [("ok", 0)]
    assert cites(results["unreadable"]) == [] and "could not read" in answer(results["unreadable"])
    failed = calls(results["failed"])
    assert [(c["status"], c["error_kind"]) for c in failed] == [("error", "tool_timeout")]
    assert "Notes:" in answer(results["failed"])
    pasted = answer(results["pasted"]).splitlines()
    assert pasted == [
        "- Readability counts (your text)",
        "- Errors should never pass silently (your text)",
    ]
    assert calls(results["pasted"]) == [] and cites(results["pasted"]) == []
    status = {name: frames[-1][1]["answer_status"] for name, frames in results.items()}
    assert status == {
        "read": "answered",
        "unreadable": "answered",
        "failed": "partial",
        "pasted": "answered",
    }
    assert all(frames[-1][0] == "done" for frames in results.values())


@pytest.mark.asyncio
async def test_the_doubles_serve_the_server_shutdown_cases() -> None:
    """K8 (a2-m6 ADR 0046, 67446e7): the labeled doubles serve a mid-stream shutdown (an
    error frame with code server_shutting_down, then done(error), and nothing recorded
    for the history), a 503 server_shutting_down with Retry-After 5 on every try, and one
    that refuses a question once and answers the retry."""
    app, server = serve_ui_doubles.build(word_delay=0.0)
    app.pause_seconds = 0.0
    session = "shutdown-check-01"
    refusal = {
        "error": "server_shutting_down",
        "message": "The server is restarting, so this answer was stopped. Please ask again "
        "in a moment.",
    }
    async with server.running():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://doubles.test") as client:

            async def chat(query: str) -> httpx.Response:
                return await client.post("/api/chat", json={"query": query, "session_id": session})

            restart = await chat("simulate server restart: what does PEP 8 say?")
            history = (await client.get(f"/api/sessions/{session}/messages")).json()
            down = [await chat("simulate shutting down: what does PEP 8 say?") for _ in range(2)]
            brief = [await chat("simulate brief shutdown: what does PEP 8 say?") for _ in range(2)]
    frames = parse(restart.text)
    errors = [d for e, d in frames if e == "error"]
    assert [(d["code"], d["message"]) for d in errors] == [
        ("server_shutting_down", refusal["message"])
    ]
    assert errors[0]["turn_id"] and frames[-1][0] == "done"
    assert frames[-1][1]["status"] == "error" and frames[-1][1]["turn_id"] == errors[0]["turn_id"]
    assert history["status"] == "empty"
    for response in [*down, brief[0]]:
        assert response.status_code == 503 and response.headers["retry-after"] == "5"
        assert response.json() == refusal
    assert brief[1].status_code == 200
    assert parse(brief[1].text)[-1][1]["status"] == "completed"
