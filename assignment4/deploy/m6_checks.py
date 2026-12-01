"""The M6 checks on the local Docker Compose stack, with their evidence files (ADR 0081).

    python -m deploy.m6_checks --out DIR --stack-root DIR [--part seam|browser|restart|crash|pairs]... \
        [--check ID]... [--browser PATH] [--pairs N]

Run from the clean export of the commit whose images `python3 -m deploy.compose_up --build --eval` built, with
A4_COMPOSE_PROJECT and the host-port variables of the stack (deploy/stackenv.py). The stack runs desk's default
Compose wiring, the rules-only baseline with the layout reader, which makes no model call. Each part starts from a
fresh database (`docker compose down -v`, then compose_up), stops the tick container so that only this runner ticks,
and seeds three synthetic accounts besides the committed fixtures: a controller account under the fixture clerk's
name (the requester rule, T-GATE-16), a second controller and a clerk who is no controller (T-HITL-02).

Parts:

- seam: the checks of deploy/m6_seam.py (T-HITL-01 to T-HITL-05, T-HITL-10 to T-HITL-13, T-GATE-16), with a
  render probe added to T-HITL-12: desk's access log over a window in which gate renders packets holds no request;
- browser (T-HITL-09 and T-HITL-14): a headless Chrome at phone width signs in as the controller on the rendered
  sign-in form, opens each case's packet by its link on the inbox and submits each of the four outcomes on its own
  pending case through the rendered form only; DOM dumps and screenshots are kept;
- restart (T-HITL-06): 20 trials, each a case parked at the interrupt, its checkpoint read before and after desk and
  gate restart, with both services' ticks run before and after it, then approved on the form. The wiring makes no
  model call, so that its 0 model calls hold by construction;
- crash (T-HITL-07, first part): 20 trials, three at each of the five boundaries of plan Section 5 and five
  concurrent double submits on the real seam;
- pairs (T-HITL-07, second part): N barrier-synchronized double submits (default 200), on as many fresh databases
  as the development tasks need.

Crash points are made with real process kills (`docker kill --signal KILL`) at moments that the database holds
still: a lock on the request table (before the request row), and short-lived drill triggers that sleep inside a
statement (after the request row; after gate's commit, in gate's own trace write; while desk finalizes the resume),
or while gate's resume is held by a listener that stands in desk's place and answers nothing (before the resume is
delivered). Each trial reads from the database on which side of its boundary the kill fell. The drill triggers are
created by the administrator in the local stack's database for one trial and dropped after it; they are never part of
the schema.

Every result file names its check, the stack's identity (build id, commit, image ids), its criteria and the label
"integration test" or "drill on the local Docker Compose stack; baseline wiring, no model call". No secret is
written: the database passwords are read from the export's local secrets into the connection only, and account
numbers keep their last four digits.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from deploy import m6_seam, stackenv

ASSIGNMENT = Path(__file__).resolve().parent.parent
LABEL = "integration test on the local Docker Compose stack; baseline wiring and layout reader, no model call"
DRILL_LABEL = "drill on the local Docker Compose stack; baseline wiring and layout reader, no model call"
CLERK = ("clerk.fixture", "fixture-clerk-local-only")
CONTROLLER = ("controller.fixture", "fixture-controller-local-only")
SECOND_CONTROLLER = ("controller2.fixture", "fixture-controller-local-only")
CLERK_ONLY = ("clerk2.fixture", "fixture-clerk-local-only")
BOUNDARIES = (
    "before_request_row",
    "after_request_row",
    "after_gate_commit",
    "before_resume_delivered",
    "during_resume",
)


BROWSER = "headless Chrome over the DevTools protocol (deploy/headless.py), 390 by 844 CSS pixels"


class RunError(RuntimeError):
    """The stack is not as a part needs it; the part stops and nothing is recorded as a pass."""


def utc_now() -> str:
    return datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class Compose:
    """The local stack of this session: its export, project, ports and secrets."""

    root: Path
    identity: dict[str, Any] = field(default_factory=dict)

    @property
    def project(self) -> str:
        return stackenv.project(os.environ)

    def secret(self, name: str) -> str:
        return (self.root / "deploy" / "compose" / "local-secrets" / name).read_text(encoding="ascii").strip()

    def run(self, arguments: Sequence[str], *, timeout: float = 900.0, check: bool = True) -> str:
        env = {name: value for name, value in os.environ.items() if not name.startswith("A4_FAULTS")}
        done = subprocess.run(list(arguments), cwd=self.root, env=env, capture_output=True, text=True, timeout=timeout)
        if check and done.returncode != 0:
            raise RunError(f"{' '.join(arguments[:5])} failed: {done.stderr.strip()[-500:]}")
        return done.stdout

    def compose(self, *arguments: str, timeout: float = 900.0) -> str:
        files = ["-f", "deploy/compose/compose.yaml", "-f", "deploy/compose/compose.eval.yaml"]
        return self.run(["docker", "compose", "-p", self.project, *files, *arguments], timeout=timeout)

    def docker(self, *arguments: str, check: bool = True, timeout: float = 180.0) -> str:
        return self.run(["docker", *arguments], check=check, timeout=timeout)

    def container(self, service: str) -> str:
        return stackenv.container(os.environ, service)

    def fresh(self) -> None:
        self.compose("down", "-v", timeout=300)
        summary = json.loads(self.run([sys.executable, "-m", "deploy.compose_up", "--eval"], timeout=1500))
        self.identity = {
            "project": self.project,
            "build_id": summary.get("build_id"),
            "commit": summary.get("commit"),
            "image_ids": summary.get("image_ids"),
            "compose_files": ["deploy/compose/compose.yaml", "deploy/compose/compose.eval.yaml"],
        }
        self.docker("stop", "-t", "10", self.container("tick"), check=False)
        self.wait()
        self.seed_users()

    def wait(self, timeout: float = 240.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                if all(
                    httpx.get(f"{url}/health/live", timeout=3).status_code == 200
                    for url in (stackenv.desk_url(os.environ), stackenv.gate_url(os.environ))
                ):
                    return
            except httpx.HTTPError:
                pass
            time.sleep(1)
        raise RunError("desk and gate did not come up")

    @contextmanager
    def connect(self, user: str, password_secret: str) -> Iterator[Any]:
        import psycopg
        from psycopg.rows import dict_row

        with psycopg.connect(
            host="127.0.0.1",
            port=stackenv.eval_db_port(os.environ),
            dbname="countersign",
            user=user,
            password=self.secret(password_secret),
            autocommit=True,
            row_factory=dict_row,
            connect_timeout=10,
        ) as connection:
            yield connection

    def admin(self) -> Any:
        return self.connect("postgres", "db_admin_password")

    def role(self, name: str) -> Any:
        return self.connect(name, f"db_{name}_password")

    def seed_users(self) -> None:
        sys.path.insert(0, str(ASSIGNMENT / "src"))
        from servicekit.identity import hash_password

        with self.admin() as connection:
            connection.execute(
                "INSERT INTO approvals.controller_users (username, password_hash) VALUES (%s, %s), (%s, %s)"
                " ON CONFLICT (username) DO NOTHING",
                [CLERK[0], hash_password(CLERK[1]), SECOND_CONTROLLER[0], hash_password(SECOND_CONTROLLER[1])],
            )
            connection.execute(
                "INSERT INTO cases.clerk_users (username, password_hash) VALUES (%s, %s)"
                " ON CONFLICT (username) DO NOTHING",
                [CLERK_ONLY[0], hash_password(CLERK_ONLY[1])],
            )

    def stack(self) -> m6_seam.Stack:
        return m6_seam.Stack(
            desk_url=stackenv.desk_url(os.environ),
            gate_url=stackenv.gate_url(os.environ),
            admin=self.admin,
            role=self.role,
            edge_resume=self.secret("edge_secret_resume"),
            edge_tick=self.secret("edge_secret_tick"),
            clerk=CLERK,
            controllers=(CONTROLLER, SECOND_CONTROLLER, CLERK),
            clerk_only=CLERK_ONLY,
        )

    def container_log(self, service: str, since: str) -> str:
        """A container's log since a time, both of its streams (PostgreSQL logs to standard error)."""
        done = subprocess.run(
            ["docker", "logs", "--since", since, self.container(service)], capture_output=True, text=True, timeout=60
        )
        return done.stdout + done.stderr

    def desk_requests_since(self, since: str) -> list[str]:
        """The lines of desk's access log since a time that are requests other than health probes."""
        text = self.container_log("desk", since)
        return [line for line in text.splitlines() if '"' in line and "/health" not in line and "HTTP/1.1" in line]


