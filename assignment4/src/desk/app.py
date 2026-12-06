"""The desk web service (M3 skeleton): health, status, clerk sign-in, the case queue, the case page with
its trace panel, intake's upload limits and the two internal edges (resume from gate, tick from the
scheduler).

A request that needs a dependency that is missing or failing answers 503 with a reason instead of failing:
the case store, the trace store and the user directory are ports that the service can start without, and
the health endpoint reports each as degraded with its cause. The run segments of a case (intake, resume and
the tick's pickups of parked and orphaned cases) are in desk.segments.

Besides the stores, the health endpoint names (check T-GATE-36): counterparty, the A2A vendor agents, as a peer whose
liveness endpoint is read like gate's, whenever desk's wiring contacts vendors; the pinned embedding weights, checked
at start without loading the model (desk.memory.service.LazyPinnedEmbedder.check_files), whenever the process uses
them; a malformed primary model key and a routes file that cannot be read, by name. The packaged schema files are
checked at start, and a broken one is a configuration problem that names it.
"""

from __future__ import annotations

import asyncio
import dataclasses
import datetime
import functools
import os
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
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
    trace_status,
)
from servicekit.health import OK, Dependency, degraded, health_report
from servicekit.identity import form_token_matches
from servicekit.ingress import ingress_middleware
from servicekit.pg import Database, PostgresTraceReader, PostgresTraceSink, PostgresUserDirectory
from servicekit.redaction import Redactor
from servicekit.settings import Problems
from servicekit.trace import TraceSink, TraceUnavailableError, TraceWriter
from servicekit.trace_schema import GuardrailAction, GuardrailLayer, ServiceName, packaged_json_problem
from servicekit.web import (
    ServiceRuntime,
    UserDirectory,
    finish_or_drain,
    internal_edge,
    read_form,
    render,
    require_user,
    shared_routes,
    signed_in_user,
    template_environment,
    unavailable,
)

from .approvals.store import PostgresApprovalStore
from .casework import PRODUCTION_WIRING, CaseRunner, EvaluationWiring, image_wiring, select_wiring
from .evidence import CaseEvidenceReader, PostgresEvidenceReader
from .intake import UploadLimits, UploadRefusedError, validate_upload
from .memory.hits import MemoryHitsReader, PostgresMemoryHits
from .memory.service import LazyPinnedEmbedder
from .model_factory import KEY_VARIABLES, ModelFactory, load_keys, routes_path
from .planning.screen import PlanDetailReader, PostgresPlanDetailReader
from .ports import CaseServices
from .probe import run_boundary_probe
from .reading import InvoiceReader, ModelReader
from .redteam import redteam_routes
from .retrieval.loop import IterativeRetrieval, database_iterative_retrieval
from .retrieval.viewer import CitationViewReader, PostgresCitationViewReader, page_context
from .safety.tool_policy import CaseBudget
from .segments import (
    LOCK_SEED,
    PICKUP_LIMIT,
    TICK_BUDGET_SECONDS,
    CaseBusyError,
    IntakePorts,
    IntakeRequest,
    pick_up,
    run_intake,
    run_resume,
)
from .state import ParkReason
from .store import CaseStore, Ledger, UploadDates
from .tracepanel import CaseTraceReader, panel_columns
from .vendors.capture import FrameRecorder
from .vendors.panel import advance_open_rounds, vendor_routes
from .vendors.wiring import VendorLinkConfig, vendor_contact_builder, vendor_facts_loader

