"""The gate web service (M3 skeleton): health, status, controller sign-in, the approval inbox shell and
the scheduler's tick. Nothing here calls a model.

Failure handling (plan Section 5; checks T-GATE-37 to T-GATE-39). A request that needs the database while
it fails gets 503 with a reason, never 500. A decision is recorded in one transaction and its resume is then
sent to desk under a short timeout (RESUME_TIMEOUT_SECONDS); a delivery that fails or times out leaves the
outbox row for the tick, which sends rows only while its budget (TICK_BUDGET_SECONDS, below the tick
driver's deadline) lasts and leaves the rest for the next tick.
"""

from __future__ import annotations

import asyncio
import functools
import os
import threading
import time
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
    trace_status,
)
from servicekit.identity import EdgeCredentials, form_token_matches
from servicekit.ingress import ingress_middleware
from servicekit.pg import Database, PostgresTraceSink, PostgresUserDirectory
from servicekit.redaction import Redactor
from servicekit.trace import TraceSink, TraceUnavailableError, TraceWriter
from servicekit.trace_schema import GuardrailAction, GuardrailLayer, ServiceName
from servicekit.web import (
    ServiceRuntime,
    UserDirectory,
    finish_or_drain,
    internal_edge,
    read_form,
    read_pairs,
    render,
    require_user,
    shared_routes,
    signed_in_user,
    template_environment,
)

from .caps import DailyCaps
from .memory.pages import MemoryPages, memory_routes
from .store import LOWER_RULE, MEMORY_RULE, Decided, DecisionRefusedError, GateStore, NotPendingError

TEMPLATES = Path(__file__).resolve().parent / "templates"
DEPENDENCIES = frozenset({"database", "desk", "trace", "secret:session", "secret:edge", "secret:database"})

# The table privileges of gate_rw that the payment boundary and memory writes read through (check T-SAFE-19): the
# database probe of the health endpoint names each one that is revoked or gone. The request and its payee account,
# the day's payments of the caps, the decision, payment and outbox rows, the packet's memory proposals and the trusted
# rows they become, the ingress counters and the trace.
GUARDRAIL_TABLES: tuple[tuple[str, str], ...] = (
    ("cases.approval_requests", "SELECT"),
    ("cases.memory_proposals", "SELECT"),
    ("erp.vendor_bank_accounts", "SELECT"),
    ("erp.payments", "SELECT"),
    ("erp.payments", "INSERT"),
    ("approvals.decisions", "INSERT"),
    ("approvals.outbox", "INSERT"),
    ("memory.vendor_facts", "INSERT"),
    ("memory.precedents", "INSERT"),
    ("memory.preferences", "INSERT"),
    ("telemetry.ingress_requests", "INSERT"),
    ("telemetry.ingress_requests", "SELECT"),
    ("telemetry.guardrail_events", "INSERT"),
    ("telemetry.trace_events", "INSERT"),
)  # What a rendered packet is read from: gate's own reads by request id, never the interrupt payload or desk.
RENDERED_FROM = (
    "cases.approval_requests",
    "cases.cases",
    "cases.case_exceptions",
    "cases.invoice_uploads",
    "erp.vendors",
    "erp.bank_account_change_records",
    "cases.memory_proposals",
    "memory.unverified_claims",
    "memory.preferences",
    "memory.precedents",
    "telemetry.tool_calls",
)
# The free texts a packet shows only under the label of untrusted text, escaped (plan Section 6).
UNTRUSTED_FIELDS = ("clerk_instruction", "cover_note")


@dataclass
class GatePorts:
    trace_sink: TraceSink | None = None
    users: UserDirectory | None = None
    store: GateStore | None = None
    memory: MemoryPages | None = None


def database_ports(database: Database, revision: str = "unset", caps: DailyCaps | None = None) -> GatePorts:
    return GatePorts(
        trace_sink=PostgresTraceSink(database),
        users=PostgresUserDirectory(database, "approvals.controller_users"),
        store=GateStore(database, revision, caps),
        memory=MemoryPages(database, revision),
    )


def refusal_layer(rule: str) -> GuardrailLayer:
    """The guardrail layer whose rule refused a decision: a memory change desk's rules could not propose is the memory
    writes layer's (M8); every other refusal of the decision transaction is the payment boundary's."""
    return GuardrailLayer.MEMORY_WRITES if rule == MEMORY_RULE else GuardrailLayer.PAYMENT_BOUNDARY


