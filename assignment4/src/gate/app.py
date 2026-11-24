"""The gate web service (M3 skeleton): health, status, controller sign-in, the approval inbox shell and
the scheduler's tick. Nothing here calls a model."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.sessions import SessionMiddleware
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse
from starlette.routing import Route

from servicekit.config import (
    ServiceConfig,
    database_dependency,
    load_config,
    peer_dependency,
    secret_dependency,
    static_dependency,
)
from servicekit.health import OK, degraded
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
)

TEMPLATES = Path(__file__).resolve().parent / "templates"
DEPENDENCIES = frozenset({"database", "desk", "trace", "secret:session", "secret:edge", "secret:database"})
WAITS_FOR_M2 = "waits for the ledger schema of M2"


@dataclass
class GatePorts:
    trace_sink: TraceSink | None = None
    users: UserDirectory | None = None


def create_app(env: Mapping[str, str] | None = None, ports: GatePorts | None = None) -> Starlette:
    env = dict(os.environ if env is None else env)
    ports = ports or GatePorts()
    config: ServiceConfig = load_config(
        "gate",
        env,
        inbound_edges=("tick",),
        outbound=True,
        peer_variable="A4_DESK_URL",
        known_dependencies=DEPENDENCIES,
    )
    redactor = Redactor(config.secrets)
    trace = TraceWriter(ports.trace_sink, redactor, service=ServiceName.GATE, build_id=config.build.build_id)
    edge_ok = (
        bool(config.verifiers)
        and config.credentials is not None
        and not any(
            "A4_EDGE_SECRET" in p or "A4_ALLOWED_CALLERS" in p or "A4_SELF_URL" in p or "A4_IDENTITY_MODE" in p
            for p in config.problem_list
        )
    )
    dependencies = (
        database_dependency(config.database),
        peer_dependency("desk", config.peer_url),
        static_dependency("trace", OK if trace.available else degraded(f"no trace store; {WAITS_FOR_M2}")),
        secret_dependency("secret:session", config.session_secret is not None, "absent or malformed"),
        secret_dependency("secret:edge", edge_ok, "absent or malformed"),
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

    async def inbox(request: Request) -> HTMLResponse:
        return render(runtime, request, "inbox.html", reason=f"The approval requests {WAITS_FOR_M2} (forms in M6).")

    async def tick(request: Request) -> JSONResponse:
        return JSONResponse({"service": "gate", "items": [], "note": f"no outbox rows; the outbox {WAITS_FOR_M2}"})

    routes = [
        *shared_routes(runtime),
        Route("/", require_user(runtime, inbox), methods=["GET"]),
        Route("/internal/tick", internal_edge(runtime, "tick", tick), methods=["POST"]),
    ]
    middleware = []
    if config.session_secret is not None:
        middleware.append(
            Middleware(
                SessionMiddleware,
                secret_key=config.session_secret.reveal(),
                session_cookie="gate_session",
                same_site="lax",
                https_only=config.cookie_secure,
            )
        )
    app = Starlette(routes=routes, middleware=middleware)
    app.state.runtime = runtime
    return app
