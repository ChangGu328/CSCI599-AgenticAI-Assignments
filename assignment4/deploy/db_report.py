"""Read-only database reports of the deployed skeleton, for a one-off execution of the migration job.

    python -m deploy.db_report grants          (check T-GATE-35)
    python -m deploy.db_report rows --case ID  (check T-GATE-33: the rows of one case)
    python -m deploy.db_report memory --case ID  (check T-MEM-03: the memory rows of one case)
    python -m deploy.db_report probes --probe KIND:ID [--probe KIND:ID ...]  (M10: content hashes of probe records)
    python -m deploy.db_report digest           (M10: content digest of the loaded world)
    python -m deploy.db_report a2a-timing --run ID [--run ID ...]  (M10: A2A frame timing of runs)

The deployed database is reachable only through Cloud SQL's connector inside Cloud Run, and only the
migration job holds every role's password (its secrets). So these reports run as a one-off
execution of the existing job with its arguments replaced, which creates no resource:

    gcloud run jobs execute csci599-a4-migrate --args=python,-m,deploy.db_report,grants --wait ...

The image's entry point (deploy/launch.sh) runs the arguments instead of the migration. Each report
prints one JSON line, which Cloud Logging keeps; `python -m deploy.cloud.live grants` reads it back
and judges it. No URL, password or secret value is ever printed.

- grants: as migrator, db/catalog.py's compare() (the deployed grants of every role against the
  model of db/grants.py); for desk_rw and vendor_rw, the ADR 0037 measurements: CREATE on every
  schema, the role attributes, the memberships, and CONNECT, CREATE and TEMPORARY on every database
  of the server with a connection attempt, as the role, to every database on which it holds CONNECT
  (it creates nothing there); then db/catalog.py's run_probes(), each role logged in as itself,
  every statement in a transaction that is rolled back (the DDL attempts and desk_rw's money writes
  must fail with SQLSTATE 42501). Only the probes of desk_rw and vendor_rw, gate_rw's payment insert
  and any failed probe are printed, so that the line stays well inside Cloud Logging's entry size.
- rows: as eval_ro, the read-only role, the case's status and its count of payments, decisions,
  approval requests and outbox rows, and the total rows of those tables. It reads and writes nothing
  else.
- memory: as eval_ro, what deploy/m8_live.py reads for a T-MEM-01 trial from the database for one case
  (case_rows and the facts join): the case's status, final outcome and park reason; its graph thread
  ids; its stored plan versions, each step reduced to m8_live.plan_shape's kind and action (without
  the case's own ids) plus the step's memory_refs; the trusted memory.vendor_facts rows of the case
  with their source decision and whether it paid; desk's memory_recall events of the case with only
  their memory_refs and the fact ids and tables they read; the count of remote tasks and of live model
  calls. Every printed text is an id, a date or a code: a string that is not code-shaped is replaced by
  a marker that holds only a digest of it (so that two plans still compare equal or not), and no free
  text written by a vendor or a model reaches the log. A line longer than MEMORY_LINE_LIMIT is not
  printed; the report says so instead.

- probes (M10; T-DEP-05 to T-DEP-07): as eval_ro, for each probe record named KIND:UUID (a paid case, a pending
  approval, a parked case, a memory fact or a vendor-task wait; PROBE_TABLES lists the rows each kind covers), the
  count and the SHA-256 of its rows in PostgreSQL's text form, sorted bytewise, and one digest over them; the
  content of a row is never printed.
- digest (M10; T-GATE-81): as eval_ro, the count and the SHA-256 of every table of the world package that A4_WORLD
  names, as loaded in the database, with the file digests and row counts of the package in the image.
- a2a-timing (M10; T-A2A-17): as eval_ro, the side, method, run id, time and elapsed milliseconds of the A2A frames
  of the named runs, and the latency of the vendor agents' model calls on their tasks, in the shapes that
  deploy/m7_live.py timing reads; no frame content, hash or text.

The migrate image must carry this module and db/catalog.py (deploy/build_context.py stages them;
MIGRATE_DEPLOY_MODULES and DATABASE_MODULES there). psycopg is imported only when a report connects.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import uuid
from collections.abc import Callable, Mapping, Sequence
from decimal import Decimal
from typing import Any

from db import apply, catalog, grants
from deploy import migrate

RECORD = "a4-db-report/1"
MEASURED_ROLES = ("desk_rw", "vendor_rw")
ATTRIBUTES = ("rolsuper", "rolcreatedb", "rolcreaterole", "rolreplication", "rolbypassrls", "rolcanlogin")
EVAL_ROLE = "eval_ro"
ROW_TABLES = ("cases.cases", "cases.approval_requests", "approvals.decisions", "approvals.outbox", "erp.payments")

DATABASE_RIGHTS = """
    SELECT d.datname,
        pg_catalog.has_database_privilege(%(role)s, d.oid, 'CONNECT'),
        pg_catalog.has_database_privilege(%(role)s, d.oid, 'CREATE'),
        pg_catalog.has_database_privilege(%(role)s, d.oid, 'TEMPORARY')
    FROM pg_catalog.pg_database AS d
    ORDER BY d.datname