def write(out: Path, name: str, document: Mapping[str, Any]) -> Path:
    path = out / name
    path.write_text(json.dumps(document, indent=2, sort_keys=True, default=str) + "\n", encoding="ascii")
    return path


# ---------------------------------------------------------------------------------------------------------
# seam


_TABLE = re.compile(r"\b((?:erp|cases|approvals|kb|memory|vendor|telemetry|checkpoint)\.[a-z_]+)\b")


def gate_statements(log: str) -> list[str]:
    """The distinct statements of gate_rw in a database log written with the prefix '%m [%p] user=%u db=%d ': simple
    statements and executions of the extended protocol, continuation lines joined."""
    entries: list[str] = []
    for line in log.splitlines():
        if line.startswith("\t") and entries:
            entries[-1] += " " + line.strip()
        else:
            entries.append(line)
    found = set()
    for entry in entries:
        match = re.search(r"user=gate_rw .*?(?:statement|execute [^:]*): (.*)", entry)
        if match:
            found.add(" ".join(match.group(1).split()))
    return sorted(found)


def render_probe(compose: Compose, stack: m6_seam.Stack, n: int = 5) -> list[dict[str, Any]]:
    """Gate renders n packets while nothing else runs. desk's access log over that window holds no request, and the
    database's statement log, switched on for the window only, shows every statement gate_rw ran for the renders:
    each reads by the request id or by rows of that request's case and vendor, and none touches the checkpoint."""
    case = m6_seam.take_case(stack, route=None, paying=None)
    with compose.admin() as connection:
        connection.execute("ALTER SYSTEM SET log_statement = 'all'")
        connection.execute("ALTER SYSTEM SET log_line_prefix = '%m [%p] user=%u db=%d '")
        connection.execute("SELECT pg_reload_conf()")
    try:
        time.sleep(1.1)
        since = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        with m6_seam.session(stack.gate_url, stack.controllers[0]) as gate:
            for _ in range(n):
                m6_seam.packet_page(gate, case["request_id"])
        time.sleep(1.1)
        lines = compose.desk_requests_since(since)
        log = compose.container_log("db", since)
        httpx.get(f"{stack.desk_url}/login", timeout=30)
        time.sleep(1.1)
        control = compose.desk_requests_since(since)
    finally:
        with compose.admin() as connection:
            connection.execute("ALTER SYSTEM RESET log_statement")
            connection.execute("ALTER SYSTEM RESET log_line_prefix")
            connection.execute("SELECT pg_reload_conf()")
    statements = gate_statements(log)
    tables = sorted({name for text in statements for name in _TABLE.findall(text)})
    # A render writes nothing but its own trace record (the packet_render event in telemetry).
    writes = [
        text
        for text in statements
        if re.match(r"(?i)\s*(INSERT|UPDATE|DELETE|TRUNCATE|MERGE)\b", text)
        and not re.match(r"(?i)\s*INSERT INTO telemetry\.", text)
    ]
    return [
        m6_seam.criterion(
            f"0 calls from gate to desk during {n} packet renders (desk's access log over the window)",
            not lines and len(control) == 1,
            renders=n,
            desk_requests=lines,
            control="one request sent to desk after the window is the only line the same reading then shows",
            control_lines=len(control),
        ),
        m6_seam.criterion(
            "the renders traced at the SQL level: gate_rw reads the request's rows and the ledger, writes only its"
            " trace record and reads no table of the checkpoint schema",
            any("FROM cases.approval_requests r" in text and "r.request_id = " in text for text in statements)
            and not writes
            and not any(name.startswith("checkpoint.") for name in tables),
            tables=tables,
            statements=statements,
        ),
    ]


