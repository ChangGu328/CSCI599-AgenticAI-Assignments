"""The FastAPI application: page, chat stream, health, and chunk viewer (M5).

Routes:

- `GET /` serves `static/index.html`; `/static/*` serves its CSS and JS.
- `POST /api/chat` takes `{query, session_id}` and streams SSE frames (`src.api.chat`).
- `GET /health` answers HTTP 200 with per-dependency status (`src.api.health`).
- `GET /api/chunks/{chunk_id}` returns one corpus chunk, so a citation's chunk ID
  opens the exact text the answer cited.

Startup never depends on a network call and never raises (REL-01): settings fall
back to defaults, the graph is built from local facts only, and any failure is
reported by `/health` instead of stopping the app. After startup, a background
warm-up opens the corpus index and runs Tavily tool discovery once, so `/health`
soon reports their real state and the first question does not wait for them; the
warm-up's failures only degrade, and nothing waits for it.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
from collections.abc import AsyncIterator, Callable, Iterable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final
from uuid import uuid4

import anyio
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

from src.api.chat import (
    KEEPALIVE_SECONDS,
    STREAM_GRACE_SECONDS,
    Frame,
    event_stream,
    turn_frames,
    unavailable_frames,
)
from src.api.health import health_payload
from src.api.runtime import LoadedSettings, Runtime, RuntimeHolder, build_runtime, load_settings
from src.api.schemas import MAX_QUERY_CHARS, ChatRequest, new_session_id
from src.api.sse import MEDIA_TYPE, STREAM_HEADERS
from src.config import ASSIGNMENT_ROOT
from src.rag.shared_collection import SharedCollection
from src.telemetry.redaction import Redactor, quiet_http_loggers, secrets_from

logger = logging.getLogger("a2.api")

STATIC_DIR: Final = ASSIGNMENT_ROOT / "static"
CHUNK_ID: Final = re.compile(r"^pep-\d{4}#s\d{2,4}-c\d{2,4}$")
# Loggers whose handlers get the redaction filter (uvicorn's own handlers are not
# root handlers, so M4's root-handler filter does not reach them).
SERVER_LOGGERS: Final = ("uvicorn", "uvicorn.error", "uvicorn.access", "a2.api")
PAGE_HEADERS: Final[dict[str, str]] = {
    "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; "
    "img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'self'; "
    "frame-ancestors 'none'; object-src 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-cache",
}
NO_STORE: Final[dict[str, str]] = {"Cache-Control": "no-store"}


class _RedactServerLogs(logging.Filter):
    def __init__(self, redactor: Redactor) -> None:
        super().__init__("a2-api-redaction")
        self.redactor = redactor

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        cleaned = self.redactor.text(message)
        if cleaned != message:
            record.msg, record.args = cleaned, None
        if record.exc_info:
            # Tracebacks can carry request URLs; keep only the exception class.
            exc_type = record.exc_info[0]
            name = exc_type.__name__ if exc_type else "error"
            record.msg = f"{record.getMessage()} ({name}; traceback omitted)"
            record.args, record.exc_info, record.exc_text = None, None, None
        return True


def install_server_log_redaction(redactor: Redactor, names: Iterable[str] = SERVER_LOGGERS) -> None:
    for name in names:
        for handler in logging.getLogger(name).handlers:
            if not any(isinstance(f, _RedactServerLogs) for f in handler.filters):
                handler.addFilter(_RedactServerLogs(redactor))


class EventStreamResponse(StreamingResponse):
    """A streaming response that always closes its body and runs `on_finish`.

    Starlette stops iterating the body when the client disconnects but leaves the
    generator to be collected later; closing it here (shielded from the
    cancellation) cancels the turn at once and releases the session.
    """

    def __init__(
        self,
        content: AsyncIterator[bytes],
        *,
        on_finish: Callable[[], None],
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(content, media_type=MEDIA_TYPE, headers=headers)
        self._on_finish = on_finish

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            with anyio.CancelScope(shield=True):
                close = getattr(self.body_iterator, "aclose", None)
                if close is not None:
                    with contextlib.suppress(Exception):
                        await close()
                self._on_finish()


class _StaticFiles(StaticFiles):
    """Static assets revalidated on every load, so a new build is never stale."""

    def file_response(self, *args: Any, **kwargs: Any) -> Response:
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response


class SessionGate:
    """One streaming turn per session at a time; a stale entry expires."""

    def __init__(self, stale_after_seconds: float) -> None:
        self.stale_after = stale_after_seconds
        self._active: dict[str, float] = {}

    def enter(self, session_id: str) -> bool:
        now = time.monotonic()
        started = self._active.get(session_id)
        if started is not None and now - started < self.stale_after:
            return False
        self._active[session_id] = now
        return True

    def leave(self, session_id: str) -> None:
        self._active.pop(session_id, None)

    def __contains__(self, session_id: str) -> bool:
        return session_id in self._active


def _read_chunk(index: SharedCollection, chunk_id: str) -> dict[str, Any] | None:
    raw = index.get().get(ids=[chunk_id], include=["documents", "metadatas"])
    if not raw.get("ids"):
        return None
    meta = (raw.get("metadatas") or [{}])[0] or {}
    return {
        "chunk_id": chunk_id,
        "pep_number": meta.get("pep"),
        "title": meta.get("title"),
        "section_path": meta.get("section_path"),
        "url": meta.get("url"),
        "text": (raw.get("documents") or [""])[0] or "",
    }


def _field(location: Iterable[Any]) -> str:
    parts = [str(part) for part in location if part != "body"]
    return ".".join(parts) or "body"


def _validation_message(item: dict[str, Any]) -> str:
    kind = str(item.get("type", ""))
    if kind == "json_invalid":
        return "The request body is not valid JSON."
    if kind == "missing":
        return f"The field '{_field(item.get('loc', ()))}' is required."
    if kind in {"string_type", "model_attributes_type", "dict_type"}:
        return f"The field '{_field(item.get('loc', ()))}' has the wrong type."
    message = str(item.get("msg", "Invalid request."))
    return message.removeprefix("Value error, ")


async def _warm_up(runtime: Runtime, status: dict[str, Any]) -> None:
    """Open the index and discover Tavily's tools once; failures only degrade."""
    status["state"] = "running"
    tools = runtime.deps.tools
    try:
        await tools.aretriever()
        status["vector_index"] = "ok"
    except Exception as error:  # noqa: BLE001 - reported by /health
        status["vector_index"] = f"failed ({type(error).__name__})"
    try:
        await tools.tavily.discover()
        status["tavily_mcp"] = "ok"
    except Exception as error:  # noqa: BLE001 - TavilyUnavailable or anything else degrades
        status["tavily_mcp"] = f"failed ({type(error).__name__})"
    status["state"] = "finished"