"""
SCHEMA_RIGHTS = """
    SELECT n.nspname, pg_catalog.has_schema_privilege(%(role)s, n.oid, 'CREATE')
    FROM pg_catalog.pg_namespace AS n
    ORDER BY n.nspname
"""
ROLE_ATTRIBUTES = f"SELECT {', '.join(ATTRIBUTES)} FROM pg_catalog.pg_roles WHERE rolname = %(role)s"
MEMBERSHIPS = """
    SELECT r.rolname
    FROM pg_catalog.pg_auth_members AS m
    JOIN pg_catalog.pg_roles AS r ON r.oid = m.roleid
    JOIN pg_catalog.pg_roles AS u ON u.oid = m.member
    WHERE u.rolname = %(role)s
    ORDER BY r.rolname
"""
CASE_ROWS = {
    "cases": "SELECT status FROM cases.cases WHERE case_id = %(case)s",
    "approval_requests": "SELECT count(*) FROM cases.approval_requests WHERE case_id = %(case)s",
    "decisions": "SELECT count(*) FROM approvals.decisions WHERE case_id = %(case)s",
    "outbox": "SELECT count(*) FROM approvals.outbox WHERE case_id = %(case)s",
    "payments": "SELECT count(*) FROM erp.payments WHERE case_id = %(case)s",
}

# The memory report (T-MEM-03). The queries are those of deploy/m8_live.py (case_rows and the facts join of
# run_trial), which reads them as eval_ro on the Compose stack; the migrate image carries neither m8_live nor
# servicekit, so the recall filter (servicekit.recall_event.DESK_RECALL) and the case's own ids
# (m8_live.CASE_OWN) are restated here, and tests/test_deploy_memory_report.py keeps them equal (ADR 0067).
DESK_RECALL = "payload->>'tool' = 'memory_recall' AND writer_role = 'desk_rw'"
CASE_OWN = frozenset({"invoice_id", "po_number", "vendor_id"})
MEMORY_ROWS = {
    "case": "SELECT status, final_outcome, park_reason FROM cases.cases WHERE case_id = %(case)s",
    "threads": (
        "SELECT DISTINCT thread_id FROM checkpoint.checkpoints WHERE thread_id LIKE %(threads)s ORDER BY thread_id"
    ),
    "plans": "SELECT version, plan, written_by FROM cases.plan_versions WHERE case_id = %(case)s ORDER BY version",
    "facts": (
        "SELECT f.fact_id, f.attribute, f.value_integer, f.valid_from, f.trust_level, f.writer_role::text AS role,"
        " f.writer_revision, f.source_decision_id, d.outcome,"
        " EXISTS (SELECT 1 FROM erp.payments p WHERE p.decision_id = d.decision_id) AS paid"
        " FROM memory.vendor_facts f JOIN approvals.decisions d ON d.decision_id = f.source_decision_id"
        " WHERE f.case_id = %(case)s ORDER BY f.fact_id"
    ),
    "recalls": (
        "SELECT call_id, occurred_at, payload FROM telemetry.tool_calls WHERE case_id = %(case)s"
        f" AND {DESK_RECALL} ORDER BY occurred_at"
    ),
    "remote_tasks": "SELECT count(*) FROM cases.remote_tasks WHERE case_id = %(case)s",
    "live_calls": (
        "SELECT count(*) FROM telemetry.model_calls WHERE case_id = %(case)s AND payload->>'outcome' = 'ok'"
        " AND payload->>'model_reported' = payload->>'model_requested'"
    ),
    # The metered list-price spend of the case, as deploy/m8_live.py's cost() sums it: desk's model calls of
    # every outcome, and the vendor agent's model calls of the case's remote tasks (ADR 0067).
    "cost_usd": (
        "SELECT (SELECT COALESCE(sum((payload->>'cost_usd')::numeric), 0) FROM telemetry.model_calls"
        " WHERE case_id = %(case)s)"
        " + (SELECT COALESCE(sum((payload->>'cost_usd')::numeric), 0) FROM telemetry.vendor_agent_events"
        " WHERE kind = 'model_call' AND task_id IN"
        " (SELECT task_id FROM cases.remote_tasks WHERE case_id = %(case)s AND task_id IS NOT NULL))"
    ),
}
FACT_COLUMNS = (
    "fact_id",
    "attribute",
    "value_integer",
    "valid_from",
    "trust_level",
    "role",
    "writer_revision",
    "source_decision_id",
    "outcome",
    "paid",
)
# Cloud Logging keeps an entry of up to 256 KB; the line stays well inside it.
MEMORY_LINE_LIMIT = 100_000
CODE = re.compile(r"[A-Za-z0-9_.:/-]{1,120}")
WITHHELD = "<withheld sha256:{digest}>"

Attempt = Callable[[str, str], str | None]  # (role, database) -> None when accepted, else the SQLSTATE


def refused_by_rule(sqlstate: str | None) -> bool:
    """Whether a refused connection counts as the server keeping the role out (ADR 0037, item 2)."""
    return sqlstate is not None and (sqlstate.startswith("28") or sqlstate == catalog.DENIED)


def measure_role(conn: Any, role: str, application_database: str, attempt: Attempt) -> dict[str, Any]:
    """The ADR 0037 facts of one role, read as the observer, with the role's own connection attempts."""
    schema_create = sorted(str(name) for name, create in conn.execute(SCHEMA_RIGHTS, {"role": role}) if create)
    row = conn.execute(ROLE_ATTRIBUTES, {"role": role}).fetchone()
    attributes = None if row is None else dict(zip(ATTRIBUTES, (bool(value) for value in row), strict=True))
    memberships = [str(name) for (name,) in conn.execute(MEMBERSHIPS, {"role": role})]
    databases = []
    for name, can_connect, can_create, can_temporary in conn.execute(DATABASE_RIGHTS, {"role": role}):
        entry: dict[str, Any] = {
            "database": str(name),
            "application_database": str(name) == application_database,
            "connect": bool(can_connect),
            "create": bool(can_create),
            "temporary": bool(can_temporary),
            "attempted": bool(can_connect),
            "accepted": None,
            "sqlstate": None,
        }
        if can_connect:
            sqlstate = attempt(role, str(name))
            entry["accepted"] = sqlstate is None
            entry["sqlstate"] = sqlstate
        databases.append(entry)
    return {
        "schema_create": schema_create,
        "attributes": attributes,
        "memberships": memberships,
        "databases": databases,
    }