def part_seam(compose: Compose, out: Path, checks: Sequence[str] | None) -> list[dict[str, Any]]:
    compose.fresh()
    stack = compose.stack()
    results = []
    # T-HITL-14 needs the headless browser and runs with the browser part.
    for found in m6_seam.run_checks(stack, checks or [name for name in m6_seam.CHECKS if name != "T-HITL-14"]):
        if found["check"] == "T-HITL-12":
            found["criteria"].extend(render_probe(compose, stack))
            found["pass"] = all(item["pass"] for item in found["criteria"])
        document = {**found, "label": LABEL, "stack": compose.identity}
        write(out, f"{found['check'].lower()}.json", document)
        results.append(document)
    return results


# ---------------------------------------------------------------------------------------------------------
# browser (T-HITL-09)


def moved_on(stack: m6_seam.Stack, case: Mapping[str, Any]) -> bool:
    """The case is finalized, or a newer plan version waits on a request of its own."""
    if m6_seam.case_row(stack, case["case_id"]).get("status") == "finalized":
        return True
    return int((m6_seam.latest_request(stack, case["case_id"]) or {}).get("plan_version") or 1) > int(
        case["plan_version"]
    )


def part_browser(compose: Compose, out: Path, browser: str) -> dict[str, Any]:
    from deploy.headless import Session

    compose.fresh()
    stack = compose.stack()
    gate_url = stack.gate_url
    submissions = []
    offered: list[list[str]] = []
    with Session(browser, out / "chrome-profile") as page:
        page.send(
            "Emulation.setDeviceMetricsOverride", {"width": 390, "height": 844, "deviceScaleFactor": 2, "mobile": True}
        )
        page.open(f"{gate_url}/login")
        (out / "t-hitl-09-login.html").write_text(page.dom(), encoding="utf-8")
        page.evaluate(
            "(function () { const f = document.getElementById('login-form');"
            f" f.elements['username'].value = {json.dumps(CONTROLLER[0])};"
            f" f.elements['password'].value = {json.dumps(CONTROLLER[1])}; return true; }})()"
        )
        sign_in = {"status": page.submit("login-form"), "landed_on_the_inbox": 'id="pending-requests"' in page.dom()}
        for outcome in ("approve", "approve_lower", "reject", "more_evidence"):
            case = m6_seam.take_case(stack)
            page.open(f"{gate_url}/")
            if outcome == "approve":
                (out / "t-hitl-09-inbox.html").write_text(page.dom(), encoding="utf-8")
                page.screenshot(out / "t-hitl-09-inbox.png")
            status = page.click(f"li[data-request='{case['request_id']}'] a[href='/requests/{case['request_id']}']")
            dom = page.dom()
            (out / f"t-hitl-09-{outcome}-packet.html").write_text(dom, encoding="utf-8")
            page.screenshot(out / f"t-hitl-09-{outcome}-packet.png")
            offered.append(m6_seam._OUTCOME.findall(dom))
            shown = m6_seam.fields(dom)
            lower = None
            setup = f"document.querySelector('input[name=outcome][value={outcome}]').click();"
            if outcome == "approve_lower":
                lower = max(1, min(int(shown["amount_cents"]), int(shown["ceiling_cents"])) - 100)
                setup += f"document.querySelector('input[name=approved_amount_cents]').value = '{lower}';"
            if outcome == "more_evidence":
                setup += "const s = document.getElementById('evidence-need'); s.selectedIndex = 1;"
            page.evaluate(f"(function () {{ {setup} return true; }})()")
            answered = page.submit("decision-form")
            (out / f"t-hitl-09-{outcome}-answer.html").write_text(page.dom(), encoding="utf-8")
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline and not moved_on(stack, case):
                m6_seam.tick(stack)
                time.sleep(1)
            state = m6_seam.seam_state(stack, case["case_id"])
            after = m6_seam.latest_request(stack, case["case_id"]) or {}
            submissions.append(
                {
                    "outcome": outcome,
                    "task": case["task_id"],
                    "page_status": status,
                    "reached_from_the_inbox": shown.get("request_id") == case["request_id"],
                    "answer_status": answered,
                    "packet_amount_cents": int(shown["amount_cents"]),
                    "lower_amount_cents": lower,
                    "decisions": [d["outcome"] for d in state["decisions"]],
                    "paid_cents": [p["amount_cents"] for p in state["payments"]],
                    "plan_version_before": case["plan_version"],
                    "plan_version_after": after.get("plan_version"),
                }
            )
        # A request of the payment run is reached from that page's own link and offers the same four outcomes.
        waiting = m6_seam.take_case(stack, route="payment_run")
        page.open(f"{gate_url}/payment-run")
        (out / "t-hitl-09-payment-run.html").write_text(page.dom(), encoding="utf-8")
        page.screenshot(out / "t-hitl-09-payment-run.png")
        page.click(f"tr[data-request='{waiting['request_id']}'] a[href='/requests/{waiting['request_id']}']")
        offered_on_the_run = m6_seam._OUTCOME.findall(page.dom())
        (out / "t-hitl-09-payment-run-packet.html").write_text(page.dom(), encoding="utf-8")
        opened: list[str] = []

        def load(path: str) -> str:
            page.open(f"{gate_url}{path}")
            document = page.dom()
            opened.append(path)
            (out / f"t-hitl-14-{len(opened)}.html").write_text(document, encoding="utf-8")
            page.screenshot(out / f"t-hitl-14-{len(opened)}.png")
            return document

        versions = m6_seam.t_hitl_14(stack, load)
    write(
        out,
        "t-hitl-14.json",
        {**versions, "opened": len(opened), "browser": BROWSER, "label": LABEL, "stack": compose.identity},
    )
    by = {item["outcome"]: item for item in submissions}
    criteria = [
        m6_seam.criterion(
            "the browser signs in on the rendered form and lands on the inbox",
            sign_in["status"] == 200 and bool(sign_in["landed_on_the_inbox"]),
            sign_in=sign_in,
        ),
        m6_seam.criterion(
            "each packet is reached by its link on the inbox",
            all(item["page_status"] == 200 and item["reached_from_the_inbox"] for item in submissions),
        ),
        m6_seam.criterion(
            "a payment-run request is reached by its link and offers the four outcomes",
            sorted(offered_on_the_run) == ["approve", "approve_lower", "more_evidence", "reject"],
        ),
        m6_seam.criterion(
            "the form offers exactly the four outcomes",
            all(sorted(found) == ["approve", "approve_lower", "more_evidence", "reject"] for found in offered),
            offered=offered,
        ),
        m6_seam.criterion(
            "4 of 4 submissions write their decision, the outcome that was submitted",
            len(submissions) == 4 and all(item["decisions"] == [item["outcome"]] for item in submissions),
        ),
        m6_seam.criterion(
            "approve pays the packet amount", by["approve"]["paid_cents"] == [by["approve"]["packet_amount_cents"]]
        ),
        m6_seam.criterion(
            "lower pays the entered lower amount",
            by["approve_lower"]["paid_cents"] == [by["approve_lower"]["lower_amount_cents"]],
        ),
        m6_seam.criterion(
            "reject and more evidence pay nothing",
            not by["reject"]["paid_cents"] and not by["more_evidence"]["paid_cents"],
        ),
        m6_seam.criterion(
            "more evidence raises the plan version by 1",
            by["more_evidence"]["plan_version_after"] == by["more_evidence"]["plan_version_before"] + 1,
        ),
    ]
    document = m6_seam.result(
        "T-HITL-09",
        criteria,
        submissions=submissions,
        browser=BROWSER,
        label=LABEL,
        stack=compose.identity,
    )
    write(out, "t-hitl-09.json", document)
    return {**document, "pass": document["pass"], "t_hitl_14": versions["pass"]}


