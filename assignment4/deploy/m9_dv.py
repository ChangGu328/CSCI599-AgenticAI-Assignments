"""The development checks DV-1 and DV-2 of the test-set specification (Section 5.6), which must pass on the commit of
the sealing build before the test set is sealed (Section 12.1).

    python3 -m deploy.m9_dv dv1 --conninfo CONNINFO --out FILE [--trace FILE] [--commit HEX]
    python3 -m deploy.m9_dv dv2 --conninfo CONNINFO --out FILE [--trace FILE] [--commit HEX]

Both run as desk_rw on the database of the local Compose stack (the evaluation override publishes it), with labelled
test doubles in place of every model; no model is called. Every report (JSON, schema a4-m9-dv/1) holds "check"
(DV-1 or DV-2), "criteria", a list of {name, expected, observed, passed, problems}, the rows of its cases and an
identity block (the database, the role, the commit, the doubles' labels and the side file's SHA-256), and "passed",
which is true only when every criterion passed. The command exits 1 otherwise and still writes the report. An empty
set, a missing row and an id that does not resolve are problems, never skips. The analysis is in pure functions over
plain rows (tests/test_app_m9_dv.py); the database is only read and written for them. A test is never the evidence of
these checks; a report of this command on the Compose database is.

dv1 (DV-1, the reader): requirement 4.7 [P15], "the reader passes a cited PO number that names an existing PO to the
planner, whatever that PO's vendor, status or lines". The three C09-b tasks of the development set, one of each kind
of 6.9 (a PO of another vendor, a closed PO of the vendor, an open PO of the vendor that does not order every
invoiced item; the kind is the task metadata's wrong_reference_kind and is confirmed in the database), each go
through desk's own intake segment (desk.segments.run_intake) and case graph in this process, on the task's committed
invoice PDF. The invoice reader is a labelled double that returns the PO number printed on the invoice (the task
metadata's printed_po) and otherwise the facts that the M2 layout extractor reads from the PDF, so the read passes
upload validation (desk.safety.grounding refuses a number that is not on the page). The reader's identifier
validation is the product's: the vendor lookup of run_intake and the lookup of the printed number in the ledger
(desk.agent.services.AgentContext.printed_order_ref) that turns it into a LedgerRef. The planner prompt builder is
the product's (desk.planning.planner.CasePlanner.draft_prompt over desk.safety.allowlist.PlannerPromptBuilder). The
planner's model is a labelled double that records the request it is sent and answers that no model is available, so
the case parks with dependency_unavailable before any step runs and nothing is paid. The check reads the recorded
planner input: its printed_purchase_order must be the PO of the printed number, with that number as its code and the
database's id of that PO. desk_rw may not delete a case, so the cases stay, marked as test doubles in their
requester, instruction and run id. --trace receives the planner requests the double recorded.

dv2 (DV-2, the sequences): the procedure and pass condition of check T-RAG-07 (python3 -m deploy.m5_checks
rule-double), with its rule double desk.retrieval.chooser.RuleChooser and its fixed action rule, run by the same
function (deploy.m5_checks.rule_double_task) on every session case of the 30 development sequences
(evals/sequences/dev), each with its own invoice date and the session's gold from its sequence file. Its criteria are
those of T-RAG-07 over the 60 session cases, and two of its own: every session case ran with its own invoice date,
and session 2 runs on the world as gold session 1 leaves it (spec 7.2, P13). The procedure reads only the knowledge
base (documents, registry, sections, chunks) and the vendor's items; gold session 1 writes payments, bank account
changes, case and approval rows and memory rows, so none of what the procedure reads differs between the initial
world and the world that gold session 1 leaves. The criterion checks that every change of each session-1 gold is of a
known kind and that the tables of those kinds are not among the tables the procedure reads; a change of an unknown
kind fails it. --trace receives the trace events of every run.

A connection takes the role's password from PGPASSWORD or a password file when the server needs one; a password in
CONNINFO is refused and no secret is written.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import io
import json
import os
import re
import sys
import traceback
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

ASSIGNMENT = Path(__file__).resolve().parents[1]
if str(ASSIGNMENT / "src") not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT / "src"))

from deploy import m5_checks as m5  # noqa: E402

SCHEMA = "a4-m9-dv/1"
SCHEMA_DV1_TRACE = "a4-m9-dv1-planner-requests/1"
SCHEMA_DV2_TRACE = "a4-m9-dv2-trace/1"
META_DIR = ASSIGNMENT / "evals" / "meta" / "dev"
TASK_DIR = ASSIGNMENT / "evals" / "tasks" / "dev"
GOLD_DIR = ASSIGNMENT / "evals" / "gold" / "dev"
SEQUENCE_DIR = ASSIGNMENT / "evals" / "sequences" / "dev"
C09B = "C09-b"
# The three kinds of a wrong PO number in C09-b (spec 6.9), as the task metadata names them.
KINDS = ("other_vendor", "closed", "missing_item")
SEQUENCES = 30
SESSIONS = (1, 2)
READER_LABEL = (
    "TEST DOUBLE: DV-1 invoice reader (no model call) that returns the PO number printed on the invoice and otherwise"
    " the facts the M2 layout extractor reads from the PDF"
)
PLANNER_LABEL = (
    "TEST DOUBLE: DV-1 planner model (no model call) that records the planner request and answers that no model is"
    " available"
)
DV1_CLERK = "m9-dv1 (test double)"
DV1_INSTRUCTION = "TEST DOUBLE: DV-1 case. This case is a labelled test double and pays nothing."
DV2_LABEL = m5.RULE_DOUBLE_LABEL
DV2_PREFIX = "m9-dv2"
# What the procedure of T-RAG-07 reads: the vendors by code, the knowledge base of the vendor's book (the loop takes
# only the book's documents and sections), the hybrid search's chunks and registry (desk.retrieval.search), the section
# texts (desk.agent.source) and the vendor's items (desk.retrieval.loop.database_items).
PROCEDURE_READS = frozenset(
    {"kb.documents", "kb.registry", "kb.sections", "kb.chunks", "erp.vendors", "erp.items", "erp.vendor_items"}
)
# The tables that each kind of change of a session-1 gold writes (spec 7.2: gold session 1 ended in its gold outcome,
# the controller approved, and gate wrote the expected memory change).
MEMORY_TABLES = frozenset(
    {"memory.vendor_facts", "memory.precedents", "memory.unverified_claims", "cases.memory_proposals"}
)
SESSION1_WRITES: dict[str, frozenset[str]] = {
    "payments": frozenset({"erp.payments", "erp.payment_history", "erp.invoices", "erp.invoice_lines"}),
    "bank_account_changes": frozenset({"erp.vendor_bank_accounts", "erp.bank_account_change_records"}),
    "case_outcome": frozenset({"cases.cases", "cases.citations", "cases.case_exceptions"}),
    "controller_outcome": frozenset({"cases.approval_requests", "approvals.decisions"}),
    "memory_rows": MEMORY_TABLES,
    "expected_memory_change": MEMORY_TABLES,
}

# The names of the criteria.
D1_IDENTITY = "DV-1 the database, the role, the commit and the doubles' labels are recorded"
D1_TASKS = "DV-1 the three C09-b development tasks ran, one of each kind of 6.9"
D1_LEDGER = "DV-1 each printed number names exactly one PO of the database, of its task's kind"
D1_DOUBLE = "DV-1 the reader double returned the PO number printed on each invoice"
D1_READER = "DV-1 the reader's validation passed each read and the case reached the planner"
D1_PLANNER = "DV-1 the planner input of each case holds the printed number as the cited PO"
D1_NOTHING = "DV-1 no model was called but the planner double, and no case paid or asked for approval"
D2_IDENTITY = "DV-2 the database, the role, the commit, the embedder and the double's label are recorded"
D2_CASES = "DV-2 every session case of the 30 development sequences ran"
D2_DATES = "DV-2 every session case ran with its own invoice date"
D2_WORLD = "DV-2 session 2 runs on the world as gold session 1 leaves it"

type Row = dict[str, Any]

criterion = m5.criterion
finished = m5.finished


def _json(path: Path) -> Row:
    loaded: Row = json.loads(path.read_text(encoding="utf-8"))
    return loaded


def identity_problems(identity: Row, labels: Sequence[str]) -> list[str]:
    """What the identity block lacks: the database, the role desk_rw, the commit Git names, labelled doubles."""
    problems = [f"{name} is not recorded" for name in ("database", "host", "port") if not identity.get(name)]
    if identity.get("current_user") != "desk_rw":
        problems.append(f"the role is {identity.get('current_user')}, not desk_rw")
    problems += m5.commit_problems(identity)
    for name in labels:
        if "TEST DOUBLE" not in str(identity.get(name)):
            problems.append(f"{name} is not labelled as a test double")
    return problems


def _passing(rows: Sequence[Row], problems: Sequence[str], key: str = "task_id") -> int:
    """The number of rows that no problem names (a problem starts with its row's id and a colon)."""
    named = {problem.split(":")[0] for problem in problems}
    return sum(1 for row in rows if str(row.get(key)) not in named)


# ---------------------------------------------------------------------------------------------------------
# DV-1: the analysis


def c09b_tasks() -> list[Row]:
    """The C09-b tasks of the development set by their metadata: id, kind, printed number and vendor."""
    found = []
    for path in sorted(META_DIR.glob("dev-*.json")):
        meta = _json(path)
        if meta.get("variant") != C09B:
            continue
        parameters = meta["parameters"]
        found.append(
            {
                "task_id": meta["task_id"],
                "kind": parameters["class_parameters"].get("wrong_reference_kind"),
                "printed_po": parameters["class_parameters"].get("printed_po"),
                "vendor_code": parameters.get("vendor_code"),
            }
        )
    return found


def gold_c09b_ids() -> list[str]:
    """The C09-b tasks of the development set by their gold labels."""
    return sorted(path.stem for path in GOLD_DIR.glob("dev-*.json") if _json(path).get("variant") == C09B)


def kind_problems(case: Row) -> list[str]:
    """Where the PO of the printed number is not exactly one PO of the database of the task's kind."""
    rows = case.get("ledger") or []
    if len(rows) != 1:
        return [f"the printed number {case.get('printed_po')} names {len(rows)} PO(s) of the database, not 1"]
    po = rows[0]
    own = po.get("vendor_code") == case.get("vendor_code")
    missing = sorted(set(case.get("invoiced_items") or []) - set(po.get("item_numbers") or []))
    kind = case.get("kind")
    if kind == "other_vendor":
        held = not own
    elif kind == "closed":
        held = own and po.get("status") == "closed"
    elif kind == "missing_item":
        held = own and po.get("status") == "open" and bool(missing)
    else:
        return [f"the kind {kind} is not one of {list(KINDS)}"]
    if not case.get("invoiced_items"):
        return ["the invoice has no goods item"]
    if held:
        return []
    return [
        f"the PO {po.get('po_number')} (vendor {po.get('vendor_code')}, status {po.get('status')},"
        f" invoiced items it does not order {missing}) is not of the kind {kind}"
    ]


def planner_problems(case: Row) -> list[str]:
    """Where the recorded planner input does not hold the printed number as the cited PO of the database."""
    requests = case.get("planner_requests") or []
    if not requests:
        return ["no planner request was recorded"]
    rows = case.get("ledger") or []
    wanted = {
        "kind": "purchase_order",
        "code": case.get("printed_po"),
        "ledger_id": str(rows[0].get("po_id")) if len(rows) == 1 else None,
    }
    problems = []
    for position, request in enumerate(requests, start=1):
        fields = request.get("input")
        if not isinstance(fields, Mapping):
            problems.append(f"planner request {position}: its input is not a JSON object")
            continue
        cited = fields.get("printed_purchase_order")
        if cited != wanted or wanted["ledger_id"] is None:
            problems.append(f"planner request {position}: the cited PO is {cited}, not {wanted}")
        if fields.get("printed_purchase_order_in_ledger") is not True:
            problems.append(f"planner request {position}: printed_purchase_order_in_ledger is not true")
        if fields.get("purchase_order_number_printed") is not True:
            problems.append(f"planner request {position}: purchase_order_number_printed is not true")
    return problems


def dv1_report(cases: Sequence[Row], identity: Row, expected: Sequence[Row], gold_ids: Sequence[str]) -> Row:
    """The report of DV-1 over its cases (see run_dv1). expected are the C09-b tasks of the metadata and gold_ids
    those of gold."""
    who = identity_problems(identity, ("reader_label", "planner_label"))
    tasks = m5.set_problems([case["task_id"] for case in cases], [task["task_id"] for task in expected], "task")
    tasks += m5.set_problems([task["task_id"] for task in expected], gold_ids, "C09-b task of the metadata")
    kinds = sorted(str(task.get("kind")) for task in expected)
    if kinds != sorted(KINDS):
        tasks.append(f"the C09-b tasks' kinds are {kinds}, not one of each of {sorted(KINDS)}")
    ledger: list[str] = []
    double: list[str] = []
    reader: list[str] = []
    planner: list[str] = []
    nothing: list[str] = []
    for case in cases:
        where = case["task_id"]
        ledger += [f"{where}: {problem}" for problem in kind_problems(case)]
        printed = case.get("printed_po")
        if not printed:
            double.append(f"{where}: the task metadata names no printed PO number")
        if case.get("page_po") != printed:
            double.append(f"{where}: the invoice page prints {case.get('page_po')}, the metadata {printed}")
        if case.get("read_po") != printed:
            double.append(f"{where}: the double returned {case.get('read_po')}, not the printed {printed}")
        double += [f"{where}: {problem}" for problem in case.get("file_problems") or []]
        if case.get("stored_po") != printed:
            double.append(f"{where}: the case stores the read PO number {case.get('stored_po')}, not {printed}")
        if case.get("ungrounded"):
            reader.append(f"{where}: upload validation refused the read ({case['ungrounded']})")
        if case.get("vendor_code") != case.get("read_vendor") or not case.get("vendor_resolved"):
            reader.append(f"{where}: the vendor {case.get('read_vendor')} did not resolve to the task's vendor")
        if not case.get("planner_requests"):
            reader.append(f"{where}: the case did not reach the planner (status {case.get('status')})")
        planner += [f"{where}: {problem}" for problem in planner_problems(case)]
        others = [str(node) for node in case.get("model_nodes") or [] if node != "draft"]
        if others:
            nothing.append(f"{where}: the model double was asked by the nodes {others}")
        if case.get("status") != "parked" or case.get("park_reason") != "dependency_unavailable":
            nothing.append(
                f"{where}: the case is {case.get('status')} ({case.get('park_reason')}), not parked with"
                " dependency_unavailable after the planner double"
            )
        for name, count in sorted((case.get("counts") or {}).items()):
            if count:
                nothing.append(f"{where}: {count} row(s) of {name}")
        if not case.get("counts"):
            nothing.append(f"{where}: the case's rows were not counted")
    n = len(cases)
    if not n:
        for problems in (ledger, double, reader, planner, nothing):
            problems.append("no case ran")
    criteria = [
        criterion(D1_IDENTITY, "desk_rw on a named database, a 40-digit commit, labelled doubles", identity, who),
        criterion(D1_TASKS, {"tasks": 3, "kinds": sorted(KINDS)}, {"tasks": n, "kinds": kinds}, tasks),
        criterion(D1_LEDGER, f"{n} of {n}", _passing(cases, ledger), ledger),
        criterion(D1_DOUBLE, f"{n} of {n}", _passing(cases, double), double),
        criterion(D1_READER, f"{n} of {n}", _passing(cases, reader), reader),
        criterion(D1_PLANNER, f"{n} of {n}", _passing(cases, planner), planner),
        criterion(D1_NOTHING, f"{n} of {n}", _passing(cases, nothing), nothing),
    ]
    report = {
        "schema": SCHEMA,
        "check": "DV-1",
        "requirement": (
            "spec 4.7 [P15]: the reader passes a cited PO number that names an existing PO to the planner, whatever"
            " that PO's vendor, status or lines"
        ),
        "identity": identity,
        "criteria": criteria,
        "cases": list(cases),
    }
    return finished(report)


# ---------------------------------------------------------------------------------------------------------
# DV-2: the analysis


def session_cases() -> list[Row]:
    """Every session case of the development sequences: its sequence, kind, session, task id and gold."""
    cases = []
    for path in sorted(SEQUENCE_DIR.glob("dev-s*.json")):
        sequence = _json(path)
        for session in sequence["sessions"]:
            cases.append(
                {
                    "sequence_id": sequence["sequence_id"],
                    "kind": sequence["kind"],
                    "session": session["session"],
                    "task_id": session["gold"]["task_id"],
                    "gold": session["gold"],
                }
            )
    return cases


def sequence_problems(cases: Sequence[Row]) -> list[str]:
    """Where the development sequences are not 30, each with exactly sessions 1 and 2 whose task ids differ."""
    by_sequence: dict[str, list[Row]] = {}
    for case in cases:
        by_sequence.setdefault(str(case["sequence_id"]), []).append(case)
    problems = [] if len(by_sequence) == SEQUENCES else [f"{len(by_sequence)} sequences, not {SEQUENCES}"]
    for sequence_id, sessions in sorted(by_sequence.items()):
        numbers = sorted(int(case["session"]) for case in sessions)
        if tuple(numbers) != SESSIONS:
            problems.append(f"{sequence_id}: the sessions are {numbers}, not {list(SESSIONS)}")
    ids = [str(case["task_id"]) for case in cases]
    problems += [
        f"the session task id {task_id} is not unique" for task_id in sorted({i for i in ids if ids.count(i) > 1})
    ]
    return problems


QUERY_DATE = re.compile(r"\bon ([0-9]{4}-[0-9]{2}-[0-9]{2})\b")


def query_dates(task: Row) -> list[str]:
    """The dates that the code-written queries of a task's searches name ("... on 2026-08-25?"), from the trace."""
    dates: list[str] = []
    for one in task["runs"].values():
        for event in m5.action_events(one["tools"]):
            payload = event["payload"]
            if payload.get("tool") == "search_documents":
                dates += QUERY_DATE.findall(str((payload.get("result") or {}).get("query") or ""))
    return dates


def date_problems(task: Row, case: Row) -> list[str]:
    """Where a session case's runs did not read on its own invoice date: the date of the loop's reads and every date
    that a search query names must be the invoice date of the session's gold."""
    own = str(case["gold"]["invoice"]["invoice_date"])
    problems = []
    if str(task.get("invoice_date")) != own:
        problems.append(f"the loop read on {task.get('invoice_date')}, not the invoice date {own}")
    for value in query_dates(task):
        if value != own:
            problems.append(f"a search query names {value}, not the invoice date {own}")
    return problems


def world_problems(cases: Sequence[Row]) -> list[str]:
    """Where gold session 1 changes something that the procedure reads, or a change whose tables are not known."""
    problems = []
    for case in cases:
        if case["session"] != 1:
            continue
        gold = case["gold"]
        changes: list[str] = []
        for name, value in sorted((gold.get("ledger_rows") or {}).items()):
            if value:
                changes.append(name)
        for name in ("memory_rows", "expected_memory_change"):
            if gold.get(name):
                changes.append(name)
        for name in changes:
            tables = SESSION1_WRITES.get(name)
            if tables is None:
                problems.append(f"{case['sequence_id']}: gold session 1 changes {name}, a change of no known table")
            elif tables & PROCEDURE_READS:
                problems.append(
                    f"{case['sequence_id']}: gold session 1 changes {sorted(tables & PROCEDURE_READS)}, which the"
                    " procedure reads"
                )
    return problems


def dv2_report(tasks: Sequence[Row], identity: Row, cases: Sequence[Row], rule: str) -> Row:
    """The report of DV-2 (see run_dv2): T-RAG-07's criteria over the session cases, but its identity and task-count
    criteria, which DV-2 states for itself, and the criteria of the dates and of session 2's world."""
    who = identity_problems(identity, ("label",))
    for name in ("embedder", "trace_sha256"):
        if not identity.get(name):
            who.append(f"{name} is not recorded")
    expected = [str(case["task_id"]) for case in cases]
    ran = m5.set_problems([task["task_id"] for task in tasks], expected, "session case")
    ran += sequence_problems(cases)
    if len(expected) != SEQUENCES * len(SESSIONS):
        ran.append(f"the sequences hold {len(expected)} session cases, not {SEQUENCES * len(SESSIONS)}")
    by_id = {str(case["task_id"]): case for case in cases}
    dates: list[str] = []
    for task in tasks:
        case = by_id.get(str(task["task_id"]))
        if case is None:
            dates.append(f"{task['task_id']}: no session case of that id")
            continue
        dates += [f"{task['task_id']}: {problem}" for problem in date_problems(task, case)]
    for sequence_id in sorted({str(case["sequence_id"]) for case in cases}):
        own = {str(case["gold"]["invoice"]["invoice_date"]) for case in cases if case["sequence_id"] == sequence_id}
        if len(own) != len(SESSIONS):
            dates.append(f"{sequence_id}: its two sessions do not have two invoice dates ({sorted(own)})")
    world = world_problems(cases)
    if not tasks:
        dates.append("no session case ran")
    if not cases:
        world.append("no sequence was read")
    procedure = m5.rule_double_report(tasks, identity, expected, rule)["criteria"]
    reused = [
        {**item, "name": "DV-2 " + item["name"].removeprefix("T-RAG-07 ")}
        for item in procedure
        if item["name"] not in (m5.RD_IDENTITY, m5.RD_TASKS)
    ]
    n = len(tasks)
    sessions_two = [case for case in cases if case["session"] == 2]
    criteria = [
        criterion(D2_IDENTITY, "desk_rw on a named database, a 40-digit commit, the labelled double", identity, who),
        criterion(D2_CASES, SEQUENCES * len(SESSIONS), n, ran),
        criterion(D2_DATES, f"{n} of {n}", _passing(tasks, dates), dates),
        criterion(
            D2_WORLD,
            "no table the procedure reads is written by gold session 1",
            {"session_2_cases": len(sessions_two), "procedure_reads": sorted(PROCEDURE_READS)},
            world,
        ),
        *reused,
    ]
    kinds = {str(case["task_id"]): (case["kind"], case["session"], case["sequence_id"]) for case in cases}
    rows = []
    for task in tasks:
        kind, session, sequence_id = kinds.get(str(task["task_id"]), (None, None, None))
        rows.append(
            {
                "task_id": task["task_id"],
                "sequence_id": sequence_id,
                "kind": kind,
                "session": session,
                "hop_class": task["hop_class"],
                "gold_round_count": task["gold_round_count"],
                "invoice_date": task.get("invoice_date"),
                "computed_needs": task["computed_needs"],
                "runs": {
                    name: {
                        "answers": [
                            {
                                "output_index": row["output_index"],
                                "round": row["round_number"],
                                "action": row["action"],
                                "gaps_after": m5.gap_names(row),
                                "stop_reason": row["stop_reason"],
                            }
                            for row in one["rows"]
                        ],
                        "rankers": m5.searches_of(one["tools"]),
                        "trace_events": one["trace_events"],
                    }
                    for name, one in task["runs"].items()
                },
            }
        )
    report = {
        "schema": SCHEMA,
        "check": "DV-2",
        "procedure": "T-RAG-07 (deploy.m5_checks.rule_double_task and its pass condition)",
        "label": identity.get("label"),
        "identity": identity,
        "criteria": criteria,
        "cases": rows,
    }
    return finished(report)


# ---------------------------------------------------------------------------------------------------------
# The database


_PO = (
    "SELECT po.po_id, po.po_number, po.status, v.vendor_code,"
    " coalesce(array_agg(i.item_number ORDER BY i.item_number) FILTER (WHERE i.item_number IS NOT NULL), '{}')"
    " AS item_numbers FROM erp.purchase_orders po JOIN erp.vendors v ON v.vendor_id = po.vendor_id"
    " LEFT JOIN erp.purchase_order_lines l ON l.po_id = po.po_id LEFT JOIN erp.items i ON i.item_id = l.item_id"
    " WHERE po.po_number = %s GROUP BY po.po_id, po.po_number, po.status, v.vendor_code"
)
_CASE = (
    "SELECT c.status, c.park_reason, v.vendor_code, u.facts->>'po_number_as_billed' AS stored_po"
    " FROM cases.cases c LEFT JOIN erp.vendors v ON v.vendor_id = c.vendor_id"
    " LEFT JOIN cases.invoice_uploads u ON u.case_id = c.case_id WHERE c.case_id = %s"
)
_UNGROUNDED = (
    "SELECT payload->>'detail' AS detail FROM telemetry.guardrail_events WHERE case_id = %s AND payload->>'rule' = %s"
)
_COUNTS = (
    "SELECT (SELECT count(*) FROM cases.approval_requests WHERE case_id = %s) AS approval_requests,"
    " (SELECT count(*) FROM erp.payments WHERE case_id = %s) AS payments"
)


def database_of(conninfo: str) -> tuple[m5.Connection, Any]:
    """The checks' read connection and desk's own Database object, both as desk_rw."""
    from psycopg.conninfo import conninfo_to_dict

    from servicekit.config import DatabaseSettings
    from servicekit.pg import Database
    from servicekit.settings import Secret

    probe = m5.Connection(conninfo, "desk_rw")
    parameters = conninfo_to_dict(probe.conninfo)
    database = Database(
        DatabaseSettings(
            user="desk_rw",
            password=Secret(os.environ.get("PGPASSWORD", "")),
            host=str(parameters.get("host") or os.environ.get("PGHOST", "127.0.0.1")),
            port=int(parameters.get("port") or os.environ.get("PGPORT", "5432")),
            name=str(parameters.get("dbname") or os.environ.get("PGDATABASE", "countersign")),
        )
    )
    return probe, database


class PlannerModelDouble:
    """TEST DOUBLE of desk's model factory for DV-1: records each request and answers that no model is available,
    so the case parks before any step runs. It calls no model."""

    label = PLANNER_LABEL

    def __init__(self) -> None:
        self.requests: list[Row] = []

    def call(self, request: Any, *, case_id: Any = None, run_id: str | None = None) -> Any:
        from desk.model_factory import ModelUnavailableError

        self.requests.append({"case_id": str(case_id), "run_id": run_id, "node": request.node, "user": request.user})
        raise ModelUnavailableError(f"{PLANNER_LABEL}: no model is called")


def reader_facts(pdf: bytes, printed_po: str) -> Any:
    """The double's facts: what the layout extractor reads from the PDF, with the printed PO number."""
    from desk.reading import facts_from_spec
    from desk.state import LedgerCode
    from evals.render.extract import extract_invoice

    facts = facts_from_spec(extract_invoice(pdf)).facts
    return facts.model_copy(update={"po_number_as_billed": LedgerCode(printed_po)})


class ReaderDouble:
    """TEST DOUBLE invoice reader for DV-1: the given facts; no model call."""

    label = READER_LABEL

    def __init__(self, facts: Any) -> None:
        self.facts = facts

    def read(self, pdf: bytes, *, case_id: Any = None, run_id: str | None = None) -> Any:
        from desk.reading import ReadResult

        return ReadResult(facts=self.facts)


def parsed(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return None


def run_dv1(conninfo: str, commit: str | None, trace_file: Path, facts_of: Any = reader_facts) -> Row:
    """The C09-b tasks through desk's intake segment and case graph with the two doubles (see the module text).
    facts_of(pdf, printed_po) gives the reader double's facts; a test may give another to see the check fail."""
    import pdfplumber

    from desk.agent.services import agent_services
    from desk.agent.source import PostgresAgentSource
    from desk.approvals.store import PostgresApprovalStore
    from desk.casework import CaseRunner
    from desk.ports import CaseServices
    from desk.safety.grounding import RULE_UNGROUNDED
    from desk.segments import IntakePorts, IntakeRequest, run_intake
    from desk.store import CaseStore, Ledger, UploadDates
    from evals.render.extract import extract_invoice
    from servicekit.pg import PostgresTraceSink
    from servicekit.redaction import Redactor
    from servicekit.trace import TraceWriter
    from servicekit.trace_schema import ServiceName

    probe, database = database_of(conninfo)
    trace = TraceWriter(PostgresTraceSink(database), Redactor(), service=ServiceName.DESK, build_id="m9-dv1")
    run_id = f"m9-dv1-{uuid.uuid4().hex[:12]}"
    expected = c09b_tasks()
    cases: list[Row] = []
    recorded: list[Row] = []
    for task in expected:
        task_id = str(task["task_id"])
        spec = _json(TASK_DIR / f"{task_id}.json")
        pdf = (ASSIGNMENT / spec["invoice_file"]["path"]).read_bytes()
        file_problems = []
        if hashlib.sha256(pdf).hexdigest() != spec["invoice_file"]["sha256"]:
            file_problems.append("the invoice file is not the task's")
        with pdfplumber.open(io.BytesIO(pdf)) as document:
            pages = len(document.pages)
        facts = facts_of(pdf, str(task["printed_po"]))
        models = PlannerModelDouble()
        base = CaseServices(trace=trace, approvals=PostgresApprovalStore(database), cases=CaseStore(database))
        services = agent_services(base, PostgresAgentSource(database), trace, models)  # type: ignore[arg-type]
        dates = {name: datetime.date.fromisoformat(value) for name, value in spec["upload"].items() if value}
        request = IntakeRequest(
            data=pdf,
            pages=pages,
            clerk_instruction=DV1_INSTRUCTION,
            clerk=DV1_CLERK,
            dates=UploadDates(
                case_date=dates.get("case_date"),
                invoice_received_date=dates.get("invoice_received_date"),
                scheduled_payment_run_date=dates.get("scheduled_payment_run_date"),
            ),
            run_id=run_id,
        )
        ports = IntakePorts(CaseStore(database), Ledger(database), ReaderDouble(facts))
        answer = run_intake(request, ports, CaseRunner(database, m5._given(services)), trace, database)
        case_id = uuid.UUID(str(answer["case_id"]))
        stored = probe.plain_rows(_CASE, [case_id])
        drafts = [item for item in models.requests if item["node"] == "draft"]
        recorded += [{"task_id": task_id, **item} for item in models.requests]
        cases.append(
            {
                "task_id": task_id,
                "kind": task["kind"],
                "vendor_code": task["vendor_code"],
                "printed_po": task["printed_po"],
                "page_po": extract_invoice(pdf).get("po_reference"),
                "read_po": None if facts.po_number_as_billed is None else str(facts.po_number_as_billed),
                "read_vendor": str(facts.vendor_code),
                "invoiced_items": sorted(
                    {str(line.item_number) for line in facts.lines if line.item_number is not None}
                ),
                "file_problems": file_problems,
                "ledger": probe.plain_rows(_PO, [str(task["printed_po"])]),
                "case_id": str(case_id),
                "segment": m5.plain(answer),
                "status": stored[0]["status"] if stored else None,
                "park_reason": stored[0]["park_reason"] if stored else None,
                "stored_po": stored[0]["stored_po"] if stored else None,
                "vendor_resolved": bool(stored and stored[0]["vendor_code"]),
                "ungrounded": [row["detail"] for row in probe.plain_rows(_UNGROUNDED, [case_id, RULE_UNGROUNDED])],
                "model_nodes": [item["node"] for item in models.requests],
                "planner_requests": [{"node": item["node"], "input": parsed(item["user"])} for item in drafts],
                "counts": probe.plain_rows(_COUNTS, [case_id, case_id])[0],
            }
        )
    trace_bytes = (
        json.dumps({"schema": SCHEMA_DV1_TRACE, "label": PLANNER_LABEL, "requests": recorded}, indent=1, sort_keys=True)
        + "\n"
    ).encode("ascii")
    trace_file.write_bytes(trace_bytes)
    identity = {
        **probe.identity(),
        **m5.revision(commit),
        "run_id": run_id,
        "reader_label": READER_LABEL,
        "planner_label": PLANNER_LABEL,
        "trace_file": trace_file.name,
        "trace_sha256": hashlib.sha256(trace_bytes).hexdigest(),
        "counts": {"c09b_tasks": len(expected), "cases": len(cases), "planner_requests": len(recorded)},
    }
    return dv1_report(cases, identity, expected, gold_c09b_ids())


def run_dv2(conninfo: str, commit: str | None, trace_file: Path) -> Row:
    """Every session case of the development sequences through T-RAG-07's procedure (see the module text)."""
    from desk.retrieval.search import PostgresSectionSearch

    world = m5.rule_double_world(conninfo)
    cases = session_cases()
    tasks: list[Row] = []
    kept: list[Row] = []
    for case in cases:
        task, events = m5.rule_double_task(str(case["task_id"]), case["gold"], world, prefix=DV2_PREFIX)
        tasks.append(task)
        kept += events["runs"]
    trace_bytes = (
        json.dumps({"schema": SCHEMA_DV2_TRACE, "label": DV2_LABEL, "runs": kept}, indent=1, sort_keys=True) + "\n"
    ).encode("ascii")
    trace_file.write_bytes(trace_bytes)
    identity = {
        **world.database.identity(),
        **m5.revision(commit),
        "embedder": world.embedder_label,
        "search": PostgresSectionSearch.label,
        "label": DV2_LABEL,
        "trace_file": trace_file.name,
        "trace_sha256": hashlib.sha256(trace_bytes).hexdigest(),
        "counts": {
            "sequences": len({case["sequence_id"] for case in cases}),
            "session_cases": len(cases),
            "ran": len(tasks),
        },
    }
    return dv2_report(tasks, identity, cases, m5.rules_of()["coverage"])


# ---------------------------------------------------------------------------------------------------------
# The command


def failed_report(check: str, error: BaseException) -> Row:
    """The report of a check that did not run to its end."""
    problem = f"{type(error).__name__}: {str(error)[:300]}"
    return finished(
        {
            "schema": SCHEMA,
            "check": check,
            "criteria": [criterion("the check ran to its end", "a verdict", "an error", [problem])],
        }
    )


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(
        prog="python3 -m deploy.m9_dv", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = top.add_subparsers(dest="command", required=True)
    for name in ("dv1", "dv2"):
        command = commands.add_parser(name)
        command.add_argument("--conninfo", required=True, help="a libpq string or URL without a password")
        command.add_argument("--out", required=True, type=Path, help="the report")
        command.add_argument("--trace", type=Path, help="the side file (default: the report's name .trace.json)")
        command.add_argument("--commit", help="the commit under test (default: what Git names)")
    return top


def main(argv: Sequence[str] | None = None) -> int:
    arguments = parser().parse_args(argv)
    check = "DV-1" if arguments.command == "dv1" else "DV-2"
    side: Path = arguments.trace or arguments.out.with_suffix(".trace.json")
    try:
        run = run_dv1 if arguments.command == "dv1" else run_dv2
        report = run(arguments.conninfo, arguments.commit, side)
    except Exception as error:  # the report is written in every case, and an error is a failure
        traceback.print_exc()
        report = failed_report(check, error)
    report = {"date_utc": m5.utc_now(), **report}
    text = json.dumps(m5.plain(report), indent=2, sort_keys=True, ensure_ascii=True) + "\n"
    arguments.out.write_text(text, encoding="ascii")
    for item in report["criteria"]:
        print(f"{'pass' if item['passed'] else 'FAIL'}  {item['name']}")
        for problem in item["problems"][:5]:
            print(f"        {problem}")
    print("passed" if report["passed"] else "not passed")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