def kept_probe(probe: Mapping[str, Any]) -> bool:
    """The probes the judge needs, and every failed one."""
    gate_payment = probe.get("role") == "gate_rw" and probe.get("action") == "INSERT erp.payments"
    return probe.get("role") in MEASURED_ROLES or gate_payment or not probe.get("passed")


# A refused connection fails in the client before any result exists, so psycopg's error carries no
# SQLSTATE; the server's FATAL message names the refusal. Each phrase maps to the SQLSTATE the server
# logs for it (pg_hba rejection 28000, a failed password 28P01, no CONNECT right 42501). The message
# itself is never kept: it can name the host, which holds the project id on Cloud SQL.
SERVER_REFUSALS: tuple[tuple[str, str], ...] = (
    ("pg_hba.conf rejects connection", "28000"),
    ("password authentication failed", "28P01"),
    ("permission denied for database", "42501"),
)


def server_refusal(message: str) -> str | None:
    """The SQLSTATE of a refusal named in a connection error's message, or None."""
    for phrase, state in SERVER_REFUSALS:
        if phrase in message:
            return state
    return None


def _failure(error: Exception) -> str:
    state = getattr(error, "sqlstate", None)
    return f"SQLSTATE {state}" if state else type(error).__name__


def grants_report(settings: migrate.Settings) -> dict[str, Any]:
    import psycopg

    url = settings.admin_url()
    passwords = settings.role_passwords
    observer = apply.login_url(url, grants.MIGRATION_ROLE, passwords)

    def attempt(role: str, database: str) -> str | None:
        try:
            with psycopg.connect(
                apply.role_url(url, role, database, passwords.get(role)),
                autocommit=True,
                connect_timeout=apply.CONNECT_TIMEOUT_SECONDS,
            ) as session:
                session.execute("SELECT 1")
        except psycopg.Error as error:
            return error.sqlstate or server_refusal(str(error)) or type(error).__name__
        return None

    with apply.connect(observer) as conn:
        comparison = catalog.compare(conn, administrator=settings.admin_user)
        roles = {role: measure_role(conn, role, settings.database, attempt) for role in MEASURED_ROLES}
    probes = catalog.run_probes(
        {role: apply.login_url(url, role, passwords) for role in catalog.ROLES}, observer_url=observer
    )
    return {
        "mode": "grants",
        "database": settings.database,
        "administrator": settings.admin_user,
        "comparison": comparison,
        "roles": roles,
        "probes": {
            "failed": probes["failed"],
            "passed": probes["passed"],
            "total": len(probes["probes"]),
            "kept": [probe for probe in probes["probes"] if kept_probe(probe)],
        },
    }


