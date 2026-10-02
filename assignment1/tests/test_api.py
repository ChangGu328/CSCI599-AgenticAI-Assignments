"""Offline HTTP contract tests using real graph memory and an explicit model double."""

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from pydantic import SecretStr

from app.agent import OUTPUT_TRUNCATED, TRUNCATION_NOTICE
from app.api import create_app
from app.settings import Settings


class RecordingModel:
    def __init__(self) -> None:
        self.histories: list[list[str]] = []
        self.fail = False

    async def complete(self, messages: list[BaseMessage]) -> AIMessage:
        history = [str(m.content) for m in messages if isinstance(m, HumanMessage)]
        self.histories.append(history)
        if self.fail:
            raise RuntimeError("SYNTHETIC_PRIVATE_PROVIDER_DETAIL")
        return AIMessage(
            content="Recorded: " + history[0],
            usage_metadata={"input_tokens": 7, "output_tokens": 3, "total_tokens": 10},
        )


def settings(**overrides: object) -> Settings:
    return Settings(
        openai_key=SecretStr("synthetic-offline-credential"), mcp_mode="off", **overrides
    )


def test_http_memory_isolation_and_private_telemetry(tmp_path: Path) -> None:
    model = RecordingModel()
    application = create_app(settings(), model=model, log_directory=tmp_path)
    with TestClient(application) as client:
        health = client.get("/health")
        instance = health.json()["instance_id"]
        assert health.json() == {
            "status": "ok",
            "instance_id": instance,
            "tools": "disabled",
            "integrations": {},
        }
        assert model.histories == []
        ids = []
        for session, query in [
            ("private-session-A", "PRIVATE_ALPHA"),
            ("private-session-B", "PRIVATE_BETA"),
            ("private-session-A", "Recall"),
            ("private-session-B", "Recall"),
        ]:
            response = client.post("/chat", json={"query": query, "session_id": session})
            assert response.status_code == 200
            assert response.headers["x-instance-id"] == instance
            assert set(response.json()) == {"response"}
            assert response.headers["cache-control"] == "no-store"
            ids.append(response.headers["x-request-id"])
        assert len(set(ids)) == 4
        assert model.histories == [
            ["PRIVATE_ALPHA"],
            ["PRIVATE_BETA"],
            ["PRIVATE_ALPHA", "Recall"],
            ["PRIVATE_BETA", "Recall"],
        ]
    log = (tmp_path / "events.jsonl").read_text()
    for private in ["PRIVATE_ALPHA", "PRIVATE_BETA", "private-session", "synthetic-offline"]:
        assert private not in log
    events = [json.loads(line) for line in log.splitlines()]
    chats = [item for item in events if item["request_id"] in ids]
    assert len(chats) == 4
    assert {item["input_tokens"] for item in chats} == {7}
    assert {item["output_tokens"] for item in chats} == {3}
    assert chats[0]["session_tag"] == chats[2]["session_tag"]
    assert chats[0]["session_tag"] != chats[1]["session_tag"]
    assert all(item["tool_calls"] == 0 for item in events)
    assert all(item["output_truncated"] is False for item in events)
    assert (tmp_path / "events.jsonl").stat().st_mode & 0o777 == 0o600


def test_budget_truncated_answer_is_http_success_with_notice(tmp_path: Path) -> None:
    class TruncatingModel:
        async def complete(self, messages: list[BaseMessage]) -> AIMessage:
            return AIMessage(
                content="Partial detailed answer",
                usage_metadata={"input_tokens": 9, "output_tokens": 64, "total_tokens": 73},
                response_metadata={OUTPUT_TRUNCATED: True},
            )

    application = create_app(settings(), model=TruncatingModel(), log_directory=tmp_path)
    with TestClient(application) as client:
        response = client.post("/chat", json={"query": "Explain in detail.", "session_id": "a"})
    assert response.status_code == 200
    assert response.json() == {"response": f"Partial detailed answer\n\n{TRUNCATION_NOTICE}"}
    events = [json.loads(line) for line in (tmp_path / "events.jsonl").read_text().splitlines()]
    chat = next(item for item in events if item["request_id"] == response.headers["x-request-id"])
    assert chat["output_truncated"] is True
    assert chat["error_code"] is None and chat["output_tokens"] == 64


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"query": "x"},
        {"query": "", "session_id": "a"},
        {"query": " \n ", "session_id": "a"},
        {"query": 42, "session_id": "a"},
        {"query": "x", "session_id": 42},
        {"query": "x", "session_id": "a/b"},
        {"query": "x", "session_id": "a" * 129},
        {"query": "x" * 4097, "session_id": "a"},
        {"query": "x", "session_id": "a", "extra": "SYNTHETIC_PRIVATE_INVALID_FIELD"},
        [],
        None,
    ],
)
def test_invalid_payloads_never_call_provider(tmp_path: Path, payload: object) -> None:
    model = RecordingModel()
    with TestClient(create_app(settings(), model=model, log_directory=tmp_path)) as client:
        result = client.post(
            "/chat", content=json.dumps(payload), headers={"Content-Type": "application/json"}
        )
        assert result.status_code == 422
        assert result.json()["error"]["code"] == "invalid_request"
        assert "SYNTHETIC_PRIVATE_INVALID_FIELD" not in result.text
    assert model.histories == []


