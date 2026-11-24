"""The desk web service (M3 skeleton): health, status, clerk sign-in, the case queue, the case page with
its trace panel, intake's upload limits and the two internal edges (resume from gate, tick from the
scheduler).

What waits for the ledger schema of M2 answers 503 with that reason instead of failing: the case
store, the trace store and the user directory are ports that the service starts without, and the
health endpoint reports each as degraded until it is configured.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.sessions import SessionMiddleware
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse
from starlette.routing import Route

from servicekit.config import (
    ServiceConfig,
    database_dependency,
    edges_configured,
    load_config,
    peer_dependency,
    secret_dependency,
    static_dependency,
)
from servicekit.health import OK, Dependency, degraded
from servicekit.redaction import Redactor
from servicekit.trace import TraceSink, TraceWriter
from servicekit.trace_schema import ServiceName
from servicekit.web import (
    ServiceRuntime,
    UserDirectory,
    internal_edge,
    render,
    require_user,
    shared_routes,
    template_environment,
    unavailable,
)

from .intake import UploadLimits, UploadRefusedError, validate_upload
from .model_factory import ModelFactory, load_keys
from .tracepanel import CaseTraceReader, panel_columns

TEMPLATES = Path(__file__).resolve().parent / "templates"
DEPENDENCIES = frozenset(
    {"database", "model_provider", "gate", "trace", "secret:session", "secret:edge", "secret:database"}
)
WAITS_FOR_M2 = "waits for the ledger schema of M2"
# Room for the multipart boundaries and headers around the file itself.
MULTIPART_OVERHEAD = 16_384


@dataclass
class DeskPorts:
    """The ports desk starts without until their implementations exist (M2 schema, M4 to M8 features)."""

    trace_sink: TraceSink | None = None
    trace_reader: CaseTraceReader | None = None
    users: UserDirectory | None = None


def _model_dependency(factory: ModelFactory | None) -> Dependency:
    async def probe() -> Any:
        if factory is None:
            return degraded("the model routes are not configured")
        if not factory.has_key(factory.routes.primary.provider):
            return degraded("no API key for the primary route")
        last = factory.health.last.get("primary")
        if last not in (None, "ok"):
            return degraded(f"the last primary attempt ended {last}")
        return OK

    return Dependency(name="model_provider", probe=probe)


def create_app(env: Mapping[str, str] | None = None, ports: DeskPorts | None = None) -> Starlette:
    env = dict(os.environ if env is None else env)
    ports = ports or DeskPorts()
    config: ServiceConfig = load_config(
        "desk",
        env,
        inbound_edges=("resume", "tick"),
        outbound=False,
        peer_variable="A4_GATE_URL",
        known_dependencies=DEPENDENCIES,
    )
    redactor = Redactor(config.secrets)
    trace = TraceWriter(ports.trace_sink, redactor, service=ServiceName.DESK, build_id=config.build.build_id)
    factory = ModelFactory.from_env(env, trace, config.faults, config.problems)
    for secret in load_keys(env, config.problems).values():
        redactor.register(secret)
    limits = UploadLimits.from_env(env, config.problems)
    dependencies = (
        database_dependency(config.database),
        _model_dependency(factory),
        peer_dependency("gate", config.peer_url),
        static_dependency("trace", OK if trace.available else degraded(f"no trace store; {WAITS_FOR_M2}")),
        secret_dependency("secret:session", config.session_secret is not None, "absent or malformed"),
        secret_dependency("secret:edge", edges_configured(config, outbound=False), "absent or malformed"),
        secret_dependency("secret:database", config.database is not None, "absent or malformed"),
    )
    runtime = ServiceRuntime(
        config=config,
        dependencies=dependencies,
        redactor=redactor,
        trace=trace,
        users=ports.users,
        templates=template_environment(TEMPLATES),
    )

    async def queue(request: Request) -> HTMLResponse:
        return render(runtime, request, "queue.html", cases=[], reason=f"The case store {WAITS_FOR_M2}.")

    async def case_columns(case_id: uuid.UUID) -> dict[str, Any] | None:
        """The panel's columns, or None when the trace store is absent or failing (the caller answers 503)."""
        if ports.trace_reader is None:
            return None
        try:
            events: Sequence[Any] = await asyncio.to_thread(ports.trace_reader.events_for, case_id)
        except Exception:
            return None
        return panel_columns(events)

    async def case_page(request: Request) -> HTMLResponse | JSONResponse:
        case_id = _case_id(request)
        if case_id is None:
            return JSONResponse({"error": "not found"}, status_code=404)
        columns = await case_columns(case_id)
        if columns is None:
            empty = panel_columns([])
            return render(
                runtime,
                request,
                "case.html",
                503,
                case_id=case_id,
                reason=f"The trace store is unavailable or {WAITS_FOR_M2}.",
                **empty,
            )
        return render(runtime, request, "case.html", case_id=case_id, reason=None, **columns)

    async def case_trace(request: Request) -> JSONResponse:
        case_id = _case_id(request)
        if case_id is None:
            return JSONResponse({"error": "not found"}, status_code=404)
        columns = await case_columns(case_id)
        return (
            unavailable(f"the trace store is unavailable or {WAITS_FOR_M2}")
            if columns is None
            else JSONResponse(columns)
        )

    async def intake(request: Request) -> JSONResponse:
        # The size is refused from the declared length before any of the body is read.
        declared = request.headers.get("content-length", "")
        if not declared.isdigit():
            return JSONResponse({"error": "refused", "reason": "the upload must declare its length"}, status_code=411)
        if int(declared) > limits.max_bytes + MULTIPART_OVERHEAD:
            return JSONResponse({"error": "refused", "reason": "the upload is too large"}, status_code=413)
        form = await request.form(max_files=1, max_fields=4)
        upload = form.get("invoice")
        if upload is None or isinstance(upload, str):
            return JSONResponse({"error": "refused", "reason": "no invoice file"}, status_code=400)
        data = await upload.read(limits.max_bytes + 1)
        try:
            pages = await asyncio.to_thread(validate_upload, data, limits)
        except UploadRefusedError as refusal:
            return JSONResponse({"error": "refused", "reason": str(refusal)}, status_code=422)
        return unavailable(f"the upload passed its limits ({pages} pages); parsing and the case store {WAITS_FOR_M2}")

    async def resume(request: Request) -> JSONResponse:
        return unavailable(f"the case graph's store {WAITS_FOR_M2}")

    async def tick(request: Request) -> JSONResponse:
        return JSONResponse(
            {"service": "desk", "items": [], "note": f"no background items; the case store {WAITS_FOR_M2}"}
        )

    routes = [
        *shared_routes(runtime),
        Route("/", require_user(runtime, queue), methods=["GET"]),
        Route("/cases/{case_id}", require_user(runtime, case_page), methods=["GET"]),
        Route("/cases/{case_id}/trace.json", require_user(runtime, case_trace), methods=["GET"]),
        Route("/intake", require_user(runtime, intake), methods=["POST"]),
        Route("/internal/resume", internal_edge(runtime, "resume", resume), methods=["POST"]),
        Route("/internal/tick", internal_edge(runtime, "tick", tick), methods=["POST"]),
    ]
    middleware = []
    if config.session_secret is not None:
        middleware.append(
            Middleware(
                SessionMiddleware,
                secret_key=config.session_secret.reveal(),
                session_cookie="desk_session",
                same_site="lax",
                https_only=config.cookie_secure,
            )
        )
    app = Starlette(routes=routes, middleware=middleware)
    app.state.runtime = runtime
    app.state.model_factory = factory
    return app


def _case_id(request: Request) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(request.path_params["case_id"]))
    except ValueError:
        return None