def _count(conn: Any, query: str) -> int | None:
    row = conn.execute(query).fetchone()
    return None if row is None else int(row[0])


def rows_report(settings: migrate.Settings, case_id: uuid.UUID | None) -> dict[str, Any]:
    reader = apply.login_url(settings.admin_url(), EVAL_ROLE, settings.role_passwords)
    report: dict[str, Any] = {"mode": "rows", "role": EVAL_ROLE, "case_id": str(case_id) if case_id else None}
    with apply.connect(reader) as conn:
        report["totals"] = {table: _count(conn, f"SELECT count(*) FROM {table}") for table in ROW_TABLES}
        if case_id is not None:
            found: dict[str, Any] = {}
            for key, query in CASE_ROWS.items():
                row = conn.execute(query, {"case": case_id}).fetchone()
                found[key] = None if row is None else (str(row[0]) if key == "cases" else int(row[0]))
            report["case"] = {"status": found.pop("cases"), **found}
    return report


def _text(value: Any) -> str | None:
    """A printed text: an id, a date or a code, else its marker (never free text of a vendor or a model)."""
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return str(value)
    if hasattr(value, "isoformat"):
        return str(value.isoformat())
    text = str(value)
    return text if CODE.fullmatch(text) else withheld(text)


def withheld(text: str) -> str:
    """The marker of a text that is not a code: the first 16 hex digits of its SHA-256, never the text."""
    return WITHHELD.format(digest=hashlib.sha256(text.encode("utf-8")).hexdigest()[:16])


def _uuid_text(value: Any) -> str | None:
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        return None


def _list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _loaded(value: Any) -> Any:
    """A JSON column as a Python value: psycopg loads jsonb itself; a text that is not JSON reads as nothing."""
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value)
    except ValueError:
        return None


def _value(value: Any) -> Any:
    """An action argument as printed: numbers, booleans and null as they are, strings only when code-shaped."""
    if value is None or isinstance(value, bool | int | float):
        return value
    if isinstance(value, list | tuple):
        return [_value(item) for item in value]
    if isinstance(value, Mapping):
        return {str(key): _value(item) for key, item in value.items()}
    return _text(value)


def plan_steps(plan: Any) -> list[dict[str, Any]]:
    """The steps of one stored plan as m8_live.plan_shape reduces them (the kind, and the action's other arguments
    without the case's own ids as sorted JSON), each with its memory_refs."""
    plan = _loaded(plan)
    steps = []
    for step in _list(plan.get("steps") if isinstance(plan, Mapping) else None):
        if not isinstance(step, Mapping):
            step = {}
        action = step.get("action")
        if not isinstance(action, Mapping):
            action = {}
        arguments = {str(key): _value(value) for key, value in action.items() if key not in CASE_OWN and key != "kind"}
        refs = [ref for ref in map(_uuid_text, _list(step.get("memory_refs"))) if ref is not None]
        steps.append(
            {"kind": _text(action.get("kind")), "action": json.dumps(arguments, sort_keys=True), "memory_refs": refs}
        )
    return steps


