"""The gate web service (M3 skeleton): health, status, controller sign-in, the approval inbox shell and
the scheduler's tick. Nothing here calls a model."""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.sessions import SessionMiddleware
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse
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
from servicekit.health import OK, degraded
from servicekit.identity import EdgeCredentials, form_token_matches
from servicekit.pg import Database, PostgresTraceSink, PostgresUserDirectory
from servicekit.redaction import Redactor
from servicekit.trace import TraceSink, TraceWriter
from servicekit.trace_schema import ServiceName
from servicekit.web import (
    ServiceRuntime,
    UserDirectory,
    internal_edge,
    read_form,
    read_pairs,
    render,
    require_user,
    shared_routes,
    signed_in_user,
    template_environment,
)

from .store import DecisionRefusedError, GateStore, NotPendingError

TEMPLATES = Path(__file__).resolve().parent / "templates"
DEPENDENCIES = frozenset({"database", "desk", "trace", "secret:session", "secret:edge", "secret:database"})
WAITS_FOR_M2 = "waits for the ledger schema of M2"


@dataclass
class GatePorts:
    trace_sink: TraceSink | None = None
    users: UserDirectory | None = None
    store: GateStore | None = None


def database_ports(database: Database) -> GatePorts:
    return GatePorts(
        trace_sink=PostgresTraceSink(database),
        users=PostgresUserDirectory(database, "approvals.controller_users"),
        store=GateStore(database),
    )


RESUME_TIMEOUT_SECONDS = 120.0


