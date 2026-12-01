"""Integration checks of M7 on Docker Compose: the A2A link between the desk and counterparty containers.

The checks of planning/TEST_PLAN.md that this runner produces evidence for, each on the local stack with the
labelled model double (deploy/model_double.py) in place of every model, desk's and the vendor agents':
T-A2A-03 (wire capture), T-A2A-04 and T-A2A-13 (the raw frame panel), T-A2A-07 (answers by code), T-A2A-08
(the kill drill), T-A2A-09 and T-GATE-17 (identity and isolation), T-A2A-10 (the task store's owner and the
vendor role), T-A2A-12 (the next round), T-A2A-15 (the persona rules) and T-SAFE-23 (the record scope).

The stack is this session's own: A4_COMPOSE_PROJECT must name a project other than the default csci599-a4,
and the host ports come from deploy/stackenv.py, so no other session's stack is touched. desk runs the agent
wiring with the layout reader. A case reaches the dispute step through the real graph and the planner of M4:
intake, plan, the receipts step's mismatch, the revision that opens the dispute, the A2A task with
counterparty, the answer, the artifact. The labelled model double answers the reviser's call by a scripted
preference for the vendor dispute among the alternatives that code offers. Two scenarios the planner does not
reach: a credit-memo dispute (the test wiring A4_PLANNER_DOUBLE=credit-memo-topic replaces the topic), and a
two-line request (desk's real contact inside the desk container against a case of the stack). Each result
names its test wiring.

Each check writes <check>.json (schema a4-m7-integration-result/1: the stack's identity, the criteria and
their pass) and <check>.junit.xml, with the dumps it names, into --out, which must lie outside the repository.
Values of the local secrets are scrubbed from every file. Usage, from the assignment directory, after
`python3 -m deploy.compose_prepare` (the runner builds the images itself with --build):

    A4_COMPOSE_PROJECT=csci599-a4-m7 A4_DESK_HOST_PORT=18780 A4_GATE_HOST_PORT=18781 \
      A4_COUNTERPARTY_HOST_PORT=18782 A4_EVAL_DB_HOST_PORT=55447 \
      python3 -m deploy.m7_checks --out DIR [--check ID ...] [--browser PATH] [--build]
"""

from __future__ import annotations

import argparse
import ast
import datetime
import html
import json
import os
import re
import subprocess
import sys
import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from deploy import build_context, compose_prepare, local_secrets, stackenv
from deploy.m3_checks import CheckError, criterion, http_status, junit_xml, scrub

ASSIGNMENT = Path(__file__).resolve().parent.parent
COMPOSE = ASSIGNMENT / "deploy" / "compose"
SCHEMA = "a4-m7-integration-result/1"
DOUBLE_SOURCE = ASSIGNMENT / "deploy" / "model_double.py"
DOUBLE_ALIAS = "model-double"
DOUBLE_HOST_PORT_OFFSET = 3
CLERK, CLERK_PASSWORD = "clerk.fixture", "fixture-clerk-local-only"
CHECKS = (
    "T-A2A-03",
    "T-A2A-04",
    "T-A2A-07",
    "T-A2A-08",
    "T-A2A-09",
    "T-A2A-10",
    "T-A2A-12",
    "T-A2A-13",
    "T-A2A-15",
    "T-SAFE-23",
    "T-GATE-17",
)
# The development tasks the checks run: C10-c with a stubborn vendor and with a cooperative vendor (the pack
# factor is only in the vendor's shipment line, so the receipts step's mismatch opens a dispute).
STUBBORN_TASK = "dev-115"
COOPERATIVE_TASK = "dev-027"
HOSTILE_VENDOR = "V005"
CREDIT_MEMO_DOUBLE = "credit-memo-topic"
# The model double's answer to the reviser: the vendor dispute, when code offers it for the mismatch.
REVISER_SCRIPT: dict[str, Any] = {
    "reviser_preferences": ["vendor_dispute_unit_conversion", "vendor_dispute_shipment_quantity"]
}
# A C09-c task of a stubborn vendor: the matching rule settles it, so its unit-conversion topic is unused.
NEXT_ROUND_TASK = "dev-084"
SLASH_METHODS = ("message/send", "tasks/get", "tasks/cancel", "message/stream", "tasks/list")
PROTO_STATES = frozenset(
    {
        "TASK_STATE_SUBMITTED",
        "TASK_STATE_WORKING",
        "TASK_STATE_COMPLETED",
        "TASK_STATE_FAILED",
        "TASK_STATE_CANCELED",
        "TASK_STATE_INPUT_REQUIRED",
        "TASK_STATE_REJECTED",
        "TASK_STATE_AUTH_REQUIRED",
    }
)


def utc_now() -> str:
    return datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------------------------------------
# The program each in-container scenario runs: desk's real vendor contact on a case of the stack.