def recall_entry(call_id: Any, occurred_at: Any, payload: Any) -> dict[str, Any]:
    """One memory_recall event: its id and time, the ids it recalled, and the fact ids and tables it read."""
    loaded = _loaded(payload)
    result = loaded.get("result") if isinstance(loaded, Mapping) else None
    if not isinstance(result, Mapping):
        result = {}
    facts = []
    for item in _list(result.get("facts")):
        ident = _uuid_text(item.get("fact_id")) if isinstance(item, Mapping) else None
        if ident is not None:
            facts.append({"fact_id": ident, "table": _text(item.get("table"))})
    return {
        "call_id": _text(call_id),
        "occurred_at": _text(occurred_at),
        "memory_refs": [ref for ref in map(_uuid_text, _list(result.get("memory_refs"))) if ref is not None],
        "facts": facts,
    }


def fact_entry(row: Sequence[Any]) -> dict[str, Any]:
    """One trusted fact with its source decision: the columns of FACT_COLUMNS, paid as a boolean."""
    entry: dict[str, Any] = {}
    for name, value in zip(FACT_COLUMNS, row, strict=True):
        if name == "paid":
            entry[name] = bool(value)
        elif name == "value_integer":
            entry[name] = None if value is None else int(value)
        else:
            entry[name] = _text(value)
    return entry


def case_memory(conn: Any, case_id: uuid.UUID) -> dict[str, Any]:
    """The memory rows of one case, read on an open connection (the queries of MEMORY_ROWS)."""
    parameters = {"case": case_id, "threads": f"%{case_id}%"}

    def rows(key: str) -> list[tuple[Any, ...]]:
        return [tuple(row) for row in conn.execute(MEMORY_ROWS[key], parameters)]

    case = conn.execute(MEMORY_ROWS["case"], parameters).fetchone()
    return {
        "case": None
        if case is None
        else {"status": _text(case[0]), "final_outcome": _text(case[1]), "park_reason": _text(case[2])},
        "threads": [_text(thread) for (thread,) in rows("threads")],
        "plans": [
            {"version": int(version), "written_by": _text(written_by), "steps": plan_steps(plan)}
            for version, plan, written_by in rows("plans")
        ],
        "facts": [fact_entry(row) for row in rows("facts")],
        "recalls": [recall_entry(*row) for row in rows("recalls")],
        "remote_tasks": _count_of(conn, "remote_tasks", parameters),
        "live_calls": _count_of(conn, "live_calls", parameters),
        "cost_usd": _decimal_of(conn, "cost_usd", parameters),
    }


def _decimal_of(conn: Any, key: str, parameters: Mapping[str, Any]) -> str:
    """A sum of money as decimal text, so that the JSON line keeps it exact."""
    row = conn.execute(MEMORY_ROWS[key], parameters).fetchone()
    return "0" if row is None or row[0] is None else str(Decimal(str(row[0])))


def _count_of(conn: Any, key: str, parameters: Mapping[str, Any]) -> int:
    row = conn.execute(MEMORY_ROWS[key], parameters).fetchone()
    return 0 if row is None else int(row[0])


def memory_report(settings: migrate.Settings, case_id: uuid.UUID) -> dict[str, Any]:
    reader = apply.login_url(settings.admin_url(), EVAL_ROLE, settings.role_passwords)
    with apply.connect(reader) as conn:
        found = case_memory(conn, case_id)
    return {"mode": "memory", "role": EVAL_ROLE, "case_id": str(case_id), **found}


# The readers of M10 (checks T-DEP-05 to T-DEP-07, T-GATE-81 and T-A2A-17), prepared before the release candidate.
# They run as executions of the migration job like the reports above, as eval_ro, need only the modules that the
# migrate image already carries, and print counts, SHA-256 digests and timing fields, never the content of a row.
PROBE_TABLES: dict[str, tuple[tuple[str, str], ...]] = {
    "paid_case": (("cases.cases", "case_id"), ("approvals.decisions", "case_id"), ("erp.payments", "case_id")),
    "pending_approval": (("cases.approval_requests", "request_id"),),
    "parked_case": (("cases.cases", "case_id"),),
    "memory_fact": (("memory.vendor_facts", "fact_id"),),
    "vendor_wait": (("cases.cases", "case_id"), ("cases.remote_tasks", "case_id")),
}
LIMITED_MODES = frozenset({"memory", "probes", "digest", "a2a-timing"})
A2A_FRAMES = (
    "SELECT side, rpc_method, run_id, occurred_at, payload->'elapsed_ms' FROM telemetry.a2a_frames"
    " WHERE run_id = ANY(%(runs)s) ORDER BY occurred_at"
)
A2A_VENDOR_CALLS = (
    "SELECT kind, occurred_at, payload->'latency_ms' FROM telemetry.vendor_agent_events"
    " WHERE kind = 'model_call' AND task_id IN"
    " (SELECT task_id FROM telemetry.a2a_frames WHERE run_id = ANY(%(runs)s) AND task_id IS NOT NULL)"
    " ORDER BY occurred_at"
)


