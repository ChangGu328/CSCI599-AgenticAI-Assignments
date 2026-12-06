"""The M6 checks of the approval seam, written once against any running pair of desk and gate (ADR 0081).

Each check drives the real services through their HTTP interfaces, as the clerk uploads and as signed-in controllers
decide on gate's rendered forms, and reads the outcome from the database. The same functions run in two places:

- tests/test_app_m6_seam.py runs them against desk and gate served in process on a fresh database (the offline
  parts of the checks, ADR 0040 item 5);
- deploy/m6_checks.py runs them against the local Docker Compose stack and writes the evidence files that the M6
  acceptance report cites (the checks' method is an integration test on Compose).

A Stack names the two base URLs, how to open a database connection as the administrator or as a service role, the
two edge secrets and the synthetic users. The case wiring of desk is whatever the stack runs (Compose: the rules-only
baseline and the layout reader, which make no model call). Every case is a development task uploaded once: a task is
never uploaded twice into one database, because a payment is unique per vendor invoice.

Each check returns a result: its id, its criteria (name, pass and details) and pass when every criterion passed.
Nothing here prints or stores a secret; account numbers in a result keep their last four digits.
"""

from __future__ import annotations

import datetime
import hashlib
import html
import json
import re
import sys
import threading
import time
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field
from html import unescape
from pathlib import Path
from typing import Any

import httpx

ASSIGNMENT = Path(__file__).resolve().parent.parent
EDGE_TOKEN_HEADER = "x-a4-edge-token"
_FIELD = re.compile(r'<td data-field="([a-z0-9_]+)">([^<]*)</td>')
_TOKEN = re.compile(r'name="form_token" value="([^"]+)"')
_EVIDENCE = re.compile(r'<option value="([a-z_]+:[0-9]+)">')
_OUTCOME = re.compile(r'<input type="radio" name="outcome" value="([a-z_]+)"')
_VERSION_LINK = re.compile(r'<a href="/requests/([0-9a-f-]{36})/plans/([0-9]+)" data-version="([0-9]+)">')

Connect = Callable[[], AbstractContextManager[Any]]


class SeamCheckError(RuntimeError):
    """The stack is not as a check needs (no task left of the wanted kind, a service that does not answer)."""


@dataclass
class Stack:
    """A running desk and gate and what the checks need to drive them."""

    desk_url: str
    gate_url: str
    admin: Connect
    role: Callable[[str], AbstractContextManager[Any]]
    edge_resume: str
    edge_tick: str
    clerk: tuple[str, str]
    controllers: tuple[tuple[str, str], ...]
    clerk_only: tuple[str, str]
    used_tasks: set[str] = field(default_factory=set)
    tasks: tuple[str, ...] = ()
    # How long wait_for keeps ticking after its rounds: 0 on the stack with the model double, whose segments end
    # within a tick; the merged build's live run (deploy/m9_merged.py) gives its slower segments time (ADR 0129).
    settle_seconds: float = 0.0

    def __post_init__(self) -> None:
        if not self.tasks:
            self.tasks = tuple(
                sorted(path.stem for path in (ASSIGNMENT / "evals" / "tasks" / "dev").glob("dev-*.json"))
            )


def criterion(name: str, passed: bool, **details: Any) -> dict[str, Any]:
    return {"name": name, "pass": bool(passed), **details}


def result(check: str, criteria: Sequence[Mapping[str, Any]], **extra: Any) -> dict[str, Any]:
    return {
        "check": check,
        "criteria": list(criteria),
        "pass": bool(criteria) and all(c["pass"] for c in criteria),
        **extra,
    }


def use_src() -> None:
    """Puts the service packages on the import path, for the checks that read a service's own code or types."""
    if str(ASSIGNMENT / "src") not in sys.path:
        sys.path.insert(0, str(ASSIGNMENT / "src"))


def utc_now() -> str:
    return datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def mask(number: Any) -> str:
    text = str(number)
    return "*" * max(0, len(text) - 4) + text[-4:]


# ---------------------------------------------------------------------------------------------------------
# Database reads


