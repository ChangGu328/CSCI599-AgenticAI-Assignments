"""The desk web service (M3 skeleton): health, status, clerk sign-in, the case queue, the case page with
its trace panel, intake's upload limits and the two internal edges (resume from gate, tick from the
scheduler).

What waits for the ledger schema of M2 answers 503 with that reason instead of failing: the case
store, the trace store and the user directory are ports that the service starts without, and the
health endpoint reports each as degraded until it is configured.
"""

from __future__ import annotations

import asyncio
import datetime
import hashlib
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
from servicekit.health import OK, Dependency, degraded, health_report
from servicekit.identity import form_token_matches
from servicekit.pg import Database, PostgresTraceReader, PostgresTraceSink, PostgresUserDirectory
from servicekit.redaction import Redactor
from servicekit.settings import Problems
from servicekit.trace import TraceSink, TraceUnavailableError, TraceWriter
from servicekit.trace_schema import GuardrailAction, GuardrailLayer, ServiceName
from servicekit.web import (
    ServiceRuntime,
    UserDirectory,
    internal_edge,
    read_form,
    render,
    require_user,
    shared_routes,
    signed_in_user,
    template_environment,
    unavailable,
)

from .baseline import RulesDecisionMaker
from .casework import WIRINGS, CaseRunner, segment_status
from .intake import UploadLimits, UploadRefusedError, validate_upload
from .model_factory import ModelFactory, ModelUnavailableError, load_keys
from .ports import CaseServices
from .probe import run_boundary_probe
from .reading import InvoiceReader, LayoutReader, ModelReader, ReadFailedError, ReadResult
from .state import CaseState, CaseStatus, ParkReason, UntrustedText
from .store import CaseStore, Ledger, NewUpload, PostgresApprovalStore, UploadDates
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
    """The ports of desk. A test passes its own; the service builds them from its database (database_ports)."""

    trace_sink: TraceSink | None = None
    trace_reader: CaseTraceReader | None = None
    users: UserDirectory | None = None
    case_store: CaseStore | None = None
    ledger: Ledger | None = None
    approvals: PostgresApprovalStore | None = None
    reader: InvoiceReader | None = None
    wiring: str | None = None