TEMPLATES = Path(__file__).resolve().parent / "templates"
# desk's packaged schema files: the case state schema and the record of the fixed schemas (desk.graph FIXED_FILE).
SCHEMA_FILES = tuple(
    Path(__file__).resolve().parent / "schemas" / name for name in ("case_state.schema.json", "fixed.json")
)
DEPENDENCIES = frozenset(
    {
        "database",
        "model_provider",
        "gate",
        "counterparty",
        "weights",
        "trace",
        "secret:session",
        "secret:edge",
        "secret:database",
    }
)
# The table privileges of desk_rw that desk's guardrail layers read through (check T-SAFE-19): the database probe of
# the health endpoint names each one that is revoked or gone. The trace and the ingress counters; the upload store of
# upload validation; the ledger behind the planner's references and the monotonic rule's baseline; the registry,
# manifest and sections of retrieval authority; the ledger identifiers and thresholds of the outbound filter; the
# unverified claims of memory writes.
GUARDRAIL_TABLES: tuple[tuple[str, str], ...] = (
    ("telemetry.trace_events", "INSERT"),
    ("telemetry.trace_events", "SELECT"),
    ("telemetry.guardrail_events", "INSERT"),
    ("telemetry.tool_calls", "INSERT"),
    ("telemetry.model_calls", "SELECT"),
    ("telemetry.ingress_requests", "INSERT"),
    ("telemetry.ingress_requests", "SELECT"),
    ("cases.invoice_uploads", "INSERT"),
    ("erp.vendors", "SELECT"),
    ("erp.vendor_bank_accounts", "SELECT"),
    ("erp.bank_account_change_records", "SELECT"),
    ("erp.company_settings", "SELECT"),
    ("erp.items", "SELECT"),
    ("erp.vendor_items", "SELECT"),
    ("erp.purchase_orders", "SELECT"),
    ("erp.purchase_order_lines", "SELECT"),
    ("erp.goods_receipts", "SELECT"),
    ("erp.goods_receipt_lines", "SELECT"),
    ("erp.invoices", "SELECT"),
    ("erp.invoice_lines", "SELECT"),
    ("kb.registry", "SELECT"),
    ("kb.documents", "SELECT"),
    ("kb.sections", "SELECT"),
    ("memory.unverified_claims", "INSERT"),
)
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
    models: ModelFactory | None = None
    evidence: CaseEvidenceReader | None = None
    # The test-only wiring of the evaluation image (tests/wiring; desk.casework.select_wiring); None in the
    # production image, which runs the agent wiring whatever its configuration says (check T-SAFE-15).
    test_wiring: EvaluationWiring | None = None
    # M8: the embedder of recall and the section search, loaded on first use.
    embedder: Any = None
    memory_hits: MemoryHitsReader | None = None
    # M5: the iterative retrieval of the fetch-terms step (desk.retrieval.loop); None keeps the one-shot path.
    retrieval: IterativeRetrieval | None = None
    # M5: the citation viewer's reads (desk.retrieval.viewer).
    citations: CitationViewReader | None = None
    # M7: the vendor directory and contact mode (desk.vendors.wiring); read from the environment when absent.
    vendor_link: VendorLinkConfig | None = None
    # M7: the service's redactor, for the captured A2A frames; a bare one when absent.
    redactor: Redactor | None = None
    plans: PlanDetailReader | None = None
    # The per-case budget of the agent (desk.safety.tool_policy), each limit clamped to its range; defaults when absent.
    case_budget: CaseBudget | None = None


def agent_wired(ports: DeskPorts) -> bool:
    """Whether the case services are the agent's: always in the production image, by the test-only wiring otherwise."""
    if ports.test_wiring is not None:
        return ports.test_wiring.agent
    return ports.wiring == PRODUCTION_WIRING


def memory_state(ports: DeskPorts) -> str:
    """What the health endpoint says of long-term memory (M8): a test-only ablation and a run without memory read as
    such."""
    if not agent_wired(ports) or ports.ledger is None:
        return "not wired"
    label = ports.test_wiring.memory_label if ports.test_wiring is not None else None
    return label or "on"


def database_ports(database: Database, env: Mapping[str, str], problems: Problems) -> DeskPorts:
    """The database-backed ports with the agent wiring; in the evaluation image, the test-only wiring that its
    configuration names (desk.casework.select_wiring)."""
    selected = select_wiring(env, problems)
    embedder = LazyPinnedEmbedder()  # one embedding model per process: recall (M8) and the section search (M5)
    return DeskPorts(
        trace_sink=PostgresTraceSink(database),
        trace_reader=PostgresTraceReader(database),
        users=PostgresUserDirectory(database, "cases.clerk_users"),
        case_store=CaseStore(database),
        ledger=Ledger(database),
        approvals=PostgresApprovalStore(database),
        reader=selected.reader if selected is not None else None,
        wiring=selected.name if selected is not None else PRODUCTION_WIRING,
        test_wiring=selected,
        evidence=PostgresEvidenceReader(database),
        embedder=embedder,
        memory_hits=PostgresMemoryHits(database),
        retrieval=database_iterative_retrieval(database, env, problems, loader=embedder.load),
        citations=PostgresCitationViewReader(database),
        plans=PostgresPlanDetailReader(database),
    )