# The longest one resume delivery may take (connect 2 s, send 2 s, wait 5 s for desk's answer, 1 s for a
# connection): desk resumes a case in well under a second, and a resume that times out is sent again by
# the tick, which desk answers as already applied.
RESUME_TIMEOUT_SECONDS = 10.0
RESUME_TIMEOUT = {"connect": 2.0, "write": 2.0, "read": 5.0, "pool": 1.0}
# The tick sends rows only while this budget lasts, below the 30 s deadline of the tick driver
# (deploy/tick.py) and of the scheduler; a row that could not finish inside it waits for the next tick.
TICK_BUDGET_SECONDS = 20.0


def post_within(url: str, body: dict[str, Any], headers: Mapping[str, str]) -> Any:
    """POSTs under the per-phase timeouts and, since a peer that answers slowly byte by byte would pass them,
    under a wall-clock bound too: the request runs in a daemon thread and the caller stops waiting at
    RESUME_TIMEOUT_SECONDS. A request given up on may still reach desk later, which answers a resume it already
    applied as applied; the outbox row stays undelivered and the tick sends it again."""
    import httpx

    outcome: dict[str, Any] = {}

    def send() -> None:
        try:
            outcome["answer"] = httpx.post(
                url, json=body, headers=dict(headers), timeout=httpx.Timeout(**RESUME_TIMEOUT)
            )
        except Exception as error:
            outcome["error"] = error

    worker = threading.Thread(target=send, daemon=True)
    worker.start()
    worker.join(RESUME_TIMEOUT_SECONDS)
    if worker.is_alive():
        raise TimeoutError(f"desk gave no whole answer within {RESUME_TIMEOUT_SECONDS:g} s")
    if "error" in outcome:
        raise outcome["error"]
    return outcome["answer"]