def deliver(
    store: GateStore, desk_url: str | None, credentials: EdgeCredentials | None, rows: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Sends each outbox row's resume to desk (seam step 3); a failure leaves the row for the next tick."""
    import httpx

    outcomes: list[dict[str, Any]] = []
    for row in rows:
        delivered = False
        detail = "desk is not configured"
        if desk_url is not None and credentials is not None:
            try:
                headers = credentials.headers_for(desk_url)
                answer = httpx.post(
                    f"{desk_url}/internal/resume",
                    json={"request_id": str(row["request_id"])},
                    headers=headers,
                    timeout=RESUME_TIMEOUT_SECONDS,
                )
                delivered = 200 <= answer.status_code < 300
                detail = f"desk answered HTTP {answer.status_code}"
            except Exception as error:
                detail = f"delivery failed: {type(error).__name__}"
        store.mark(row["outbox_id"], delivered)
        outcomes.append({"outbox_id": str(row["outbox_id"]), "delivered": delivered, "detail": detail})
    return outcomes


def create_app(env: Mapping[str, str] | None = None, ports: GatePorts | None = None) -> Starlette:
    env = dict(os.environ if env is None else env)
    config: ServiceConfig = load_config(
        "gate",
        env,
        inbound_edges=("tick",),
        outbound=True,
        peer_variable="A4_DESK_URL",
        known_dependencies=DEPENDENCIES,
    )
    database = Database(config.database) if config.database is not None else None
    if ports is None:
        ports = database_ports(database) if database is not None else GatePorts()
    redactor = Redactor(config.secrets)
    trace = TraceWriter(ports.trace_sink, redactor, service=ServiceName.GATE, build_id=config.build.build_id)
    dependencies = (
        database_dependency(config.database),
        peer_dependency("desk", config.peer_url),
        static_dependency("trace", OK if trace.available else degraded(f"no trace store; {WAITS_FOR_M2}")),
        secret_dependency("secret:session", config.session_secret is not None, "absent or malformed"),
        secret_dependency("secret:edge", edges_configured(config, outbound=True), "absent or malformed"),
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
        if ports.store is None:
            return render(
                runtime,
                request,
                "inbox.html",
                503,
                requests=[],
                payment_run_count=0,
                reason="The approval store is not configured.",
            )
        try:
            individual = await asyncio.to_thread(ports.store.pending, "individual_approval")
            payment_run = await asyncio.to_thread(ports.store.pending, "payment_run")
        except Exception:
            return render(
                runtime,
                request,
                "inbox.html",
                503,
                requests=[],
                payment_run_count=0,
                reason="The approval store is unavailable.",
            )
        return render(
            runtime, request, "inbox.html", requests=individual, payment_run_count=len(payment_run), reason=None
        )

    async def packet_page(request: Request) -> HTMLResponse:
        request_id = _uuid(request.path_params.get("request_id"))
        if ports.store is None or request_id is None:
            return render(runtime, request, "packet.html", 404, packet={}, reason="No such request.")
        try:
            packet = await asyncio.to_thread(ports.store.packet, request_id)
        except Exception:
            return render(runtime, request, "packet.html", 503, packet={}, reason="The approval store is unavailable.")
        if packet is None:
            return render(runtime, request, "packet.html", 404, packet={}, reason="No such request.")
        return render(runtime, request, "packet.html", packet=packet, reason=None)

    async def decide(request: Request) -> HTMLResponse | RedirectResponse:
        request_id = _uuid(request.path_params.get("request_id"))
        form = await read_form(request)
        if not form_token_matches(request.session.get("form_token"), form.get("form_token")):
            return render(runtime, request, "packet.html", 403, packet={}, reason="The form expired; open it again.")
        if ports.store is None or request_id is None:
            return render(runtime, request, "packet.html", 404, packet={}, reason="No such request.")
        raw_amount = form.get("approved_amount_cents", "").strip()
        amount = int(raw_amount) if raw_amount.isdigit() and form.get("outcome") == "approve_lower" else None
        controller = str(signed_in_user(request))
        try:
            decided = await asyncio.to_thread(
                ports.store.decide, request_id, form.get("outcome", ""), controller, amount
            )
        except (NotPendingError, DecisionRefusedError) as refusal:
            return render(runtime, request, "packet.html", 409, packet={}, reason=str(refusal))
        except Exception:
            return render(runtime, request, "packet.html", 503, packet={}, reason="The decision could not be recorded.")
        await asyncio.to_thread(
            deliver,
            ports.store,
            config.peer_url,
            config.credentials,
            [{"outbox_id": decided.outbox_id, "request_id": decided.request_id}],
        )
        return RedirectResponse("/", status_code=303)

    async def payment_run_page(request: Request) -> HTMLResponse:
        if ports.store is None:
            return render(
                runtime, request, "payment_run.html", 503, requests=[], reason="The approval store is not configured."
            )
        try:
            items = await asyncio.to_thread(ports.store.pending, "payment_run")
        except Exception:
            return render(
                runtime, request, "payment_run.html", 503, requests=[], reason="The approval store is unavailable."
            )
        return render(runtime, request, "payment_run.html", requests=items, reason=None)

    async def payment_run(request: Request) -> HTMLResponse | RedirectResponse:
        pairs = await read_pairs(request, 65_536)
        token = next((value for key, value in pairs if key == "form_token"), None)
        if not form_token_matches(request.session.get("form_token"), token):
            return render(
                runtime, request, "payment_run.html", 403, requests=[], reason="The form expired; open it again."
            )
        if ports.store is None:
            return render(
                runtime, request, "payment_run.html", 503, requests=[], reason="The approval store is not configured."
            )
        controller = str(signed_in_user(request))
        rows: list[dict[str, Any]] = []
        for key, value in pairs:
            request_id = _uuid(value) if key == "request_id" else None
            if request_id is None:
                continue
            try:
                decided = await asyncio.to_thread(ports.store.decide, request_id, "approve", controller, None)
            except (NotPendingError, DecisionRefusedError):
                continue
            rows.append({"outbox_id": decided.outbox_id, "request_id": decided.request_id})
        await asyncio.to_thread(deliver, ports.store, config.peer_url, config.credentials, rows)
        return RedirectResponse("/payment-run", status_code=303)

    async def tick(request: Request) -> JSONResponse:
        if ports.store is None:
            return JSONResponse({"service": "gate", "items": [], "note": "the approval store is not configured"})
        try:
            rows = await asyncio.to_thread(ports.store.undelivered)
        except Exception as error:
            return JSONResponse(
                {"service": "gate", "items": [], "note": f"the outbox is unavailable: {type(error).__name__}"}
            )
        items = await asyncio.to_thread(deliver, ports.store, config.peer_url, config.credentials, rows)
        return JSONResponse({"service": "gate", "items": items})

    routes = [
        *shared_routes(runtime),
        Route("/", require_user(runtime, inbox), methods=["GET"]),
        Route("/requests/{request_id}", require_user(runtime, packet_page), methods=["GET"]),
        Route("/requests/{request_id}/decision", require_user(runtime, decide), methods=["POST"]),
        Route("/payment-run", require_user(runtime, payment_run_page), methods=["GET"]),
        Route("/payment-run", require_user(runtime, payment_run), methods=["POST"]),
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


def _uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None