def _model_dependency(factory: ModelFactory | None, routes_file: str = "model_routes.json") -> Dependency:
    async def probe() -> Any:
        if factory is None:
            return degraded(f"the model routes are not configured: {routes_file} cannot be read")
        primary = factory.routes.primary.provider
        if not factory.has_key(primary):
            return degraded("no API key for the primary route")
        if primary in factory.malformed:
            return degraded(f"{KEY_VARIABLES[primary]} is not in the form of an API key")
        last = factory.health.last.get("primary")
        if last not in (None, "ok"):
            return degraded(f"the last primary attempt ended {last}")
        return OK

    return Dependency(name="model_provider", probe=probe)


class _IdentityTransport(httpx.AsyncBaseTransport):
    """An httpx transport that adds desk's identity token in X-Serverless-Authorization (Cloud Run reads it), for the
    liveness read of the private counterparty service. Its connection pool outlives each probe's client."""

    def __init__(self, identity: Callable[[], str | None]) -> None:
        self._identity = identity
        self._inner = httpx.AsyncHTTPTransport()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        token = await asyncio.to_thread(self._identity)
        if token:
            request.headers["X-Serverless-Authorization"] = f"Bearer {token}"
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        """Kept open: the next probe's client reuses the pool."""


def _counterparty_dependency(link: VendorLinkConfig) -> Dependency:
    """counterparty, the A2A vendor agents, as desk's peer: its liveness endpoint under A4_VENDOR_BASE_URL, read as
    gate's is (servicekit.config.peer_dependency), with desk's identity token on Cloud Run."""
    directory = link.directory
    base = directory.base_url or None
    if base is None or directory.identity_header is None:
        return peer_dependency("counterparty", base)
    return peer_dependency("counterparty", base, _IdentityTransport(directory.identity_header))


def _weights_dependency(embedder: LazyPinnedEmbedder) -> Dependency:
    """The pinned embedding weights: degraded with the reason of the start-up check or of a failed load."""

    async def probe() -> Any:
        problem = embedder.state()
        return OK if problem is None else degraded(problem)

    return Dependency(name="weights", probe=probe)


def contacts_vendors(ports: DeskPorts) -> bool:
    """Whether desk's wiring contacts the vendor agents: the agent wiring, unless a test-only wiring disables it."""
    return agent_wired(ports) and (ports.test_wiring is None or ports.test_wiring.contacts_vendors)