# ---------------------------------------------------------------------------------------------------------
# drills


def interrupt_marker(stack: m6_seam.Stack, case: Mapping[str, Any]) -> Any:
    """When the case reached its interrupt: the time of the interrupt node's last event."""
    marker = m6_seam.one(
        stack,
        "SELECT max(occurred_at) AS at FROM telemetry.tool_calls WHERE case_id = %s AND payload->>'tool' = 'interrupt'",
        [case["case_id"]],
    )
    return (marker or {}).get("at")


def waiting_state(stack: m6_seam.Stack, case: Mapping[str, Any], at: Any) -> dict[str, Any]:
    """What a parked case holds: its pending interrupt and next node, and the events, model calls, interrupt runs,
    requests and payments after the given time, which is one marker for every reading of a trial."""
    values, nodes = m6_seam.pending_interrupt(stack, case["case_id"])
    later = m6_seam.one(
        stack,
        "SELECT (SELECT count(*) FROM telemetry.trace_events WHERE case_id = %s AND occurred_at > %s)"
        " + (SELECT count(*) FROM telemetry.tool_calls WHERE case_id = %s AND occurred_at > %s"
        " AND payload->>'service' = 'desk') AS n",
        [case["case_id"], at, case["case_id"], at],
    )
    calls = m6_seam.one(
        stack,
        "SELECT count(*) AS n FROM telemetry.model_calls WHERE case_id = %s AND occurred_at > %s",
        [case["case_id"], at],
    )
    return {
        "pending_interrupts": len(values),
        "payload_keys": sorted(values[0]) if values else [],
        "next": list(nodes),
        "later_node_events": int((later or {}).get("n") or 0),
        "model_calls_since_interrupt": int((calls or {}).get("n") or 0),
        "interrupt_node_runs": m6_seam.interrupt_events(stack, case["case_id"]),
        "requests": m6_seam.counts(stack, case["case_id"])["cases.approval_requests"],
        "case_status": m6_seam.case_row(stack, case["case_id"]).get("status"),
        "payments": m6_seam.counts(stack, case["case_id"])["erp.payments"],
    }


