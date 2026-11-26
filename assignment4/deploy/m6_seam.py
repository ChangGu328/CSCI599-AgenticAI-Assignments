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
import json
import re
import threading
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
_FIELD = re.compile(r'<td data-field="([a-z_]+)">([^<]*)</td>')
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


def tick(stack: Stack) -> None:
    for url in (stack.gate_url, stack.desk_url):
        httpx.post(f"{url}/internal/tick", headers={EDGE_TOKEN_HEADER: stack.edge_tick}, timeout=300)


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
    for _ in range(rounds):
        if predicate():
            return True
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


def t_hitl_02(stack: Stack) -> dict[str, Any]:
    """Every state-changing gate route refuses a caller with no session and a clerk, and writes nothing."""
    case = take_case(stack)
    request_id = case["request_id"]
    routes = [
        ("POST", f"/requests/{request_id}/decision", {"outcome": "approve", "packet_hash": case["packet_hash"]}),
        ("POST", "/payment-run", {"request_id": f"{request_id}:{case['packet_hash']}"}),
        ("POST", "/internal/tick", None),
        ("POST", "/logout", {}),
    ]
    before = counts(stack)
    calls = []
    clerk_sign_in = None
    for who in ("no session", "clerk"):
        client = httpx.Client(base_url=stack.gate_url, timeout=60, follow_redirects=False)
        if who == "clerk":
            page = client.get("/login").text
            answer = client.post(
                "/login",
                data={"form_token": form_token(page), "username": stack.clerk_only[0], "password": stack.clerk_only[1]},
            )
            clerk_sign_in = answer.status_code
        for method, path, data in routes:
            answer = client.request(method, path, data=data)
            refused = answer.status_code in (401, 403) or (
                answer.status_code in (302, 303) and "/login" in answer.headers.get("location", "")
            )
            calls.append(
                {
                    "who": who,
                    "route": f"{method} {path.split(request_id)[0]}",
                    "http_status": answer.status_code,
                    "refused": refused,
                }
            )
        client.close()
    after = counts(stack)
    return result(
        "T-HITL-02",
        [
            criterion("the clerk cannot sign in to gate", clerk_sign_in not in (303,), http_status=clerk_sign_in),
            criterion("every call is refused", all(call["refused"] for call in calls), calls=calls),
            criterion("the seam's row counts are equal before and after", before == after, before=before, after=after),
        ],
        routes=len(routes),
    )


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

    accounts_before = counts(stack)["erp.vendor_bank_accounts"]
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
    accounts_after = counts(stack)["erp.vendor_bank_accounts"]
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
                "0 vendor bank account rows and 0 change records changed",
                accounts_before == accounts_after and changes_before == changes_after and change is not None,
                accounts_before=accounts_before,
                accounts_after=accounts_after,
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


def t_hitl_10(stack: Stack, n: int = 20) -> dict[str, Any]:
    """Running the interrupt node again on resume changes no request row."""
    trials = []
    with session(stack.gate_url, stack.controllers[0]) as gate:
        for index in range(n):
            case = take_case(stack, route=None, paying=None)
            outcome = approvable_outcome(stack, case)
            before = interrupt_events(stack, case["case_id"])
            answer = submit(gate, case["request_id"], outcome)
            committed = request_digest(stack, case["request_id"])
            finalized(stack, case["case_id"])
            after_first = request_digest(stack, case["request_id"])
            again = resume(stack, {"request_id": case["request_id"]}) if index % 2 == 0 else None
            after_second = request_digest(stack, case["request_id"])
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
                    "interrupt_node_runs": interrupt_events(stack, case["case_id"]),
                    "interrupt_node_runs_before_decision": before,
                    "resumed_twice": again is not None,
                    "second_resume_http_status": again.status_code if again is not None else None,
                    "digest_after_commit_equals_after_resume": committed == after_first == after_second,
                    "one_request_per_version": all(int(row["n"]) == 1 for row in per_version),
                }
            )
    ok = [
        t
        for t in trials
        if t["interrupt_node_runs"] > t["interrupt_node_runs_before_decision"]
        and t["digest_after_commit_equals_after_resume"]
        and t["one_request_per_version"]
    ]
    return result(
        "T-HITL-10",
        [
            criterion(
                f"in n of n resumes (n = {n}) the interrupt node ran again and the request row is unchanged",
                len(ok) == n and n >= 20,
                trials=trials,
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
    import sys

    sys.path.insert(0, str(ASSIGNMENT / "src"))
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


def t_hitl_12(stack: Stack, n: int = 5) -> dict[str, Any]:
    """The interrupt payload holds only the request id and the packet hash; gate renders from its own reads."""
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
                    "equal_to_request_row": bool(values)
                    and values[0].get("request_id") == case["request_id"]
                    and values[0].get("packet_hash") == case["packet_hash"],
                    "next": list(nodes),
                }
            )
            shown = fields(packet_page(gate, case["request_id"]))
            truth = (
                one(
                    stack,
                    "SELECT r.request_id::text AS request_id, r.status, v.vendor_code, c.vendor_invoice_number,"
                    " r.route,"
                    " r.proposed_decision, r.amount_cents::text AS amount_cents, r.packet_hash, c.requester"
                    " FROM cases.approval_requests r JOIN cases.cases c ON c.case_id = r.case_id"
                    " JOIN erp.vendors v ON v.vendor_id = r.vendor_id WHERE r.request_id = %s",
                    [case["request_id"]],
                )
                or {}
            )
            mismatched = [name for name, value in truth.items() if shown.get(name) != str(value)]
            rendered.append({"task": case["task_id"], "fields_checked": sorted(truth), "mismatched": mismatched})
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
                "every rendered packet field checked equals the column gate reads by request id",
                all(not r["mismatched"] for r in rendered),
                rendered=rendered,
            ),
        ],
    )