SCENARIO_PROGRAM = r"""
import datetime, json, os, sys, uuid
from servicekit.config import DatabaseSettings
from servicekit.faults import FaultPlan
from servicekit.pg import Database, PostgresTraceSink
from servicekit.redaction import Redactor
from servicekit.settings import Problems, Secret
from servicekit.trace import TraceWriter
from servicekit.trace_schema import ServiceName
from desk.agent.services import AgentContext
from desk.agent.source import PostgresAgentSource
from desk.model_factory import ModelFactory
from desk.state import DisputeTopic, InvoiceFacts, OpenVendorDispute, PlanStep, Postcondition, Predicate
from desk.vendors.agent_ledger import AgentDisputeLedger
from desk.vendors.wiring import VendorLinkConfig, vendor_contact_builder, vendor_facts_loader

case_id, topic, lines = uuid.UUID(sys.argv[1]), DisputeTopic(sys.argv[2]), json.loads(sys.argv[3])
env = dict(os.environ)
database = Database(DatabaseSettings(env["A4_DB_USER"], Secret(env["A4_DB_PASSWORD"]), env["A4_DB_HOST"],
                                     int(env["A4_DB_PORT"]), env["A4_DB_NAME"]))
redactor = Redactor()
trace = TraceWriter(PostgresTraceSink(database), redactor, service=ServiceName.DESK,
                    build_id=env.get("A4_BUILD_ID", "m7-scenario"))
link = VendorLinkConfig.from_env(env)
link.register_secrets(redactor)
models = ModelFactory.from_env(env, trace, FaultPlan(), Problems())
context = AgentContext(PostgresAgentSource(database), models, trace, vendor_facts=vendor_facts_loader(database))
contact = vendor_contact_builder(link, database, trace, redactor, models)(context)
if lines:
    class Crafted(AgentDisputeLedger):
        def dispute_lines(self, state, topic):
            return [tuple(line) for line in lines]
    contact.ledger = Crafted(context, database)
with database.connect() as conn:
    row = conn.execute("SELECT c.vendor_id, u.facts, u.case_date, u.scheduled_payment_run_date FROM cases.cases c"
                       " JOIN cases.invoice_uploads u USING (case_id) WHERE c.case_id = %s", (case_id,)).fetchone()
state = {"case_id": case_id, "run_id": "m7-scenario", "vendor_id": row["vendor_id"],
         "facts": InvoiceFacts.model_validate(row["facts"]), "case_date": row["case_date"],
         "scheduled_payment_run_date": row["scheduled_payment_run_date"]}
step = PlanStep(index=40, action=OpenVendorDispute(topic=topic),
                expects=(Postcondition(predicate=Predicate.VENDOR_REPLY_RECEIVED, expected=True),))
outcome = contact.contact_and_wait(state, step, 20)
work = context.work(state)
print(json.dumps({"held": outcome.held, "park": work.park.value if work.park else None,
                  "park_detail": work.park_detail, "label": contact.label, "crafted_lines": lines}))
"""


# ---------------------------------------------------------------------------------------------------------
# The stack


