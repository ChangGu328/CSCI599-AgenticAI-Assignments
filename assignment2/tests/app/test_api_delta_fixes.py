"""Regression tests for the coordinator's delta review of M5 (92fb7f5..1e604de),
findings D2 to D27 (ADR 0039). The graph runs over M4's LABELED TEST DOUBLES;
nothing reaches the network (the guard in conftest.py)."""

from __future__ import annotations

import asyncio
import errno
import logging
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from test_api_audit_fixes import _make_read_only, _make_writable
from test_api_doubles import (
    MODEL_LOG,
    api_world,
    corpus_scenario,
    live_server,
    post_chat,
    slow_executor,
)
from test_graph_doubles import SENTINEL, Scenario, fake_settings, make_world, route, tool_call
from test_rag_doubles import build_sample_index

import src.rag.store as store
from src.api.app import SessionGate, _index_count_check, _RedactServerLogs, create_app
from src.api.runtime import BoundedMemorySaver, LoadedSettings, Runtime, load_settings
from src.config import Settings, redact_url
from src.graph import build_graph
from src.telemetry.redaction import Redactor


@pytest.fixture(autouse=True)
def private_tempdir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Read-only index copies stay inside pytest's temporary tree (finding D14).
    copies = tmp_path / "tempdir"
    copies.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(copies))


def events(frames: list[tuple[str, dict[str, Any]]]) -> list[str]:
    return [event for event, _ in frames]


# ------------------------------------------------------------------ D16, D23: secrets and cuts


@pytest.mark.asyncio
async def test_a_secret_across_a_token_cut_never_reaches_the_page(tmp_path: Path) -> None:
    """A key inside a long run with no whitespace, placed across the 4,000-character
    cut of the fallback stream, is scrubbed before the text is cut."""
    run = "x" * 3_990 + SENTINEL + "y" * 5_000
    scenario = Scenario(
        scripts={
            "supervisor": [route("research", "naming"), route("finish")],
            "research": [
                AIMessage(content="", tool_calls=[tool_call("search_corpus", "c", query="naming")]),
                f"Result {run} [S1].",
            ],
        },
        failures={(p, "finalize"): RuntimeError("down") for p in ("openai", "anthropic", "google")},
    )
    api = api_world(tmp_path, scenario)
    async with api.running():
        response, frames = await post_chat(api.app, {"query": "How are functions named?"})
    tokens = [d["text"] for e, d in frames if e == "token" and not d.get("reset")]
    joined = "".join(tokens)
    assert len(tokens) >= 3
    assert SENTINEL not in joined and SENTINEL not in response.text
    assert "x" * 3_990 in joined  # the text around it is kept, not cut


# ------------------------------------------------------------------ D24: log arguments


@pytest.mark.parametrize("argument", [{"key": SENTINEL}, SENTINEL.encode(), ValueError(SENTINEL)])
def test_non_string_log_arguments_are_redacted(argument: Any) -> None:
    from uvicorn.logging import AccessFormatter, DefaultFormatter

    access = logging.LogRecord(
        "uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:5000", "GET", argument, "1.1", 200), None,
    )  # fmt: skip
    plain = logging.LogRecord(
        "uvicorn.error", logging.INFO, __file__, 1, "value %s", (argument,), None
    )
    for record in (access, plain):
        assert _RedactServerLogs(Redactor([SENTINEL])).filter(record)
    line = AccessFormatter('%(client_addr)s - "%(request_line)s" %(status_code)s').format(access)
    other = DefaultFormatter("%(message)s").format(plain)
    assert "200" in line and SENTINEL not in line and SENTINEL not in other


# ------------------------------------------------------------------ D25: fullwidth URLs


@pytest.mark.asyncio
async def test_a_url_with_fullwidth_punctuation_never_fails_a_turn(tmp_path: Path) -> None:
    text = "see https://example\uff1f.com\uff0fpath?apiKey=" + SENTINEL + " and https://a\uff20b/x"
    assert SENTINEL not in Redactor([SENTINEL]).text(text)
    scenario = corpus_scenario()
    scenario.scripts["supervisor"] = [route("finish", reason=text)]
    scenario.scripts["finalize"] = [f"Echo: {text}"]
    api = api_world(tmp_path, scenario)
    response, frames = await post_chat(api.app, {"query": "Hello there"})
    assert frames[-1][0] == "done" and frames[-1][1]["status"] == "completed"
    assert SENTINEL not in response.text


# ------------------------------------------------------------------ D2, D4: the session gate


def test_a_late_release_never_frees_a_newer_requests_session() -> None:
    gate = SessionGate(stale_after_seconds=300)
    first = gate.enter("session-gate-01")
    assert first is not None
    gate.leave("session-gate-01", first)
    second = gate.enter("session-gate-01")
    assert second is not None
    gate.leave("session-gate-01", first)  # the first request's second release
    assert "session-gate-01" in gate
    assert gate.enter("session-gate-01") is None  # a third request is still refused
    gate.leave("session-gate-01", second)
    assert "session-gate-01" not in gate