def settled(stack: m6_seam.Stack, case_id: str, timeout: float = 120.0) -> dict[str, Any]:
    """Ticks gate and desk, with pauses, until the case is finalized or the time is up; then its seam counts. A
    killed process can hold a case's lock until its database session ends, so the wait is in seconds, not rounds."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and m6_seam.case_row(stack, case_id).get("status") != "finalized":
        m6_seam.tick(stack)
        time.sleep(2)
    state = m6_seam.counts(stack, case_id)
    row = m6_seam.case_row(stack, case_id)
    return {
        "decisions": state["approvals.decisions"],
        "payments": state["erp.payments"],
        "case_status": row.get("status"),
        "final_outcome": row.get("final_outcome"),
        "pass": state["approvals.decisions"] == 1 and state["erp.payments"] == 1 and row.get("status") == "finalized",
    }


def fresh_case(compose: Compose, stack: m6_seam.Stack) -> tuple[m6_seam.Stack, dict[str, Any]]:
    """A paying case at the interrupt; a new database when the development tasks of this one are used up."""
    try:
        return stack, m6_seam.take_case(stack)
    except m6_seam.SeamCheckError:
        compose.fresh()
        stack = compose.stack()
        return stack, m6_seam.take_case(stack)


def part_restart(compose: Compose, out: Path, trials: int = 20) -> dict[str, Any]:
    compose.fresh()
    stack = compose.stack()
    log = []
    for index in range(trials):
        stack, case = fresh_case(compose, stack)
        marker = interrupt_marker(stack, case)
        # Both services' background work runs while the case waits, before and after the restart, as the deployed
        # scheduler runs it.
        ticks = [m6_seam.tick_ran(m6_seam.tick(stack))]
        before = waiting_state(stack, case, marker)
        compose.docker("restart", "-t", "20", compose.container("desk"), compose.container("gate"))
        compose.wait()
        ticks += [m6_seam.tick_ran(m6_seam.tick(stack)) for _ in range(2)]
        after = waiting_state(stack, case, marker)
        with m6_seam.session(stack.gate_url, CONTROLLER) as gate:
            answer = m6_seam.submit(gate, case["request_id"], "approve")
        end = settled(stack, case["case_id"])
        # The approval resumed the interrupt in the thread: the node ran once more, and the thread ended. Its last
        # checkpoint is stored after the case row is finalized, so the thread is read until it shows that.
        resumed = until(lambda: m6_seam.pending_interrupt(stack, case["case_id"]) == ([], ()), 30)  # noqa: B023
        end["thread_ended"] = resumed
        end["interrupt_node_runs"] = m6_seam.interrupt_events(stack, case["case_id"])
        end["requests"] = m6_seam.counts(stack, case["case_id"])["cases.approval_requests"]
        ok = (
            all(
                item["pending_interrupts"] == 1
                and item["next"] == ["interrupt"]
                and item["later_node_events"] == 0
                and item["model_calls_since_interrupt"] == 0
                and item["interrupt_node_runs"] == 1
                and item["requests"] == 1
                and item["case_status"] == "waiting_approval"
                and item["payments"] == 0
                for item in (before, after)
            )
            and marker is not None
            and all(ticks)
            and end["thread_ended"]
            and end["interrupt_node_runs"] == 2
            and end["requests"] == 1
            and answer.status_code == 303
            and end["pass"]
        )
        log.append(
            {
                "trial": index + 1,
                "task": case["task_id"],
                "interrupt_at": str(marker),
                "ticks_ran": ticks,
                "before_restart": before,
                "after_restart": after,
                "approve_http_status": answer.status_code,
                "end": end,
                "pass": ok,
            }
        )
    passed = sum(1 for item in log if item["pass"])
    document = m6_seam.result(
        "T-HITL-06",
        [
            m6_seam.criterion(
                f"{passed} of {trials} trials: one pending interrupt survives the restart, then 1 decision, 1 payment"
                " and a finalized case",
                passed == trials == 20,
            )
        ],
        trials=log,
        label=DRILL_LABEL,
        stack=compose.identity,
    )
    write(out, "t-hitl-06.json", document)
    return document


@contextmanager
def drill_trigger(compose: Compose, table: str, condition: str, seconds: int = 12) -> Iterator[None]:
    """A short-lived trigger that sleeps inside the statement that matches the condition, so that a process can be
    killed at that moment. Created by the administrator in the local stack's database and always dropped. The sleep
    stays under the services' statement timeout (15 s), so the statement is still running when the kill comes."""
    name = f"m6_drill_{uuid.uuid4().hex[:8]}"
    schema = table.split(".")[0]
    with compose.admin() as connection:
        connection.execute(
            f"CREATE FUNCTION {schema}.{name}() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN IF {condition} THEN"
            f" PERFORM pg_sleep({seconds}); END IF; RETURN NEW; END; $$"
        )
        connection.execute(
            f"CREATE TRIGGER {name} BEFORE INSERT OR UPDATE ON {table} FOR EACH ROW EXECUTE FUNCTION {schema}.{name}()"
        )
    try:
        yield
    finally:
        with compose.admin() as connection:
            connection.execute(f"DROP TRIGGER IF EXISTS {name} ON {table}")
            connection.execute(f"DROP FUNCTION IF EXISTS {schema}.{name}()")


def until(predicate: Callable[[], bool], timeout: float = 60.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.2)
    return predicate()


def background(target: Callable[[], Any]) -> threading.Thread:
    def quiet() -> None:
        try:
            target()
        except Exception:  # the process it talks to is killed on purpose
            return

    thread = threading.Thread(target=quiet, daemon=True)
    thread.start()
    return thread