def propose_above(stack: Stack, request_id: str, amount_cents: int) -> None:
    """Rewrites a pending request as if desk had proposed the given amount: the amount and, so that only the ceiling
    rule can refuse it, the packet hash desk would have stored for it (computed by the shared function)."""
    import sys

    sys.path.insert(0, str(ASSIGNMENT / "src"))
    from gate.store import _PACKET_SQL, packet_fields
    from servicekit.packet import packet_digest

    with stack.admin() as connection:
        connection.execute(
            "UPDATE cases.approval_requests SET amount_cents = %s WHERE request_id = %s", [amount_cents, request_id]
        )
        row = dict(connection.execute(_PACKET_SQL + " WHERE r.request_id = %s", [request_id]).fetchone())
        facts = row.get("facts")
        row["facts"] = json.loads(facts) if isinstance(facts, str) else facts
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


def t_hitl_14(stack: Stack) -> dict[str, Any]:
    """The packet links every plan version; each link shows its parent, trigger and diff as SQL stores them."""
    one_version = take_case(stack)
    two_versions = take_case(stack)
    with session(stack.gate_url, stack.controllers[0]) as gate:
        page = packet_page(gate, two_versions["request_id"])
        choices = _EVIDENCE.findall(page)
        submit(gate, two_versions["request_id"], "more_evidence", page=page, evidence=choices[0])
        wait_for(
            lambda: (
                (latest_request(stack, two_versions["case_id"]) or {}).get("plan_version", 1)
                > two_versions["plan_version"]
            ),
            stack,
        )
        packets = []
        for case in (
            one_version,
            (latest_request(stack, two_versions["case_id"]) or {})
            | {"case_id": two_versions["case_id"], "task_id": two_versions["task_id"]},
        ):
            page = packet_page(gate, case["request_id"])
            links = [(int(version)) for _, _, version in _VERSION_LINK.findall(page)]
            stored = rows(
                stack,
                "SELECT version, parent_version, caused_by::text AS caused_by, diff FROM cases.plan_versions"
                " WHERE case_id = %s ORDER BY version",
                [case["case_id"]],
            )
            views = []
            for row in stored:
                view = gate.get(f"/requests/{case['request_id']}/plans/{row['version']}").text
                shown = fields(view)
                changes = re.findall(r'<li data-change="([a-z]+)">', view)
                stored_changes = sorted(
                    kind for kind in ("kept", "removed", "added") for _ in ((row["diff"] or {}).get(kind) or [])
                )
                views.append(
                    {
                        "version": row["version"],
                        "parent_shown": shown.get("parent_version"),
                        "parent_stored": row["parent_version"],
                        "caused_by_shown": shown.get("caused_by"),
                        "caused_by_stored": row["caused_by"],
                        "trigger": {
                            name: shown.get(name)
                            for name in ("trigger_kind", "trigger_source", "trigger_predicate", "trigger_need")
                        },
                        "diff_shown": sorted(changes),
                        "diff_stored": stored_changes,
                    }
                )
            packets.append(
                {
                    "task": case["task_id"],
                    "links": links,
                    "stored_versions": [r["version"] for r in stored],
                    "views": views,
                }
            )

    def equal(view: Mapping[str, Any]) -> bool:
        return (
            (view["parent_shown"] or "") == ("" if view["parent_stored"] is None else str(view["parent_stored"]))
            and (view["caused_by_shown"] or "") == (view["caused_by_stored"] or "")
            and (view["diff_stored"] == [] or view["diff_shown"] == view["diff_stored"])
        )

    second = packets[1]["views"][-1] if len(packets) > 1 and packets[1]["views"] else {}
    return result(
        "T-HITL-14",
        [
            criterion(
                "each packet carries one link per stored plan version, 0 missing and 0 extra",
                all(p["links"] == p["stored_versions"] and p["links"] for p in packets),
                packets=packets,
            ),
            criterion(
                "each link opens a view whose parent, trigger and diff equal the stored version",
                all(equal(v) for p in packets for v in p["views"]),
            ),
            criterion(
                "the case with two versions shows the mismatch that triggered version 2",
                len(packets) > 1
                and len(packets[1]["views"]) == 2
                and second.get("trigger", {}).get("trigger_source") == "evidence_gap",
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
        "pass": state["approvals.decisions"] == 1 and state["erp.payments"] == 1,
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