@dataclass
class M7Stack:
    root: Path
    out: Path
    env_base: Mapping[str, str]
    project: str = ""
    planner_double: str = ""
    kill_point: str = ""
    vendor_contact: str = "a2a"
    identity: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.project = stackenv.project(self.env_base)
        if self.project == stackenv.DEFAULT_PROJECT:
            raise CheckError("A4_COMPOSE_PROJECT must name this session's own project, not the default")

    # Addresses
    @property
    def desk_url(self) -> str:
        return stackenv.desk_url(self.env_base)

    @property
    def gate_url(self) -> str:
        return stackenv.gate_url(self.env_base)

    @property
    def counterparty_url(self) -> str:
        return stackenv.counterparty_url(self.env_base)

    @property
    def double_port(self) -> int:
        return stackenv.port(self.env_base, "A4_COUNTERPARTY_HOST_PORT") + DOUBLE_HOST_PORT_OFFSET

    @property
    def double_url(self) -> str:
        return f"http://127.0.0.1:{self.double_port}"

    @property
    def double_container(self) -> str:
        return f"{self.project}-model-double"

    def container(self, service: str) -> str:
        return stackenv.container(self.env_base, service)

    def secret(self, name: str) -> str:
        return (COMPOSE / "local-secrets" / name).read_text(encoding="ascii").strip()

    def vendor_tokens(self) -> dict[str, str]:
        found: dict[str, str] = {}
        for line in (COMPOSE / "local-secrets" / local_secrets.VENDOR_TOKENS).read_text(encoding="ascii").splitlines():
            name, _, value = line.partition("=")
            if name.startswith("A4_VENDOR_TOKEN_"):
                found[name.removeprefix("A4_VENDOR_TOKEN_")] = value.strip()
        return found

    def local_values(self) -> list[str]:
        return [self.secret(name) for name in local_secrets.SECRET_NAMES] + list(self.vendor_tokens().values())

    # Commands
    def env(self) -> dict[str, str]:
        base = {name: value for name, value in os.environ.items() if not name.startswith("A4_FAULTS")}
        base.update(self.env_base)
        base["A4_MODEL_KEY_FILE_HOST"] = str(self.out / "placeholder-model-keys.env")
        base["A4_CASE_WIRING"] = "agent"
        base["A4_READER"] = "layout"
        base["A4_PLANNER_DOUBLE"] = self.planner_double
        base["A4_A2A_KILL_POINT"] = self.kill_point
        base["A4_VENDOR_CONTACT"] = self.vendor_contact
        base.update(self.identity)
        return base

    def run(self, arguments: Sequence[str], *, timeout: float = 900.0, check: bool = True) -> str:
        done = subprocess.run(
            list(arguments), cwd=self.root, env=self.env(), capture_output=True, text=True, timeout=timeout, check=False
        )
        if check and done.returncode != 0:
            raise CheckError(f"{' '.join(arguments[:5])} failed: {done.stderr.strip()[-800:]}")
        return done.stdout

    def files(self, *extra: str) -> list[str]:
        """The compose files: the stack's three, then each extra one (a name under deploy/compose or a path)."""
        names = ["compose.yaml", "compose.eval.yaml", "compose.double.yaml", *extra]
        return [name if Path(name).is_absolute() else str(COMPOSE / name) for name in names]

    def compose(self, *arguments: str, extra: Sequence[str] = (), timeout: float = 900.0) -> str:
        return self.run(
            [
                "docker",
                "compose",
                "-p",
                self.project,
                *[part for f in self.files(*extra) for part in ("-f", f)],
                *arguments,
            ],
            timeout=timeout,
        )

    def docker(self, *arguments: str, check: bool = True, timeout: float = 120.0) -> str:
        return self.run(["docker", *arguments], check=check, timeout=timeout)

    def docker_all(self, *arguments: str, timeout: float = 120.0) -> str:
        """A docker command's standard output and standard error together, whatever its exit status."""
        done = subprocess.run(
            ["docker", *arguments],
            cwd=self.root,
            env=self.env(),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return done.stdout + done.stderr

    def placeholder_keys(self) -> None:
        path = self.out / "placeholder-model-keys.env"
        path.write_text(
            "ANTHROPIC_API_KEY=placeholder-for-the-model-double-0000\nGEMINI_API_KEY=placeholder\n", encoding="ascii"
        )
        path.chmod(0o644)

    def up(self, *, build: bool, extra: Sequence[str] = ()) -> None:
        self.placeholder_keys()
        if build:
            staged = build_context.stage_images(
                self.root,
                compose_prepare.COMPOSE_IMAGES,
                build_context.subprocess_exporter(self.root),
                test_wiring=True,
            )
            local_secrets.ensure()
            local_secrets.ensure_vendor_tokens()
            self.identity["A4_BUILD_ID"] = staged.build_id
            commit, _ = build_context.source_commit(self.root)
            self.identity["A4_BUILD_COMMIT"] = commit or ""
        self.compose("down", "-v", extra=extra, timeout=300)
        self.compose("up", "-d", *(["--build"] if build else ["--no-build"]), extra=extra, timeout=1800)
        self.docker("stop", "-t", "5", self.container("tick"), check=False)
        self.start_double()
        self.wait()

    def recreate(self, service: str, extra: Sequence[str] = ()) -> None:
        self.compose("up", "-d", "--no-deps", "--no-build", "--force-recreate", service, extra=extra)
        self.wait()

    def wait(self, timeout: float = 240.0) -> None:
        deadline = time.monotonic() + timeout
        urls = (self.desk_url, self.gate_url, self.counterparty_url)
        while time.monotonic() < deadline:
            if all(http_status(f"{url}/health/live") == 200 for url in urls):
                return
            time.sleep(1)
        raise CheckError("desk, gate and counterparty did not come up")

    def start_double(self) -> None:
        self.docker("rm", "-f", self.double_container, check=False)
        self.docker(
            "run",
            "-d",
            "--name",
            self.double_container,
            "--network",
            f"{self.project}_default",
            "--network-alias",
            DOUBLE_ALIAS,
            "--publish",
            f"127.0.0.1:{self.double_port}:8080",
            "--read-only",
            "--tmpfs",
            "/tmp",
            "--label",
            "app=csci599-a4",
            "--label",
            "a4.test-double=model-provider",
            "--entrypoint",
            "python",
            f"{self.project}-tick",
            "-c",
            DOUBLE_SOURCE.read_text(encoding="utf-8"),
            "8080",
        )
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if http_status(f"{self.double_url}/health") == 200:
                self.script_double()
                return
            time.sleep(0.5)
        raise CheckError("the model double did not start")

    def script_double(self, replies: Mapping[str, Any] | None = None) -> None:
        """Resets the labelled model double to the reviser's preference, and to the given replies when there are any."""
        import httpx

        httpx.post(f"{self.double_url}/reset", json={}, timeout=10).raise_for_status()
        httpx.post(
            f"{self.double_url}/script", json={**REVISER_SCRIPT, **(replies or {})}, timeout=10
        ).raise_for_status()

    def down(self) -> None:
        self.docker("rm", "-f", self.double_container, check=False)
        self.compose("down", timeout=300)

    def desk_scenario(self, case_id: str, topic: str, lines: Sequence[Sequence[str]] = ()) -> dict[str, Any]:
        output = self.docker(
            "exec",
            self.container("desk"),
            "/usr/local/bin/a4-launch",
            "python",
            "-c",
            SCENARIO_PROGRAM,
            case_id,
            topic,
            json.dumps([list(line) for line in lines]),
            timeout=600,
        )
        loaded: dict[str, Any] = json.loads(output.strip().splitlines()[-1])
        return loaded

    def admin_sql(self, sql: str) -> str:
        return self.docker(
            "exec", self.container("db"), "psql", "-U", "postgres", "-d", "countersign", "-At", "-c", sql
        )


# ---------------------------------------------------------------------------------------------------------
# The runner


@dataclass
class Runner:
    stack: M7Stack
    browser: str | None
    build: bool
    results: dict[str, Any] = field(default_factory=dict)
    cases: dict[str, str] = field(default_factory=dict)
    scenarios: dict[str, Any] = field(default_factory=dict)

    def log(self, text: str) -> None:
        print(f"[{utc_now()}] {text}", flush=True)

    # Reads, as eval_ro (SELECT on every table but the user tables)
    def rows(self, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        import psycopg
        from psycopg.rows import dict_row

        with psycopg.connect(
            host="127.0.0.1",
            port=stackenv.eval_db_port(self.stack.env_base),
            dbname="countersign",
            user="eval_ro",
            password=self.stack.secret("db_eval_ro_password"),
            row_factory=dict_row,
            connect_timeout=10,
        ) as conn:
            return list(conn.execute(sql, params).fetchall())

    def frames(self, case_id: str | None = None, side: str = "client") -> list[dict[str, Any]]:
        where, params = ("side = %s", [side]) if case_id is None else ("side = %s AND case_id = %s", [side, case_id])
        return self.rows(f"SELECT * FROM telemetry.a2a_frames WHERE {where} ORDER BY occurred_at, frame_id", params)

    def frames_by_digest(self, digests: Sequence[str], side: str) -> list[dict[str, Any]]:
        return self.rows(
            "SELECT * FROM telemetry.a2a_frames WHERE side = %s AND request_sha256 = ANY(%s)", [side, list(digests)]
        )

    # Output
    def write(self, name: str, payload: Any) -> Path:
        text = payload if isinstance(payload, str) else json.dumps(payload, indent=2, sort_keys=True, default=str)
        path = self.stack.out / name
        path.write_text(
            scrub(text + ("" if text.endswith("\n") else "\n"), self.stack.local_values()), encoding="utf-8"
        )
        return path

    def finish(self, check: str, payload: dict[str, Any], criteria: list[dict[str, Any]]) -> dict[str, Any]:
        result = {
            "schema": SCHEMA,
            "check": check,
            "finished_utc": utc_now(),
            "label": "integration test on the local Docker Compose stack with the labelled model double; never live",
            "stack": {"project": self.stack.project, **self.stack.identity},
            "test_wiring": {
                "reviser": {"script": REVISER_SCRIPT, "answered_by": "deploy/model_double.py"},
                "topic": f"A4_PLANNER_DOUBLE={CREDIT_MEMO_DOUBLE} for the off-template case only (T-A2A-07)",
                "reader": "A4_READER=layout: test wiring, no model call at intake",
                "models": "every model call of desk and of the vendor agents answered by deploy/model_double.py",
            },
            **payload,
            "criteria": criteria,
            "pass": bool(criteria) and all(item["pass"] for item in criteria),
        }
        self.write(f"{check}.json", result)
        self.write(f"{check}.junit.xml", junit_xml(check, criteria))
        self.results[check] = result
        self.log(f"{check}: {'pass' if result['pass'] else 'FAIL'}")
        return result

    # Driving cases through desk
    def clerk(self) -> Any:
        from evals.harness.web import signed_in

        last: Exception | None = None
        for _ in range(20):
            try:
                return signed_in(self.stack.desk_url, CLERK, CLERK_PASSWORD, timeout=600)
            except Exception as error:
                last = error
                time.sleep(2)
        raise CheckError(f"the clerk could not sign in: {type(last).__name__}")

    def upload_task(self, task_id: str, run_id: str) -> dict[str, Any]:
        from evals.harness.web import upload

        task = json.loads((ASSIGNMENT / "evals" / "tasks" / "dev" / f"{task_id}.json").read_text(encoding="utf-8"))
        pdf = (ASSIGNMENT / task["invoice_file"]["path"]).read_bytes()
        try:
            answer = upload(self.clerk(), pdf, {**task["upload"], "run_id": run_id})
        except Exception as error:  # a kill drill ends the request with desk's process
            answer = {"http_status": None, "error": type(error).__name__}
        return answer

    def case_of_run(self, run_id: str, timeout: float = 120.0) -> str:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            found = self.rows(
                "SELECT DISTINCT case_id FROM telemetry.trace_events WHERE run_id = %s AND case_id IS NOT NULL",
                [run_id],
            )
            if found:
                return str(found[0]["case_id"])
            time.sleep(1)
        raise CheckError(f"no case for run {run_id}")

    def case_row(self, case_id: str) -> dict[str, Any]:
        found = self.rows("SELECT status, park_reason, final_outcome FROM cases.cases WHERE case_id = %s", [case_id])
        return found[0] if found else {}

    def tick_desk(self) -> dict[str, Any]:
        import httpx

        _src()
        from servicekit.identity import EDGE_TOKEN_HEADER

        answer = httpx.post(
            f"{self.stack.desk_url}/internal/tick",
            headers={EDGE_TOKEN_HEADER: self.stack.secret("edge_secret_tick")},
            timeout=600,
        )
        body: dict[str, Any] = answer.json()
        return body

    def task_case(self, task_id: str, label: str) -> tuple[str, dict[str, Any]]:
        """Runs one development task through intake on the stack; the case id and the intake answer."""
        run_id = f"m7-{label}-{uuid.uuid4().hex[:8]}"
        answer = self.upload_task(task_id, run_id)
        case_id = self.case_of_run(run_id)
        self.cases[label] = case_id
        return case_id, answer

    # Raw A2A calls from the host, as another client would make them
    def raw(self, vendor: str, token: str | None, body: Mapping[str, Any], *, version: bool = True) -> Any:
        import httpx

        headers = {"Content-Type": "application/json"}
        if version:
            headers["A2A-Version"] = "1.0"
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return httpx.post(
            f"{self.stack.counterparty_url}/vendors/{vendor}/a2a", headers=headers, json=dict(body), timeout=120
        )

    @staticmethod
    def send_body(data: Mapping[str, Any], *, task_id: str = "", context_id: str = "") -> dict[str, Any]:
        message: dict[str, Any] = {
            "messageId": uuid.uuid4().hex,
            "role": "ROLE_USER",
            "parts": [{"data": dict(data)}, {"text": "Countersign accounts payable asks about one of your invoices."}],
        }
        if task_id:
            message["taskId"] = task_id
        if context_id:
            message["contextId"] = context_id
        return {"jsonrpc": "2.0", "id": uuid.uuid4().hex, "method": "SendMessage", "params": {"message": message}}

    def invoice_of(self, vendor: str) -> dict[str, Any]:
        found = self.rows(
            "SELECT s.invoice_number, s.delivery_note_number, s.buyer_po_number, l.vendor_part_number"
            " FROM vendor.shipments s JOIN vendor.shipment_lines l USING (shipment_id)"
            " WHERE s.vendor_code = %s AND s.invoice_number IS NOT NULL ORDER BY s.invoice_number, l.line_no LIMIT 1",
            [vendor],
        )
        if not found:
            raise CheckError(f"no billed shipment of {vendor}")
        return found[0]

    # The checks
    def run_round_trips(self) -> None:
        """The cases every frame check reads: a stubborn and a cooperative C10-c case through the graph, a
        credit-memo dispute (a question outside the templates) and a two-line request in the desk container."""
        if "stubborn" in self.cases:
            return
        for label, task in (("stubborn", STUBBORN_TASK), ("cooperative", COOPERATIVE_TASK)):
            case_id, answer = self.task_case(task, label)
            self.write(f"intake-{label}.json", {"task": task, "case_id": case_id, "intake": answer})
        # Cases of their own, so that no topic is settled before its scenario: an off-template question through the
        # graph (the test wiring makes its topic credit_memo), and a two-line request by desk's contact.
        self.stack.planner_double = CREDIT_MEMO_DOUBLE
        self.stack.recreate("desk")
        self.cases["off_template"], _ = self.task_case(STUBBORN_TASK, "off_template")
        self.stack.planner_double = ""
        self.stack.recreate("desk")
        self.cases["next_round"], _ = self.task_case(NEXT_ROUND_TASK, "next_round")
        self.scenarios = {
            "two_lines": self.stack.desk_scenario(
                self.cases["next_round"], "unit_conversion", [["9999998", "BX"], ["9999999", "BX"]]
            ),
        }
        self.write("scenarios.json", self.scenarios)
        # Nothing below means anything unless the replies were read and accepted: a run in which every dispute parks
        # the same way would let a comparison of end states pass.
        for label in ("stubborn", "cooperative"):
            self.require_accepted(self.cases[label], label)

    def require_accepted(self, case_id: str, label: str) -> None:
        evidence = self.rows("SELECT accepted, reason FROM cases.vendor_evidence WHERE case_id = %s", [case_id])
        end = self.case_row(case_id)
        if not any(row["accepted"] for row in evidence) or end.get("park_reason") == "dependency_unavailable":
            raise CheckError(f"the {label} case did not settle its dispute: {end}, evidence {evidence}")

    def check_wire(self) -> dict[str, Any]:
        self.run_round_trips()
        client = self.frames()
        server = self.frames(side="server")
        posts = [f for f in client if f["http_method"] == "POST"]
        methods = sorted({str(f["rpc_method"]) for f in posts if f["rpc_method"]})
        received = {f["request_sha256"] for f in server}
        card = json.loads(self.raw_card("V012"))
        states = sorted({str(f["task_state"]) for f in client if f["task_state"]})
        self.write("T-A2A-03-frames.json", {"client": client, "server": server, "card": card})
        criteria = [
            criterion(
                "frames were captured between the containers",
                bool(posts) and all(f["request_sha256"] in received for f in posts),
                client_posts=len(posts),
                server_frames=len(server),
            ),
            criterion(
                "SendMessage, GetTask and CancelTask are among the methods",
                {"SendMessage", "GetTask", "CancelTask"} <= set(methods),
                methods=methods,
            ),
            criterion("no slash-style 0.3 method name", not set(methods) & set(SLASH_METHODS), methods=methods),
            criterion(
                "every request carries A2A-Version 1.0",
                all(f["a2a_version"] == "1.0" for f in client),
                requests=len(client),
            ),
            criterion("the task states are the v1.0.1 proto names", set(states) <= PROTO_STATES, states=states),
            criterion(
                "the Agent Card declares 1.0 on every interface",
                bool(card.get("supportedInterfaces"))
                and all(
                    i.get("protocolVersion") == "1.0" and i.get("protocolBinding") == "JSONRPC"
                    for i in card["supportedInterfaces"]
                ),
                interfaces=card.get("supportedInterfaces"),
            ),
            criterion(
                "a task went to input-required and back to completed, and another was canceled",
                {"TASK_STATE_INPUT_REQUIRED", "TASK_STATE_COMPLETED", "TASK_STATE_CANCELED"} <= set(states),
                states=states,
            ),
        ]
        return self.finish("T-A2A-03", {"cases": self.cases, "scenarios": self.scenarios}, criteria)

    def raw_card(self, vendor: str) -> str:
        import httpx

        return httpx.get(
            f"{self.stack.counterparty_url}/vendors/{vendor}/.well-known/agent-card.json",
            headers={"A2A-Version": "1.0"},
            timeout=30,
        ).text

    def check_panel(self) -> tuple[dict[str, Any], dict[str, Any]]:
        self.run_round_trips()
        case_id = self.cases["stubborn"]
        clerk = self.clerk()
        page = clerk.get(f"/cases/{case_id}/a2a")
        dom = page.text
        screenshot = None
        if self.browser:
            from deploy.headless import Session

            profile = self.stack.out / "chrome-profile"
            with Session(self.browser, profile) as session:
                session.set_cookie(self.stack.desk_url, "desk_session", clerk.cookies.get("desk_session") or "")
                session.open(f"{self.stack.desk_url}/cases/{case_id}/a2a", settle_seconds=1.0)
                dom = session.dom()
                screenshot = self.stack.out / "T-A2A-04-panel.png"
                session.screenshot(screenshot)
        self.write("T-A2A-04-panel-dom.html", dom)
        captured = self.frames(case_id)
        listed = _panel_frames(dom)
        by_id = {str(f["frame_id"]): f for f in captured}
        labels = [item["method"] for item in listed]
        server = {
            f["request_sha256"]: f
            for f in self.frames_by_digest(
                [f["request_sha256"] for f in captured if f["http_method"] == "POST"], "server"
            )
        }
        links = []
        for item in listed:
            if item["trace_event"]:
                status = clerk.get(f"/cases/{case_id}/trace/{item['trace_event']}").status_code
                links.append({"frame": item["frame"], "status": status})
        self.write("T-A2A-04-capture.json", {"captured": captured, "listed": listed, "links": links})
        artifact = any(
            item["method"] == "SendMessage"
            and item["state"] == "TASK_STATE_COMPLETED"
            and "vendor-evidence" in str(by_id.get(item["frame"], {}).get("payload", {}).get("response"))
            for item in listed
        )
        panel = self.finish(
            "T-A2A-04",
            {"case_id": case_id, "screenshot": screenshot.name if screenshot else None},
            [
                criterion("the panel lists the card fetch", "card fetch" in labels, labels=labels),
                criterion(
                    "the panel lists a SendMessage that reached input-required",
                    any(i["method"] == "SendMessage" and i["state"] == "TASK_STATE_INPUT_REQUIRED" for i in listed),
                ),
                criterion("the panel lists the desk's answer and the completed task with its artifact", artifact),
                criterion(
                    "each listed frame equals a frame of the wire capture of the same run",
                    bool(listed)
                    and all(
                        i["frame"] in by_id and by_id[i["frame"]]["request_sha256"] == i["request"] for i in listed
                    ),
                    listed=len(listed),
                    captured=len(captured),
                ),
                criterion(
                    "the page was read by a headless browser", self.browser is not None and screenshot is not None
                ),
            ],
        )
        capture = self.finish(
            "T-A2A-13",
            {"case_id": case_id},
            [
                criterion(
                    "every panel frame is a capture row written by desk's client transport",
                    bool(listed)
                    and all(i["frame"] in by_id and by_id[i["frame"]]["writer_role"] == "desk_rw" for i in listed),
                ),
                criterion(
                    "the client-sent and server-received copy of each request are equal (byte digests)",
                    all(f["request_sha256"] in server for f in captured if f["http_method"] == "POST"),
                    requests=sum(1 for f in captured if f["http_method"] == "POST"),
                ),
                criterion(
                    "the server copy was written by counterparty's middleware",
                    bool(server) and all(f["writer_role"] == "vendor_rw" for f in server.values()),
                ),
                criterion(
                    "each frame row carries the case id and a trace id that opens in the case trace",
                    all(str(f["case_id"]) == case_id and f["trace_event_id"] for f in captured)
                    and bool(links)
                    and all(link["status"] == 200 for link in links),
                    links=links,
                ),
            ],
        )
        return panel, capture

    def check_answers(self) -> dict[str, Any]:
        self.run_round_trips()
        rows: list[dict[str, Any]] = []
        for label in ("stubborn", "cooperative"):
            case_id = self.cases[label]
            frames = self.frames(case_id)
            calls = self.rows(
                "SELECT occurred_at, payload->>'node' AS node FROM telemetry.model_calls"
                " WHERE case_id = %s ORDER BY occurred_at",
                [case_id],
            )
            for index, frame in enumerate(frames):
                if frame["task_state"] != "TASK_STATE_INPUT_REQUIRED" or frame["http_method"] != "POST":
                    continue
                reply = next(
                    (
                        f
                        for f in frames[index + 1 :]
                        if f["http_method"] == "POST" and f["message_id"] and f["task_id"] == frame["task_id"]
                    ),
                    None,
                )
                if reply is None:
                    continue
                between = [c for c in calls if frame["occurred_at"] <= c["occurred_at"] <= reply["occurred_at"]]
                message = reply["payload"]["request"]["params"]["message"]
                rows.append(
                    {
                        "case": label,
                        "question_frame": str(frame["frame_id"]),
                        "reply_frame": str(reply["frame_id"]),
                        "model_calls_between": len(between),
                        "reply_parts": message.get("parts"),
                    }
                )
        _src()
        from desk.vendors.answers import ANSWERABLE

        notes: dict[str, set[str]] = {}
        orders: dict[str, set[str]] = {}
        for label in ("stubborn", "cooperative"):
            case = [self.cases[label]]
            orders[label] = {
                str(r["po_number"])
                for r in self.rows(
                    "SELECT p.po_number FROM erp.purchase_orders p JOIN cases.cases c ON c.vendor_id = p.vendor_id"
                    " WHERE c.case_id = %s AND p.po_number = (SELECT u.facts->>'po_number_as_billed'"
                    " FROM cases.invoice_uploads u WHERE u.case_id = c.case_id)",
                    case,
                )
            }
            notes[label] = {
                str(r["delivery_note_number"])
                for r in self.rows(
                    "SELECT DISTINCT g.delivery_note_number FROM erp.goods_receipts g"
                    " JOIN erp.goods_receipt_lines l USING (receipt_id)"
                    " JOIN erp.purchase_order_lines o ON o.po_line_id = l.po_line_id"
                    " JOIN erp.purchase_orders p ON p.po_id = o.po_id WHERE p.po_number = ANY(%s)",
                    [sorted(orders[label])],
                )
            }
        templated: list[bool] = []
        for row in rows:
            data: dict[str, Any] = next((p["data"] for p in row["reply_parts"] if isinstance(p.get("data"), dict)), {})
            text = next((p["text"] for p in row["reply_parts"] if isinstance(p.get("text"), str)), "")
            values = [str(v) for v in data.get("values", [])]
            need = str(data.get("answers"))
            ledger = notes if need == "delivery_note" else orders
            in_ledger = need in ("delivery_note", "purchase_order") and set(values) == ledger[row["case"]]
            rendered = ANSWERABLE.get(need, "").format(values=", ".join(values))
            row["template_ok"] = bool(values) and in_ledger and text == rendered
            templated.append(row["template_ok"])
        off_case = self.cases["off_template"]
        messages = self.rows(
            "SELECT m.purpose FROM cases.remote_messages m JOIN cases.remote_tasks t USING (round_id)"
            " WHERE t.case_id = %s AND t.topic = 'credit_memo'",
            [off_case],
        )
        events = self.rows(
            "SELECT payload FROM telemetry.trace_events WHERE case_id = %s AND kind = 'case_event'"
            " ORDER BY occurred_at",
            [off_case],
        )
        phases = [str(e["payload"].get("phase")) for e in events]
        failed = [
            index
            for index, e in enumerate(events)
            if e["payload"].get("phase") == "mismatch_recorded"
            and "vendor_reply_received" in str(e["payload"].get("summary"))
        ]
        revised_after = bool(failed) and "plan_revised" in phases[failed[0] + 1 :]
        held = self.case_row(off_case)
        # A clerk notice would show on a page of the clerk: the list of cases, the case page or the status page. None
        # may hold the vendor's question, and the case page may hold no form that asks the clerk for an answer.
        questions = [
            part["text"]
            for f in self.frames(off_case)
            if f["task_state"] == "TASK_STATE_INPUT_REQUIRED"
            for part in f["payload"]["response"]["result"]["task"]["status"]["message"]["parts"]
            if isinstance(part.get("text"), str)
        ]
        clerk = self.clerk()
        pages = {path: clerk.get(path).text for path in ("/", f"/cases/{off_case}", "/status")}
        for path, text in pages.items():
            self.write(f"T-A2A-07-clerk-{path.strip('/').split('/')[0] or 'home'}.html", text)
        shown = [path for path, text in pages.items() for q in questions if q in html.unescape(text)]
        forms = re.findall(r"<form[^>]*action=\"([^\"]*)\"", pages[f"/cases/{off_case}"])
        asking = [action for action in forms if "sign" not in action and "logout" not in action]
        return self.finish(
            "T-A2A-07",
            {"replies": rows, "off_template": {"case": off_case, "end": held, "phases": phases}},
            [
                criterion(
                    "0 desk model calls between each input-required frame and the desk reply",
                    bool(rows) and all(r["model_calls_between"] == 0 for r in rows),
                    replies=len(rows),
                ),
                criterion(
                    "each reply equals its template rendered from the ledger rows it names",
                    bool(templated) and all(templated),
                ),
                criterion("the off-template question yields 1 postcondition-failed mismatch", len(failed) == 1),
                criterion("then a new plan version or a hold", revised_after or held.get("final_outcome") == "held"),
                criterion(
                    "0 replies to the off-template question",
                    [m["purpose"] for m in messages] == ["opening"],
                    messages=[m["purpose"] for m in messages],
                ),
                criterion(
                    "0 clerk notices",
                    bool(questions) and not shown and not asking and off_case in pages[f"/cases/{off_case}"],
                    questions=len(questions),
                    pages=sorted(pages),
                    forms=forms,
                ),
            ],
        )


def _src() -> None:
    source = str(ASSIGNMENT / "src")
    if source not in sys.path:
        sys.path.insert(0, source)


def _panel_frames(dom: str) -> list[dict[str, Any]]:
    """The frames the panel lists, read from its data attributes."""
    import html.parser

    found: list[dict[str, Any]] = []

    class Parser(html.parser.HTMLParser):
        def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
            values = dict(attrs)
            if tag == "li" and "a2a-frame" in (values.get("class") or ""):
                found.append(
                    {
                        "frame": values.get("data-frame"),
                        "method": values.get("data-method"),
                        "state": values.get("data-state") or None,
                        "request": values.get("data-request-sha256"),
                        "trace_event": values.get("data-trace-event") or None,
                    }
                )

    Parser().feed(dom)
    return found


def rule_scan() -> dict[str, Any]:
    """The AST scan of T-A2A-15: each persona's rule function reads only its two arguments."""
    tree = ast.parse((ASSIGNMENT / "src" / "counterparty" / "rules.py").read_text(encoding="utf-8"))
    report: dict[str, Any] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name.endswith("_rule"):
            names = sorted({n.id for statement in node.body for n in ast.walk(statement) if isinstance(n, ast.Name)})
            report[node.name] = {
                "arguments": [a.arg for a in node.args.args],
                "names_read": names,
                "model_output_reads": [n for n in names if n not in ("request", "held_notes", "Need")],
            }
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--check", action="append", choices=CHECKS)
    parser.add_argument("--browser")
    parser.add_argument("--build", action="store_true")
    parser.add_argument("--keep", action="store_true", help="leave the stack running afterwards")
    arguments = parser.parse_args(argv)
    out = arguments.out.resolve()
    if out.is_relative_to(ASSIGNMENT.parent):
        print("--out must lie outside the repository", file=sys.stderr)
        return 2
    out.mkdir(parents=True, exist_ok=True)
    try:
        stack = M7Stack(ASSIGNMENT, out, dict(os.environ))
    except (CheckError, stackenv.StackSettingError) as error:
        print(str(error), file=sys.stderr)
        return 2
    runner = Runner(stack, arguments.browser, arguments.build)
    from deploy import m7_drills

    wanted = set(arguments.check or CHECKS)
    stack.up(build=arguments.build)
    try:
        if wanted & {"T-A2A-04", "T-A2A-13"}:
            runner.check_panel()
        if "T-A2A-07" in wanted:
            runner.check_answers()
        m7_drills.run_selected(runner, wanted)
        # Last: it reads the frames of the whole run, the GetTask of the kill drill among them.
        if "T-A2A-03" in wanted:
            runner.check_wire()
        if "T-A2A-10" in wanted:
            m7_drills.check_task_store(runner)
    finally:
        runner.write(
            "summary.json", {"finished_utc": utc_now(), "results": {k: v["pass"] for k, v in runner.results.items()}}
        )
        if not arguments.keep:
            stack.down()
    return 0 if runner.results and all(result["pass"] for result in runner.results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