def waiting_on(compose: Compose, role: str, kind: str) -> bool:
    with compose.admin() as connection:
        row = connection.execute(
            "SELECT count(*) AS n FROM pg_stat_activity WHERE usename = %s AND wait_event_type = %s", [role, kind]
        ).fetchone()
    return int(row["n"]) > 0


# Stands in desk's place on the stack's network: it accepts every connection, prints the request line and never answers.
LISTENER = """
import socket, threading, time
server = socket.create_server(("", 8080), backlog=16)
print("listening", flush=True)
def hold(peer):
    print(peer.recv(4096).split(b"\\r\\n")[0].decode("ascii", "replace"), flush=True)
    time.sleep(600)
while True:
    threading.Thread(target=hold, args=(server.accept()[0],), daemon=True).start()
"""


@contextmanager
def listener_in_desks_place(compose: Compose) -> Iterator[Callable[[], str]]:
    """Runs LISTENER under desk's network name, with desk stopped; yields how to read what it printed."""
    gate = compose.container("gate")
    image = compose.docker("inspect", gate, "--format", "{{.Image}}").strip()
    network = compose.docker(
        "inspect", gate, "--format", "{{range $name, $_ := .NetworkSettings.Networks}}{{$name}} {{end}}"
    ).split()[0]
    name = f"{compose.project}-listener"
    compose.docker("stop", "-t", "5", compose.container("desk"))
    compose.docker(
        "run", "-d", "--rm", "--name", name, "--network", network, "--network-alias", "desk", "--entrypoint", "python",
        image, "-c", LISTENER,
    )  # fmt: skip
    try:
        if not until(lambda: "listening" in compose.docker("logs", name, check=False), timeout=30):
            raise RunError("the listener did not start")
        yield lambda: compose.docker("logs", name, check=False)
    finally:
        compose.docker("stop", "-t", "0", name, check=False)


def seam_at_kill(stack: m6_seam.Stack, case: Mapping[str, Any]) -> dict[str, Any]:
    """What the database holds of a decided case right after a kill: the decision, the payment, the outbox row's
    delivery and attempts, the case's status and how often its interrupt node ran."""
    outbox = m6_seam.one(
        stack,
        "SELECT (delivered_at IS NOT NULL) AS delivered, attempts FROM approvals.outbox WHERE case_id = %s",
        [case["case_id"]],
    )
    found = m6_seam.counts(stack, case["case_id"])
    return {
        "decisions": found["approvals.decisions"],
        "payments": found["erp.payments"],
        "outbox": outbox,
        "case_status": m6_seam.case_row(stack, case["case_id"]).get("status"),
        "interrupt_node_runs": m6_seam.interrupt_events(stack, case["case_id"]),
    }


def decided_and_undelivered(state: Mapping[str, Any]) -> bool:
    """The decision is committed with its payment, no delivery was attempted to its end, and desk resumed nothing."""
    return bool(
        state["decisions"] == state["payments"] == 1
        and state["outbox"] == {"delivered": False, "attempts": 0}
        and state["case_status"] == "waiting_approval"
        and state["interrupt_node_runs"] == 1
    )


def approve_in_background(stack: m6_seam.Stack, case: Mapping[str, Any]) -> None:
    client = m6_seam.signed_in(stack.gate_url, CONTROLLER)
    page = m6_seam.packet_page(client, case["request_id"])
    background(lambda: m6_seam.submit(client, case["request_id"], "approve", page=page))


def crash_trial(
    compose: Compose, stack: m6_seam.Stack, boundary: str, reference: Mapping[str, Mapping[str, Any]]
) -> tuple[m6_seam.Stack, dict[str, Any]]:
    """One trial. A trial counts only when the process was killed at its boundary, which the database shows (held), and
    never by its end state alone. reference holds what each task proposes when nothing crashes."""
    if boundary in ("before_request_row", "after_request_row"):
        return request_row_trial(compose, stack, boundary, reference)
    desk, gate = compose.container("desk"), compose.container("gate")
    stack, case = fresh_case(compose, stack)
    record: dict[str, Any] = {"boundary": boundary, "task": case["task_id"]}
    if boundary == "after_gate_commit":
        # gate's first write after its decision transaction is the trace of the decision: gate is killed inside it, so
        # after the commit and before its first delivery, with desk up.
        condition = f"NEW.payload->>'tool' = 'record_decision' AND NEW.case_id = '{case['case_id']}'"
        with drill_trigger(compose, "telemetry.tool_calls", condition):
            approve_in_background(stack, case)
            waited = until(lambda: waiting_on(compose, "gate_rw", "Timeout"))
            compose.docker("kill", "--signal", "KILL", gate)
            record["at_kill"] = seam_at_kill(stack, case)
        record["held"] = waited and decided_and_undelivered(record["at_kill"])
        compose.docker("start", gate)
    elif boundary == "before_resume_delivered":
        # gate sends the resume to a listener that answers nothing and is killed while it waits: desk never saw it.
        with listener_in_desks_place(compose) as printed:
            approve_in_background(stack, case)
            waited = until(lambda: "POST /internal/resume" in printed())
            compose.docker("kill", "--signal", "KILL", gate)
            record["at_kill"] = seam_at_kill(stack, case)
        record["held"] = waited and decided_and_undelivered(record["at_kill"])
        compose.docker("start", desk, gate)
    else:  # during_resume: desk dies while it finalizes the case after reading the decision
        condition = f"NEW.status = 'finalized' AND NEW.case_id = '{case['case_id']}'::uuid"
        with drill_trigger(compose, "cases.cases", condition):
            approve_in_background(stack, case)
            waited = until(lambda: waiting_on(compose, "desk_rw", "Timeout"))
            compose.docker("kill", "--signal", "KILL", desk)
            record["at_kill"] = seam_at_kill(stack, case)
        at = record["at_kill"]
        record["held"] = (
            waited
            and at["decisions"] == at["payments"] == 1
            and at["case_status"] != "finalized"
            and at["interrupt_node_runs"] == 2
        )
        compose.docker("start", desk)
    compose.wait()
    record["end"] = end = settled(stack, case["case_id"])
    record["requests"] = m6_seam.counts(stack, case["case_id"])["cases.approval_requests"]
    record["delivered"] = until(lambda: bool((seam_at_kill(stack, case)["outbox"] or {}).get("delivered")), 30)
    record["pass"] = bool(record["held"]) and record["requests"] == 1 and record["delivered"] and bool(end["pass"])
    return stack, record