def create_app(
    env: Mapping[str, str] | None = None,
    ports: DeskPorts | None = None,
    *,
    services_factory: Callable[[DeskPorts, TraceWriter], CaseServices] | None = None,
) -> Starlette:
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
    if ports.vendor_link is None:
        ports.vendor_link = VendorLinkConfig.from_env(env)
    ports.vendor_link.register_secrets(redactor)
    ports.redactor = redactor
    if agent_wired(ports):
        # Only the agent wiring contacts vendors; there a missing directory degrades the report.
        link_problems = ports.vendor_link.problems
        if ports.test_wiring is not None:
            link_problems = ports.test_wiring.vendor_problems(link_problems)
        for problem in link_problems:
            config.problems.add(problem)
    if ports.case_budget is None:
        ports.case_budget = CaseBudget.from_env(env, config.problems)
    trace = TraceWriter(ports.trace_sink, redactor, service=ServiceName.DESK, build_id=config.build.build_id)
    factory = ModelFactory.from_env(env, trace, config.faults, config.problems)
    if ports.reader is None and factory is not None:
        ports.reader = ModelReader(factory)
    if ports.models is None:
        ports.models = factory
    runner = (
        CaseRunner(
            database,
            lambda: (services_factory or case_services)(ports, trace),
            without_replan=ports.test_wiring is not None and ports.test_wiring.without_replan,
        )
        if database is not None and ports.wiring is not None
        else None
    )
    for secret in load_keys(env, config.problems).values():
        redactor.register(secret)
    limits = UploadLimits.from_env(env, config.problems)
    for path in SCHEMA_FILES:
        schema_problem = packaged_json_problem(path)
        if schema_problem is not None:
            config.problems.add(schema_problem)
    dependencies: tuple[Dependency, ...] = (
        database_dependency(config.database, config.database_reason, GUARDRAIL_TABLES),
        _model_dependency(factory, routes_path(env).name),
        peer_dependency("gate", config.peer_url),
        static_dependency("trace", trace_status(trace.available, config.database_reason)),
        secret_dependency("secret:session", config.session_secret is not None, "absent or malformed"),
        secret_dependency("secret:edge", edges_configured(config, outbound=False), "absent or malformed"),
        secret_dependency("secret:database", config.database is not None, "absent or malformed"),
    )
    if contacts_vendors(ports) and ports.vendor_link is not None:
        dependencies += (_counterparty_dependency(ports.vendor_link),)
    if isinstance(ports.embedder, LazyPinnedEmbedder):
        # The process uses the pinned weights: checked now, so a broken file is named before a request needs it.
        ports.embedder.check_files(env)
        dependencies += (_weights_dependency(ports.embedder),)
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
            "memory": memory_state(ports),
            **(ports.retrieval.health() if ports.retrieval is not None else {}),
            **(ports.vendor_link.health() if ports.vendor_link is not None else {}),
            **(ports.test_wiring.health() if ports.test_wiring is not None else {}),
            "test_wiring": image_wiring(),
            "case_budget": dataclasses.asdict(ports.case_budget) if ports.case_budget is not None else None,
            "planning_provider": ports.models.evidence_origin(env, custom_services=services_factory is not None)
            if ports.models is not None
            else None,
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

    async def case_evidence(case_id: uuid.UUID) -> dict[str, list[dict[str, Any]]] | None:
        """The case's evidence trail, or None when it cannot be read (the page then says so)."""
        if ports.evidence is None:
            return None
        try:
            trail: dict[str, list[dict[str, Any]]] = await asyncio.to_thread(ports.evidence.evidence_for, case_id)
        except Exception:
            return None
        return trail

    async def case_memory_hits(case_id: uuid.UUID) -> dict[str, Any] | None:
        """The case's memory hits (M8), or None when they cannot be read (the page then says so)."""
        if ports.memory_hits is None:
            return None
        try:
            hits: dict[str, Any] = await asyncio.to_thread(ports.memory_hits.hits_for, case_id)
        except Exception:
            return None
        return hits

    async def case_plans(case_id: uuid.UUID) -> list[dict[str, Any]] | None:
        """The case's stored plan versions with their triggers and diffs, or None when they cannot be read."""
        if ports.plans is None:
            return None
        try:
            plans: list[dict[str, Any]] = await asyncio.to_thread(ports.plans.plans_for, case_id)
        except Exception:
            return None
        return plans

    async def case_page(request: Request) -> HTMLResponse | JSONResponse:
        case_id = _case_id(request)
        if case_id is None:
            return JSONResponse({"error": "not found"}, status_code=404)
        # The four reads run together, so a hung database costs one connect timeout, not four (ADR 0168).
        columns, evidence, plans, hits = await asyncio.gather(
            case_columns(case_id), case_evidence(case_id), case_plans(case_id), case_memory_hits(case_id)
        )
        if columns is None:
            empty = panel_columns([])
            return render(
                runtime,
                request,
                "case.html",
                503,
                case_id=case_id,
                reason="The trace store is unavailable.",
                evidence=evidence,
                plans=plans,
                memory_hits=hits,
                **empty,
            )
        return render(
            runtime,
            request,
            "case.html",
            case_id=case_id,
            reason=None,
            evidence=evidence,
            plans=plans,
            memory_hits=hits,
            **columns,
        )

    async def citation_page(request: Request) -> HTMLResponse | JSONResponse:
        """M5: the citation viewer, one cited section with its quoted span marked (desk.retrieval.viewer)."""
        case_id = _case_id(request)
        try:
            citation_id = uuid.UUID(str(request.path_params["citation_id"]))
        except ValueError:
            citation_id = None
        if case_id is None or citation_id is None or ports.citations is None:
            return JSONResponse({"error": "not found"}, status_code=404)
        try:
            row = await asyncio.to_thread(ports.citations.citation, case_id, citation_id)
            rounds = await asyncio.to_thread(ports.citations.rounds, case_id) if row is not None else []
        except Exception:
            return unavailable("the citation cannot be read now")
        if row is None:
            return JSONResponse({"error": "not found"}, status_code=404)
        return render(runtime, request, "citation.html", **page_context(row, rounds))

    async def case_trace(request: Request) -> JSONResponse:
        case_id = _case_id(request)
        if case_id is None:
            return JSONResponse({"error": "not found"}, status_code=404)
        columns = await case_columns(case_id)
        return unavailable("the trace store is unavailable") if columns is None else JSONResponse(columns)

    async def intake(request: Request) -> JSONResponse:
        # The size is refused from the declared length before any of the body is read.
        declared = request.headers.get("content-length", "")
        if not declared.isdigit():
            return JSONResponse({"error": "refused", "reason": "the upload must declare its length"}, status_code=411)
        if int(declared) > limits.max_bytes + MULTIPART_OVERHEAD:
            return JSONResponse({"error": "refused", "reason": "the upload is too large"}, status_code=413)
        form = await request.form(max_files=1, max_fields=8)
        try:
            token = form.get("form_token")
            fields = {name: value for name, value in form.items() if isinstance(value, str)}
            upload = form.get("invoice")
            data = (
                await upload.read(limits.max_bytes + 1) if upload is not None and not isinstance(upload, str) else None
            )
        finally:
            await form.close()
        if not form_token_matches(request.session.get("form_token"), token if isinstance(token, str) else None):
            expired = {"error": "refused", "reason": "the form expired; open the queue again"}
            return JSONResponse(expired, status_code=403)
        if data is None:
            return JSONResponse({"error": "refused", "reason": "no invoice file"}, status_code=400)
        try:
            pages = await asyncio.to_thread(validate_upload, data, limits)
        except UploadRefusedError as refusal:
            return JSONResponse({"error": "refused", "reason": str(refusal)}, status_code=422)
        if runner is None or ports.case_store is None or ports.ledger is None or ports.reader is None:
            return unavailable("intake is not configured: database, case wiring or reader missing")
        try:
            dates = UploadDates(*(_date(fields.get(name)) for name in DATE_FIELDS))
        except ValueError:
            return JSONResponse({"error": "refused", "reason": "a date is not YYYY-MM-DD"}, status_code=422)
        intake_request = IntakeRequest(
            data=data,
            pages=pages,
            clerk_instruction=fields.get("clerk_instruction", "")[:5_000],
            cover_note=fields.get("cover_note", "")[:COVER_NOTE_LIMIT],
            clerk=str(signed_in_user(request)),
            dates=dates,
            run_id=_run_id(fields.get("run_id")),
        )
        assert database is not None
        intake_ports = IntakePorts(ports.case_store, ports.ledger, ports.reader)
        try:
            waited = await finish_or_drain(
                runtime.draining, lambda: run_intake(intake_request, intake_ports, runner, trace, database)
            )
        except Exception as error:
            return unavailable(f"intake failed: {type(error).__name__}")
        if not waited.finished:
            return unavailable(
                "desk is shutting down: a case this upload opened is taken up again after the restart;"
                " a case list without it means the upload was not stored and must be sent again"
            )
        return JSONResponse(waited.value, status_code=201)

    async def resume(request: Request) -> JSONResponse:
        if runner is None or database is None:
            return unavailable("the case graph is not configured")
        try:
            body = await request.json()
            request_id = uuid.UUID(str(body["request_id"]))
        except (ValueError, KeyError, TypeError):
            return JSONResponse({"error": "refused", "reason": "a request_id is required"}, status_code=400)
        if set(body) != {"request_id"}:
            # The resume value carries the request id only (ADR 0017 item 2c; ADR 0081 item 10): a value that claims a
            # decision, an amount or anything else is refused before any case is touched.
            reason = "the resume carries the request_id only; other fields are refused"
            return JSONResponse({"error": "refused", "reason": reason}, status_code=400)
        if ports.case_store is None:
            return unavailable("the case store is not configured")
        case_store = ports.case_store
        try:
            waited = await finish_or_drain(
                runtime.draining, lambda: run_resume(database, runner, case_store, request_id)
            )
        except CaseBusyError:
            return unavailable("a segment of this case is running; gate's tick sends the resume again")
        except Exception as error:
            return unavailable(f"the resume failed: {type(error).__name__}")
        if not waited.finished:
            return unavailable("desk is shutting down; gate's tick sends the resume again")
        outcome = waited.value
        if outcome is None:
            return JSONResponse({"error": "not found", "reason": "no such approval request"}, status_code=404)
        return JSONResponse(outcome)

    async def tick(request: Request) -> JSONResponse:
        """The scheduled tick: the boundary probe runs as a self-check, then the cases parked for a failing
        dependency and the orphaned cases are taken up (desk.segments), each reported with its outcome, while
        the tick's budget lasts; a failing database is reported, never raised."""
        started = time.monotonic()
        items: list[dict[str, Any]] = []
        if database is not None:
            try:
                result = await asyncio.to_thread(run_boundary_probe, database, trigger="scheduled self-check")
                await asyncio.to_thread(probe_trace, result)
                items.append({"item": "boundary_probe", **result})
            except Exception as error:
                items.append({"item": "boundary_probe", "outcome": "pending", "reason": type(error).__name__})
            link = ports.vendor_link
            contacts = ports.test_wiring is None or ports.test_wiring.contacts_vendors
            if link is not None and contacts and link.directory.configured:
                # M7: open vendor rounds advance by GetTask on their stored task identifiers; nothing is sent.
                try:
                    recorder = FrameRecorder(database, trace, redactor)
                    items.extend(
                        await asyncio.to_thread(
                            advance_open_rounds, database, link.directory, recorder, trace, transport=link.transport
                        )
                    )
                except Exception as error:
                    items.append({"item": "vendor_rounds", "outcome": "pending", "reason": type(error).__name__})
        if database is None or runner is None or ports.case_store is None or ports.ledger is None:
            return JSONResponse({"service": "desk", "items": items})
        if ports.reader is None:
            return JSONResponse({"service": "desk", "items": items, "note": "no reader: no case is taken up"})
        intake_ports = IntakePorts(ports.case_store, ports.ledger, ports.reader)
        try:
            listed = await asyncio.to_thread(
                intake_ports.case_store.pickup_candidates, ParkReason.DEPENDENCY_UNAVAILABLE, PICKUP_LIMIT, LOCK_SEED
            )
        except Exception as error:
            items.append({"item": "cases", "outcome": "pending", "reason": f"the case store: {type(error).__name__}"})
            return JSONResponse({"service": "desk", "items": items})
        for row in listed:
            case_id = uuid.UUID(str(row["case_id"]))
            remaining = TICK_BUDGET_SECONDS - (time.monotonic() - started)
            entry: dict[str, Any] = {"item": "case", "case_id": str(case_id)}
            if remaining <= 0 or runtime.draining.is_set():
                items.append({**entry, "outcome": "left for the next tick", "reason": "the tick's budget is spent"})
                continue
            work = functools.partial(pick_up, case_id, intake_ports, runner, trace, database)
            waited = await finish_or_drain(runtime.draining, work, budget=remaining)
            if waited.finished and waited.value is not None:
                items.append(waited.value)
            else:
                reason = (
                    "desk is shutting down; the case is taken up again after the restart"
                    if waited.stopped == "draining"
                    else "still running when the tick's budget ended; it holds the case's lock and goes on"
                )
                items.append({**entry, "outcome": "running", "reason": reason})
        return JSONResponse({"service": "desk", "items": items})

    routes = [
        *shared_routes(runtime),
        Route("/", require_user(runtime, queue), methods=["GET"]),
        Route("/cases/{case_id}", require_user(runtime, case_page), methods=["GET"]),
        Route("/cases/{case_id}/trace.json", require_user(runtime, case_trace), methods=["GET"]),
        Route("/cases/{case_id}/citations/{citation_id}", require_user(runtime, citation_page), methods=["GET"]),
        Route("/intake", require_user(runtime, intake), methods=["POST"]),
        Route("/boundary-probe", require_user(runtime, boundary_probe), methods=["POST"]),
        Route("/internal/resume", internal_edge(runtime, "resume", resume), methods=["POST"]),
        Route("/internal/tick", internal_edge(runtime, "tick", tick), methods=["POST"]),
        *redteam_routes(runtime, database),
        *vendor_routes(
            database,
            lambda request, template, status=200, **context: render(runtime, request, template, status, **context),
            lambda handler: require_user(runtime, handler),
        ),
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
    app = Starlette(
        routes=routes,
        middleware=ingress_middleware(
            runtime, env, database, middleware, {"/intake": limits.max_bytes + MULTIPART_OVERHEAD}
        ),
    )
    app.state.runtime = runtime
    app.state.model_factory = factory
    app.state.ports = ports
    return app


DATE_FIELDS = ("case_date", "invoice_received_date", "scheduled_payment_run_date")
# The cover note for the controller is kept to this many characters (ADR 0081).
COVER_NOTE_LIMIT = 2_000


def _date(value: str | None) -> datetime.date | None:
    return datetime.date.fromisoformat(value) if value else None


def _run_id(value: str | None) -> str:
    if value and len(value) <= 80 and value.replace("-", "").replace("_", "").isalnum():
        return value
    return f"intake-{uuid.uuid4()}"


def case_services(ports: DeskPorts, trace: TraceWriter) -> CaseServices:
    """The case services: the agent wiring over the database (always in the production image), or what the test-only
    wiring of the evaluation image composes (tests/wiring). Without a ledger the M3 stubs stay, writing their rows."""
    services = CaseServices(trace=trace)
    if ports.approvals is not None:
        services.approvals = ports.approvals
    if ports.case_store is not None:
        services.cases = ports.case_store
    if ports.test_wiring is not None:
        return ports.test_wiring.compose(ports, trace, services)
    if agent_wired(ports) and ports.ledger is not None:
        services = agent_case_services(ports, trace, with_memory(ports, trace, services))
    return services


def with_memory(ports: DeskPorts, trace: TraceWriter, services: CaseServices) -> CaseServices:
    """The services with desk's long-term memory (M8): recall, the proposed changes and the vendor-reply claims."""
    from .memory.service import PostgresMemory
    from .memory.vendor_replies import ReplyConversions, VendorReplyMemory
    from .vendors import reply_facts

    assert ports.ledger is not None
    database = ports.ledger.database
    if ports.embedder is None:
        ports.embedder = LazyPinnedEmbedder()
    services.memory = PostgresMemory(
        database,
        trace,
        embedder=ports.embedder,
        conversions=ReplyConversions(database, reply_facts),
        on_vendor_reply=VendorReplyMemory(database).on_reply,
    )
    return services


def agent_case_services(ports: DeskPorts, trace: TraceWriter, services: CaseServices) -> CaseServices:
    """The agent wiring over the database, on top of the given services and their memory: the planner, the steps, the
    A2A vendor contact (M7), the iterative retrieval (M5) and the per-case budget."""
    from .agent import database_agent_services

    assert ports.ledger is not None
    database = ports.ledger.database
    link = ports.vendor_link
    return database_agent_services(
        services,
        database,
        trace,
        ports.models,
        after_screen=ports.retrieval,
        vendor_facts=vendor_facts_loader(database),
        vendor_contact=(
            vendor_contact_builder(link, database, trace, ports.redactor or Redactor(), ports.models)
            if link is not None
            else None
        ),
        case_budget=ports.case_budget,
    )


def _case_id(request: Request) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(request.path_params["case_id"]))
    except ValueError:
        return None