def deliver(
    store: GateStore,
    desk_url: str | None,
    credentials: EdgeCredentials | None,
    rows: list[dict[str, Any]],
    budget: float | None = None,
) -> list[dict[str, Any]]:
    """Sends each outbox row's resume to desk (seam step 3); a failure leaves the row for the next tick, and
    with a budget a row is started only when it can finish inside it."""

    started = time.monotonic()
    outcomes: list[dict[str, Any]] = []
    for row in rows:
        if budget is not None and time.monotonic() - started + RESUME_TIMEOUT_SECONDS > budget:
            detail = "left for the next tick: the tick's budget is spent"
            outcomes.append({"outbox_id": str(row["outbox_id"]), "delivered": False, "detail": detail})
            continue
        delivered = False
        detail = "desk is not configured"
        if desk_url is not None and credentials is not None:
            try:
                headers = credentials.headers_for(desk_url)
                answer = post_within(f"{desk_url}/internal/resume", {"request_id": str(row["request_id"])}, headers)
                delivered = 200 <= answer.status_code < 300
                detail = f"desk answered HTTP {answer.status_code}"
            except Exception as error:
                detail = f"delivery failed: {type(error).__name__}"
        try:
            store.mark(row["outbox_id"], delivered)
        except Exception as error:  # the row keeps its state and is sent again by the next tick
            detail += f"; the attempt was not recorded ({type(error).__name__})"
            delivered = False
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
    # The daily payment caps, within their code ranges; a clamp is a configuration problem on the health endpoint.
    caps = DailyCaps.from_env(env, config.problems)
    if ports is None:
        revision = config.build.revision or config.build.build_id
        ports = database_ports(database, revision, caps) if database is not None else GatePorts()
    redactor = Redactor(config.secrets)
    trace = TraceWriter(ports.trace_sink, redactor, service=ServiceName.GATE, build_id=config.build.build_id)
    dependencies = (
        database_dependency(config.database, config.database_reason, GUARDRAIL_TABLES),
        peer_dependency("desk", config.peer_url),
        static_dependency("trace", trace_status(trace.available, config.database_reason)),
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

    def trace_render(packet: dict[str, Any]) -> None:
        """Records that gate rendered a packet, from which rows and with which untrusted texts under their label; a
        trace that cannot be written does not stop the page, which only reads."""
        try:
            trace.write(
                "tool_call",
                case_id=str(packet["case_id"]),
                node="packet_render",
                tool="packet_render",
                allowed=True,
                arguments={"request_id": str(packet["request_id"])},
                result={
                    "status": packet.get("status"),
                    "packet_hash": packet.get("packet_hash"),
                    "rendered_from": RENDERED_FROM,
                    "untrusted_fields": [name for name in UNTRUSTED_FIELDS if packet.get(name)],
                },
            )
        except TraceUnavailableError:
            return

    def refusal_trace(request_id: uuid.UUID | None, rule: str, detail: str, case_id: uuid.UUID | None = None) -> None:
        """A decision a guardrail refused, as a guardrail event of the layer of its rule, with the case when gate read
        it; nothing else was written."""
        try:
            trace.write(
                "guardrail",
                case_id=str(case_id) if case_id is not None else None,
                node="decision",
                layer=refusal_layer(rule).value,
                action=GuardrailAction.BLOCKED.value,
                rule=rule,
                field="request_id",
                detail=f"request {request_id}: {detail}",
            )
        except TraceUnavailableError:
            return

    def decision_trace(decided: Decided) -> None:
        """A recorded decision, as a tool call of gate's decision transaction."""
        try:
            trace.write(
                "tool_call",
                case_id=str(decided.case_id) if decided.case_id is not None else None,
                node="decision",
                tool="record_decision",
                allowed=True,
                arguments={"request_id": str(decided.request_id), "outcome": decided.outcome},
                result={
                    "decision_id": str(decided.decision_id),
                    "payment_id": str(decided.payment_id) if decided.payment_id is not None else None,
                    "outbox_id": str(decided.outbox_id),
                },
            )
        except TraceUnavailableError:
            return

    async def send_resumes(rows: list[dict[str, Any]]) -> None:
        """Sends the resumes of decisions just recorded; whatever fails waits in the outbox for the tick, and
        the decision's answer never waits on it past the drain grace."""
        if not rows or ports.store is None:
            return
        store = ports.store
        try:
            await finish_or_drain(runtime.draining, lambda: deliver(store, config.peer_url, config.credentials, rows))
        except Exception:  # the decision is recorded; its outbox row is sent again by the tick
            return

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
        if ports.memory is not None:
            # M8: the signed-in controller's inbox_order setting, a typed preference from the settings form.
            individual = await asyncio.to_thread(ports.memory.ordered, str(signed_in_user(request)), individual)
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
        precedents: list[dict[str, Any]] = []
        if ports.memory is not None:
            precedents = await asyncio.to_thread(ports.memory.packet_precedents, str(signed_in_user(request)), packet)
        await asyncio.to_thread(trace_render, packet)
        return render(runtime, request, "packet.html", packet=packet, reason=None, precedents=precedents)

    async def decide(request: Request) -> HTMLResponse | RedirectResponse:
        request_id = _uuid(request.path_params.get("request_id"))
        form = await read_form(request)
        if not form_token_matches(request.session.get("form_token"), form.get("form_token")):
            return render(runtime, request, "packet.html", 403, packet={}, reason="The form expired; open it again.")
        if ports.store is None or request_id is None:
            return render(runtime, request, "packet.html", 404, packet={}, reason="No such request.")
        outcome = form.get("outcome", "")
        raw_amount = form.get("approved_amount_cents", "").strip()
        amount = None
        if outcome == "approve_lower":
            if not (raw_amount.isascii() and raw_amount.isdigit()) or len(raw_amount) > 15:
                await asyncio.to_thread(refusal_trace, request_id, LOWER_RULE, "the lower amount is not whole cents")
                return render(
                    runtime, request, "packet.html", 409, packet={}, reason="Enter the lower amount in cents."
                )
            amount = int(raw_amount)
        controller = str(signed_in_user(request))
        store = ports.store
        try:
            decided = await asyncio.to_thread(
                lambda: store.decide(
                    request_id,
                    outcome,
                    controller,
                    amount,
                    packet_hash=form.get("packet_hash"),
                    evidence=form.get("evidence_need") if outcome == "more_evidence" else None,
                )
            )
        except NotPendingError as refusal:
            return render(runtime, request, "packet.html", 409, packet={}, reason=str(refusal))
        except DecisionRefusedError as refusal:
            await asyncio.to_thread(refusal_trace, request_id, refusal.rule, str(refusal), refusal.case_id)
            return render(runtime, request, "packet.html", 409, packet={}, reason=str(refusal), rule=refusal.rule)
        except Exception as error:
            reason = f"The decision could not be recorded: the approval store is unavailable ({type(error).__name__})."
            return render(runtime, request, "packet.html", 503, packet={}, reason=reason)
        await asyncio.to_thread(decision_trace, decided)
        await send_resumes([{"outbox_id": decided.outbox_id, "request_id": decided.request_id}])
        return RedirectResponse("/", status_code=303)

    async def plan_version_page(request: Request) -> HTMLResponse:
        request_id = _uuid(request.path_params.get("request_id"))
        raw = str(request.path_params.get("version", ""))
        version = int(raw) if raw.isascii() and raw.isdigit() and len(raw) < 4 else None
        if ports.store is None or request_id is None or version is None:
            return render(
                runtime, request, "plan_version.html", 404, version={}, request_id=None, reason="No such plan version."
            )
        store = ports.store
        try:
            found = await asyncio.to_thread(lambda: store.plan_version(request_id, version))
        except Exception:
            return render(
                runtime,
                request,
                "plan_version.html",
                503,
                version={},
                request_id=None,
                reason="The approval store is unavailable.",
            )
        if found is None:
            return render(
                runtime, request, "plan_version.html", 404, version={}, request_id=None, reason="No such plan version."
            )
        return render(runtime, request, "plan_version.html", version=found, request_id=request_id, reason=None)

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
        store = ports.store
        rows: list[dict[str, Any]] = []
        refused: list[str] = []
        for key, value in pairs:
            ticked, _, digest = value.partition(":") if key == "request_id" else ("", "", "")
            request_id = _uuid(ticked) if key == "request_id" else None
            if request_id is None:
                continue
            try:
                decided = await asyncio.to_thread(
                    functools.partial(store.decide, request_id, "approve", controller, packet_hash=digest)
                )
            except NotPendingError:
                continue
            except DecisionRefusedError as refusal:
                await asyncio.to_thread(refusal_trace, request_id, refusal.rule, str(refusal), refusal.case_id)
                refused.append(refusal.rule)
                continue
            except Exception as error:
                await send_resumes(rows)
                reason = (
                    f"The payment run stopped: the approval store is unavailable ({type(error).__name__});"
                    f" {len(rows)} request(s) were approved before it stopped."
                )
                return render(runtime, request, "payment_run.html", 503, requests=[], reason=reason)
            await asyncio.to_thread(decision_trace, decided)
            rows.append({"outbox_id": decided.outbox_id, "request_id": decided.request_id})
        await send_resumes(rows)
        if refused:
            try:
                items = await asyncio.to_thread(store.pending, "payment_run")
            except Exception:
                items = []
            reason = (
                f"{len(rows)} request(s) were approved; {len(refused)} were refused and stay pending"
                f" ({', '.join(sorted(set(refused)))}): open the packet to reject it or ask for more evidence."
            )
            return render(runtime, request, "payment_run.html", 409, requests=items, reason=reason)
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
        store = ports.store
        waited = await finish_or_drain(
            runtime.draining,
            lambda: deliver(store, config.peer_url, config.credentials, rows, budget=TICK_BUDGET_SECONDS),
        )
        if not waited.finished:
            note = "gate is shutting down; every undelivered row waits for the next tick"
            return JSONResponse({"service": "gate", "items": [], "note": note})
        return JSONResponse({"service": "gate", "items": waited.value})

    routes = [
        *shared_routes(runtime),
        Route("/", require_user(runtime, inbox), methods=["GET"]),
        Route("/requests/{request_id}", require_user(runtime, packet_page), methods=["GET"]),
        Route("/requests/{request_id}/decision", require_user(runtime, decide), methods=["POST"]),
        Route("/requests/{request_id}/plans/{version}", require_user(runtime, plan_version_page), methods=["GET"]),
        Route("/payment-run", require_user(runtime, payment_run_page), methods=["GET"]),
        Route("/payment-run", require_user(runtime, payment_run), methods=["POST"]),
        Route("/internal/tick", internal_edge(runtime, "tick", tick), methods=["POST"]),
        *memory_routes(runtime, lambda: ports.memory),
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
    app = Starlette(routes=routes, middleware=ingress_middleware(runtime, env, database, middleware))
    app.state.runtime = runtime
    return app


def _uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None