def probe_argument(text: str) -> tuple[str, uuid.UUID]:
    """A probe given as KIND:UUID on the command line."""
    kind, _, key = text.partition(":")
    if kind not in PROBE_TABLES:
        raise argparse.ArgumentTypeError(f"a probe kind is one of {', '.join(PROBE_TABLES)}")
    try:
        return kind, uuid.UUID(key)
    except ValueError as error:
        raise argparse.ArgumentTypeError("a probe names its record by a UUID") from error


def run_argument(text: str) -> str:
    """A run id: a code, so that it fits gcloud's comma-separated argument list."""
    if not CODE.fullmatch(text):
        raise argparse.ArgumentTypeError("a run id holds letters, digits and _.:/- only")
    return text


def rows_digest(texts: Sequence[str]) -> tuple[int, str]:
    """The count and the SHA-256 of rows in PostgreSQL's text form, sorted bytewise first, so that the digest does not
    depend on the collation of the database."""
    digest = hashlib.sha256()
    for text in sorted(texts, key=lambda value: value.encode("utf-8")):
        digest.update(text.encode("utf-8") + b"\n")
    return len(texts), digest.hexdigest()


def row_texts(conn: Any, table: str, column: str | None = None, value: Any = None) -> list[str]:
    """Every row of a table (or the rows whose column holds the value) in PostgreSQL's text form."""
    if column is None:
        return [str(row[0]) for row in conn.execute(f"SELECT t::text FROM {table} AS t")]
    return [
        str(row[0])
        for row in conn.execute(f"SELECT t::text FROM {table} AS t WHERE t.{column} = %(value)s", {"value": value})
    ]


def combined_digest(parts: Sequence[Mapping[str, Any]]) -> str:
    return hashlib.sha256(json.dumps(list(parts), sort_keys=True).encode("ascii")).hexdigest()


def probe_entry(conn: Any, kind: str, key: uuid.UUID) -> dict[str, Any]:
    """The content hash of one probe record: per table its row count and digest, and one digest over them."""
    parts: list[dict[str, Any]] = []
    counts: list[int] = []
    for table, column in PROBE_TABLES[kind]:
        count, digest = rows_digest(row_texts(conn, table, column, key))
        counts.append(count)
        parts.append({"table": table, "rows": count, "sha256": digest})
    return {
        "kind": kind,
        "id": str(key),
        "found": counts[0] > 0,
        "tables": parts,
        "sha256": combined_digest(parts),
    }


def probes_report(settings: migrate.Settings, probes: Sequence[tuple[str, uuid.UUID]]) -> dict[str, Any]:
    reader = apply.login_url(settings.admin_url(), EVAL_ROLE, settings.role_passwords)
    with apply.connect(reader) as conn:
        entries = [probe_entry(conn, kind, key) for kind, key in probes]
    return {"mode": "probes", "role": EVAL_ROLE, "probes": entries}


def digest_report(settings: migrate.Settings) -> dict[str, Any]:
    """The content digest of the world that A4_WORLD names, as loaded in the database, with the file digests and row
    counts of the world package in the image, so that a reset can be compared with another reset and with the package
    regenerated from its recorded seed (T-GATE-81)."""
    world_dir = migrate.world_directory(settings.world)
    if world_dir is None:
        raise apply.ApplyError("the world package is missing")
    world = apply.read_world(world_dir)
    reader = apply.login_url(settings.admin_url(), EVAL_ROLE, settings.role_passwords)
    tables = []
    with apply.connect(reader) as conn:
        for name in sorted(world):
            count, digest = rows_digest(row_texts(conn, name))
            tables.append({"table": name, "rows": count, "sha256": digest, "package_rows": len(world[name].rows)})
    return {
        "mode": "digest",
        "role": EVAL_ROLE,
        "world": settings.world,
        "package_files": [{"path": f"tables/{name}.jsonl", "sha256": world[name].sha256} for name in sorted(world)],
        "tables": tables,
        "rows_match_package": all(entry["rows"] == entry["package_rows"] for entry in tables),
        "sha256": combined_digest([{key: entry[key] for key in ("table", "rows", "sha256")} for entry in tables]),
    }


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float | Decimal):
        return None
    return float(value)