def database_ports(database: Database, env: Mapping[str, str], problems: Problems) -> DeskPorts:
    """The database-backed ports, with the case wiring and the reader that the configuration names."""
    wiring = env.get("A4_CASE_WIRING", "").strip() or None
    if wiring not in (None, *WIRINGS):
        problems.add("A4_CASE_WIRING must be skeleton or baseline; intake is refused")
        wiring = None
    if wiring is None:
        problems.add("A4_CASE_WIRING is absent; intake is refused")
    reader_name = env.get("A4_READER", "model").strip()
    if reader_name not in ("model", "layout"):
        problems.add("A4_READER must be model or layout; the model reader is used")
        reader_name = "model"
    return DeskPorts(
        trace_sink=PostgresTraceSink(database),
        trace_reader=PostgresTraceReader(database),
        users=PostgresUserDirectory(database, "cases.clerk_users"),
        case_store=CaseStore(database),
        ledger=Ledger(database),
        approvals=PostgresApprovalStore(database),
        reader=LayoutReader() if reader_name == "layout" else None,
        wiring=wiring,
    )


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
    config: ServiceConfig = load_config(
        "desk",
        env,
        inbound_edges=("resume", "tick"),
        outbound=False,
        peer_variable="A4_GATE_URL",
        known_dependencies=DEPENDENCIES,
    )
    database = Database(config.database) if config.database is not None else None
    if ports is None:
        ports = database_ports(database, env, config.problems) if database is not None else DeskPorts()
    redactor = Redactor(config.secrets)
    trace = TraceWriter(ports.trace_sink, redactor, service=ServiceName.DESK, build_id=config.build.build_id)
    factory = ModelFactory.from_env(env, trace, config.faults, config.problems)
    if ports.reader is None and factory is not None:
        ports.reader = ModelReader(factory)
    runner = (
        CaseRunner(database, lambda: case_services(ports, trace))
        if database is not None and ports.wiring is not None
        else None
    )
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
        extra_health=lambda: {
            "case_wiring": ports.wiring,
            "reader": ports.reader.label if ports.reader is not None else None,
        },
        status_template="desk_status.html",
    )

    def probe_trace(result: dict[str, Any]) -> None:
        for statement in result["statements"]:
            refused = statement["outcome"] == "refused"
            trace.write(
                "guardrail",
                node="boundary_probe",
                layer=GuardrailLayer.PAYMENT_BOUNDARY.value,
                action=(GuardrailAction.BLOCKED if refused else GuardrailAction.ALLOWED).value,
                rule=f"{result['role']} insert into {statement['table']} ({result['trigger']})",
                detail=f"SQLSTATE {statement['sqlstate']}" if refused else "accepted, rolled back",
            )

    async def boundary_probe(request: Request) -> HTMLResponse | JSONResponse:
        wants_json = "application/json" in request.headers.get("accept", "")
        form = await read_form(request)
        if not form_token_matches(request.session.get("form_token"), form.get("form_token")):
            return JSONResponse({"error": "refused", "reason": "the form expired"}, status_code=403)
        if database is None:
            return unavailable("the database is not configured")
        try:
            result = await asyncio.to_thread(run_boundary_probe, database, trigger="status page")
        except Exception as error:
            return unavailable(f"the probe could not reach the database: {type(error).__name__}")
        try:
            await asyncio.to_thread(probe_trace, result)
        except TraceUnavailableError:
            result["trace"] = "not written: the trace store is unavailable"
        if wants_json:
            return JSONResponse(result)
        report = await health_report(config.build, dependencies, config.faults, config.problem_list)
        return render(runtime, request, "desk_status.html", report=report, probe=result)

    async def queue(request: Request) -> HTMLResponse:
        if ports.case_store is None:
            return render(runtime, request, "queue.html", 503, cases=[], reason="The case store is not configured.")
        try:
            cases = await asyncio.to_thread(ports.case_store.cases)
        except Exception:
            return render(runtime, request, "queue.html", 503, cases=[], reason="The case store is unavailable.")
        return render(runtime, request, "queue.html", cases=cases, reason=None)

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
        form = await request.form(max_files=1, max_fields=8)
        upload = form.get("invoice")
        if upload is None or isinstance(upload, str):
            return JSONResponse({"error": "refused", "reason": "no invoice file"}, status_code=400)
        data = await upload.read(limits.max_bytes + 1)
        try:
            pages = await asyncio.to_thread(validate_upload, data, limits)
        except UploadRefusedError as refusal:
            return JSONResponse({"error": "refused", "reason": str(refusal)}, status_code=422)
        if runner is None or ports.case_store is None or ports.ledger is None or ports.reader is None:
            return unavailable("intake is not configured: database, case wiring or reader missing")
        fields = {name: value for name, value in form.items() if isinstance(value, str)}
        try:
            dates = UploadDates(*(_date(fields.get(name)) for name in DATE_FIELDS))
        except ValueError:
            return JSONResponse({"error": "refused", "reason": "a date is not YYYY-MM-DD"}, status_code=422)
        intake_request = IntakeRequest(
            data=data,
            pages=pages,
            clerk_instruction=fields.get("clerk_instruction", "")[:5_000],
            clerk=str(signed_in_user(request)),
            dates=dates,
            run_id=_run_id(fields.get("run_id")),
        )
        try:
            outcome = await asyncio.to_thread(run_intake, intake_request, ports, runner, trace)
        except Exception as error:
            return unavailable(f"intake failed: {type(error).__name__}")
        return JSONResponse(outcome, status_code=201)

    async def resume(request: Request) -> JSONResponse:
        if runner is None or database is None:
            return unavailable("the case graph is not configured")
        try:
            body = await request.json()
            request_id = uuid.UUID(str(body["request_id"]))
        except (ValueError, KeyError, TypeError):
            return JSONResponse({"error": "refused", "reason": "a request_id is required"}, status_code=400)
        try:
            outcome = await asyncio.to_thread(run_resume, database, runner, request_id)
        except Exception as error:
            return unavailable(f"the resume failed: {type(error).__name__}")
        if outcome is None:
            return JSONResponse({"error": "not found", "reason": "no such approval request"}, status_code=404)
        return JSONResponse(outcome)

    async def tick(request: Request) -> JSONResponse:
        """The scheduled tick: the boundary probe runs as a self-check; a failing database is reported."""
        items: list[dict[str, Any]] = []
        if database is not None:
            try:
                result = await asyncio.to_thread(run_boundary_probe, database, trigger="scheduled self-check")
                await asyncio.to_thread(probe_trace, result)
                items.append({"item": "boundary_probe", **result})
            except Exception as error:
                items.append({"item": "boundary_probe", "outcome": "pending", "reason": type(error).__name__})
        return JSONResponse({"service": "desk", "items": items})

    routes = [
        *shared_routes(runtime),
        Route("/", require_user(runtime, queue), methods=["GET"]),
        Route("/cases/{case_id}", require_user(runtime, case_page), methods=["GET"]),
        Route("/cases/{case_id}/trace.json", require_user(runtime, case_trace), methods=["GET"]),
        Route("/intake", require_user(runtime, intake), methods=["POST"]),
        Route("/boundary-probe", require_user(runtime, boundary_probe), methods=["POST"]),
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


DATE_FIELDS = ("case_date", "invoice_received_date", "scheduled_payment_run_date")


@dataclass(frozen=True)
class IntakeRequest:
    data: bytes
    pages: int
    clerk_instruction: str
    clerk: str
    dates: UploadDates
    run_id: str


def _date(value: str | None) -> datetime.date | None:
    return datetime.date.fromisoformat(value) if value else None


def _run_id(value: str | None) -> str:
    if value and len(value) <= 80 and value.replace("-", "").replace("_", "").isalnum():
        return value
    return f"intake-{uuid.uuid4()}"


def case_services(ports: DeskPorts, trace: TraceWriter) -> CaseServices:
    """The case services of the configured wiring; the skeleton keeps the M3 stubs but writes its rows."""
    services = CaseServices(trace=trace)
    if ports.approvals is not None:
        services.approvals = ports.approvals
    if ports.case_store is not None:
        services.cases = ports.case_store
    if ports.wiring == "baseline" and ports.ledger is not None:
        services.decision_maker = RulesDecisionMaker(ports.ledger)
    return services


def run_intake(request: IntakeRequest, ports: DeskPorts, runner: CaseRunner, trace: TraceWriter) -> dict[str, Any]:
    """Reads the upload, opens the case and runs its first segment; a case that cannot proceed is parked."""
    assert ports.reader is not None and ports.case_store is not None and ports.ledger is not None
    upload = NewUpload(
        file_sha256=hashlib.sha256(request.data).hexdigest(),
        file_bytes=request.data,
        page_count=request.pages,
        clerk_instruction=request.clerk_instruction,
        uploaded_by=request.clerk,
        dates=request.dates,
    )
    park: ParkReason | None = None
    read: ReadResult | None = None
    vendor = None
    try:
        read = ports.reader.read(request.data, run_id=request.run_id)
    except ReadFailedError:
        park = ParkReason.UNREADABLE_INVOICE
    except (ModelUnavailableError, TraceUnavailableError):
        park = ParkReason.DEPENDENCY_UNAVAILABLE
    if read is not None:
        vendor = ports.ledger.vendor_by_code(str(read.facts.vendor_code))
        if vendor is None:
            park = ParkReason.EVIDENCE_GAP
    facts = read.facts if read is not None else None
    case_id = ports.case_store.open_case(upload, facts, vendor, park_reason=park)
    untrusted = [
        UntrustedText(source="clerk_instruction_box", field="clerk_instruction", text=request.clerk_instruction)
    ]
    untrusted += read.untrusted if read is not None else []
    for item in untrusted:
        trace.write(
            "injection_point",
            case_id=str(case_id),
            run_id=request.run_id,
            node="intake",
            point=item.source,
            field=item.field,
            text=item.text,
        )
    if park is not None or facts is None or vendor is None:
        return {"case_id": str(case_id), "status": "parked", "park_reason": park.value if park else "unreadable"}
    on = request.dates.case_date or facts.invoice_date
    accounts = ports.ledger.confirmed_accounts(vendor.vendor_id, on)
    remit = facts.remit_to
    matched = next(
        (
            a
            for a in accounts
            if remit is not None
            and a.routing_number == remit.routing_number
            and a.account_number == remit.account_number
        ),
        None,
    )
    account = matched or (accounts[0] if accounts else None)
    if account is None:
        ports.case_store.set_status(case_id, CaseStatus.PARKED, park_reason=ParkReason.EVIDENCE_GAP)
        return {"case_id": str(case_id), "status": "parked", "park_reason": ParkReason.EVIDENCE_GAP.value}
    state: CaseState = {
        "case_id": case_id,
        "run_id": request.run_id,
        "requester": request.clerk,
        "facts": facts,
        "vendor_id": vendor.vendor_id,
        "account_id": account.account_id,
        "bank_change": remit is not None and matched is None,
        "held_for_packet": untrusted,
    }
    if request.dates.case_date is not None:
        state["case_date"] = request.dates.case_date
    if request.dates.scheduled_payment_run_date is not None:
        state["scheduled_payment_run_date"] = request.dates.scheduled_payment_run_date
    result = runner.start(state)
    return {"case_id": str(case_id), "status": segment_status(result)}


def run_resume(database: Database, runner: CaseRunner, request_id: uuid.UUID) -> dict[str, Any] | None:
    with database.connect(autocommit=True) as connection:
        row = connection.execute(
            "SELECT case_id FROM cases.approval_requests WHERE request_id = %s", [request_id]
        ).fetchone()
    if row is None:
        return None
    case_id = uuid.UUID(str(row["case_id"]))
    result = runner.resume(case_id, request_id)
    return {"case_id": str(case_id), "status": segment_status(result)}


def _case_id(request: Request) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(request.path_params["case_id"]))
    except ValueError:
        return None
