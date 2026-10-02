"""Native local HTTP application with one lifespan-owned conversation graph."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from typing import Annotated
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.agent import ChatModel, ConversationAgent, ToolExecutor
from app.errors import ServiceError
from app.mcp_gateway import open_gateway
from app.provider import OpenAIChatModel
from app.run_metrics import TurnMetrics
from app.settings import BODY_MAX_BYTES, QUERY_MAX_CHARS, ROOT, Settings, load_settings
from app.telemetry import Telemetry


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    query: Annotated[str, StringConstraints(min_length=1, max_length=QUERY_MAX_CHARS)]
    session_id: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")]

    @field_validator("query")
    @classmethod
    def meaningful_query(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("The query must contain text.")
        return value.strip()


class ChatResponse(BaseModel):
    response: str = Field(min_length=1)


def error_response(request: Request, code: str, message: str, status: int) -> JSONResponse:
    request.state.error_code = code
    return JSONResponse(
        {"error": {"code": code, "message": message, "request_id": request.state.request_id}},
        status_code=status,
    )


class RequestBoundary:
    """Bound body consumption and retain only generated identifiers and safe counts."""

    def __init__(self, app: ASGIApp, *, owner: FastAPI) -> None:
        self.app = app
        self.owner = owner
        self._active_chat_requests = 0

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        state = scope.setdefault("state", {})
        state["request_id"] = str(uuid4())
        started = time.monotonic()
        status_code = 500
        response_started = False
        admitted = False

        async def send_metadata(message: Message) -> None:
            nonlocal status_code, response_started
            if message["type"] == "http.response.start":
                response_started = True
                status_code = message["status"]
                message["headers"] = [
                    *message.get("headers", []),
                    (b"x-request-id", state["request_id"].encode()),
                    (b"x-instance-id", self.owner.state.instance_id.encode()),
                    (b"cache-control", b"no-store"),
                ]
            await send(message)

        request = Request(scope)
        try:
            if scope["path"] == "/chat" and scope["method"] == "POST":
                if self._active_chat_requests >= self.owner.state.request_limit:
                    response = error_response(
                        request, "service_busy", "The service is busy. Please retry later.", 503
                    )
                    await response(scope, receive, send_metadata)
                    return
                self._active_chat_requests += 1
                admitted = True
                if (
                    request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
                    != "application/json"
                ):
                    response = error_response(
                        request, "unsupported_media_type", "Use application/json.", 415
                    )
                    await response(scope, receive, send_metadata)
                    return
                body = bytearray()
                async with asyncio.timeout(10):
                    while True:
                        part = await receive()
                        if part["type"] == "http.disconnect":
                            status_code = 499
                            return
                        body.extend(part.get("body", b""))
                        if len(body) > BODY_MAX_BYTES:
                            response = error_response(
                                request, "request_too_large", "The request body is too large.", 413
                            )
                            await response(scope, receive, send_metadata)
                            return
                        if not part.get("more_body", False):
                            break
                replayed = False

                async def replay() -> Message:
                    nonlocal replayed
                    if not replayed:
                        replayed = True
                        return {"type": "http.request", "body": bytes(body), "more_body": False}
                    return await receive()

                await self.app(scope, replay, send_metadata)
            else:
                await self.app(scope, receive, send_metadata)
        except asyncio.CancelledError:
            status_code = 499
            raise
        except TimeoutError:
            if not response_started:
                response = error_response(request, "request_timeout", "The request timed out.", 504)
                await response(scope, receive, send_metadata)
        except Exception:
            if not response_started:
                response = error_response(
                    request, "internal_error", "The request could not be completed.", 500
                )
                await response(scope, receive, send_metadata)
        finally:
            if admitted:
                self._active_chat_requests -= 1
            self.owner.state.telemetry.request(
                request_id=state["request_id"],
                session_id=state.get("session_id"),
                status_code=status_code,
                error_code=state.get("error_code"),
                duration_ms=round((time.monotonic() - started) * 1000),
                metrics=state.get("metrics"),
            )


def create_app(
    settings: Settings | None = None,
    *,
    model: ChatModel | None = None,
    gateway: ToolExecutor | None = None,
    log_directory: Path | None = None,
) -> FastAPI:
    """Tests may inject an offline model; the production launcher never does."""

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        configured = settings or load_settings()
        instance_id = str(uuid4())
        telemetry = Telemetry(
            instance_id, configured.model, log_directory, destination=configured.log_destination
        )
        try:
            async with AsyncExitStack() as stack:
                active_gateway = gateway
                if active_gateway is None and configured.mcp_mode != "off":
                    active_gateway = await stack.enter_async_context(
                        open_gateway(
                            ROOT, tavily_key=configured.tavily_key, mode=configured.mcp_mode
                        )
                    )
                active_model = model
                if active_model is None:
                    provider = await OpenAIChatModel.create(
                        configured, tools=active_gateway.tools if active_gateway else None
                    )
                    stack.push_async_callback(provider.aclose)
                    active_model = provider
                application.state.instance_id = instance_id
                application.state.gateway = active_gateway
                application.state.request_limit = configured.max_concurrent_requests
                application.state.telemetry = telemetry
                application.state.agent = ConversationAgent(
                    active_model,
                    gateway=active_gateway,
                    max_tool_calls=configured.max_tool_calls,
                    max_model_calls=configured.max_model_calls,
                    max_sessions=configured.max_sessions,
                    max_turns=configured.max_turns,
                    max_concurrent_requests=configured.max_concurrent_requests,
                    request_timeout_seconds=configured.request_timeout_seconds,
                    max_response_chars=configured.max_response_chars,
                    session_idle_seconds=configured.session_idle_seconds,
                )
                yield
        finally:
            telemetry.close()

    application = FastAPI(title="Assignment 1 Local Agent", lifespan=lifespan, debug=False)
    application.add_middleware(RequestBoundary, owner=application)

    @application.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, _: RequestValidationError) -> JSONResponse:
        return error_response(
            request, "invalid_request", "Supply valid query and session_id strings.", 422
        )

    @application.exception_handler(HTTPException)
    async def http_failure(request: Request, error: HTTPException) -> JSONResponse:
        return error_response(
            request, "http_error", "The requested operation is unavailable.", error.status_code
        )

    @application.exception_handler(ServiceError)
    async def service_failure(request: Request, error: ServiceError) -> JSONResponse:
        return error_response(request, error.code, error.message, error.status_code)

    @application.get("/health")
    async def health() -> JSONResponse:
        """Report integration state without contacting any provider (ADR 0021, 0023).

        HTTP 503 asks a liveness probe for a restart, so it is reserved for failures a
        restart repairs: a lost local stdio child. An unavailable remote server is
        reported as degraded with HTTP 200 and the service keeps answering.
        """
        gateway = application.state.gateway
        report = getattr(gateway, "availability", None)
        integrations: dict[str, str] = report() if callable(report) else {}
        degraded = any(state != "available" for state in integrations.values())
        restart = getattr(gateway, "restart_required", None)
        return JSONResponse(
            {
                "status": "degraded" if degraded else "ok",
                "instance_id": application.state.instance_id,
                "tools": "enabled" if gateway is not None else "disabled",
                "integrations": integrations,
            },
            status_code=503 if callable(restart) and restart() else 200,
        )

    @application.post("/chat", response_model=ChatResponse)
    async def chat(payload: ChatRequest, request: Request) -> ChatResponse:
        request.state.session_id = payload.session_id
        metrics = TurnMetrics()
        request.state.metrics = metrics
        result = await application.state.agent.reply(
            payload.query, payload.session_id, metrics=metrics
        )
        return ChatResponse(response=result.response)

    return application