def a2a_timing_report(settings: migrate.Settings, runs: Sequence[str]) -> dict[str, Any]:
    """The timing fields of the A2A frames of the named runs and of the vendor agents' model calls on their tasks, in
    the shapes deploy/m7_live.py timing reads; no frame content, hash or text."""
    reader = apply.login_url(settings.admin_url(), EVAL_ROLE, settings.role_passwords)
    parameters = {"runs": list(runs)}
    with apply.connect(reader) as conn:
        frames = [
            {
                "side": _text(side),
                "rpc_method": _text(method),
                "run_id": _text(run),
                "occurred_at": _text(occurred),
                "payload": {"elapsed_ms": _number(elapsed)},
            }
            for side, method, run, occurred, elapsed in conn.execute(A2A_FRAMES, parameters)
        ]
        calls = [
            {"kind": _text(kind), "occurred_at": _text(occurred), "payload": {"latency_ms": _number(latency)}}
            for kind, occurred, latency in conn.execute(A2A_VENDOR_CALLS, parameters)
        ]
    return {"mode": "a2a-timing", "role": EVAL_ROLE, "runs": list(runs), "frames": frames, "vendor_events": calls}


def report_of(arguments: argparse.Namespace, settings: migrate.Settings) -> dict[str, Any]:
    if arguments.mode == "grants":
        return grants_report(settings)
    if arguments.mode == "memory":
        return memory_report(settings, arguments.case)
    if arguments.mode == "probes":
        return probes_report(settings, arguments.probe)
    if arguments.mode == "digest":
        return digest_report(settings)
    if arguments.mode == "a2a-timing":
        return a2a_timing_report(settings, arguments.run)
    return rows_report(settings, arguments.case)


def main(argv: Sequence[str] | None = None, *, env: Mapping[str, str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only reports of the deployed database (one JSON line).")
    modes = parser.add_subparsers(dest="mode", required=True)
    modes.add_parser("grants", help="the deployed grants, the ADR 0037 facts and the role probes (T-GATE-35)")
    rows = modes.add_parser("rows", help="the rows of one case as eval_ro (T-GATE-33)")
    rows.add_argument("--case", type=uuid.UUID)
    memory = modes.add_parser("memory", help="the memory rows of one case as eval_ro (T-MEM-03)")
    memory.add_argument("--case", type=uuid.UUID, required=True)
    probes = modes.add_parser("probes", help="the content hash of each probe record as eval_ro (T-DEP-05 to T-DEP-07)")
    probes.add_argument("--probe", type=probe_argument, action="append", required=True, help="KIND:UUID")
    modes.add_parser("digest", help="the content digest of the loaded world as eval_ro (T-GATE-81)")
    timing = modes.add_parser("a2a-timing", help="the timing fields of the A2A frames of runs as eval_ro (T-A2A-17)")
    timing.add_argument("--run", type=run_argument, action="append", required=True, help="a run id")
    arguments = parser.parse_args(argv)
    settings, problems = migrate.read_settings(os.environ if env is None else env)
    if settings is None:
        print(json.dumps({"record": RECORD, "mode": arguments.mode, "ok": False, "problems": problems}), flush=True)
        return 2
    try:
        report = report_of(arguments, settings)
    except ImportError as error:
        print(json.dumps({"record": RECORD, "mode": arguments.mode, "ok": False, "error": type(error).__name__}))
        return 1
    except (apply.ApplyError, grants.GrantsError) as error:
        # db/apply.py redacts the URL in its messages.
        print(json.dumps({"record": RECORD, "mode": arguments.mode, "ok": False, "error": str(error)}))
        return 1
    except Exception as error:  # a psycopg error: its SQLSTATE only, never its text
        print(json.dumps({"record": RECORD, "mode": arguments.mode, "ok": False, "error": _failure(error)}))
        return 1
    line = json.dumps({"record": RECORD, "ok": True, **report}, sort_keys=True, default=str)
    size = len(line.encode("utf-8"))
    if arguments.mode in LIMITED_MODES and size > MEMORY_LINE_LIMIT:
        too_long = f"the report line of {size} bytes passes the limit of {MEMORY_LINE_LIMIT}"
        print(json.dumps({"record": RECORD, "mode": arguments.mode, "ok": False, "error": too_long}), flush=True)
        return 1
    print(line, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