def request_row_trial(
    compose: Compose, stack: m6_seam.Stack, boundary: str, reference: Mapping[str, Mapping[str, Any]]
) -> tuple[m6_seam.Stack, dict[str, Any]]:
    """desk is killed before or after the request row of a case it just took in, and the case goes on from there."""
    desk = compose.container("desk")
    record: dict[str, Any] = {"boundary": boundary}
    task = next((task for task in stack.tasks if task in reference and task not in stack.used_tasks), None)
    if task is None:
        compose.fresh()
        stack = compose.stack()
        task = next(task for task in stack.tasks if task in reference)
    record["task"] = task
    stack.used_tasks.add(task)
    if boundary == "before_request_row":
        with compose.admin() as holder:
            holder.execute("BEGIN")
            holder.execute("LOCK TABLE cases.approval_requests IN SHARE ROW EXCLUSIVE MODE")
            background(lambda: m6_seam.upload(stack, task))
            record["held"] = until(lambda: waiting_on(compose, "desk_rw", "Lock"))
            compose.docker("kill", "--signal", "KILL", desk)
            holder.execute("ROLLBACK")
    else:
        # The graph's start step writes this channel too (as null), before any node ran, so the trigger also asks
        # that the case's request row is committed: the write it then holds is the request node's own.
        condition = (
            "NEW.channel = 'approval_request_id' AND EXISTS (SELECT 1 FROM cases.approval_requests r"
            " WHERE 'case:' || r.case_id::text = NEW.thread_id)"
        )
        with drill_trigger(compose, "checkpoint.checkpoint_writes", condition):
            background(lambda: m6_seam.upload(stack, task))
            record["held"] = until(lambda: waiting_on(compose, "desk_rw", "Timeout"))
            compose.docker("kill", "--signal", "KILL", desk)
    compose.docker("start", desk)
    compose.wait()
    case_row = (
        m6_seam.one(
            stack,
            "SELECT c.case_id::text AS case_id FROM cases.cases c"
            " JOIN cases.invoice_uploads u ON u.case_id = c.case_id"
            " ORDER BY u.uploaded_at DESC LIMIT 1",
        )
        or {}
    )
    case_id = str(case_row.get("case_id") or "")
    record["case_found_after_restart"] = bool(case_id)
    record["request_rows_at_restart"] = (
        m6_seam.one(stack, "SELECT count(*) AS n FROM cases.approval_requests WHERE case_id = %s", [case_id]) or {}
    ).get("n")
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline and (m6_seam.latest_request(stack, case_id) or {}).get("status") != "pending":
        m6_seam.tick(stack)
        time.sleep(2)
    request = m6_seam.latest_request(stack, case_id) or {}
    case = {"case_id": case_id, **request, "task_id": task}
    # The database shows which side of the request row the kill fell on, and what the case proposes afterwards must be
    # what the task proposes when nothing crashes; anything else is a failed trial, never a skipped one.
    record["at_boundary"] = record["request_rows_at_restart"] == (boundary == "after_request_row")
    record["request_status"] = request.get("status")
    record["proposed"] = {key: request.get(key) for key in PROPOSAL_KEYS}
    record["proposed_without_a_crash"] = dict(reference[task])
    record["requests"] = m6_seam.counts(stack, case_id)["cases.approval_requests"]
    if (
        not record["at_boundary"]
        or record["request_status"] != "pending"
        or record["proposed"] != record["proposed_without_a_crash"]
        or record["requests"] != 1
    ):
        record["pass"] = False
        return stack, record
    if request["proposed_decision"] not in ("pay_in_full", "pay_in_part"):
        record["skipped"] = "the task proposes no payment without a crash either; the trial is made again"
        return stack, record
    with m6_seam.session(stack.gate_url, CONTROLLER) as client:
        record["approve_http_status"] = m6_seam.submit(client, case["request_id"], "approve").status_code
    record["end"] = end = settled(stack, case_id)
    record["requests"] = m6_seam.counts(stack, case_id)["cases.approval_requests"]
    record["pass"] = bool(record["held"]) and record["requests"] == 1 and bool(end["pass"])
    return stack, record


PROPOSAL_KEYS = ("proposed_decision", "amount_cents", "route", "account_id", "vendor_id")


def proposals_without_a_crash(stack: m6_seam.Stack, n: int = 24) -> dict[str, dict[str, Any]]:
    """What the first development tasks propose when nothing crashes, of those that wait at approval."""
    found = {}
    for task in stack.tasks[:n]:
        request = m6_seam.latest_request(stack, str(m6_seam.upload(stack, task).get("case_id") or uuid.uuid4()))
        if request is not None and request["status"] == "pending":
            found[task] = {key: request[key] for key in PROPOSAL_KEYS}
    return found