@pytest.mark.asyncio
async def test_the_session_stays_held_until_a_cancelled_call_has_cleaned_up(
    tmp_path: Path,
) -> None:
    """An early-release ordering (finding D4) would free the session while the
    cancelled call is still cleaning up; this records the gate at that moment."""
    seen: list[bool] = []
    scenario = corpus_scenario("abandoned [S1].")
    scenario.scripts["finalize"].append("second.")
    api_holder: dict[str, Any] = {}

    def hook() -> None:
        seen.append("session-held-01" in api_holder["app"].state.gate)

    executor = slow_executor(
        scenario, fake_settings(), 0.02, {"finalize": 6.0}, cancel_cleanup=0.5, cancel_hook=hook
    )
    api = api_world(tmp_path, scenario, executor=executor)
    api_holder["app"] = api.app
    MODEL_LOG.clear()
    body = {"query": "How are functions named?", "session_id": "session-held-01"}
    async with api.running(), live_server(api.app) as base:
        async with httpx.AsyncClient(base_url=base, timeout=30) as client:
            async with client.stream("POST", "/api/chat", json=body) as response:
                buffer = ""
                async for chunk in response.aiter_text():
                    buffer += chunk
                    if '"call_site":"finalize"' in buffer:
                        break
            await asyncio.sleep(0.2)  # inside the 0.5 s cleanup
            busy = await client.post("/api/chat", json=body)
            assert busy.status_code == 409
            for _ in range(100):
                if seen:
                    break
                await asyncio.sleep(0.05)
    assert seen == [True]


# ------------------------------------------------------------------ D10, D12: state read-backs


@pytest.mark.asyncio
async def test_a_stalled_state_read_back_never_turns_an_answer_into_a_timeout(
    tmp_path: Path,
) -> None:
    scenario = corpus_scenario()
    scenario.scripts["supervisor"] = [route("finish", reason="direct reply")]
    scenario.scripts["finalize"] = ["Noted."]
    world = make_world(tmp_path, scenario)
    graph = build_graph(world.deps, checkpointer=BoundedMemorySaver())
    original = graph.aget_state
    calls = {"n": 0}

    async def stall_second(config: Any, **kwargs: Any) -> Any:
        calls["n"] += 1
        if calls["n"] == 2:
            await asyncio.sleep(30)
        return await original(config, **kwargs)

    graph.aget_state = stall_second  # type: ignore[method-assign]
    app = create_app(
        loaded=LoadedSettings(world.settings),
        runtime_factory=lambda _: Runtime(world.deps, graph, {}),
        warm_up=False,
    )
    started = time.monotonic()
    _, frames = await post_chat(app, {"query": "Hello there"})
    assert time.monotonic() - started < 10
    save = next(d for e, d in frames if e == "trace" and d["type"] == "state_save")
    # ADR 0040 (R5): a read-back that times out after a confirmed write is
    # "not_checked", not "unavailable" (until ADR 0040: "unavailable").
    assert save["status"] == "not_checked" and save["error_kind"] == "TimeoutError"
    assert frames[-1][1]["status"] == "completed"


@pytest.mark.asyncio
async def test_a_turn_whose_checkpoint_did_not_change_is_reported_as_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scenario = corpus_scenario()
    scenario.scripts["supervisor"] = [route("finish", reason="direct reply")]
    scenario.scripts["finalize"] = ["Noted."]
    world = make_world(tmp_path, scenario)
    saver = BoundedMemorySaver()
    graph = build_graph(world.deps, checkpointer=saver)
    app = create_app(
        loaded=LoadedSettings(world.settings),
        runtime_factory=lambda _: Runtime(world.deps, graph, {}, saver),
        warm_up=False,
    )
    body = {"query": "Hello there", "session_id": "session-unchanged-1"}
    await post_chat(app, body)
    monkeypatch.setattr(saver, "put", lambda config, *args, **kwargs: config)  # writes lost
    _, frames = await post_chat(app, body)
    save = next(d for e, d in frames if e == "trace" and d["type"] == "state_save")
    assert save["status"] == "unchanged"


# ------------------------------------------------------------------ D13, D14, D27: copies


def test_a_failed_copy_is_removed_and_not_retried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    index = tmp_path / "index"
    build_sample_index(index)
    calls: list[Path] = []

    def full_disk(source: Any, target: Any, **kwargs: Any) -> Any:
        # The copy writes file by file since ADR 0040 (R8): fail on the first file.
        calls.append(Path(target))
        Path(target).write_bytes(b"x" * 1024)
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(shutil, "copyfile", full_disk)
    _make_read_only(index)
    try:
        for _ in range(2):
            with pytest.raises(store.IndexUnavailable, match="ENOSPC"):
                store.open_collection(index)
        assert len(calls) == 1  # the failure is remembered, not retried
        holder = calls[0]
        while not holder.name.startswith("a2-index-"):
            holder = holder.parent
        assert not holder.exists()  # the partial copy is gone
    finally:
        _make_writable(index)
        store._COPY_FAILURES.pop(index.resolve(), None)


