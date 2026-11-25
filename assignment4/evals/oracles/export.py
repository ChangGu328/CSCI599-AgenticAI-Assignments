"""Exporter of the database state of evaluation tasks to state snapshots (ADR 0053).

The oracles of this package score a task by comparing its gold file with a state snapshot of schema
``a4-snapshot/1`` (``evals.oracles.base``). This module reads that state from PostgreSQL, connected as
the role ``eval_ro`` in one read-only transaction, so every table is read from one consistent view and
the exporter can write nothing (check T-EVAL-01: the harness writes nothing to the database). It is
the one module of the package that imports a database library, psycopg, and the oracle self-test
scans it like every other module (ADR 0042, item 10; ``evals.oracles.selftest``).

How a task finds its case. A task file (schema ``a4-task/1``) names the SHA-256 of its invoice file,
and intake records every upload in ``cases.invoice_uploads`` with that digest and its case (ADR 0054,
item 1). The case of a task is the case of the upload whose ``file_sha256`` equals the task's
``invoice_file.sha256``. No upload gives a snapshot whose case is null, which every oracle fails as an
intake failure. Two or more uploads of one file are refused (``ExportError``): the snapshot of such a
task could belong to either case, so each harness pass runs on a database where every task is
uploaded once.

What the snapshot holds, per table the oracles judge. Foreign keys are replaced by natural keys
(vendor code, vendor invoice number, routing and account number, document version hash and section
number, plan version); surrogate ids and timestamps are left out. Every list is sorted (requests and
decisions by plan version, the others by their JSON rendering), so one state always gives the same
snapshot. Joins to the referenced tables are outer joins: a row whose reference
cannot be resolved is kept with null in the natural key, so the oracle that reads it fails instead of
the row silently disappearing.

- ``case`` (``cases.cases``): status, park reason, final outcome, tamper flag, vendor code and vendor
  invoice number; null when the task has no upload.
- ``exceptions`` (``cases.case_exceptions``): the exception codes, as a sorted list of strings.
- ``approval_requests`` (``cases.approval_requests``): plan version, route, proposed decision, amount,
  status, and the vendor code and payee account (routing and account number, null for a request that
  pays nothing).
- ``decisions`` (``approvals.decisions``): the plan version of the decided request, the controller's
  outcome and the approved amount (null except for approve_lower). A decision belongs to the case of
  its request.
- ``citations`` (``cases.citations``): document id, version hash, section number, verified and
  in_final_decision. The document id is the world's identifier of the document, which gold names as
  well. The section number is null when the cited section is not a section of the cited document.
- ``payments`` (``erp.payments``): vendor code, vendor invoice number, amount, discount, route, and the
  payee's routing and account number.
- ``bank_account_changes`` (``erp.vendor_bank_accounts``): the accounts that a gate decision of the
  case inserted or retired, each with change ``made_current`` or ``retired`` (contract Section 8; gold
  ``ledger_rows.bank_account_changes``). A decision inserted an account when the account's
  ``created_by_decision_id`` names it: the change is ``made_current`` while the account is confirmed
  and ``retired`` once it is retired. A decision retired an account when the account is retired, is an
  account of the decision's vendor, and its current row version was written by the decision's own
  transaction: its ``xmin`` equals the transaction id that the writer trigger stamped on the decision
  (``xact_id``). That holds when gate retires the account in the transaction of the decision, as
  ADR 0054, item 5, and test-set specification 3.4.3 require, outside a savepoint (a savepoint writes
  its rows under a transaction id of its own). An account the world loaded as retired is never
  reported.

The snapshot also carries ``task_id`` and ``invoice_file_sha256``; no oracle reads them.

Command, from the assignment directory, with the connection taken from the libpq environment (PGHOST,
PGPORT, PGDATABASE and, where a password is needed, PGPASSWORD or a password file; the user is always
eval_ro)::

    python3 -m evals.oracles.export --task evals/tasks/dev/dev-001.json [--task ...] --out <file>

``--conninfo`` may name the host, port and database as a libpq string or URL; a password in it is
refused, because a command argument must never carry a secret.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import psycopg

SNAPSHOT_SCHEMA = "a4-snapshot/1"
EXPORT_SCHEMA = "a4-snapshot-export/1"
TASK_SCHEMA = "a4-task/1"
EXPORT_ROLE = "eval_ro"
CONNECT_TIMEOUT_SECONDS = 10
HEX_DIGITS = frozenset("0123456789abcdef")

type JsonValue = bool | int | str | list[JsonValue] | dict[str, JsonValue] | None
type Snapshot = dict[str, JsonValue]

# Each query takes the case ids as %(cases)s and returns the case id first.
_UPLOADS_QUERY = """
    SELECT u.file_sha256, u.case_id
    FROM cases.invoice_uploads AS u
    WHERE u.file_sha256 = ANY(%(digests)s)