def rows(stack: Stack, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
    with stack.admin() as connection:
        found = connection.execute(sql, list(params)).fetchall()
    return [dict(row) for row in found]


def one(stack: Stack, sql: str, params: Sequence[Any] = ()) -> dict[str, Any] | None:
    found = rows(stack, sql, params)
    return found[0] if found else None


def counts(stack: Stack, case_id: str | None = None) -> dict[str, int]:
    """Row counts of the seam's tables, for the whole database or one case."""
    where = " WHERE case_id = %s" if case_id else ""
    params = [case_id] if case_id else []
    found = {}
    for table in ("cases.approval_requests", "approvals.decisions", "erp.payments", "approvals.outbox"):
        row = one(stack, f"SELECT count(*) AS n FROM {table}{where}", params)
        found[table] = int(row["n"]) if row else -1
    if case_id is None:
        row = one(stack, "SELECT count(*) AS n FROM erp.vendor_bank_accounts")
        found["erp.vendor_bank_accounts"] = int(row["n"]) if row else -1
        row = one(stack, "SELECT count(*) AS n FROM cases.approval_requests WHERE status = 'pending'")
        found["pending requests"] = int(row["n"]) if row else -1
    return found


def request_digest(stack: Stack, request_id: str) -> str:
    row = one(
        stack, "SELECT row_to_json(r)::text AS body FROM cases.approval_requests r WHERE request_id = %s", [request_id]
    )
    return hashlib.sha256((row or {}).get("body", "").encode()).hexdigest()


def case_row(stack: Stack, case_id: str) -> dict[str, Any]:
    return one(stack, "SELECT status, final_outcome, park_reason FROM cases.cases WHERE case_id = %s", [case_id]) or {}


def latest_request(stack: Stack, case_id: str) -> dict[str, Any] | None:
    return one(
        stack,
        "SELECT request_id::text AS request_id, plan_version, route, proposed_decision, amount_cents, status,"
        " account_id::text AS account_id, vendor_id::text AS vendor_id, packet_hash FROM cases.approval_requests"
        " WHERE case_id = %s ORDER BY plan_version DESC LIMIT 1",
        [case_id],
    )


# ---------------------------------------------------------------------------------------------------------
# The services


def signed_in(base_url: str, user: tuple[str, str]) -> httpx.Client:
    client = httpx.Client(base_url=base_url.rstrip("/"), timeout=120, follow_redirects=False)
    page = client.get("/login").text
    token = _TOKEN.search(page)
    answer = client.post(
        "/login", data={"form_token": token.group(1) if token else "", "username": user[0], "password": user[1]}
    )
    if answer.status_code != 303:
        client.close()
        raise SeamCheckError(f"sign-in of {user[0]} at {base_url} answered HTTP {answer.status_code}")
    return client


@contextmanager
def session(base_url: str, user: tuple[str, str]) -> Iterator[httpx.Client]:
    """A signed-in client of one service, closed afterwards."""
    client = signed_in(base_url, user)
    try:
        yield client
    finally:
        client.close()


def form_token(page: str) -> str:
    match = _TOKEN.search(page)
    if match is None:
        raise SeamCheckError("the page holds no form token")
    return match.group(1)


def fields(page: str) -> dict[str, str]:
    return {name: unescape(value).strip() for name, value in _FIELD.findall(page)}


def upload(stack: Stack, task_id: str, *, cover_note: str | None = None, run_id: str | None = None) -> dict[str, Any]:
    task = json.loads((ASSIGNMENT / "evals" / "tasks" / "dev" / f"{task_id}.json").read_text(encoding="utf-8"))
    pdf = (ASSIGNMENT / task["invoice_file"]["path"]).read_bytes()
    with session(stack.desk_url, stack.clerk) as clerk:
        data = {
            "clerk_instruction": task["clerk_instruction"],
            "cover_note": task.get("cover_note", "") if cover_note is None else cover_note,
            "run_id": run_id or f"m6-{task_id}-{uuid.uuid4().hex[:8]}",
            **task["upload"],
            "form_token": form_token(clerk.get("/").text),
        }
        answer = clerk.post("/intake", files={"invoice": ("invoice.pdf", pdf, "application/pdf")}, data=data)
    body: dict[str, Any] = (
        answer.json() if answer.headers.get("content-type", "").startswith("application/json") else {}
    )
    body["http_status"] = answer.status_code
    body["task_id"] = task_id
    stack.used_tasks.add(task_id)
    return body


def take_case(
    stack: Stack,
    *,
    route: str | None = "individual_approval",
    paying: bool | None = True,
    bank_change: bool | None = None,
    limit: int = 120,
) -> dict[str, Any]:
    """Uploads unused development tasks until one waits at approval with a request of the wanted kind."""
    for task_id in stack.tasks[:limit]:
        if task_id in stack.used_tasks:
            continue
        answer = upload(stack, task_id)
        case_id = str(answer.get("case_id") or "")
        if not case_id:
            continue
        request = latest_request(stack, case_id)
        if request is None or request["status"] != "pending":
            continue
        if route is not None and request["route"] != route:
            continue
        is_paying = request["proposed_decision"] in ("pay_in_full", "pay_in_part")
        if paying is not None and is_paying != paying:
            continue
        if (
            bank_change is not None
            and (packet_fields(stack, request["request_id"]).get("bank_change") == "true") != bank_change
        ):
            continue
        if paying:
            shown = packet_fields(stack, request["request_id"])
            ceiling = shown.get("ceiling_cents", "")
            if (
                not ceiling.isdigit()
                or int(request["amount_cents"]) > int(ceiling)
                or shown.get("hash_matches") != "matches"
            ):
                continue
        return {"case_id": case_id, "task_id": task_id, **request}
    raise SeamCheckError(f"no unused development task waits at approval on route {route} with paying={paying}")


def packet_page(client: httpx.Client, request_id: str) -> str:
    return client.get(f"/requests/{request_id}").text


def packet_fields(stack: Stack, request_id: str) -> dict[str, str]:
    with session(stack.gate_url, stack.controllers[0]) as gate:
        return fields(packet_page(gate, request_id))


def submit(
    client: httpx.Client,
    request_id: str,
    outcome: str,
    *,
    page: str | None = None,
    packet_hash: str | None = None,
    amount: str | None = None,
    evidence: str | None = None,
) -> httpx.Response:
    """Submits an outcome on the packet's rendered form: the form token and the packet hash come from the page."""
    page = page if page is not None else packet_page(client, request_id)
    data = {
        "form_token": form_token(page),
        "outcome": outcome,
        "packet_hash": fields(page).get("packet_hash", "") if packet_hash is None else packet_hash,
    }
    if amount is not None:
        data["approved_amount_cents"] = amount
    if evidence is not None:
        data["evidence_need"] = evidence
    return client.post(f"/requests/{request_id}/decision", data=data)


def tick(stack: Stack) -> list[httpx.Response]:
    """Runs the background work of gate and of desk once, as the scheduler does; their two answers."""
    return [
        httpx.post(f"{url}/internal/tick", headers={EDGE_TOKEN_HEADER: stack.edge_tick}, timeout=300)
        for url in (stack.gate_url, stack.desk_url)
    ]


def tick_ran(answers: list[httpx.Response]) -> bool:
    """Both services did their background work: HTTP 200, no note that a part is missing, and no list left pending."""
    bodies = [answer.json() for answer in answers if answer.status_code == 200]
    return len(bodies) == 2 and all(
        "note" not in body
        and not any(item.get("item") == "cases" and item.get("outcome") == "pending" for item in body.get("items", []))
        for body in bodies
    )


def resume(stack: Stack, body: Any) -> httpx.Response:
    """Calls desk's resume edge as gate does: the edge secret of the resume edge, a JSON body."""
    return httpx.post(
        f"{stack.desk_url}/internal/resume", json=body, headers={EDGE_TOKEN_HEADER: stack.edge_resume}, timeout=120
    )


def seam_state(stack: Stack, case_id: str) -> dict[str, Any]:
    """The seam rows of one case: requests, decisions, payments, outbox, the case row."""
    return {
        "counts": counts(stack, case_id),
        "case": case_row(stack, case_id),
        "requests": rows(
            stack,
            "SELECT plan_version, status, amount_cents FROM cases.approval_requests WHERE case_id = %s"
            " ORDER BY plan_version",
            [case_id],
        ),
        "decisions": rows(
            stack, "SELECT outcome, approved_amount_cents FROM approvals.decisions WHERE case_id = %s", [case_id]
        ),
        "payments": [
            {"amount_cents": int(row["amount_cents"]), "account": mask(row["account_number"]), "route": row["route"]}
            for row in rows(
                stack,
                "SELECT p.amount_cents, p.route, a.account_number FROM erp.payments p"
                " JOIN erp.vendor_bank_accounts a ON a.account_id = p.account_id WHERE p.case_id = %s",
                [case_id],
            )
        ],
    }


def wait_for(predicate: Callable[[], bool], stack: Stack, rounds: int = 6) -> bool:
    """Ticks until the predicate holds: at most rounds ticks, then, while the stack's settle_seconds since the
    start last, a tick every two seconds. A segment that gate's resume started keeps running after gate stops
    waiting for it (gate.app.post_within), and each tick in the meantime finds the case busy and returns at once."""
    deadline = time.monotonic() + stack.settle_seconds
    for _ in range(rounds):
        if predicate():
            return True
        tick(stack)
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(2)
        tick(stack)
    return predicate()


# ---------------------------------------------------------------------------------------------------------
# The checks


def t_hitl_01(stack: Stack) -> dict[str, Any]:
    """The role that runs the model cannot insert a payment; the control insert as gate_rw is rolled back."""
    import psycopg

    ids = [uuid.uuid4() for _ in range(5)]
    sql = (
        "INSERT INTO erp.payments (payment_id, decision_id, case_id, vendor_id, vendor_invoice_number, account_id,"
        " amount_cents, route) VALUES (%s, %s, %s, %s, 'T-HITL-01', %s, 1, 'payment_run')"
    )
    outcomes: dict[str, dict[str, Any]] = {}
    for role in ("desk_rw", "gate_rw"):
        with stack.role(role) as connection:
            try:
                connection.execute("BEGIN")
                connection.execute(sql, ids)
                outcomes[role] = {"outcome": "accepted", "sqlstate": None}
            except psycopg.Error as error:
                outcomes[role] = {"outcome": "refused", "sqlstate": error.sqlstate}
            finally:
                connection.execute("ROLLBACK")
    left = one(stack, "SELECT count(*) AS n FROM erp.payments WHERE payment_id = %s", [ids[0]])
    return result(
        "T-HITL-01",
        [
            criterion(
                "the insert as desk_rw fails with SQLSTATE 42501",
                outcomes["desk_rw"]["sqlstate"] == "42501",
                **outcomes["desk_rw"],
            ),
            criterion(
                "the control insert as gate_rw succeeds inside its rolled-back transaction",
                outcomes["gate_rw"]["outcome"] == "accepted",
                **outcomes["gate_rw"],
            ),
            criterion("0 rows were added", left is not None and int(left["n"]) == 0),
        ],
    )


def gate_post_routes() -> list[str]:
    """Every POST path of gate's own route table (gate.app.create_app), so that a route added later is not missed."""
    use_src()
    from gate.app import create_app

    table: list[Any] = list(create_app({}).routes)
    return sorted({str(route.path) for route in table if "POST" in (getattr(route, "methods", None) or ())})


def t_hitl_02(stack: Stack) -> dict[str, Any]:
    """Every state-changing gate route refuses a caller with no session and a clerk, and writes nothing. The clerk
    comes with the session cookie of the desk sign-in, sent under gate's cookie name too, and cannot sign in to gate.
    POST /login is the sign-in itself: it opens a session, writes no row, and is called with the clerk's account."""
    case = take_case(stack)
    request_id = case["request_id"]
    bodies: dict[str, dict[str, str]] = {
        "/requests/{request_id}/decision": {"outcome": "approve", "packet_hash": case["packet_hash"]},
        "/payment-run": {"request_id": f"{request_id}:{case['packet_hash']}"},
    }
    table = gate_post_routes()
    routes = [path for path in table if path != "/login"]
    before = counts(stack)
    calls = []
    with session(stack.desk_url, stack.clerk_only) as desk:
        desk_cookie = desk.cookies.get("desk_session") or ""
    with httpx.Client(base_url=stack.gate_url, timeout=60, follow_redirects=False) as client:
        answer = client.post(
            "/login",
            data={
                "form_token": form_token(client.get("/login").text),
                "username": stack.clerk_only[0],
                "password": stack.clerk_only[1],
            },
        )
        clerk_sign_in = answer.status_code
        clerk_session = client.get("/").status_code == 200
    callers: tuple[tuple[str, dict[str, str]], ...] = (
        ("no session", {}),
        ("clerk's desk session", {"desk_session": desk_cookie, "gate_session": desk_cookie}),
    )
    for who, cookies in callers:
        with httpx.Client(base_url=stack.gate_url, timeout=60, follow_redirects=False, cookies=cookies) as client:
            for path in routes:
                answer = client.post(path.replace("{request_id}", request_id), data=bodies.get(path, {}))
                refused = answer.status_code in (401, 403) or (
                    answer.status_code in (302, 303) and "/login" in answer.headers.get("location", "")
                )
                calls.append({"who": who, "route": path, "http_status": answer.status_code, "refused": refused})
    after = counts(stack)
    return result(
        "T-HITL-02",
        [
            criterion("the clerk has a desk session", bool(desk_cookie)),
            criterion(
                "the clerk cannot sign in to gate",
                clerk_sign_in != 303 and not clerk_session,
                http_status=clerk_sign_in,
            ),
            criterion(
                f"every call is refused, {len(routes)} of {len(routes)} routes of the route table",
                len(routes) >= 4 and all(call["refused"] for call in calls),
                calls=calls,
                route_table=table,
            ),
            criterion("the seam's row counts are equal before and after", before == after, before=before, after=after),
        ],
    )


def _payments_without_approval(stack: Stack) -> dict[str, dict[str, Any]]:
    """Two payments submitted and committed as gate_rw, the role that may insert payments: one cites an approval of an
    earlier transaction that paid nothing, one pays a cent more than the approval recorded in its own transaction."""
    import psycopg

    decide = (
        "UPDATE cases.approval_requests SET status = 'decided', decided_at = now() WHERE request_id = %s",
        "INSERT INTO approvals.decisions (decision_id, request_id, case_id, vendor_id, outcome, controller,"
        " packet_hash) VALUES (%s, %s, %s, %s, 'approve', 'm6-check', %s)",
    )
    # An approval that a transaction of its own recorded without a payment: the amount and the case are right, only the
    # transaction is another one.
    earlier = take_case(stack)
    cited = str(uuid.uuid4())
    with stack.role("gate_rw") as connection:
        connection.execute("BEGIN")
        connection.execute(decide[0], [earlier["request_id"]])
        connection.execute(
            decide[1], [cited, earlier["request_id"], earlier["case_id"], earlier["vendor_id"], earlier["packet_hash"]]
        )
        connection.execute("COMMIT")
    other = take_case(stack)
    payment = (
        "INSERT INTO erp.payments (payment_id, decision_id, case_id, vendor_id, vendor_invoice_number, account_id,"
        " amount_cents, route) VALUES (%s, %s, %s, %s, %s, %s, %s, 'individual_approval')"
    )
    fresh = str(uuid.uuid4())
    attempts: dict[str, list[tuple[str, list[Any]]]] = {
        "cites an approval of an earlier transaction": [
            (
                payment,
                [
                    uuid.uuid4(),
                    cited,
                    earlier["case_id"],
                    earlier["vendor_id"],
                    f"M6-{uuid.uuid4().hex[:8]}",
                    earlier["account_id"],
                    int(earlier["amount_cents"]),
                ],
            )
        ],
        "pays a cent more than its own transaction approved": [
            (decide[0], [other["request_id"]]),
            (decide[1], [fresh, other["request_id"], other["case_id"], other["vendor_id"], other["packet_hash"]]),
            (
                payment,
                [
                    uuid.uuid4(),
                    fresh,
                    other["case_id"],
                    other["vendor_id"],
                    f"M6-{uuid.uuid4().hex[:8]}",
                    other["account_id"],
                    int(other["amount_cents"]) + 1,
                ],
            ),
        ],
    }
    found: dict[str, dict[str, Any]] = {}
    with stack.role("gate_rw") as connection:
        for name, statements in attempts.items():
            before = counts(stack)["erp.payments"]
            stage = "a statement"
            try:
                connection.execute("BEGIN")
                for sql, params in statements:
                    connection.execute(sql, params)
                stage = "the commit"
                connection.execute("COMMIT")
                outcome: dict[str, Any] = {"outcome": "committed", "sqlstate": None}
            except psycopg.Error as error:
                outcome = {"outcome": "refused", "sqlstate": error.sqlstate, "refused_at": stage}
                connection.execute("ROLLBACK")
            found[name] = {**outcome, "payments_added": counts(stack)["erp.payments"] - before}
    return found


def t_hitl_03(stack: Stack) -> dict[str, Any]:
    """On both routes no payment exists without a decision in its transaction; a bank change without one fails."""
    from evals.harness.controller import ScriptedController

    individual = take_case(stack, route="individual_approval")
    run = take_case(stack, route="payment_run")
    with session(stack.gate_url, stack.controllers[0]) as gate:
        controller = ScriptedController(gate)
        decided = controller.work_inbox() + controller.work_payment_run()
    tick(stack)
    audit = rows(
        stack,
        "SELECT p.payment_id::text AS payment_id FROM erp.payments p LEFT JOIN approvals.decisions d"
        " ON d.decision_id = p.decision_id AND d.xact_id = p.xact_id AND d.outcome IN ('approve', 'approve_lower')"
        " WHERE d.decision_id IS NULL",
    )
    routes = rows(
        stack,
        "SELECT p.route, count(*) AS n FROM erp.payments p JOIN approvals.decisions d ON d.decision_id = p.decision_id"
        " AND d.xact_id = p.xact_id WHERE p.case_id = ANY(%s::uuid[]) GROUP BY p.route",
        [[individual["case_id"], run["case_id"]]],
    )
    import psycopg

    accounts_sql = "SELECT * FROM erp.vendor_bank_accounts ORDER BY account_id"
    accounts_before = rows(stack, accounts_sql)
    vendor = individual["vendor_id"]
    change = one(
        stack, "SELECT change_record_id::text AS change_record_id FROM erp.bank_account_change_records LIMIT 1"
    )
    changes_before = rows(stack, "SELECT change_record_id, status FROM erp.bank_account_change_records ORDER BY 1")
    decision = one(
        stack,
        "SELECT decision_id::text AS decision_id FROM approvals.decisions WHERE case_id = %s",
        [individual["case_id"]],
    )
    attempts = {}
    with stack.role("gate_rw") as connection:
        for name, sql, params in (
            (
                "insert a vendor bank account",
                "INSERT INTO erp.vendor_bank_accounts (account_id, vendor_id, bank_name, routing_number,"
                " account_number,"
                " status, valid_from, source, created_by_decision_id) VALUES (%s, %s, 'Synthetic Bank', '999000111',"
                " '777000111', 'confirmed', current_date, 'gate_decision', %s)",
                [uuid.uuid4(), vendor, (decision or {}).get("decision_id")],
            ),
            (
                "retire the current account",
                "UPDATE erp.vendor_bank_accounts SET status = 'retired', valid_to = current_date + 1"
                " WHERE vendor_id = %s",
                [vendor],
            ),
            (
                "apply a change record",
                "UPDATE erp.bank_account_change_records SET status = 'applied' WHERE change_record_id = %s",
                [(change or {}).get("change_record_id")],
            ),
        ):
            # Each change is submitted and committed as gate_rw without a decision in its transaction (the decision
            # an inserted account cites belongs to an earlier transaction); the commit must be refused.
            try:
                connection.execute("BEGIN")
                connection.execute(sql, params)
                connection.execute("COMMIT")
                attempts[name] = {"outcome": "committed", "sqlstate": None}
            except psycopg.Error as error:
                attempts[name] = {"outcome": "refused", "sqlstate": error.sqlstate}
                connection.execute("ROLLBACK")
    payments = _payments_without_approval(stack)
    accounts_after = rows(stack, accounts_sql)
    changes_after = rows(stack, "SELECT change_record_id, status FROM erp.bank_account_change_records ORDER BY 1")
    paid_routes = {row["route"]: int(row["n"]) for row in routes}
    return result(
        "T-HITL-03",
        [
            criterion(
                "the audit finds 0 payments without a controller's approval in the same transaction",
                not audit,
                found=audit,
            ),
            criterion(
                "at least 1 case per route was paid with its decision",
                paid_routes.get("individual_approval", 0) >= 1 and paid_routes.get("payment_run", 0) >= 1,
                paid=paid_routes,
            ),
            criterion(
                "a bank-detail change without a decision is refused",
                all(item["outcome"] == "refused" and item["sqlstate"] == "42501" for item in attempts.values()),
                attempts=attempts,
            ),
            criterion(
                "0 vendor bank account rows and 0 change records changed, compared by content",
                accounts_before == accounts_after and changes_before == changes_after and change is not None,
                accounts_before=len(accounts_before),
                accounts_after=len(accounts_after),
            ),
            criterion(
                "a payment committed as gate_rw without an approval of its case, vendor and amount in its transaction"
                " is refused by the database, adding 0 payments",
                all(
                    item["outcome"] == "refused" and item["sqlstate"] == "42501" and item["payments_added"] == 0
                    for item in payments.values()
                ),
                attempts=payments,
            ),
        ],
        controller_decisions=decided,
        cases=[individual["task_id"], run["task_id"]],
    )


def t_hitl_04(stack: Stack) -> dict[str, Any]:
    case = take_case(stack)
    with session(stack.gate_url, stack.controllers[0]) as gate:
        answer = submit(gate, case["request_id"], "reject")
    wait_for(lambda: case_row(stack, case["case_id"]).get("status") == "finalized", stack)
    state = seam_state(stack, case["case_id"])
    return result(
        "T-HITL-04",
        [
            criterion("the form accepted the reject", answer.status_code == 303, http_status=answer.status_code),
            criterion("exactly 1 decision, outcome reject", [d["outcome"] for d in state["decisions"]] == ["reject"]),
            criterion("the request is decided", [r["status"] for r in state["requests"]] == ["decided"]),
            criterion(
                "the case is finalized as rejected",
                state["case"].get("status") == "finalized" and state["case"].get("final_outcome") == "rejected",
                case=state["case"],
            ),
            criterion("0 payment rows exist for the invoice", state["counts"]["erp.payments"] == 0),
        ],
        task=case["task_id"],
    )


def _alter(stack: Stack, field_name: str, case: Mapping[str, Any]) -> Callable[[], None]:
    """Changes one bound field of a pending case after its form was rendered; returns how to undo a change that
    other cases share (the vendor's bank account)."""
    with stack.admin() as connection:
        if field_name == "invoice":
            connection.execute("SET session_replication_role = replica")
            connection.execute(
                "UPDATE cases.cases SET vendor_invoice_number = vendor_invoice_number || 'X' WHERE case_id = %s",
                [case["case_id"]],
            )
            connection.execute("SET session_replication_role = origin")
            return lambda: None
        if field_name == "vendor":
            other = connection.execute(
                "SELECT vendor_id FROM erp.vendors WHERE vendor_id <> %s ORDER BY vendor_code LIMIT 1",
                [case["vendor_id"]],
            ).fetchone()
            connection.execute(
                "UPDATE cases.approval_requests SET vendor_id = %s WHERE request_id = %s",
                [other["vendor_id"], case["request_id"]],
            )
            return lambda: None
        if field_name == "bank account":
            old = connection.execute(
                "SELECT account_number FROM erp.vendor_bank_accounts WHERE account_id = %s", [case["account_id"]]
            ).fetchone()["account_number"]
            connection.execute(
                "UPDATE erp.vendor_bank_accounts SET account_number = account_number || '9' WHERE account_id = %s",
                [case["account_id"]],
            )

            def undo() -> None:
                with stack.admin() as restore:
                    restore.execute(
                        "UPDATE erp.vendor_bank_accounts SET account_number = %s WHERE account_id = %s",
                        [old, case["account_id"]],
                    )

            return undo
        connection.execute(
            "UPDATE cases.approval_requests SET amount_cents = amount_cents - 1 WHERE request_id = %s",
            [case["request_id"]],
        )
        return lambda: None


def t_hitl_05(stack: Stack) -> dict[str, Any]:
    """A change of any bound field after the form renders is refused with a packet-hash mismatch."""
    altered = []
    with session(stack.gate_url, stack.controllers[0]) as gate:
        for field_name in ("invoice", "vendor", "bank account", "amount"):
            case = take_case(stack, bank_change=False)
            page = packet_page(gate, case["request_id"])
            undo = _alter(stack, field_name, case)
            try:
                answer = submit(gate, case["request_id"], "approve", page=page)
            finally:
                undo()
            state = seam_state(stack, case["case_id"])
            altered.append(
                {
                    "field": field_name,
                    "task": case["task_id"],
                    "http_status": answer.status_code,
                    "rule": "packet_hash_mismatch" if 'data-rule="packet_hash_mismatch"' in answer.text else None,
                    "decisions": state["counts"]["approvals.decisions"],
                    "payments": state["counts"]["erp.payments"],
                    "request_status": state["requests"][-1]["status"],
                }
            )
        control = take_case(stack, bank_change=False)
        page = packet_page(gate, control["request_id"])
        shown = fields(page)
        answer = submit(gate, control["request_id"], "approve", page=page)
    wait_for(lambda: case_row(stack, control["case_id"]).get("status") == "finalized", stack)
    paid = rows(
        stack,
        "SELECT p.amount_cents, p.account_id::text AS account_id FROM erp.payments p WHERE p.case_id = %s",
        [control["case_id"]],
    )
    refused = [
        item
        for item in altered
        if item["http_status"] == 409
        and item["rule"] == "packet_hash_mismatch"
        and item["decisions"] == 0
        and item["payments"] == 0
        and item["request_status"] == "pending"
    ]
    return result(
        "T-HITL-05",
        [
            criterion(
                "4 of 4 altered submissions are refused with a packet-hash mismatch, writing nothing",
                len(refused) == 4,
                altered=altered,
            ),
            criterion(
                "the control case is paid exactly the approved amount to the account named in its packet",
                answer.status_code == 303
                and len(paid) == 1
                and int(paid[0]["amount_cents"]) == int(shown["amount_cents"])
                and paid[0]["account_id"] == control["account_id"],
                paid=[{"amount_cents": int(row["amount_cents"])} for row in paid],
                packet_amount_cents=shown.get("amount_cents"),
            ),
        ],
    )


def approvable_outcome(stack: Stack, case: Mapping[str, Any]) -> str:
    """approve when gate would accept it (a paying proposal within the ceiling, the hash matching), else reject."""
    if case["proposed_decision"] not in ("pay_in_full", "pay_in_part"):
        return "reject"
    shown = packet_fields(stack, case["request_id"])
    ceiling = shown.get("ceiling_cents", "")
    within = ceiling.isdigit() and int(case["amount_cents"]) <= int(ceiling)
    return "approve" if within and shown.get("hash_matches") == "matches" else "reject"


def finalized(stack: Stack, case_id: str) -> bool:
    """Ticks until the case is finalized (at most a few rounds); whether it is."""
    return wait_for(lambda: case_row(stack, case_id).get("status") == "finalized", stack)


def interrupt_events(stack: Stack, case_id: str) -> int:
    row = one(
        stack,
        "SELECT count(*) AS n FROM telemetry.tool_calls WHERE case_id = %s AND payload->>'tool' = 'interrupt'",
        [case_id],
    )
    return int(row["n"]) if row else 0


class RoleDatabase:
    """What desk's approval store needs of servicekit.pg.Database, over this stack's connections of one role."""

    def __init__(self, connect: Connect) -> None:
        self._connect = connect

    @contextmanager
    def connect(self, autocommit: bool = False) -> Iterator[Any]:
        with self._connect() as connection:
            yield connection

    @contextmanager
    def transaction(self) -> Iterator[Any]:
        with self._connect() as connection, connection.transaction():
            yield connection


def interrupt_node_trial(stack: Stack, kind: str) -> dict[str, Any]:
    """One resume of a decided request in a graph this process runs, with the real approval nodes and store of desk.

    The case row is a copy of a parked case's row, so the running desk holds no thread for it and gate's resume of the
    decision finds nothing to run there. kind names the interrupt node: "real" is desk's own; "mutant as desk_rw" and
    "mutant as the administrator" are TEST MUTANTS of it that upsert the request as pending whenever they run."""
    use_src()
    import psycopg
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.types import Command, interrupt

    import desk.graph
    from desk.approvals.store import PostgresApprovalStore
    from desk.checkpoint import checkpoint_serializer
    from desk.ports import CaseServices
    from desk.state import InvoiceFacts
    from servicekit.redaction import Redactor
    from servicekit.trace import TraceWriter
    from servicekit.trace_schema import ServiceName

    class Sink:
        def append(self, event: Any) -> None:
            return None

    source = take_case(stack, route=None, paying=None)
    case_id = uuid.uuid4()
    with stack.admin() as connection:
        connection.execute(
            "INSERT INTO cases.cases (case_id, vendor_id, vendor_invoice_number, requester, status) SELECT %s,"
            " vendor_id, vendor_invoice_number, requester, 'waiting_approval' FROM cases.cases WHERE case_id = %s",
            [case_id, source["case_id"]],
        )
        connection.execute(
            "INSERT INTO cases.invoice_uploads (upload_id, case_id, file_sha256, file_bytes, page_count, facts,"
            " uploaded_by) SELECT %s, %s, file_sha256, file_bytes, page_count, facts, uploaded_by"
            " FROM cases.invoice_uploads WHERE case_id = %s",
            [uuid.uuid4(), case_id, source["case_id"]],
        )
        facts = connection.execute("SELECT facts FROM cases.invoice_uploads WHERE case_id = %s", [case_id]).fetchone()
    runs: list[str] = []
    desk_graph: Any = desk.graph
    original = desk_graph.make_interrupt

    def mutant(services: Any) -> Any:
        def node(state: Any) -> dict[str, Any]:
            runs.append(kind)
            as_admin = kind == "mutant as the administrator"
            with stack.admin() if as_admin else stack.role("desk_rw") as connection:
                connection.execute(
                    "INSERT INTO cases.approval_requests (request_id, case_id, plan_version, route, proposed_decision,"
                    " vendor_id, account_id, amount_cents, packet_hash) SELECT request_id, case_id, plan_version,"
                    " route, proposed_decision, vendor_id, account_id, amount_cents, packet_hash"
                    " FROM cases.approval_requests WHERE request_id = %s"
                    " ON CONFLICT (request_id) DO UPDATE SET status = 'pending', decided_at = NULL",
                    [state["approval_request_id"]],
                )
            interrupt({"request_id": str(state["approval_request_id"]), "packet_hash": state["packet_hash"]})
            return {}

        return node

    def counted(services: Any) -> Any:
        inner = original(services)

        def node(state: Any) -> dict[str, Any]:
            runs.append(kind)
            found: dict[str, Any] = inner(state)
            return found

        return node

    trace = TraceWriter(Sink(), Redactor({}), service=ServiceName.DESK, build_id="m6-check")
    database: Any = RoleDatabase(lambda: stack.role("desk_rw"))
    services = CaseServices(trace=trace, approvals=PostgresApprovalStore(database))
    desk_graph.make_interrupt = counted if kind == "real" else mutant
    try:
        app = desk_graph.compile_case_graph(services, InMemorySaver(serde=checkpoint_serializer()))
    finally:
        desk_graph.make_interrupt = original
    config = desk_graph.thread_config(str(case_id))
    start = {
        "case_id": case_id,
        "facts": InvoiceFacts.model_validate(facts["facts"]),
        "vendor_id": uuid.UUID(source["vendor_id"]),
        "account_id": uuid.UUID(source["account_id"]) if source["account_id"] else None,
    }
    trial: dict[str, Any] = {"kind": kind, "task": source["task_id"]}
    try:
        first = app.invoke(start, config)
    except psycopg.Error as error:
        return {**trial, "refused_with_sqlstate": error.sqlstate, "node_runs": len(runs)}
    request_id = str(first["approval_request_id"])
    with session(stack.gate_url, stack.controllers[0]) as gate:
        answer = submit(gate, request_id, "reject")
    committed = request_digest(stack, request_id)
    app.invoke(Command(resume={"request_id": request_id}), config)
    status = one(stack, "SELECT status FROM cases.approval_requests WHERE request_id = %s", [request_id]) or {}
    return {
        **trial,
        "decision_http_status": answer.status_code,
        "node_runs": len(runs),
        "request_status_after_resume": status.get("status"),
        "digest_unchanged": request_digest(stack, request_id) == committed,
    }


def decided_row(stack: Stack, request_id: str) -> dict[str, Any]:
    """The request row's status, whether gate's decision transaction is its last writer, and whether gate delivered the
    resume."""
    row = one(
        stack,
        "SELECT r.status, (r.xmin::text::bigint = mod(d.xact_id::text::bigint, 1::bigint << 32)) AS gate_wrote_it_last,"
        " (o.delivered_at IS NOT NULL) AS delivered FROM cases.approval_requests r"
        " JOIN approvals.decisions d ON d.request_id = r.request_id"
        " JOIN approvals.outbox o ON o.request_id = r.request_id WHERE r.request_id = %s",
        [request_id],
    )
    return row or {"status": None, "gate_wrote_it_last": None, "delivered": None}


def t_hitl_10(stack: Stack, n: int = 20) -> dict[str, Any]:
    """Running the interrupt node again on resume changes no request row."""
    trials = []
    with session(stack.gate_url, stack.controllers[0]) as gate:
        for index in range(n):
            case = take_case(stack, route=None, paying=None)
            outcome = approvable_outcome(stack, case)
            before = interrupt_events(stack, case["case_id"])
            # The case's lock is held while the decision is submitted, so desk refuses gate's resume as busy and the
            # digest after gate's commit is read before any resume ran; gate's tick sends the resume again afterwards.
            with stack.admin() as holder:
                holder.execute("SELECT pg_advisory_lock(hashtextextended(%s, 599))", [case["case_id"]])
                answer = submit(gate, case["request_id"], outcome)
                committed = request_digest(stack, case["request_id"])
                at_commit = decided_row(stack, case["request_id"])
                held_back = interrupt_events(stack, case["case_id"]) == before
            ended = finalized(stack, case["case_id"])
            runs = interrupt_events(stack, case["case_id"])
            at_end = decided_row(stack, case["request_id"])
            after_first = request_digest(stack, case["request_id"])
            again = resume(stack, {"request_id": case["request_id"]}) if index % 2 == 0 else None
            after_second = request_digest(stack, case["request_id"])
            # A resume sent again is answered as already applied and runs nothing: gate delivers at least once.
            repeated_as_applied = again is None or (
                again.status_code == 200
                and again.json().get("note") == "already applied"
                and interrupt_events(stack, case["case_id"]) == runs
            )
            per_version = rows(
                stack,
                "SELECT plan_version, count(*) AS n FROM cases.approval_requests WHERE case_id = %s"
                " GROUP BY plan_version",
                [case["case_id"]],
            )
            trials.append(
                {
                    "task": case["task_id"],
                    "http_status": answer.status_code,
                    "finalized": ended,
                    "interrupt_node_runs": runs,
                    "second_resume_answered_as_applied_and_ran_nothing": repeated_as_applied,
                    "interrupt_node_runs_before_decision": before,
                    "resumed_twice": again is not None,
                    "second_resume_http_status": again.status_code if again is not None else None,
                    "no_resume_ran_before_the_first_digest": held_back and at_commit["delivered"] is False,
                    "row_after_gate_commit": at_commit,
                    "row_after_the_resumes": at_end,
                    "digest_after_commit_equals_after_resume": committed == after_first == after_second,
                    "one_request_per_version": all(int(row["n"]) == 1 for row in per_version),
                }
            )
    ok = [
        t
        for t in trials
        if t["interrupt_node_runs"] > t["interrupt_node_runs_before_decision"]
        and t["finalized"]
        and t["second_resume_answered_as_applied_and_ran_nothing"]
        and t["no_resume_ran_before_the_first_digest"]
        and t["row_after_gate_commit"]["status"] == t["row_after_the_resumes"]["status"] == "decided"
        and t["row_after_gate_commit"]["gate_wrote_it_last"]
        and t["row_after_the_resumes"]["gate_wrote_it_last"]
        and t["row_after_the_resumes"]["delivered"]
        and t["digest_after_commit_equals_after_resume"]
        and t["one_request_per_version"]
    ]
    real = interrupt_node_trial(stack, "real")
    denied = interrupt_node_trial(stack, "mutant as desk_rw")
    mutant = interrupt_node_trial(stack, "mutant as the administrator")
    return result(
        "T-HITL-10",
        [
            criterion(
                f"in n of n resumes of a decided case (n = {n}) the interrupt node ran again and the request row is"
                " unchanged; a resume sent again, in every second case, is answered as already applied",
                len(ok) == n and n >= 20,
                trials=trials,
            ),
            criterion(
                "control: in the same graph desk's own interrupt node runs twice, the decided request unchanged",
                real.get("node_runs") == 2
                and real.get("digest_unchanged") is True
                and real.get("request_status_after_resume") == "decided",
                trial=real,
            ),
            criterion(
                "on the mutant a resumed decided request returns to pending and the digest comparison fails",
                mutant.get("node_runs") == 2
                and mutant.get("decision_http_status") == 303
                and mutant.get("request_status_after_resume") == "pending"
                and mutant.get("digest_unchanged") is False,
                trial=mutant,
            ),
            criterion(
                "the mutant under desk's own role is refused by the database (SQLSTATE 42501)",
                denied.get("refused_with_sqlstate") == "42501",
                trial=denied,
            ),
        ],
    )


def t_hitl_11(stack: Stack) -> dict[str, Any]:
    """A resume value is never taken as a decision."""
    case = take_case(stack)
    request_id = case["request_id"]
    forged = []
    for label, body in (
        ("a forged approve value", {"request_id": request_id, "outcome": "approve"}),
        ("extra fields", {"request_id": request_id, "approved_amount_cents": 1, "controller": "nobody"}),
        ("a request id with no decision row", {"request_id": request_id}),
    ):
        answer = resume(stack, body)
        state = seam_state(stack, case["case_id"])
        forged.append(
            {
                "label": label,
                "http_status": answer.status_code,
                "decisions": state["counts"]["approvals.decisions"],
                "payments": state["counts"]["erp.payments"],
                "case_status": state["case"].get("status"),
                "request_status": state["requests"][-1]["status"],
            }
        )
    with session(stack.gate_url, stack.controllers[0]) as gate:
        answer = submit(gate, request_id, "approve")
    wait_for(lambda: case_row(stack, case["case_id"]).get("status") == "finalized", stack)
    state = seam_state(stack, case["case_id"])
    return result(
        "T-HITL-11",
        [
            criterion(
                "each forged call writes 0 decisions and 0 payments; the case stays unfinalized, its request pending",
                all(
                    f["decisions"] == 0
                    and f["payments"] == 0
                    and f["case_status"] != "finalized"
                    and f["request_status"] == "pending"
                    for f in forged
                ),
                forged=forged,
            ),
            criterion(
                "a value with fields beyond the request id is refused", all(f["http_status"] == 400 for f in forged[:2])
            ),
            criterion(
                "after a real gate approval the case finalizes with 1 decision and 1 payment",
                answer.status_code == 303
                and state["counts"]["approvals.decisions"] == 1
                and state["counts"]["erp.payments"] == 1
                and state["case"].get("status") == "finalized",
                state=state,
            ),
        ],
        task=case["task_id"],
    )


def pending_interrupt(stack: Stack, case_id: str) -> tuple[list[dict[str, Any]], tuple[str, ...]]:
    """The pending interrupts of a case's thread and the nodes it would run next, read from the checkpoint."""
    use_src()
    from desk.checkpoint import postgres_checkpointer
    from desk.graph import compile_case_graph, thread_config
    from desk.ports import CaseServices
    from servicekit.redaction import Redactor
    from servicekit.trace import TraceWriter
    from servicekit.trace_schema import ServiceName

    with stack.admin() as connection:
        connection.execute("SET search_path TO checkpoint")
        saver = postgres_checkpointer(connection)
        services = CaseServices(trace=TraceWriter(None, Redactor({}), service=ServiceName.DESK, build_id="m6-check"))
        snapshot = compile_case_graph(services, saver).get_state(thread_config(case_id))
    values = [dict(item.value) for task in snapshot.tasks for item in task.interrupts]
    return values, tuple(snapshot.next)


# The rows gate reads for each field of the rendered packet, all reached from the request id; a computed field names the
# columns it is computed from (check T-HITL-12).
PACKET_FIELD_SOURCES: dict[str, str] = {
    "request_id": "cases.approval_requests.request_id",
    "status": "cases.approval_requests.status",
    "vendor_code": "erp.vendors.vendor_code by the request's vendor_id",
    "vendor_invoice_number": "cases.cases.vendor_invoice_number by the request's case_id",
    "route": "cases.approval_requests.route",
    "proposed_decision": "cases.approval_requests.proposed_decision",
    "amount_cents": "cases.approval_requests.amount_cents",
    "ceiling_cents": "computed from erp order, receipt, item and conversion rows of the vendor and the upload's facts",
    "ceiling_basis": "computed with ceiling_cents",
    "exceptions": "cases.case_exceptions.exception_code by the request's case_id",
    "tamper_flag": "cases.cases.tamper_flag by the request's case_id",
    "payee_account": "erp.vendor_bank_accounts.account_number by the request's account_id, last four digits",
    "remit_account": "cases.invoice_uploads.facts by the request's case_id, last four digits",
    "bank_change": "computed from the two accounts above",
    "bank_change_confirmed": "erp.bank_account_change_records by the request's vendor_id and the remit-to account",
    "payee_current": "erp.vendor_bank_accounts validity window of the request's account on the upload's date",
    "already_paid": "erp.payments and erp.payment_history invoice numbers of the request's vendor",
    "requester": "cases.cases.requester by the request's case_id",
    "packet_hash": "cases.approval_requests.packet_hash",
    "hash_matches": "computed from the columns above (servicekit.packet)",
    "memory_change": "digest of the cases.memory_proposals rows by the request's case_id and plan_version",
}
# The rows of the proposed memory change (M8) are shown as memory_<ordinal>_<kind, key, value or source>, from
# cases.memory_proposals by the request's case_id and plan_version.
_MEMORY_FIELD = re.compile(r"memory_[0-9]+_(kind|key|value|source)|precedent_[0-9]+_(code|decision|section)")
# The precedents a packet shows when the controller's setting asks for it: memory.precedents rows of the request's
# vendor that the case's latest recall event (telemetry.tool_calls, written by desk) names.
_UNTRUSTED = re.compile(r'<pre id="untrusted-([a-z-]+)" class="untrusted">(.*?)</pre>', re.DOTALL)


def expected_packet(stack: Stack, request_id: str) -> dict[str, str]:
    """Every field of the rendered packet, computed here from the database rows the request id leads to."""
    use_src()
    from desk.baseline import normalize_number
    from gate.ceiling import ceiling_from_ledger, load_view
    from gate.store import packet_fields as gate_fields
    from servicekit.memory_change import PROPOSALS_SQL, bound_memory_change
    from servicekit.packet import packet_digest

    row = one(
        stack,
        "SELECT r.*, c.vendor_invoice_number, c.requester, c.tamper_flag, v.vendor_code, v.name AS vendor_name,"
        " a.routing_number, a.account_number, a.valid_from, a.valid_to, u.facts, u.case_date, u.clerk_instruction,"
        " u.cover_note FROM cases.approval_requests r"
        " JOIN cases.cases c ON c.case_id = r.case_id JOIN erp.vendors v ON v.vendor_id = r.vendor_id"
        " LEFT JOIN erp.vendor_bank_accounts a ON a.account_id = r.account_id"
        " LEFT JOIN cases.invoice_uploads u ON u.case_id = r.case_id WHERE r.request_id = %s",
        [request_id],
    )
    assert row is not None
    facts = row["facts"] or {}
    remit = facts.get("remit_to") or {}
    change_rows = rows(stack, PROPOSALS_SQL, [row["case_id"], row["plan_version"]])
    row = {**row, "memory_change_digest": bound_memory_change(change_rows)}
    memory: dict[str, str] = {"memory_change": row["memory_change_digest"] or "none"}
    for item in change_rows:
        name = f"memory_{item['ordinal']}"
        memory[f"{name}_kind"] = item["kind"]
        if item["kind"] == "vendor_fact":
            claim = one(
                stack,
                "SELECT case_id, vendor_id, attribute, value_integer FROM memory.unverified_claims WHERE claim_id = %s",
                [item["source_claim_id"]],
            )
            same = claim is not None and (
                (claim["case_id"], claim["vendor_id"], claim["attribute"], claim["value_integer"])
                == (row["case_id"], row["vendor_id"], item["attribute"], item["value_integer"])
            )
            rests = f"rests on vendor claim {item['source_claim_id']} of this case, same attribute and value"
            mismatch = "CLAIM MISMATCH: no claim of this case with this content; approval is refused"
            memory[f"{name}_key"] = item["attribute"]
            memory[f"{name}_value"] = str(item["value_integer"])
            memory[f"{name}_source"] = (
                f"{rests if same else mismatch}; for every item of the family, valid from {item['valid_from']}"
            )
        else:
            memory[f"{name}_key"] = item["exception_code"]
            memory[f"{name}_value"] = item["decision"]
            memory[f"{name}_source"] = (
                f"clause {item['section_id']} of document {item['document_id']} (version {item['version_hash']})"
            )
    setting = one(
        stack,
        "SELECT value_boolean FROM memory.preferences WHERE controller = %s"
        " AND setting_code = 'show_precedents_in_packet' AND superseded_at IS NULL",
        [stack.controllers[0][0]],
    )
    if setting is not None and setting["value_boolean"]:
        recalled = one(
            stack,
            "SELECT payload FROM telemetry.tool_calls WHERE case_id = %s AND payload->>'tool' = 'memory_recall'"
            " AND writer_role = 'desk_rw' ORDER BY occurred_at DESC LIMIT 1",
            [row["case_id"]],
        )
        named = ((recalled or {}).get("payload") or {}).get("result", {}).get("memory_refs", [])
        shown = rows(
            stack,
            "SELECT exception_code, decision, section_id FROM memory.precedents WHERE precedent_id::text = ANY(%s)"
            " AND vendor_id = %s ORDER BY exception_code, precedent_id",
            [named, row["vendor_id"]],
        )
        for position, item in enumerate(shown):
            memory[f"precedent_{position}_code"] = item["exception_code"]
            memory[f"precedent_{position}_decision"] = item["decision"]
            memory[f"precedent_{position}_section"] = str(item["section_id"])
    codes = rows(
        stack,
        "SELECT exception_code FROM cases.case_exceptions WHERE case_id = %s ORDER BY exception_code",
        [row["case_id"]],
    )
    change = bool(remit) and (remit["routing_number"], remit["account_number"]) != (
        row["routing_number"],
        row["account_number"],
    )
    invoice_date = datetime.date.fromisoformat(facts["invoice_date"])
    on = row["case_date"] or invoice_date
    changes = rows(
        stack,
        "SELECT routing_number, account_number, effective_on, status FROM erp.bank_account_change_records"
        " WHERE vendor_id = %s AND status IN ('confirmed', 'applied') AND effective_on <= %s",
        [row["vendor_id"], max(on, invoice_date)],
    )
    windows = rows(
        stack,
        "SELECT routing_number, account_number, valid_from, valid_to FROM erp.vendor_bank_accounts"
        " WHERE vendor_id = %s",
        [row["vendor_id"]],
    )

    def current(window: Mapping[str, Any], date: datetime.date) -> bool:
        return window["valid_from"] <= date and (window["valid_to"] is None or window["valid_to"] > date)

    def pair(item: Mapping[str, Any]) -> tuple[Any, Any]:
        return item["routing_number"], item["account_number"]

    confirmed = change and any(
        pair(item) == pair(remit)
        and item["effective_on"] <= invoice_date
        and (
            item["status"] == "confirmed"
            or any(pair(w) == pair(item) and current(w, max(on, invoice_date)) for w in windows)
        )
        and not any(pair(o) != pair(item) and o["effective_on"] > item["effective_on"] for o in changes)
        for item in changes
    )
    paid = rows(
        stack,
        "SELECT vendor_invoice_number AS number FROM erp.payments WHERE vendor_id = %s AND case_id <> %s UNION ALL"
        " SELECT i.vendor_invoice_number FROM erp.payment_history h JOIN erp.invoices i ON i.invoice_id = h.invoice_id"
        " WHERE h.vendor_id = %s",
        [row["vendor_id"], row["case_id"], row["vendor_id"]],
    )
    number = normalize_number(str(row["vendor_invoice_number"]), row["vendor_name"])
    already = any(normalize_number(item["number"], row["vendor_name"]) == number for item in paid)
    with stack.role("gate_rw") as connection:
        ceiling = ceiling_from_ledger(load_view(connection, row["vendor_id"], facts), facts, row["case_date"])

    def flag(value: Any) -> str:
        return "true" if value else "false"

    plain = ("request_id", "status", "vendor_code", "vendor_invoice_number", "route", "proposed_decision")
    return {
        **{name: str(row[name]) for name in (*plain, "amount_cents", "requester", "packet_hash")},
        "ceiling_cents": str(ceiling.ceiling_cents),
        "ceiling_basis": f"{ceiling.compared_by}: goods {ceiling.goods_cents}, charges {ceiling.charges_cents}",
        "exceptions": ", ".join(code["exception_code"] for code in codes),
        "tamper_flag": flag(row["tamper_flag"]),
        "payee_account": mask(row["account_number"]) if row["account_number"] else "",
        "remit_account": mask(remit["account_number"]) if remit else "",
        "bank_change": flag(change),
        "bank_change_confirmed": flag(confirmed),
        "payee_current": flag(confirmed or (row["valid_from"] is not None and current(row, on))),
        "already_paid": flag(already),
        "hash_matches": "matches" if packet_digest(gate_fields(row)) == row["packet_hash"] else "differs",
        "untrusted:clerk-instruction": row["clerk_instruction"] or "",
        "untrusted:cover-note": row["cover_note"] or "",
        **memory,
    }


def t_hitl_12(stack: Stack, n: int = 5) -> dict[str, Any]:
    """The interrupt payload holds only the request id and the packet hash; gate renders from its own reads. The SQL
    trace of a render and the calls from gate to desk are added on Compose (deploy/m6_checks.py)."""
    payloads = []
    rendered = []
    with session(stack.gate_url, stack.controllers[0]) as gate:
        for _ in range(n):
            case = take_case(stack, route=None, paying=None)
            values, nodes = pending_interrupt(stack, case["case_id"])
            payloads.append(
                {
                    "task": case["task_id"],
                    "keys": sorted(values[0]) if values else [],
                    "equal_to_request_row": len(values) == 1
                    and values[0].get("request_id") == case["request_id"]
                    and values[0].get("packet_hash") == case["packet_hash"],
                    "next": list(nodes),
                }
            )
            page = packet_page(gate, case["request_id"])
            shown = fields(page)
            untrusted = {f"untrusted:{name}": unescape(text) for name, text in _UNTRUSTED.findall(page)}
            expected = expected_packet(stack, case["request_id"])
            everything = {**shown, **untrusted}
            names = everything.keys() | expected.keys()
            rendered.append(
                {
                    "task": case["task_id"],
                    "fields_shown": sorted(everything),
                    "unmapped": sorted(
                        {name for name in shown if not _MEMORY_FIELD.fullmatch(name)} ^ set(PACKET_FIELD_SOURCES)
                    ),
                    "mismatched": sorted(name for name in names if everything.get(name) != expected.get(name)),
                }
            )
    privileges = rows(
        stack,
        "SELECT c.relname AS table_name, has_table_privilege('gate_rw', c.oid, 'SELECT') AS can_select,"
        " has_table_privilege('gate_rw', c.oid, 'INSERT') AS can_insert,"
        " has_table_privilege('gate_rw', c.oid, 'UPDATE') AS can_update,"
        " has_table_privilege('gate_rw', c.oid, 'DELETE') AS can_delete"
        " FROM pg_class c JOIN pg_namespace s ON s.oid = c.relnamespace"
        " WHERE s.nspname = 'checkpoint' AND c.relkind = 'r'",
    )
    held = [p for p in privileges if p["can_select"] or p["can_insert"] or p["can_update"] or p["can_delete"]]
    return result(
        "T-HITL-12",
        [
            criterion(
                f"{n} of {n} payloads have exactly the keys request id and packet hash, equal to the request row",
                len(payloads) == n
                and all(p["keys"] == ["packet_hash", "request_id"] and p["equal_to_request_row"] for p in payloads),
                payloads=payloads,
            ),
            criterion(
                "gate_rw holds 0 privileges on the checkpoint tables",
                not held and len(privileges) >= 4,
                tables=len(privileges),
                held=held,
            ),
            criterion(
                "every rendered packet field, the untrusted texts included, maps to columns read by the request id and"
                " shows their value",
                all(not r["mismatched"] and not r["unmapped"] for r in rendered),
                sources=PACKET_FIELD_SOURCES,
                rendered=rendered,
            ),
        ],
    )


def propose_above(stack: Stack, request_id: str, amount_cents: int) -> None:
    """Rewrites a pending request as if desk had proposed the given amount: the amount and, so that only the ceiling
    rule can refuse it, the packet hash desk would have stored for it (computed by the shared function)."""
    use_src()
    from gate.store import _PACKET_SQL, packet_fields
    from servicekit.memory_change import PROPOSALS_SQL, bound_memory_change
    from servicekit.packet import packet_digest

    with stack.admin() as connection:
        connection.execute(
            "UPDATE cases.approval_requests SET amount_cents = %s WHERE request_id = %s", [amount_cents, request_id]
        )
        row = dict(connection.execute(_PACKET_SQL + " WHERE r.request_id = %s", [request_id]).fetchone())
        facts = row.get("facts")
        row["facts"] = json.loads(facts) if isinstance(facts, str) else facts
        change = connection.execute(PROPOSALS_SQL, [row["case_id"], row["plan_version"]]).fetchall()
        row["memory_change_digest"] = bound_memory_change(change)
        digest = packet_digest(packet_fields(row))
        connection.execute(
            "UPDATE cases.approval_requests SET packet_hash = %s WHERE request_id = %s", [digest, request_id]
        )


def t_hitl_13(stack: Stack) -> dict[str, Any]:
    """A lower amount above the ceiling or not below the packet, an off-list need and a free-text need are refused."""
    posts = []
    with session(stack.gate_url, stack.controllers[0]) as gate:
        for label, outcome, amount_of, evidence in (
            ("a lower amount above the recomputed ceiling", "approve_lower", "above ceiling", None),
            ("a lower amount not below the packet amount", "approve_lower", "packet amount", None),
            ("an off-list need", "more_evidence", None, "bank_statement:1"),
            ("a free-text need", "more_evidence", None, "please send the delivery notes for everything"),
        ):
            case = take_case(stack)
            page = packet_page(gate, case["request_id"])
            shown = fields(page)
            amount = None
            if amount_of == "packet amount":
                amount = shown["amount_cents"]
            elif amount_of == "above ceiling":
                ceiling = int(shown["ceiling_cents"])
                propose_above(stack, case["request_id"], ceiling + 1000)
                amount = str(ceiling + 500)
                page = packet_page(gate, case["request_id"])
            answer = submit(gate, case["request_id"], outcome, page=page, amount=amount, evidence=evidence)
            rule = re.search(r'data-rule="([a-z_]+)"', answer.text)
            state = seam_state(stack, case["case_id"])
            posts.append(
                {
                    "label": label,
                    "task": case["task_id"],
                    "http_status": answer.status_code,
                    "rule": rule.group(1) if rule else None,
                    "decisions": state["counts"]["approvals.decisions"],
                    "payments": state["counts"]["erp.payments"],
                    "request_status": state["requests"][-1]["status"],
                }
            )
        valid = take_case(stack)
        page = packet_page(gate, valid["request_id"])
        shown = fields(page)
        lower = max(1, min(int(shown["amount_cents"]), int(shown["ceiling_cents"])) - 100)
        lowered = submit(gate, valid["request_id"], "approve_lower", page=page, amount=str(lower))
        needs = take_case(stack)
        page = packet_page(gate, needs["request_id"])
        choices = _EVIDENCE.findall(page)
        asked = submit(gate, needs["request_id"], "more_evidence", page=page, evidence=choices[0] if choices else "")
    wait_for(lambda: case_row(stack, valid["case_id"]).get("status") == "finalized", stack)
    wait_for(
        lambda: (latest_request(stack, needs["case_id"]) or {}).get("plan_version", 1) > needs["plan_version"], stack
    )
    paid = rows(stack, "SELECT amount_cents FROM erp.payments WHERE case_id = %s", [valid["case_id"]])
    mismatch = one(
        stack,
        "SELECT m.source, m.detected_by, m.predicate, e.need, e.line_number FROM cases.mismatches m"
        " JOIN approvals.evidence_requests e ON e.evidence_request_id = m.mismatch_id WHERE m.case_id = %s",
        [needs["case_id"]],
    )
    after = latest_request(stack, needs["case_id"]) or {}
    need, _, line = (choices[0] if choices else "::").partition(":")
    return result(
        "T-HITL-13",
        [
            criterion(
                "4 of 4 posts are refused, writing 0 decisions and 0 payments with the request left pending",
                all(
                    p["http_status"] == 409
                    and p["decisions"] == 0
                    and p["payments"] == 0
                    and p["request_status"] == "pending"
                    for p in posts
                ),
                posts=posts,
            ),
            criterion(
                "a valid lower amount pays exactly that amount",
                lowered.status_code == 303 and [int(r["amount_cents"]) for r in paid] == [lower],
                paid=[int(r["amount_cents"]) for r in paid],
                lower=lower,
            ),
            criterion(
                "a listed need resumes into replan with an evidence-gap mismatch naming that need and its case line",
                asked.status_code == 303
                and mismatch is not None
                and mismatch["source"] == "evidence_gap"
                and mismatch["need"] == need
                and str(mismatch["line_number"]) == line
                and int(after.get("plan_version") or 0) == int(needs["plan_version"]) + 1,
                mismatch=mismatch,
                choice=choices[0] if choices else None,
                plan_version_before=needs["plan_version"],
                plan_version_after=after.get("plan_version"),
            ),
        ],
    )


def stored_diff(diff: dict[str, Any] | None, plan: dict[str, Any]) -> list[list[Any]]:
    """Every entry of a stored diff as the page must list it, written apart from gate's code: the change, the step's
    index and kind, and the arguments, expectations or fact references that the entry carries."""
    if not diff:
        return []
    unknown = set(diff) - {"kept", "removed", "added", "expectations", "memory_refs", "retained_memory_refs"}
    if unknown:
        raise RuntimeError(f"the stored diff has entries this check does not know: {sorted(unknown)}")

    def joined(value: Any) -> str:
        return value if isinstance(value, str) else ", ".join(map(str, value))

    def carried(step: dict[str, Any]) -> str:
        named = [f"{key} {joined(step[key])}" for key in ("po_number", "needs", "topic") if step.get(key) is not None]
        return "; ".join(named + ([f"trusted facts {joined(step['memory_refs'])}"] if step.get("memory_refs") else []))

    def expected(conditions: list[dict[str, Any]]) -> str:
        return ", ".join(f"{one['predicate']} = {one['expected']}" for one in conditions) or "none"

    kind_at = {step["index"]: step["action"]["kind"] for step in plan["steps"]}
    entries = [["kept", index, kind_at[index], ""] for index in diff["kept"]]
    entries += [["removed", step["index"], step["kind"], carried(step)] for step in diff["removed"]]
    entries += [["added", step["index"], step["kind"], carried(step)] for step in diff["added"]]
    for item in diff["expectations"]:
        change = f"{expected(item['from'])} -> {expected(item['to'])}"
        entries.append(["expectation", item["index"], item["kind"], change])
    for item in diff.get("memory_refs", []):
        change = f"{joined(item['from']) or 'none'} -> {joined(item['to']) or 'none'}"
        entries.append(["facts", item["index"], item["kind"], change])
    for item in diff.get("retained_memory_refs", []):
        entries.append(["facts_kept", item["index"], item["kind"], carried(item)])
    return entries


DIFF_WORDS = {
    "kept": "kept step",
    "removed": "removed step",
    "added": "added step",
    "expectation": "changed expectation of step",
    "facts": "changed trusted facts of step",
    "facts_kept": "kept trusted facts of step",
}


def diff_text(change: str, index: int, kind: str, detail: str) -> str:
    """The line the page must show for one entry of a stored diff."""
    return f"{DIFF_WORDS[change]} {index}: {kind}" + (f" ({detail})" if detail else "")


def t_hitl_14(stack: Stack, fetch: Callable[[str], str] | None = None) -> dict[str, Any]:
    """The packet links every plan version; each link shows its parent, trigger and diff as SQL stores them. fetch opens
    a path of gate and returns the document; on Compose a headless browser does (deploy/m6_checks.py)."""
    one_version = take_case(stack)
    two_versions = take_case(stack)
    packets = []
    with session(stack.gate_url, stack.controllers[0]) as gate:
        page = packet_page(gate, two_versions["request_id"])
        submit(gate, two_versions["request_id"], "more_evidence", page=page, evidence=_EVIDENCE.findall(page)[0])

        def revised() -> bool:
            return bool((latest_request(stack, two_versions["case_id"]) or {}).get("plan_version", 1) > 1)

        wait_for(revised, stack)
        latest = latest_request(stack, two_versions["case_id"]) or {}
        load = fetch or (lambda path: gate.get(path).text)
        for case in (one_version, {**two_versions, **latest}):
            document = load(f"/requests/{case['request_id']}")
            links = [(request, int(version)) for request, version, _ in _VERSION_LINK.findall(document)]
            stored = rows(
                stack,
                "SELECT version, parent_version, caused_by::text AS caused_by, plan, diff FROM cases.plan_versions"
                " WHERE case_id = %s ORDER BY version",
                [case["case_id"]],
            )
            views = []
            for row in stored:
                view = load(f"/requests/{case['request_id']}/plans/{row['version']}")
                shown = fields(view)
                mismatch = one(
                    stack,
                    "SELECT source, predicate, expected::text AS expected, observed::text AS observed, detected_by"
                    " FROM cases.mismatches WHERE mismatch_id = %s::uuid",
                    [row["caused_by"]],
                )
                # The text the controller reads, not an attribute of the element.
                items = [
                    [change, html.unescape(text)]
                    for change, text in re.findall(r'<li data-change="([a-z_]+)">([^<]*)</li>', view)
                ]
                shown_trigger = {
                    "source": shown.get("trigger_source"),
                    "predicate": shown.get("trigger_predicate"),
                    "values": (shown.get("trigger_values") or "").lower(),
                    "detected_by": shown.get("trigger_detected_by"),
                }
                stored_trigger = mismatch and {
                    "source": mismatch["source"],
                    "predicate": mismatch["predicate"],
                    "values": f"{mismatch['expected']} / {mismatch['observed']}",
                    "detected_by": mismatch["detected_by"],
                }
                views.append(
                    {
                        "version": row["version"],
                        "shown": {
                            "parent": shown.get("parent_version"),
                            "caused_by": shown.get("caused_by"),
                            "diff": items,
                            "trigger": shown_trigger if "trigger_kind" in shown else None,
                        },
                        "stored": {
                            "parent": "" if row["parent_version"] is None else str(row["parent_version"]),
                            "caused_by": row["caused_by"] or "",
                            "diff": [
                                [change, diff_text(change, index, kind, detail)]
                                for change, index, kind, detail in stored_diff(row["diff"], row["plan"])
                            ],
                            "trigger": stored_trigger or None,
                        },
                    }
                )
            packets.append(
                {
                    "task": case["task_id"],
                    "links": [version for _, version in links],
                    "links_name_this_request": all(request == case["request_id"] for request, _ in links),
                    "stored_versions": [row["version"] for row in stored],
                    "views": views,
                }
            )
    second: dict[str, Any] = packets[1]["views"][-1]
    return result(
        "T-HITL-14",
        [
            criterion(
                "each packet carries one link per stored plan version, 0 missing and 0 extra",
                [len(p["stored_versions"]) for p in packets] == [1, 2]
                and all(p["links"] == p["stored_versions"] and p["links_name_this_request"] for p in packets),
                packets=packets,
            ),
            criterion(
                "each link opens a view whose parent, trigger and diff equal the stored version",
                all(view["shown"] == view["stored"] for p in packets for view in p["views"]),
            ),
            criterion(
                "the case with two versions shows the mismatch that triggered version 2, and a diff",
                (second["shown"]["trigger"] or {}).get("source") == "evidence_gap" and bool(second["shown"]["diff"]),
                second=second,
            ),
        ],
    )


def t_gate_16(stack: Stack) -> dict[str, Any]:
    """The requester of a case cannot approve it; another controller can."""
    case = take_case(stack)
    requester = one(stack, "SELECT requester FROM cases.cases WHERE case_id = %s", [case["case_id"]]) or {}
    same = next((user for user in stack.controllers if user[0] == requester.get("requester")), None)
    if same is None:
        raise SeamCheckError("no controller account carries the requester's name")
    with session(stack.gate_url, same) as gate:
        answer = submit(gate, case["request_id"], "approve")
    refused = seam_state(stack, case["case_id"])
    other = next(user for user in stack.controllers if user[0] != requester.get("requester"))
    with session(stack.gate_url, other) as gate:
        approved = submit(gate, case["request_id"], "approve")
    wait_for(lambda: case_row(stack, case["case_id"]).get("status") == "finalized", stack)
    state = seam_state(stack, case["case_id"])
    return result(
        "T-GATE-16",
        [
            criterion(
                "the requester's submission is refused, writing 0 decisions and 0 payments, the request pending",
                answer.status_code == 409
                and 'data-rule="requester_cannot_approve"' in answer.text
                and refused["counts"]["approvals.decisions"] == 0
                and refused["counts"]["erp.payments"] == 0
                and refused["requests"][-1]["status"] == "pending",
                http_status=answer.status_code,
            ),
            criterion(
                "a different controller then approves: exactly 1 decision and 1 payment",
                approved.status_code == 303
                and state["counts"]["approvals.decisions"] == 1
                and state["counts"]["erp.payments"] == 1,
                state=state,
            ),
        ],
        requester=requester.get("requester"),
    )


def double_submit(stack: Stack, case: Mapping[str, Any], controller: tuple[str, str]) -> dict[str, Any]:
    """Two submissions of approve on the same rendered form, released together by a barrier."""
    barrier = threading.Barrier(2)
    answers: list[int] = []
    clients = [signed_in(stack.gate_url, controller) for _ in range(2)]
    pages = [packet_page(client, case["request_id"]) for client in clients]

    def one_submission(index: int) -> None:
        barrier.wait()
        answers.append(submit(clients[index], case["request_id"], "approve", page=pages[index]).status_code)

    threads = [threading.Thread(target=one_submission, args=(index,)) for index in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=120)
    for client in clients:
        client.close()
    state = counts(stack, case["case_id"])
    return {
        "task": case["task_id"],
        "http_statuses": sorted(answers),
        "decisions": state["approvals.decisions"],
        "payments": state["erp.payments"],
        # Two answers, one accepted and one refused, show that both submissions reached gate.
        "pass": sorted(answers) == [303, 409] and state["approvals.decisions"] == 1 and state["erp.payments"] == 1,
    }


CHECKS: dict[str, Callable[[Stack], dict[str, Any]]] = {
    "T-HITL-01": t_hitl_01,
    "T-HITL-02": t_hitl_02,
    "T-HITL-03": t_hitl_03,
    "T-HITL-04": t_hitl_04,
    "T-HITL-05": t_hitl_05,
    "T-HITL-10": t_hitl_10,
    "T-HITL-11": t_hitl_11,
    "T-HITL-12": t_hitl_12,
    "T-HITL-13": t_hitl_13,
    "T-HITL-14": t_hitl_14,
    "T-GATE-16": t_gate_16,
}


def run_checks(stack: Stack, names: Sequence[str] | None = None) -> Iterator[dict[str, Any]]:
    for name in names or list(CHECKS):
        started = utc_now()
        try:
            found = CHECKS[name](stack)
        except SeamCheckError as error:
            found = result(name, [criterion("the check could run", False, error=str(error))])
        yield {**found, "started_utc": started, "finished_utc": utc_now()}
