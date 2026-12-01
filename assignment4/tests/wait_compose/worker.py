"""One HTTP desk segment in an ephemeral Compose container. Only the M3 vendor and model ports are doubles.

Reads a synthetic input on stdin and emits one sanitized JSON result. Nothing is published on a host port.
No credentials or model clients from the host environment are loaded. The normal desk graph, SQL store,
PostgreSQL checkpointer, form authentication, lease and /internal/tick all run as in the service.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import socket
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import uvicorn
from starlette.applications import Starlette

from deploy import model_double
from desk import app as desk_app
from desk.model_factory import ROUTES_FILE, ModelFactory, ModelRequest, ProviderReply, Route, parse_routes
from desk.ports import CaseServices
from desk.state import CaseState, OpenVendorDispute, PlanStep, Predicate, StepOutcome
from servicekit.config import DatabaseSettings
from servicekit.identity import EDGE_TOKEN_HEADER
from servicekit.pg import Database, PostgresTraceSink
from servicekit.redaction import Redactor
from servicekit.settings import Problems, Secret
from servicekit.trace import TraceWriter
from servicekit.trace_schema import ServiceName

# Public, local-only fixture values, never production account credentials.
CLERK = "clerk.wait.fixture"
LOGIN = "fixture-password-wait"
TICK = "local-fixture-only-tick-for-wait-recovery"
DB_NAME = re.compile(r"a4_fresh_[0-9a-f]{12}")


def source_digest(root: Path) -> str:
    h = hashlib.sha256()
    for path in sorted(root.rglob("*.py")):
        h.update(path.relative_to(root).as_posix().encode() + b"\0" + hashlib.sha256(path.read_bytes()).digest())
    return h.hexdigest()


class PendingReplyError(RuntimeError):
    """M3 vendor-wait TEST DOUBLE: a committed unique intent exists, but the result is not available yet."""


class VendorDouble:
    def __init__(self, db: Database) -> None:
        self.db = db

    def contact_and_wait(self, state: CaseState, step: PlanStep, plan_version: int) -> StepOutcome:
        assert isinstance(step.action, OpenVendorDispute)
        coordinates = (state["case_id"], step.action.topic.value)
        # The intent and its poll must commit before the pending reply interrupts the segment.
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO wait_fixture.replies(case_id,topic) VALUES (%s,%s) ON CONFLICT DO NOTHING", coordinates
            )
            row = conn.execute(
                "SELECT intent_id,ready FROM wait_fixture.replies WHERE case_id=%s AND topic=%s", coordinates
            ).fetchone()
            conn.execute(
                "INSERT INTO wait_fixture.polls(intent_id,ready) VALUES (%s,%s)", (row["intent_id"], row["ready"])
            )
        if not row["ready"]:
            raise PendingReplyError("fixture vendor reply pending")
        return StepOutcome(
            plan_version=plan_version,
            step_index=step.index,
            held=True,
            observed=((Predicate.VENDOR_REPLY_RECEIVED, True),),
        )


class ProviderDouble:
    provider = "claude_api"

    def send(self, route: Route, request: ModelRequest) -> ProviderReply:
        schema = request.output_schema
        if request.node == "draft":
            answer = model_double.planner_plan(
                schema, ["load_purchase_order", "fetch_terms", "load_receipts", "compute_payable"]
            )
        elif request.node == "replan":
            answer = model_double.reviser_choice(
                schema, ["recheck", "vendor_dispute_unit_conversion", "accept_observed", "park_for_a_person"]
            )
        elif model_double.request_kind(request.system) == model_double.CHOOSER:
            answer = model_double.chooser_rule(request.user)
        elif request.node == "retrieval":
            answer = model_double.smallest(schema or {})
            # An actual payment-terms candidate must pass the ordinary section and registry checks.
            # The fixture does not assert a price, a discount or a pack conversion.
            matched = re.search(
                r'<untrusted_evidence section_id="([0-9a-f-]+)"[^>]* heading="Payment terms">'
                r"[^<]*?\bwithin (\d{1,3}) days of the invoice date\b",
                request.user,
            )
            if matched:
                answer["payment_terms"] = [
                    {
                        "section_id": matched[1],
                        "refers_elsewhere": False,
                        "net_days": int(matched[2]),
                        "discount_basis_points": None,
                        "discount_window_days": None,
                        "discount_basis": None,
                        "discount_base": None,
                    }
                ]
        else:
            raise AssertionError("unexpected model node in the wait fixture")
        return ProviderReply(
            model_reported=route.model,
            text=json.dumps(answer),
            tool_calls=(),
            input_tokens=0,
            output_tokens=0,
            stop="end_turn",
        )


def fixture_app(
    name: str, build: str, *, configure: Callable[[CaseServices, Database], None] | None = None
) -> Starlette:
    if not DB_NAME.fullmatch(name):
        raise ValueError("not a scratch database")
    host = "host.docker.internal"
    # Only the approved host-mapped fixture port, not any database of the inherited Compose stack.
    env = {
        "A4_BUILD_ID": build,
        "A4_DB_HOST": host,
        "A4_DB_PORT": "55434",
        "A4_DB_NAME": name,
        "A4_DB_USER": "desk_rw",
        "A4_DB_PASSWORD": "trust-auth-placeholder",
        "A4_SESSION_SECRET": "local-fixture-only-session-for-wait-recovery",
        "A4_COOKIE_SECURE": "0",
        "A4_IDENTITY_MODE": "shared-secret",
        "A4_EDGE_SECRET_RESUME": "local-fixture-only-resume-for-wait-recovery",
        "A4_EDGE_SECRET_TICK": TICK,
        "A4_GATE_URL": "http://127.0.0.1:1",
        "A4_CASE_WIRING": "agent",
        "A4_READER": "layout",
    }
    db = Database(DatabaseSettings("desk_rw", Secret("trust-auth-placeholder"), host, 55434, name))
    ports = desk_app.database_ports(db, env, Problems())
    trace = TraceWriter(PostgresTraceSink(db), Redactor(), service=ServiceName.DESK, build_id=build)
    routes = parse_routes(json.loads(ROUTES_FILE.read_bytes()))
    model = ProviderDouble()
    ports.models = ModelFactory(routes, {model.provider: model}, trace, sleep=lambda _: None)

    def build_services(p: desk_app.DeskPorts, writer: TraceWriter) -> CaseServices:
        services = desk_app.case_services(p, writer)
        if configure is None:
            services.vendors = VendorDouble(db)
        else:
            configure(services, db)
        return services

    return desk_app.create_app(env, ports, services_factory=build_services)


def token(page: str) -> str:
    match = re.search(r'name="form_token" value="([^"]+)"', page)
    if not match:
        raise RuntimeError("fixture form token missing")
    return match[1]


def request_once(input_data: dict[str, Any]) -> dict[str, Any]:
    digest = source_digest(Path(desk_app.__file__).parent)
    build = "wait-" + digest[:16]
    app = fixture_app(input_data["database"], build)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 15
            while not server.started and thread.is_alive() and time.monotonic() < deadline:
                thread.join(timeout=0.025)
            if not server.started:
                raise RuntimeError("fixture HTTP service did not start")
            with httpx.Client(
                base_url=f"http://127.0.0.1:{sock.getsockname()[1]}", timeout=60, trust_env=False
            ) as client:
                mode = input_data["mode"]
                if mode == "intake":
                    auth = client.post(
                        "/login",
                        data={"username": CLERK, "password": LOGIN, "form_token": token(client.get("/login").text)},
                    )
                    if auth.status_code != 303:
                        raise RuntimeError("fixture clerk sign-in rejected")
                    r = client.post(
                        "/intake",
                        files={
                            "invoice": (
                                "fixture.pdf",
                                base64.b64decode(input_data["pdf"], validate=True),
                                "application/pdf",
                            )
                        },
                        data={
                            **input_data["upload"],
                            "clerk_instruction": "Please check the received quantities.",
                            "run_id": input_data["run_id"],
                            "form_token": token(client.get("/").text),
                        },
                    )
                    if r.status_code != 201:
                        raise RuntimeError(f"intake HTTP {r.status_code}")
                    value = r.json()
                    data = {k: value.get(k) for k in ("case_id", "status")}
                elif mode == "tick":
                    r = client.post("/internal/tick", headers={EDGE_TOKEN_HEADER: TICK})
                    if r.status_code != 200:
                        raise RuntimeError(f"tick HTTP {r.status_code}")
                    case: dict[str, Any] = next(
                        (x for x in r.json()["items"] if x.get("case_id") == input_data["case_id"]), {}
                    )
                    data = {k: case.get(k) for k in ("case_id", "resumed", "outcome", "from", "reason")}
                else:
                    raise ValueError("unsupported fixture mode")
                # Compose assigns each one-shot container a distinct hostname. No invented boot identifier.
                return {
                    "build": build,
                    "desk_sha256": digest,
                    "instance": socket.gethostname(),
                    "http_status": r.status_code,
                    **data,
                }
        finally:
            server.should_exit = True
            thread.join(timeout=12)
            if thread.is_alive():
                raise RuntimeError("fixture HTTP service did not stop")


if __name__ == "__main__":
    try:
        print(json.dumps(request_once(json.load(sys.stdin)), sort_keys=True))
    except Exception as error:
        print(
            json.dumps(
                {"fixture_failed": type(error).__name__, "stage": str(error) if type(error) is RuntimeError else None}
            )
        )
        sys.exit(1)