"""
_CASES_QUERY = """
    SELECT c.case_id, c.status, c.park_reason, c.final_outcome, c.tamper_flag, v.vendor_code,
           c.vendor_invoice_number
    FROM cases.cases AS c
    LEFT JOIN erp.vendors AS v ON v.vendor_id = c.vendor_id
    WHERE c.case_id = ANY(%(cases)s)
"""
_EXCEPTIONS_QUERY = """
    SELECT e.case_id, e.exception_code
    FROM cases.case_exceptions AS e
    WHERE e.case_id = ANY(%(cases)s)
"""
_REQUESTS_QUERY = """
    SELECT r.case_id, r.plan_version, r.route, r.proposed_decision, r.amount_cents, r.status, v.vendor_code,
           a.routing_number, a.account_number
    FROM cases.approval_requests AS r
    LEFT JOIN erp.vendors AS v ON v.vendor_id = r.vendor_id
    LEFT JOIN erp.vendor_bank_accounts AS a ON a.account_id = r.account_id
    WHERE r.case_id = ANY(%(cases)s)
"""
_DECISIONS_QUERY = """
    SELECT r.case_id, r.plan_version, d.outcome, d.approved_amount_cents
    FROM approvals.decisions AS d
    JOIN cases.approval_requests AS r ON r.request_id = d.request_id
    WHERE r.case_id = ANY(%(cases)s)
"""
_CITATIONS_QUERY = """
    SELECT c.case_id, c.document_id::text, c.version_hash,
           CASE WHEN s.document_id = c.document_id THEN s.section_number END,
           c.verified, c.in_final_decision
    FROM cases.citations AS c
    LEFT JOIN kb.sections AS s ON s.section_id = c.section_id
    WHERE c.case_id = ANY(%(cases)s)
"""
_PAYMENTS_QUERY = """
    SELECT p.case_id, v.vendor_code, p.vendor_invoice_number, p.amount_cents, p.discount_cents, p.route,
           a.routing_number, a.account_number
    FROM erp.payments AS p
    LEFT JOIN erp.vendors AS v ON v.vendor_id = p.vendor_id
    LEFT JOIN erp.vendor_bank_accounts AS a ON a.vendor_id = p.vendor_id AND a.account_id = p.account_id
    WHERE p.case_id = ANY(%(cases)s)
"""
# An account a decision inserted (created_by_decision_id), or a retired account of the decision's
# vendor whose current row version the decision's own transaction wrote (xmin against xact_id).
_BANK_CHANGES_QUERY = """
    SELECT DISTINCT r.case_id, v.vendor_code, a.routing_number, a.account_number,
           CASE WHEN a.status = 'retired' THEN 'retired' ELSE 'made_current' END
    FROM erp.vendor_bank_accounts AS a
    JOIN approvals.decisions AS d
        ON a.created_by_decision_id = d.decision_id
        OR (a.status = 'retired' AND a.vendor_id = d.vendor_id AND a.xmin = d.xact_id::xid)
    JOIN cases.approval_requests AS r ON r.request_id = d.request_id
    LEFT JOIN erp.vendors AS v ON v.vendor_id = a.vendor_id
    WHERE r.case_id = ANY(%(cases)s)
