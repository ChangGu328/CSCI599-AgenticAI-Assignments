"""The FastAPI application: page, chat stream, health, and chunk viewer (M5).

Routes:

- `GET /` (and `HEAD /`) serves `static/index.html`; `/static/*` serves its CSS and
  JS, and `/index.html` and `/static/index.html` redirect to `/`, where the page's
  relative URLs work.
- `POST /api/chat` takes `{query, session_id}` and streams SSE frames (`src.api.chat`);
  a request over a usage limit gets HTTP 429 before any stream (`src.api.limits`).
- `GET /health` (and `HEAD /health`) answers HTTP 200 with per-dependency status
  (`src.api.health`).
- `GET /api/chunks/{chunk_id}` returns one corpus chunk, so a citation's chunk ID
  opens the exact text the answer cited.
- `GET /api/sessions/{session_id}/messages` returns a session's stored conversation,
  so a reloaded page continues it (`src.api.history`, ADR 0044).

Startup never depends on a network call and never raises (REL-01): settings fall
back to defaults, the graph is built from local facts only, and any failure is
reported by `/health` instead of stopping the app. After startup, a background
warm-up opens the corpus index (checking its chunk count against the build
manifest), reads the metadata database once, and runs Tavily tool discovery once,
so `/health` soon reports their real state and the first question does not wait
for them; the warm-up's failures only degrade, and nothing waits for it.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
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
from fastapi.responses import (
    FileResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
)
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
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
from src.api.history import MEMORY_UNAVAILABLE, MemoryUnavailable, session_history
from src.api.limits import UsageLimits, client_address
from src.api.runtime import LoadedSettings, Runtime, RuntimeHolder, build_runtime, load_settings
from src.api.schemas import (
    MAX_QUERY_CHARS,
    SESSION_ID,
    SESSION_ID_MESSAGE,
    ChatRequest,
    new_session_id,
)
from src.api.shutdown import (
    SHUTDOWN_CODE,
    SHUTDOWN_MESSAGE,
    SHUTDOWN_RETRY_AFTER_SECONDS,
    ShutdownNotice,
)
from src.api.sse import FRAME_EVENTS, MEDIA_TYPE, STREAM_HEADERS, finite
from src.config import ASSIGNMENT_ROOT
from src.data.sql_tool import connect_readonly
from src.rag.parameters import INDEX_MANIFEST_PATH
from src.rag.shared_collection import SharedCollection
from src.rag.store import remove_read_only_copies
from src.telemetry.redaction import Redactor, quiet_http_loggers, secrets_from

logger = logging.getLogger("a2.api")

STATIC_DIR: Final = ASSIGNMENT_ROOT / "static"
# Matched with fullmatch and ASCII digits only (coordinator audit, finding 13).
CHUNK_ID: Final = re.compile(r"pep-[0-9]{4}#s[0-9]{2,4}-c[0-9]{2,4}")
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
# OpenAPI description of the chat route: an event stream, not JSON (finding 38).
CHAT_RESPONSES: Final[dict[int | str, dict[str, Any]]] = {
    200: {
        "description": "Server-Sent Events: "
        + ", ".join(FRAME_EVENTS)
        + " frames; done is always last (docs/sections/api-and-frontend.md).",
        "content": {MEDIA_TYPE: {"schema": {"type": "string"}}},
    },
    409: {"description": "A reply is still streaming for this session (session_busy)."},
    429: {
        "description": "A usage limit is reached (rate_limited or spend_limit_reached): "
        "{error, message, retry_after_seconds}, with a Retry-After header.",
    },
    503: {"description": "The server is shutting down (server_shutting_down)."},
    422: {
        "description": "Invalid body: {error: invalid_request, message, errors, max_query_chars}.",
    },
}


class _RedactServerLogs(logging.Filter):
    def __init__(self, redactor: Redactor) -> None:
        super().__init__("a2-api-redaction")
        self.redactor = redactor

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple) and record.args:
            # Keep the arguments as a tuple: uvicorn's AccessFormatter reads them
            # positionally (coordinator audit, finding 14). Numbers stay numbers (it
            # formats the status with %d); every other argument becomes redacted text,
            # so a dict, bytes, or exception argument is scrubbed too (ADR 0039).
            record.args = tuple(
                arg
                if isinstance(arg, int | float) and not isinstance(arg, bool)
                else self.redactor.text(str(arg))
                for arg in record.args
            )
            if isinstance(record.msg, str):
                record.msg = self.redactor.text(record.msg)
        else:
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
    generator to be collected later. Closing it here, shielded from the request's
    cancellation, runs `event_stream`'s cleanup if it has not run yet; that cleanup
    cancels the turn once and waits (bounded) for it to stop. `on_finish` releases
    the session even if the body never started.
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
    """Static assets revalidated on every load, so a new build is never stale.

    `index.html` is served only at `/`, with its security headers: at
    `/static/index.html` its relative URLs would break (coordinator audit, finding
    22), so that path redirects to the page.
    """

    async def get_response(self, path: str, scope: Scope) -> Response:
        # Case-insensitive, for case-insensitive file systems (ADR 0039).
        if path.strip("/").lower() == "index.html":
            return RedirectResponse(url="../", status_code=307)
        return await super().get_response(path, scope)

    def file_response(self, *args: Any, **kwargs: Any) -> Response:
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response


class SessionGate:
    """One streaming turn per session at a time; a stale entry expires.

    `enter` returns a token for the request that holds the session, and `leave`
    releases the entry only while it still holds that token, so a late release by
    an earlier request can never free a newer request's entry (ADR 0039).
    """

    def __init__(self, stale_after_seconds: float) -> None:
        self.stale_after = stale_after_seconds
        self._active: dict[str, tuple[float, str]] = {}

    def enter(self, session_id: str) -> str | None:
        now = time.monotonic()
        held = self._active.get(session_id)
        if held is not None and now - held[0] < self.stale_after:
            return None
        token = uuid4().hex
        self._active[session_id] = (now, token)
        return token

    def leave(self, session_id: str, token: str) -> None:
        held = self._active.get(session_id)
        if held is not None and held[1] == token:
            del self._active[session_id]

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


def _validation_message(item: dict[str, Any], json_body: bool = True) -> str:
    kind = str(item.get("type", ""))
    if not json_body and tuple(item.get("loc", ())) == ("body",):
        return "Send the body as JSON with the header Content-Type: application/json."
    if kind == "json_invalid":
        return "The request body is not valid JSON."
    if kind == "missing":
        return f"The field '{_field(item.get('loc', ()))}' is required."
    if kind in {"string_type", "model_attributes_type", "dict_type"}:
        return f"The field '{_field(item.get('loc', ()))}' has the wrong type."
    message = str(item.get("msg", "Invalid request."))
    return message.removeprefix("Value error, ")


def _index_count_check(index: SharedCollection | None, manifest: Path) -> str:
    """Compare the opened collection's chunk count with the build manifest, then run
    nearest-neighbour queries with the first and last stored vectors: a truncated or
    corrupt HNSW file passes the count check but fails a read (ADR 0039, ADR 0040)."""
    if index is None:
        return "not checked (no index handle)"
    collection = index.get()
    count = int(collection.count())
    if not count:
        return "failed (empty)"
    try:
        expected: int | None = int(json.loads(manifest.read_text(encoding="utf-8"))["chunk_count"])
    except (OSError, ValueError, KeyError, TypeError):
        expected = None
    if expected is not None and count != expected:
        return f"failed ({count} chunks, manifest says {expected})"
    # The first and the last stored vectors: a cut-short HNSW data file still holds
    # the first one (final-review R9, ADR 0040).
    for offset in sorted({0, count - 1}):
        sample = collection.get(offset=offset, limit=1, include=["embeddings"])
        vectors = sample.get("embeddings")
        if vectors is None or not len(vectors):
            return "failed (no stored vector to probe)"
        found = collection.query(query_embeddings=[list(vectors[0])], n_results=min(5, count))
        if not (found.get("ids") or [[]])[0]:
            return "failed (probe query returned nothing)"
    compared = "" if expected is not None else "; no build manifest to compare"
    return f"ok ({count} chunks; probe query ok, first and last vectors{compared})"


def _metadata_check(db_path: Path) -> str:
    connection = connect_readonly(db_path)
    try:
        rows = connection.execute("SELECT COUNT(*) FROM peps").fetchone()
    finally:
        connection.close()
    return f"ok ({int(rows[0])} PEPs)"


async def _warm_up(runtime: Runtime, status: dict[str, Any]) -> None:
    """Open the index and check it, read the metadata database, and discover
    Tavily's tools once; failures only degrade and are reported by /health."""
    status["state"] = "running"
    tools = runtime.deps.tools
    # The build manifest sits beside the metadata database it was built with.
    manifest = tools.db_path.parent / INDEX_MANIFEST_PATH.name
    try:
        await tools.aretriever()
        status["vector_index"] = await asyncio.to_thread(
            _index_count_check, runtime.deps.index, manifest
        )
    except Exception as error:  # noqa: BLE001 - reported by /health
        status["vector_index"] = f"failed ({type(error).__name__})"
    try:
        status["metadata_db"] = await asyncio.to_thread(_metadata_check, tools.db_path)
    except Exception as error:  # noqa: BLE001 - reported by /health
        status["metadata_db"] = f"failed ({type(error).__name__})"
    try:
        await tools.tavily.discover(background=True)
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
    limits = UsageLimits(
        settings_info.settings.rate_limit_turns_per_hour,
        settings_info.settings.daily_spend_limit_usd,
    )
    warmup: dict[str, Any] = {"state": "not_started" if warm_up else "disabled"}
    # Set on SIGTERM or SIGINT (chained in front of the server's handler) and at the
    # lifespan shutdown, so open streams end with error then done (K8, ADR 0046).
    shutdown = ShutdownNotice(settings_info.settings.shutdown_cancel_seconds)
    started_at = datetime.now(UTC).isoformat(timespec="seconds")
    tasks: set[asyncio.Task[None]] = set()

    def redactor() -> Redactor:
        runtime = holder.runtime
        return runtime.deps.redactor if runtime is not None else base_redactor

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        restore_signals: Callable[[], None] = lambda: None  # noqa: E731
        try:
            shutdown.bind(asyncio.get_running_loop())
            restore_signals = shutdown.install()
        except Exception as error:  # noqa: BLE001 - startup must not stop the app
            logger.warning("shutdown notice not installed: %s", type(error).__name__)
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
        shutdown.begin("lifespan shutdown")
        try:
            restore_signals()
            for task in list(tasks):
                task.cancel()
            for task in list(tasks):
                with contextlib.suppress(BaseException):
                    await task
            remove_read_only_copies()
        except Exception as error:  # noqa: BLE001 - shutdown must not raise either
            logger.warning("shutdown step failed: %s", type(error).__name__)

    app = FastAPI(
        title="CSCI 599 Assignment 2: multi-agent PEP assistant",
        summary="LangGraph supervisor with RAG, Tavily MCP, and multi-provider routing.",
        lifespan=lifespan,
    )
    app.state.holder = holder
    app.state.gate = gate
    app.state.limits = limits
    app.state.shutdown = shutdown
    app.state.warmup = warmup

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, error: RequestValidationError) -> JSONResponse:
        items = [dict(item) for item in error.errors()]
        json_body = "json" in request.headers.get("content-type", "").lower()
        errors = [
            {
                "field": _field(item.get("loc", ())),
                "message": _validation_message(item, json_body),
            }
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

    @app.head("/", include_in_schema=False)
    @app.get("/", include_in_schema=False)
    async def page() -> Response:
        index = static_dir / "index.html"
        if not index.is_file():
            return PlainTextResponse(
                "The chat page is missing from this build; /health and /api/chat still work.",
                status_code=503,
            )
        return FileResponse(index, media_type="text/html", headers=PAGE_HEADERS)

    @app.head("/health", include_in_schema=False)
    @app.get("/health")
    async def health() -> JSONResponse:
        try:
            payload = health_payload(
                settings_info,
                holder,
                started_at=started_at,
                warmup=dict(warmup),
                redactor=redactor(),
                static_dir=static_dir,
                limits=limits,
            )
            # Serialize here, so a value JSON cannot hold becomes the fallback below
            # instead of an HTTP 500 (coordinator audit, finding 8).
            return JSONResponse(finite(payload), status_code=200, headers=NO_STORE)
        except Exception as error:  # noqa: BLE001 - health answers 200 even when it fails
            fallback = {
                "status": "degraded",
                "service": "csci599-a2",
                "detail": f"Health could not be computed ({type(error).__name__}).",
            }
            return JSONResponse(fallback, status_code=200, headers=NO_STORE)

    @app.post(
        "/api/chat",
        response_model=None,
        response_class=StreamingResponse,
        responses=CHAT_RESPONSES,
    )
    async def chat(body: ChatRequest, request: Request) -> Response:
        session_id = body.session_id or new_session_id()
        turn_id = uuid4().hex[:12]
        peer = request.client.host if request.client else None
        client = client_address(
            request.headers, peer, os.environ, settings_info.settings.rate_limit_client_hop
        )
        if shutdown.is_set:
            return JSONResponse(
                {"error": SHUTDOWN_CODE, "message": SHUTDOWN_MESSAGE},
                status_code=503,
                headers={**NO_STORE, "Retry-After": str(SHUTDOWN_RETRY_AFTER_SECONDS)},
            )
        refusal = limits.check(client)
        if refusal is not None:
            return JSONResponse(
                refusal.body(),
                status_code=429,
                headers={**NO_STORE, "Retry-After": str(refusal.retry_after_seconds)},
            )
        token = gate.enter(session_id)
        if token is None:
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
            limits.record_turn(client)
            runtime = holder.get()
            source: AsyncIterator[Frame]
            if runtime is None:
                source = _frames(unavailable_frames(turn_id, session_id, holder.error or "unknown"))
            else:
                source = turn_frames(
                    runtime, body.query, session_id, turn_id, on_cost=limits.add_cost
                )
            stream = event_stream(
                source,
                redactor(),
                turn_id=turn_id,
                session_id=session_id,
                keepalive_seconds=keepalive_seconds,
                limit_seconds=limit_seconds,
                on_close=lambda: gate.leave(session_id, token),
                shutdown=shutdown,
            )
            headers = {**STREAM_HEADERS, "X-Session-Id": session_id, "X-Turn-Id": turn_id}
            return EventStreamResponse(
                stream, headers=headers, on_finish=lambda: gate.leave(session_id, token)
            )
        except BaseException:
            gate.leave(session_id, token)
            raise

    @app.get("/api/sessions/{session_id}/messages")
    async def session_messages(session_id: str) -> JSONResponse:
        """The stored conversation of one session (G60, ADR 0044; src.api.history)."""
        if not SESSION_ID.fullmatch(session_id):
            return JSONResponse(
                {"error": "invalid_request", "message": SESSION_ID_MESSAGE},
                status_code=422,
                headers=NO_STORE,
            )
        runtime = holder.get()
        if runtime is None:
            return JSONResponse(
                {
                    "error": "service_unavailable",
                    "message": "The assistant could not start its components "
                    f"({holder.error or 'unknown'}). /health shows which dependency is "
                    "affected.",
                },
                status_code=503,
                headers=NO_STORE,
            )
        try:
            payload = await session_history(
                runtime, session_id, busy=session_id in gate, redactor=redactor()
            )
        except MemoryUnavailable as error:
            return JSONResponse(
                {
                    "error": "memory_unavailable",
                    "message": MEMORY_UNAVAILABLE.format(kind=error.kind),
                },
                status_code=503,
                headers=NO_STORE,
            )
        return JSONResponse(finite(payload), headers=NO_STORE)

    @app.get("/api/chunks/{chunk_id}")
    async def chunk(chunk_id: str) -> JSONResponse:
        if not CHUNK_ID.fullmatch(chunk_id):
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

    if static_dir.is_dir():
        app.mount("/static", _StaticFiles(directory=static_dir), name="static")
    else:
        # A build without the page still answers /static/* cleanly (finding 32).
        @app.api_route("/static/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
        async def no_assets(path: str) -> PlainTextResponse:
            return PlainTextResponse("The page assets are missing from this build.", 404)

    # Registered last, so it never shadows a route above: `/index.html`, in any letter
    # case, opens the page (ADR 0040, R27); any other single-segment path stays 404.
    @app.api_route("/{name}", methods=["GET", "HEAD"], include_in_schema=False)
    async def index_alias(name: str) -> Response:
        if name.lower() != "index.html":
            raise StarletteHTTPException(status_code=404)
        return RedirectResponse(url="./", status_code=307)

    return app


async def _frames(frames: Iterable[Frame]) -> AsyncIterator[Frame]:
    for frame in frames:
        yield frame