def create_app(
    *,
    loaded: LoadedSettings | None = None,
    runtime_factory: Callable[[LoadedSettings], Runtime] | None = None,
    warm_up: bool = True,
    static_dir: Path = STATIC_DIR,
    keepalive_seconds: float = KEEPALIVE_SECONDS,
) -> FastAPI:
    """The application. Building it never raises and makes no network call."""
    quiet_http_loggers()
    settings_info = loaded or load_settings()
    factory = runtime_factory or build_runtime
    holder = RuntimeHolder(lambda: factory(settings_info))
    base_redactor = Redactor(secrets_from(settings_info.settings))
    limit_seconds = settings_info.settings.turn_deadline_seconds + STREAM_GRACE_SECONDS
    gate = SessionGate(stale_after_seconds=limit_seconds + STREAM_GRACE_SECONDS)
    warmup: dict[str, Any] = {"state": "not_started" if warm_up else "disabled"}
    started_at = datetime.now(UTC).isoformat(timespec="seconds")
    tasks: set[asyncio.Task[None]] = set()

    def redactor() -> Redactor:
        runtime = holder.runtime
        return runtime.deps.redactor if runtime is not None else base_redactor

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            install_server_log_redaction(base_redactor)
            runtime = holder.get()
            if runtime is None:
                logger.warning("graph runtime unavailable at startup: %s", holder.error)
            elif warm_up:
                task = asyncio.create_task(_warm_up(runtime, warmup))
                tasks.add(task)
                task.add_done_callback(tasks.discard)
        except Exception as error:  # noqa: BLE001 - startup must not stop the app
            logger.warning("startup step failed: %s", type(error).__name__)
        yield
        try:
            for task in list(tasks):
                task.cancel()
            for task in list(tasks):
                with contextlib.suppress(BaseException):
                    await task
        except Exception as error:  # noqa: BLE001 - shutdown must not raise either
            logger.warning("shutdown step failed: %s", type(error).__name__)

    app = FastAPI(
        title="CSCI 599 Assignment 2: multi-agent PEP assistant",
        summary="LangGraph supervisor with RAG, Tavily MCP, and multi-provider routing.",
        lifespan=lifespan,
    )
    app.state.holder = holder
    app.state.gate = gate
    app.state.warmup = warmup

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_: Request, error: RequestValidationError) -> JSONResponse:
        items = [dict(item) for item in error.errors()]
        errors = [
            {"field": _field(item.get("loc", ())), "message": _validation_message(item)}
            for item in items
        ]
        message = errors[0]["message"] if errors else "Invalid request."
        return JSONResponse(
            {
                "error": "invalid_request",
                "message": message,
                "errors": errors,
                "max_query_chars": MAX_QUERY_CHARS,
            },
            status_code=422,
            headers=NO_STORE,
        )

    @app.exception_handler(Exception)
    async def unexpected(_: Request, error: Exception) -> JSONResponse:
        logger.warning("request failed: %s", type(error).__name__)
        return JSONResponse(
            {"error": "internal_error", "message": f"Internal error ({type(error).__name__})."},
            status_code=500,
            headers=NO_STORE,
        )

    @app.get("/", include_in_schema=False)
    async def page() -> Response:
        index = static_dir / "index.html"
        if not index.is_file():
            return PlainTextResponse(
                "The chat page is missing from this build; /health and /api/chat still work.",
                status_code=503,
            )
        return FileResponse(index, media_type="text/html", headers=PAGE_HEADERS)

    @app.get("/health")
    async def health() -> JSONResponse:
        try:
            payload = health_payload(
                settings_info,
                holder,
                started_at=started_at,
                warmup=dict(warmup),
                redactor=redactor(),
            )
        except Exception as error:  # noqa: BLE001 - health answers 200 even when it fails
            payload = {
                "status": "degraded",
                "service": "csci599-a2",
                "detail": f"Health could not be computed ({type(error).__name__}).",
            }
        return JSONResponse(payload, status_code=200, headers=NO_STORE)

    @app.post("/api/chat", response_model=None)
    async def chat(body: ChatRequest) -> Response:
        session_id = body.session_id or new_session_id()
        turn_id = uuid4().hex[:12]
        if not gate.enter(session_id):
            return JSONResponse(
                {
                    "error": "session_busy",
                    "message": "A reply is still streaming for this conversation. Wait for "
                    "it to finish, or press Reset to start a new conversation.",
                },
                status_code=409,
                headers=NO_STORE,
            )
        try:
            runtime = holder.get()
            source: AsyncIterator[Frame]
            if runtime is None:
                source = _frames(unavailable_frames(turn_id, session_id, holder.error or "unknown"))
            else:
                source = turn_frames(runtime, body.query, session_id, turn_id)
            stream = event_stream(
                source,
                redactor(),
                turn_id=turn_id,
                session_id=session_id,
                keepalive_seconds=keepalive_seconds,
                limit_seconds=limit_seconds,
                on_close=lambda: gate.leave(session_id),
            )
            headers = {**STREAM_HEADERS, "X-Session-Id": session_id, "X-Turn-Id": turn_id}
            return EventStreamResponse(
                stream, headers=headers, on_finish=lambda: gate.leave(session_id)
            )
        except BaseException:
            gate.leave(session_id)
            raise

    @app.get("/api/chunks/{chunk_id}")
    async def chunk(chunk_id: str) -> JSONResponse:
        if not CHUNK_ID.match(chunk_id):
            return JSONResponse(
                {"error": "not_found", "message": "That is not a corpus chunk ID."},
                status_code=404,
                headers=NO_STORE,
            )
        runtime = holder.get()
        index = runtime.deps.index if runtime is not None else None
        if index is None:
            return JSONResponse(
                {"error": "unavailable", "message": "The corpus index is unavailable."},
                status_code=503,
                headers=NO_STORE,
            )
        try:
            record = await asyncio.to_thread(_read_chunk, index, chunk_id)
        except Exception as error:  # noqa: BLE001 - a missing index degrades this route only
            return JSONResponse(
                {
                    "error": "unavailable",
                    "message": f"The corpus index is unavailable ({type(error).__name__}).",
                },
                status_code=503,
                headers=NO_STORE,
            )
        if record is None:
            return JSONResponse(
                {"error": "not_found", "message": f"No chunk {chunk_id} in the index."},
                status_code=404,
                headers=NO_STORE,
            )
        return JSONResponse(redactor().value(record), headers=NO_STORE)

    app.mount("/static", _StaticFiles(directory=static_dir, check_dir=False), name="static")
    return app


async def _frames(frames: Iterable[Frame]) -> AsyncIterator[Frame]:
    for frame in frames:
        yield frame