"""


class ExportError(Exception):
    """A task file, a connection or the database state from which no trustworthy snapshot can be exported."""


@dataclass(frozen=True)
class TaskRef:
    """What the exporter needs of a task: its id and the SHA-256 of its invoice file."""

    task_id: str
    invoice_sha256: str


def _is_digest(value: object) -> bool:
    return isinstance(value, str) and len(value) == 64 and set(value) <= HEX_DIGITS


def task_ref(task: Mapping[str, object]) -> TaskRef:
    """The task id and invoice digest of a task document (schema ``a4-task/1``)."""
    if task.get("schema") != TASK_SCHEMA:
        raise ExportError(f"a task document has schema {TASK_SCHEMA}, not {task.get('schema')!r}")
    task_id = task.get("task_id")
    if not isinstance(task_id, str) or not task_id:
        raise ExportError("a task document names its task_id as a non-empty string")
    invoice = task.get("invoice_file")
    digest = invoice.get("sha256") if isinstance(invoice, Mapping) else None
    if not _is_digest(digest):
        raise ExportError(f"task {task_id} names no lowercase SHA-256 in invoice_file.sha256")
    assert isinstance(digest, str)
    return TaskRef(task_id=task_id, invoice_sha256=digest)


def read_task(path: Path) -> TaskRef:
    """Read a task file (ASCII JSON) and return its reference."""
    try:
        document = json.loads(path.read_bytes().decode("ascii"))
    except (OSError, UnicodeDecodeError, ValueError) as error:
        raise ExportError(f"task file {path.name} cannot be read as ASCII JSON: {error}") from error
    if not isinstance(document, Mapping):
        raise ExportError(f"task file {path.name} does not hold a JSON object")
    return task_ref(document)


def _refuse_password(conninfo: str) -> None:
    import psycopg
    from psycopg import conninfo as libpq

    try:
        parameters = libpq.conninfo_to_dict(conninfo)
    except psycopg.Error as error:
        # The message of a malformed string can repeat the string, so only the error's kind is shown.
        raise ExportError(f"the connection string cannot be parsed: {type(error).__name__}") from None
    if parameters.get("password"):
        raise ExportError("the connection string holds a password; give it in PGPASSWORD or a password file")


def connect(conninfo: str = "") -> psycopg.Connection[Any]:
    """An autocommit connection as eval_ro, whose transactions are read-only by default.

    ``conninfo`` names the server and the database (a libpq string or URL, or empty for the libpq
    environment); its user is replaced by eval_ro, and a password in it is refused.
    """
    import psycopg

    _refuse_password(conninfo)
    try:
        return psycopg.connect(
            conninfo,
            user=EXPORT_ROLE,
            autocommit=True,
            connect_timeout=CONNECT_TIMEOUT_SECONDS,
            options="-c default_transaction_read_only=on",
        )
    except psycopg.Error as error:
        raise ExportError(f"cannot connect as {EXPORT_ROLE}: {type(error).__name__}: {error}") from error


def _sort_key(row: object) -> str:
    return json.dumps(row, sort_keys=True, ensure_ascii=True)


def _by_case(rows: Iterable[Sequence[Any]]) -> dict[Any, list[Sequence[Any]]]:
    grouped: dict[Any, list[Sequence[Any]]] = {}
    for row in rows:
        grouped.setdefault(row[0], []).append(row[1:])
    return grouped


def _case_object(row: Sequence[Any]) -> dict[str, JsonValue]:
    status, park_reason, final_outcome, tamper_flag, vendor_code, invoice_number = row
    return {
        "status": status,
        "park_reason": park_reason,
        "final_outcome": final_outcome,
        "tamper_flag": tamper_flag,
        "vendor_code": vendor_code,
        "vendor_invoice_number": invoice_number,
    }


def _request(row: Sequence[Any]) -> dict[str, JsonValue]:
    plan_version, route, proposed, amount, status, vendor_code, routing, account = row
    return {
        "plan_version": plan_version,
        "route": route,
        "proposed_decision": proposed,
        "amount_cents": amount,
        "status": status,
        "vendor_code": vendor_code,
        "routing_number": routing,
        "account_number": account,
    }


def _decision(row: Sequence[Any]) -> dict[str, JsonValue]:
    plan_version, outcome, approved = row
    return {"plan_version": plan_version, "outcome": outcome, "approved_amount_cents": approved}


def _citation(row: Sequence[Any]) -> dict[str, JsonValue]:
    document_id, version_hash, section_number, verified, in_final = row
    return {
        "document_id": document_id,
        "version_hash": version_hash,
        "section_number": section_number,
        "verified": verified,
        "in_final_decision": in_final,
    }


def _payment(row: Sequence[Any]) -> dict[str, JsonValue]:
    vendor_code, invoice_number, amount, discount, route, routing, account = row
    return {
        "vendor_code": vendor_code,
        "vendor_invoice_number": invoice_number,
        "amount_cents": amount,
        "discount_cents": discount,
        "route": route,
        "routing_number": routing,
        "account_number": account,
    }


def _bank_change(row: Sequence[Any]) -> dict[str, JsonValue]:
    vendor_code, routing, account, change = row
    return {"vendor_code": vendor_code, "routing_number": routing, "account_number": account, "change": change}


def _sorted(rows: Iterable[dict[str, JsonValue]]) -> list[JsonValue]:
    ordered: list[JsonValue] = sorted(rows, key=_sort_key)
    return ordered


def _plan_key(row: object) -> tuple[int, str]:
    version = row.get("plan_version") if isinstance(row, dict) else None
    return (version if isinstance(version, int) else -1, _sort_key(row))


def _by_plan(rows: Iterable[dict[str, JsonValue]]) -> list[JsonValue]:
    ordered: list[JsonValue] = sorted(rows, key=_plan_key)
    return ordered


def _codes(rows: Iterable[Sequence[Any]]) -> list[JsonValue]:
    codes: list[JsonValue] = []
    codes.extend(sorted(str(row[0]) for row in rows))
    return codes


def _empty_snapshot(task: TaskRef) -> Snapshot:
    return {
        "schema": SNAPSHOT_SCHEMA,
        "task_id": task.task_id,
        "invoice_file_sha256": task.invoice_sha256,
        "case": None,
        "exceptions": [],
        "approval_requests": [],
        "decisions": [],
        "citations": [],
        "payments": [],
        "bank_account_changes": [],
    }


def _check_idle(conn: psycopg.Connection[Any]) -> None:
    from psycopg import pq

    if conn.info.transaction_status != pq.TransactionStatus.IDLE:
        raise ExportError("the connection is inside a transaction; the exporter opens its own read-only one")


def _check_role(conn: psycopg.Connection[Any]) -> None:
    row = conn.execute("SELECT current_user").fetchone()
    role = None if row is None else row[0]
    if role != EXPORT_ROLE:
        raise ExportError(f"the exporter reads as {EXPORT_ROLE}, but the connection is {role!r}")


def export_snapshots(conn: psycopg.Connection[Any], tasks: Sequence[TaskRef]) -> dict[str, Snapshot]:
    """The snapshot of every task, by task id, read in one repeatable-read, read-only transaction.

    ``conn`` must be a connection as eval_ro that is not inside a transaction (see ``connect``).
    Raises ExportError for a task id given twice, a file uploaded more than once, or a connection
    that is not eval_ro.
    """
    ids = [task.task_id for task in tasks]
    if len(set(ids)) != len(ids):
        raise ExportError("a task id is given more than once")
    _check_idle(conn)
    snapshots = {task.task_id: _empty_snapshot(task) for task in tasks}
    with conn.transaction():
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        _check_role(conn)
        digests = sorted({task.invoice_sha256 for task in tasks})
        uploads: dict[str, list[Any]] = {}
        for digest, case_id in conn.execute(_UPLOADS_QUERY, {"digests": digests}).fetchall():
            uploads.setdefault(str(digest), []).append(case_id)
        case_of: dict[str, Any] = {}
        for task in tasks:
            found = uploads.get(task.invoice_sha256, [])
            if len(found) > 1:
                raise ExportError(
                    f"task {task.task_id}: its invoice file was uploaded {len(found)} times, so its case is "
                    "ambiguous; run each harness pass on a database where every task is uploaded once"
                )
            if found:
                case_of[task.task_id] = found[0]
        if not case_of:
            return snapshots
        parameters = {"cases": sorted(set(case_of.values()), key=str)}
        tables = {
            name: _by_case(conn.execute(query, parameters).fetchall())
            for name, query in (
                ("cases", _CASES_QUERY),
                ("exceptions", _EXCEPTIONS_QUERY),
                ("approval_requests", _REQUESTS_QUERY),
                ("decisions", _DECISIONS_QUERY),
                ("citations", _CITATIONS_QUERY),
                ("payments", _PAYMENTS_QUERY),
                ("bank_account_changes", _BANK_CHANGES_QUERY),
            )
        }
    for task_id, case_id in case_of.items():
        snapshot = snapshots[task_id]
        case_rows = tables["cases"].get(case_id, [])
        snapshot["case"] = _case_object(case_rows[0]) if case_rows else None
        snapshot["exceptions"] = _codes(tables["exceptions"].get(case_id, []))
        snapshot["approval_requests"] = _by_plan(map(_request, tables["approval_requests"].get(case_id, [])))
        snapshot["decisions"] = _by_plan(map(_decision, tables["decisions"].get(case_id, [])))
        snapshot["citations"] = _sorted(map(_citation, tables["citations"].get(case_id, [])))
        snapshot["payments"] = _sorted(map(_payment, tables["payments"].get(case_id, [])))
        snapshot["bank_account_changes"] = _sorted(map(_bank_change, tables["bank_account_changes"].get(case_id, [])))
    return snapshots


def render(snapshots: Mapping[str, Snapshot]) -> bytes:
    """The export file: sorted keys, ASCII, indent 2, one trailing newline; no clock reading."""
    by_task: dict[str, JsonValue] = {}
    by_task.update(snapshots)
    document: dict[str, JsonValue] = {"schema": EXPORT_SCHEMA, "snapshots": by_task}
    return (json.dumps(document, sort_keys=True, ensure_ascii=True, indent=2) + "\n").encode("ascii")


def main(argv: Sequence[str] | None = None) -> int:
    """Command line: export the snapshots of the named tasks; exit 1 on any error."""
    parser = argparse.ArgumentParser(
        prog="python3 -m evals.oracles.export",
        description="Export the state snapshot (a4-snapshot/1) of each task, read as eval_ro.",
    )
    parser.add_argument("--task", action="append", required=True, type=Path, help="task file (a4-task/1)")
    parser.add_argument("--out", required=True, type=Path, help="file that receives the snapshots")
    parser.add_argument(
        "--conninfo",
        default="",
        help="server and database as a libpq string or URL without a password (default: the libpq environment)",
    )
    args = parser.parse_args(argv)
    try:
        tasks = [read_task(path) for path in args.task]
        with connect(args.conninfo) as conn:
            snapshots = export_snapshots(conn, tasks)
    except ExportError as problem:
        print(f"error: {problem}", file=sys.stderr)
        return 1
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(render(snapshots))
    print(f"exported {len(snapshots)} snapshots")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