def test_a_copy_is_removed_at_shutdown(tmp_path: Path) -> None:
    index = tmp_path / "index"
    build_sample_index(index)
    _make_read_only(index)
    try:
        store.open_collection(index)
        copy = store.read_only_copy(index)
        assert copy is not None and copy.exists()
        assert str(copy).startswith(tempfile.gettempdir())
        store.remove_read_only_copies()
        assert not copy.parent.exists() and store.read_only_copy(index) is None
    finally:
        _make_writable(index)


# ------------------------------------------------------------------ D15, D19: index probes


class _Handle:
    def __init__(self, collection: Any) -> None:
        self.collection = collection

    def get(self) -> Any:
        return self.collection


def test_the_warm_up_probe_catches_a_broken_vector_segment(tmp_path: Path) -> None:
    class Broken:
        def count(self) -> int:
            return 3

        def get(self, **kwargs: Any) -> dict[str, Any]:
            return {"embeddings": [[0.1, 0.2]]}

        def query(self, **kwargs: Any) -> Any:
            raise RuntimeError("Error loading hnsw index")

    with pytest.raises(RuntimeError):
        _index_count_check(_Handle(Broken()), tmp_path / "missing.json")  # type: ignore[arg-type]


def test_the_warm_up_probe_passes_on_a_good_index(tmp_path: Path) -> None:
    index = tmp_path / "index"
    build_sample_index(index)
    result = _index_count_check(_Handle(store.open_collection(index)), tmp_path / "none.json")  # type: ignore[arg-type]
    assert result.startswith("ok (") and "probe query ok" in result


@pytest.mark.asyncio
async def test_a_query_time_retrieval_failure_degrades_health(tmp_path: Path) -> None:
    class BrokenRetriever:
        async def aretrieve(self, *args: Any, **kwargs: Any) -> Any:
            raise RuntimeError("hnsw segment unreadable")

    api = api_world(tmp_path, corpus_scenario(), retriever=lambda: BrokenRetriever())
    async with api.running():
        await post_chat(api.app, {"query": "How are functions named?"})
    with TestClient(api.app) as client:
        index = client.get("/health").json()["components"]["vector_index"]
    assert index["status"] == "degraded" and index["last_query_error"] == "RuntimeError"


# ------------------------------------------------------------------ D17: honest fallback


@pytest.mark.asyncio
async def test_a_fallback_with_no_agent_result_is_an_error_even_if_the_supervisor_answered(
    tmp_path: Path,
) -> None:
    scenario = corpus_scenario()
    scenario.failures = {
        (p, role): RuntimeError("down")
        for p in ("openai", "anthropic", "google")
        for role in ("research", "finalize")
    }
    api = api_world(tmp_path, scenario)
    async with api.running():
        _, frames = await post_chat(api.app, {"query": "How are functions named?"})
    errors = [d for e, d in frames if e == "error"]
    assert errors and errors[0]["code"] == "no_agent_result"
    assert frames[-1][1]["status"] == "error"
    assert frames[-1][1]["summary"]["providers"]  # the supervisor's call did answer


# ------------------------------------------------------------------ D20, D21, D26: configuration


def test_a_malformed_tavily_url_is_rejected_and_never_breaks_health(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert redact_url("http://[::1/mcp/?tavilyApiKey=x") == "(invalid URL)"
    monkeypatch.setenv("TAVILY_MCP_URL", "http://[::1/mcp/")
    loaded = load_settings(lambda **kw: Settings(_env_file=None, **kw))  # type: ignore[call-arg]
    assert loaded.rejected == ["tavily_mcp_url"]
    assert loaded.settings.tavily_mcp_url == "https://mcp.tavily.com/mcp/"
    app = create_app(loaded=loaded, warm_up=False)
    with TestClient(app) as client:
        components = client.get("/health").json()["components"]
    assert components["configuration"]["rejected"] == ["tavily_mcp_url"]
    assert {"providers", "vector_index", "metadata_db", "tavily_mcp"} <= components.keys()


def test_an_unreadable_env_file_is_reported_with_rejected_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_bytes(b"# caf\xe9\n")
    monkeypatch.setenv("GRAPH_HOP_LIMIT", "-1")
    loaded = load_settings(lambda **kw: Settings(**{"_env_file": env_file, **kw}))
    assert loaded.env_file_unreadable and loaded.rejected == ["graph_hop_limit"]
    with TestClient(create_app(loaded=loaded, warm_up=False)) as client:
        configuration = client.get("/health").json()["components"]["configuration"]
    assert configuration["env_file_unreadable"] is True
    assert configuration["rejected"] == ["graph_hop_limit"]
    assert ".env" in configuration["detail"] and "credentials" in configuration


# ------------------------------------------------------------------ D22: static index


def test_any_case_of_static_index_redirects_to_the_page(tmp_path: Path) -> None:
    api = api_world(tmp_path, corpus_scenario())
    with TestClient(api.app) as client:
        for path in ("/static/index.html", "/static/Index.html", "/static/INDEX.HTML"):
            response = client.get(path, follow_redirects=False)
            if response.status_code == 404:  # a case-sensitive file system
                continue
            assert response.status_code == 307 and response.headers["location"] == "../"