def test_body_limits_and_protocol_errors(tmp_path: Path) -> None:
    model = RecordingModel()
    with TestClient(create_app(settings(), model=model, log_directory=tmp_path)) as client:
        assert client.post("/chat", content="x").status_code == 415
        assert (
            client.post(
                "/chat", content="{", headers={"Content-Type": "application/json"}
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/chat", content="x" * 32769, headers={"Content-Type": "application/json"}
            ).status_code
            == 413
        )
        assert client.get("/chat").status_code == 405
        assert client.get("/SYNTHETIC_PRIVATE_PATH").status_code == 404
    assert model.histories == []
    assert "SYNTHETIC_PRIVATE_PATH" not in (tmp_path / "events.jsonl").read_text()


def test_failure_is_sanitized_and_same_session_recovers(tmp_path: Path) -> None:
    model = RecordingModel()
    with TestClient(create_app(settings(), model=model, log_directory=tmp_path)) as client:
        client.post("/chat", json={"query": "original", "session_id": "a"}).raise_for_status()
        model.fail = True
        failed = client.post("/chat", json={"query": "failed", "session_id": "a"})
        assert failed.status_code == 502
        assert "SYNTHETIC_PRIVATE_PROVIDER_DETAIL" not in failed.text
        model.fail = False
        recovered = client.post("/chat", json={"query": "recovered", "session_id": "a"})
        assert recovered.status_code == 200
        assert model.histories[-1] == ["original", "recovered"]
    assert "SYNTHETIC_PRIVATE_PROVIDER_DETAIL" not in (tmp_path / "events.jsonl").read_text()


def test_session_limit_preserves_existing_session(tmp_path: Path) -> None:
    with TestClient(
        create_app(
            settings(max_sessions=1, max_turns=2), model=RecordingModel(), log_directory=tmp_path
        )
    ) as client:
        assert client.post("/chat", json={"query": "first", "session_id": "a"}).status_code == 200
        assert client.post("/chat", json={"query": "second", "session_id": "b"}).status_code == 503
        assert (
            client.post("/chat", json={"query": "recall", "session_id": "a"}).json()["response"]
            == "Recorded: first"
        )
        assert (
            client.post("/chat", json={"query": "over limit", "session_id": "a"}).status_code == 409
        )


@pytest.mark.asyncio
async def test_request_timeout_recovers_and_logs_safe_code(tmp_path: Path) -> None:
    class SlowModel(RecordingModel):
        slow = True

        async def complete(self, messages: list[BaseMessage]) -> AIMessage:
            if self.slow:
                await asyncio.sleep(1)
            return await super().complete(messages)

    model = SlowModel()
    application = create_app(
        settings(request_timeout_seconds=0.02), model=model, log_directory=tmp_path
    )
    async with application.router.lifespan_context(application):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=application), base_url="http://test"
        ) as client:
            result = await client.post("/chat", json={"query": "slow", "session_id": "a"})
            assert result.status_code == 504
            model.slow = False
            assert (
                await client.post("/chat", json={"query": "next", "session_id": "a"})
            ).status_code == 200
    assert model.histories == [["next"]]


def test_owned_model_is_created_and_closed_once(tmp_path: Path) -> None:
    model = RecordingModel()
    model.aclose = AsyncMock()
    with patch(
        "app.api.OpenAIChatModel.create", new_callable=AsyncMock, return_value=model
    ) as factory:
        with TestClient(create_app(settings(), log_directory=tmp_path)) as client:
            client.get("/health").raise_for_status()
            client.get("/health").raise_for_status()
        factory.assert_awaited_once()
        model.aclose.assert_awaited_once()


@pytest.mark.asyncio
async def test_admission_bounds_slow_bodies_before_model_work(tmp_path: Path) -> None:
    model = RecordingModel()
    application = create_app(
        settings(max_concurrent_requests=1), model=model, log_directory=tmp_path
    )
    entered = asyncio.Event()
    release = asyncio.Event()

    async def slow_body():
        entered.set()
        await release.wait()
        yield b'{"query":"first","session_id":"a"}'

    async with application.router.lifespan_context(application):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=application), base_url="http://test"
        ) as client:
            first = asyncio.create_task(
                client.post(
                    "/chat", content=slow_body(), headers={"Content-Type": "application/json"}
                )
            )
            await asyncio.wait_for(entered.wait(), timeout=1)
            busy = await client.post("/chat", json={"query": "second", "session_id": "b"})
            assert busy.status_code == 503
            assert busy.json()["error"]["code"] == "service_busy"
            assert model.histories == []
            assert (await client.get("/health")).status_code == 200
            release.set()
            assert (await first).status_code == 200
            assert (
                await client.post("/chat", json={"query": "next", "session_id": "a"})
            ).status_code == 200


@pytest.mark.parametrize(
    ("integrations", "restart", "code"),
    [
        # A remote outage is reported, but the service stays in rotation (ADR 0023).
        ({"filesystem": "available", "tavily": "unavailable"}, False, 200),
        # A lost local stdio child needs a restart, which HTTP 503 requests.
        ({"filesystem": "unavailable", "tavily": "available"}, True, 503),
    ],
)
def test_health_reports_degraded_integrations(
    tmp_path: Path, integrations: dict[str, str], restart: bool, code: int
) -> None:
    class DegradedGateway:
        tools: list[object] = []

        def availability(self) -> dict[str, str]:
            return integrations

        def restart_required(self) -> bool:
            return restart

    application = create_app(
        settings(), model=RecordingModel(), gateway=DegradedGateway(), log_directory=tmp_path
    )
    with TestClient(application) as client:
        health = client.get("/health")
        assert health.status_code == code
        assert health.json()["status"] == "degraded"
        assert health.json()["integrations"] == integrations
        assert health.json()["tools"] == "enabled"
        chat = client.post("/chat", json={"query": "Still answering?", "session_id": "a"})
        assert chat.status_code == 200