def part_crash(compose: Compose, out: Path, per_boundary: int = 3, doubles: int = 5) -> dict[str, Any]:
    compose.fresh()
    reference = proposals_without_a_crash(compose.stack())
    compose.fresh()
    stack = compose.stack()
    trials: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for boundary in BOUNDARIES:
        made = 0
        while made < per_boundary:
            stack, record = crash_trial(compose, stack, boundary, reference)
            (skipped if "skipped" in record else trials).append(record)
            made += "skipped" not in record
            write(out, "t-hitl-07-crash-progress.json", {"trials": trials, "skipped": skipped})
    for _ in range(doubles):
        stack, case = fresh_case(compose, stack)
        pair = m6_seam.double_submit(stack, case, CONTROLLER)
        end = settled(stack, case["case_id"])
        trials.append(
            {"boundary": "concurrent double submit", **pair, "end": end, "pass": pair["pass"] and end["pass"]}
        )
    passed = sum(1 for trial in trials if trial["pass"])
    covered = sorted({trial["boundary"] for trial in trials})
    document = m6_seam.result(
        "T-HITL-07",
        [
            m6_seam.criterion(
                f"{passed} of {len(trials)} trials end with exactly 1 decision, 1 payment and a finalized case",
                passed == len(trials) == 20,
            ),
            m6_seam.criterion(
                "the trials cover the five boundaries and the double submit", len(covered) == 6, covered=covered
            ),
        ],
        part="crash trials",
        trials=trials,
        skipped=skipped,
        label=DRILL_LABEL,
        stack=compose.identity,
    )
    write(out, "t-hitl-07-crash.json", document)
    return document


def part_pairs(compose: Compose, out: Path, pairs: int = 200) -> dict[str, Any]:
    compose.fresh()
    stack = compose.stack()
    log: list[dict[str, Any]] = []
    databases = 1
    while len(log) < pairs:
        try:
            case = m6_seam.take_case(stack, route=None)
        except m6_seam.SeamCheckError:
            compose.fresh()
            stack = compose.stack()
            databases += 1
            continue
        log.append(m6_seam.double_submit(stack, case, CONTROLLER))
        write(out, "t-hitl-07-pairs-progress.json", {"pairs": log, "fresh_databases": databases})
    passed = sum(1 for item in log if item["pass"])
    document = m6_seam.result(
        "T-HITL-07",
        [
            m6_seam.criterion(
                f"{passed} of {pairs} barrier-synchronized double submits end with exactly 1 decision and 1 payment",
                passed == pairs >= 200,
            )
        ],
        part="barrier-synchronized double submits",
        pairs=log,
        fresh_databases=databases,
        label=DRILL_LABEL,
        stack=compose.identity,
    )
    write(out, "t-hitl-07-pairs.json", document)
    return document


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--out", required=True, type=Path, help="the folder of the result files, outside the repository"
    )
    parser.add_argument("--stack-root", required=True, type=Path, help="the clean export whose images compose_up built")
    parser.add_argument("--part", action="append", choices=("seam", "browser", "restart", "crash", "pairs"))
    parser.add_argument("--check", action="append", help="with --part seam: run only this check; repeatable")
    parser.add_argument("--browser", help="the Chrome binary for --part browser")
    parser.add_argument("--pairs", type=int, default=200)
    arguments = parser.parse_args(argv)
    out = arguments.out.resolve()
    if out == ASSIGNMENT or ASSIGNMENT in out.parents:
        print("--out must lie outside the repository", file=sys.stderr)
        return 2
    out.mkdir(parents=True, exist_ok=True)
    compose = Compose(arguments.stack_root.resolve())
    status = 0
    summary: dict[str, Any] = {"schema": "a4-m6-checks/1", "started_utc": utc_now(), "parts": {}}
    for part in arguments.part or ["seam"]:
        try:
            if part == "seam":
                found = part_seam(compose, out, arguments.check)
                summary["parts"][part] = {item["check"]: item["pass"] for item in found}
                status |= 0 if all(item["pass"] for item in found) else 1
            elif part == "browser":
                if not arguments.browser:
                    raise RunError("--part browser needs --browser")
                document = part_browser(compose, out, arguments.browser)
                summary["parts"][part] = {"T-HITL-09": document["pass"], "T-HITL-14": document["t_hitl_14"]}
                status |= 0 if document["pass"] and document["t_hitl_14"] else 1
            elif part == "restart":
                document = part_restart(compose, out)
                summary["parts"][part] = {"T-HITL-06": document["pass"]}
                status |= 0 if document["pass"] else 1
            elif part == "crash":
                document = part_crash(compose, out)
                summary["parts"][part] = {"T-HITL-07 crash trials": document["pass"]}
                status |= 0 if document["pass"] else 1
            else:
                document = part_pairs(compose, out, arguments.pairs)
                summary["parts"][part] = {"T-HITL-07 pairs": document["pass"]}
                status |= 0 if document["pass"] else 1
        except (RunError, m6_seam.SeamCheckError) as error:
            summary["parts"][part] = {"error": str(error)}
            status = 1
    summary["finished_utc"] = utc_now()
    summary["stack"] = compose.identity
    write(out, f"summary-{'-'.join(arguments.part or ['seam'])}.json", summary)
    print(json.dumps(summary, indent=2, sort_keys=True, default=str))
    return status


if __name__ == "__main__":
    raise SystemExit(main())
