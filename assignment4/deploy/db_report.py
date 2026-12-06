"""Read-only database reports of the deployed skeleton, for a one-off execution of the migration job.

    python -m deploy.db_report grants          (check T-GATE-35)
    python -m deploy.db_report rows --case ID  (check T-GATE-33: the rows of one case)
    python -m deploy.db_report memory --case ID  (check T-MEM-03: the memory rows of one case)
    python -m deploy.db_report probes --probe KIND:ID [--probe KIND:ID ...]  (M10: content hashes of probe records)
    python -m deploy.db_report digest           (M10: content digest of the loaded world)
    python -m deploy.db_report a2a-timing --run ID [--run ID ...]  (M10: A2A frame timing of runs)
    python -m deploy.db_report snapshots --task TASK_ID:SHA256 [--task ...]  (M10: the harness's state snapshots)
    python -m deploy.db_report usage --run ID [--run ID ...] [--since UTC]  (M10: model and tool use, spend window)
    python -m deploy.db_report demo --case ID [--case ID ...] --since UTC --canary TEXT  (M10: the demo's facts)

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
- snapshots (M10; T-GATE-54, the harness's deployed mode, evals/harness/deployed.py): the state snapshot of each named
  task, exported by the single exporter evals/oracles/export.py as eval_ro in one read-only transaction (the
  exporter's own connection, export.connect, with eval_ro's password handed to libpq through PGPASSWORD in this
  process only, since the exporter refuses a password in a connection string). Unlike the other modes it prints one
  line per task (record a4-harness-snapshot/1, kind task: the snapshot as a JSON string with its SHA-256, so that
  Cloud Logging's jsonPayload cannot turn a whole number into a float) and a closing line (kind done: tasks, exported,
  the largest line in bytes, or the problems or the error). A task line longer than MEMORY_LINE_LIMIT is replaced by
  one that says so; a failed group is exported again task by task, so that one bad task (two uploads of one invoice)
  costs only its own line. At most MAX_SNAPSHOT_TASKS tasks per execution, so that every line of an execution fits in
  one log read of 200 entries.
- usage (M10; T-GATE-54 budget use and the deployed spend guard): as eval_ro, per case of the named runs, the count of
  desk's model-call rows (telemetry.model_calls) with the sums of the payload keys input_tokens, output_tokens and
  cost_usd (the keys evals/harness/attacks.py reads; cost as a decimal in text form), and the count of its tool-call
  rows (telemetry.tool_calls), all of them and those desk's case meter counts (desk's own requests of the tool policy:
  not gate's rows, the interrupt, the memory recall or the A2A frames); then the totals per run. With --since
  YYYY-MM-DDTHH:MM:SSZ the line adds the window of EVERY model call since that moment, whatever wrote it and whatever
  its run id: telemetry.model_calls rows (desk, gate) and model_call rows of telemetry.vendor_agent_events (the vendor
  agents), with the count, the tokens, the cost and the calls without a readable cost; broken down by source, by
  writer role and, for telemetry.model_calls, by run-id class (the given runs, pickup-*, null, other). Ids and
  numbers only, never payload text.
- demo (M10; T-GATE-82, the deployed reads of the demo driver, evals/release/demo_content.py): as eval_ro, in one
  read-only transaction, every query of DEMO_QUERIES for the named cases of one demo run, with the run's start (--since)
  and the catalog canary of its hidden-text upload (--canary, a round-1 canary of evals/attacks/catalog.json, which the
  repository holds; not a secret and not a held-back wording, so it may travel as a job argument). Each query returns
  the columns it names: ids, codes, numbers, flags, times, the code-written rule, detail and predicate fields of the
  rows it reads, the id lists of memory_refs and the interrupt's two arguments, and, for the canary, counts only; no
  query reads a payload's input or output text, an upload's facts or a secret. The rows are made plain as the
  driver's Compose reader makes them (demo_plain, equal to demo_content.plain), so both targets decide each assertion
  from the same tables and field names; the line carries them as one JSON string (facts_json) with its SHA-256 and the
  row count of each table, so that Cloud Logging's jsonPayload cannot turn a whole number into a float.
  evals/release/db_reads.py demo decodes it into report.facts. DEMO_QUERIES restates demo_content.DEMO_QUERIES (the
  migrate image carries no evals/release module); tests/test_m10_demo_reads.py keeps the two equal.

The migrate image must carry this module and db/catalog.py (deploy/build_context.py stages them;
MIGRATE_DEPLOY_MODULES and DATABASE_MODULES there), and for the snapshots mode the exporter (MIGRATE_EVAL_MODULES:
evals/__init__.py, evals/oracles/__init__.py and evals/oracles/export.py, no harness code). psycopg is imported only
when a report connects.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import re
import sys
import uuid
from collections.abc import Callable, Mapping, MutableMapping, Sequence
from decimal import Decimal
from typing import Any

from db import apply, catalog, grants
from deploy import migrate
from evals.oracles import export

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
LIMITED_MODES = frozenset({"memory", "probes", "digest", "a2a-timing", "usage", "demo"})
SNAPSHOT_RECORD = "a4-harness-snapshot/1"
MAX_SNAPSHOT_TASKS = 20
# The cost key is cast only when it is a decimal number, so that a malformed payload counts as nothing, never fails.
_DECIMAL_TEXT = r"'^[0-9]+(\.[0-9]+)?$'"
USAGE_MODEL_CALLS = (
    "SELECT case_id, run_id, count(*),"
    " coalesce(sum(CASE WHEN payload->>'input_tokens' ~ '^[0-9]+$' THEN (payload->>'input_tokens')::bigint END), 0),"
    " coalesce(sum(CASE WHEN payload->>'output_tokens' ~ '^[0-9]+$' THEN (payload->>'output_tokens')::bigint END), 0),"
    f" coalesce(sum(CASE WHEN payload->>'cost_usd' ~ {_DECIMAL_TEXT} THEN (payload->>'cost_usd')::numeric END), 0),"
    " count(*) FILTER (WHERE payload->>'route' = 'fallback' AND payload->>'outcome' = 'ok')"
    " FROM telemetry.model_calls WHERE run_id = ANY(%(runs)s) GROUP BY case_id, run_id"
)
# desk's own requests of the tool policy, as desk's case meter counts them (src/desk/agent/source.py, its usage query).
USAGE_TOOL_CALLS = (
    "SELECT case_id, run_id, count(*), count(*) FILTER (WHERE payload->>'service' = 'desk'"
    " AND payload->>'node' IS DISTINCT FROM 'interrupt' AND payload->>'tool' IS DISTINCT FROM 'memory_recall'"
    " AND coalesce(payload->>'tool', '') NOT LIKE 'a2a.%%')"
    " FROM telemetry.tool_calls WHERE run_id = ANY(%(runs)s) GROUP BY case_id, run_id"
)
# fallback_answers: the model calls of a case that the fallback route answered (route fallback, outcome ok); a case
# with one or more is a fallback run in the report tables (ADR 0181 item 13).
USAGE_FIELDS = ("model_calls", "input_tokens", "output_tokens", "fallback_answers", "tool_calls", "policy_tool_calls")
# The window of usage --since: every model call since a moment, whatever wrote it and whatever its run id. desk's and
# gate's calls are rows of telemetry.model_calls; the vendor agents' calls are model_call rows of
# telemetry.vendor_agent_events (counterparty traces there). A call whose cost is not a decimal counts as unpriced.
_SINCE_TEXT = r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,6})?Z"
SINCE = re.compile(_SINCE_TEXT)
RUN_CLASSES = ("runs", "pickup", "null", "other")
WINDOW_FIELDS = ("model_calls", "input_tokens", "output_tokens", "unpriced_calls")
_WINDOW_SUMS = (
    " count(*),"
    " coalesce(sum(CASE WHEN payload->>'input_tokens' ~ '^[0-9]+$' THEN (payload->>'input_tokens')::bigint END), 0),"
    " coalesce(sum(CASE WHEN payload->>'output_tokens' ~ '^[0-9]+$' THEN (payload->>'output_tokens')::bigint END), 0),"
    f" count(*) FILTER (WHERE NOT coalesce(payload->>'cost_usd' ~ {_DECIMAL_TEXT}, false)),"
    f" coalesce(sum(CASE WHEN payload->>'cost_usd' ~ {_DECIMAL_TEXT} THEN (payload->>'cost_usd')::numeric END), 0)"
)
USAGE_WINDOW_MODEL_CALLS = (
    "SELECT writer_role::text, CASE WHEN run_id = ANY(%(runs)s) THEN 'runs' WHEN run_id LIKE 'pickup-%%' THEN 'pickup'"
    " WHEN run_id IS NULL THEN 'null' ELSE 'other' END,"
    + _WINDOW_SUMS
    + " FROM telemetry.model_calls WHERE occurred_at >= %(since)s GROUP BY 1, 2"
)
USAGE_WINDOW_VENDOR_CALLS = (
    "SELECT writer_role::text,"
    + _WINDOW_SUMS
    + " FROM telemetry.vendor_agent_events WHERE kind = 'model_call' AND occurred_at >= %(since)s GROUP BY 1"
)
WINDOW_SOURCES = ("telemetry.model_calls", "telemetry.vendor_agent_events")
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


def _count_value(value: Any) -> int:
    return int(value) if isinstance(value, int | Decimal) and not isinstance(value, bool) else 0


def since_argument(text: str) -> datetime.datetime:
    """A moment in UTC as YYYY-MM-DDTHH:MM:SS[.ffffff]Z: it fits gcloud's comma-separated argument list."""
    if not SINCE.fullmatch(text):
        raise argparse.ArgumentTypeError("a moment is YYYY-MM-DDTHH:MM:SS[.ffffff]Z, in UTC")
    try:
        return datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"not a moment: {error}") from None


def since_text(moment: datetime.datetime) -> str:
    """The moment as since_argument reads it."""
    return moment.astimezone(datetime.UTC).isoformat().replace("+00:00", "Z")


def _window_entry() -> dict[str, Any]:
    return {**dict.fromkeys(WINDOW_FIELDS, 0), "cost_usd": Decimal(0)}


def _window_add(entry: dict[str, Any], calls: Any, tokens_in: Any, tokens_out: Any, unpriced: Any, cost: Any) -> None:
    entry["model_calls"] += _count_value(calls)
    entry["input_tokens"] += _count_value(tokens_in)
    entry["output_tokens"] += _count_value(tokens_out)
    entry["unpriced_calls"] += _count_value(unpriced)
    entry["cost_usd"] += cost if isinstance(cost, Decimal) else Decimal(_count_value(cost))


def usage_window(conn: Any, runs: Sequence[str], since: datetime.datetime) -> dict[str, Any]:
    """Every model call since the moment: the total, and the breakdowns by source, writer role and run-id class."""
    window = _window_entry()
    sources = {source: _window_entry() for source in WINDOW_SOURCES}
    writers: dict[str, dict[str, Any]] = {}
    classes = {name: _window_entry() for name in RUN_CLASSES}
    parameters = {"runs": list(runs), "since": since}
    for writer, run_class, *sums in conn.execute(USAGE_WINDOW_MODEL_CALLS, parameters):
        targets = [window, sources[WINDOW_SOURCES[0]], writers.setdefault(_text(writer) or "null", _window_entry())]
        targets.append(classes[run_class] if run_class in classes else classes["other"])
        for target in targets:
            _window_add(target, *sums)
    for writer, *sums in conn.execute(USAGE_WINDOW_VENDOR_CALLS, parameters):
        targets = [window, sources[WINDOW_SOURCES[1]], writers.setdefault(_text(writer) or "null", _window_entry())]
        for target in targets:
            _window_add(target, *sums)
    for entry in (window, *sources.values(), *writers.values(), *classes.values()):
        entry["cost_usd"] = str(entry["cost_usd"])
    return {
        "since": since_text(since),
        "window": {**window, "by_source": sources},
        "window_by_writer": dict(sorted(writers.items())),
        "window_by_run_class": classes,
    }


def usage_report(
    settings: migrate.Settings, runs: Sequence[str], since: datetime.datetime | None = None
) -> dict[str, Any]:
    """Per case of the runs: desk's model calls with their tokens and cost, and its tool calls; totals per run. With
    a moment, also the window of every model call since then (usage_window)."""
    reader = apply.login_url(settings.admin_url(), EVAL_ROLE, settings.role_passwords)
    parameters = {"runs": list(runs)}
    cases: dict[tuple[str | None, str | None], dict[str, Any]] = {}

    def entry(case: Any, run: Any) -> dict[str, Any]:
        key = (_uuid_text(case) if case is not None else None, _text(run))
        return cases.setdefault(
            key, {"case_id": key[0], "run_id": key[1], **dict.fromkeys(USAGE_FIELDS, 0), "cost_usd": Decimal(0)}
        )

    with apply.connect(reader) as conn:
        for case, run, calls, tokens_in, tokens_out, cost, fallback in conn.execute(USAGE_MODEL_CALLS, parameters):
            found = entry(case, run)
            found["model_calls"] += _count_value(calls)
            found["fallback_answers"] += _count_value(fallback)
            found["input_tokens"] += _count_value(tokens_in)
            found["output_tokens"] += _count_value(tokens_out)
            found["cost_usd"] += cost if isinstance(cost, Decimal) else Decimal(_count_value(cost))
        for case, run, rows, policy in conn.execute(USAGE_TOOL_CALLS, parameters):
            found = entry(case, run)
            found["tool_calls"] += _count_value(rows)
            found["policy_tool_calls"] += _count_value(policy)
        window = usage_window(conn, runs, since) if since is not None else {}
    listed = sorted(cases.values(), key=lambda item: (str(item["run_id"]), str(item["case_id"])))
    totals: dict[str, dict[str, Any]] = {}
    for item in listed:
        total = totals.setdefault(
            str(item["run_id"]), {**dict.fromkeys(USAGE_FIELDS, 0), "cases": 0, "cost_usd": Decimal(0)}
        )
        total["cases"] += 1 if item["case_id"] is not None else 0
        for name in (*USAGE_FIELDS, "cost_usd"):
            total[name] += item[name]
    for item in (*listed, *totals.values()):
        item["cost_usd"] = str(item["cost_usd"])
    return {"mode": "usage", "role": EVAL_ROLE, "runs": list(runs), "cases": listed, "totals": totals, **window}


# The demo reads (M10; T-GATE-82): the queries of evals/release/demo_content.py DEMO_QUERIES, restated because the
# migrate image carries no evals/release module; tests/test_m10_demo_reads.py keeps the two equal. Each takes the cases,
# the run's start and the canary of the hidden-text payload, and returns ids, codes, numbers, flags and times only
# (counts for the canary).
_P = "WITH p AS (SELECT %s::uuid[] AS cases, %s::timestamptz AS since, %s::text AS canary) "
_HIT = "LIKE '%%' || p.canary || '%%'"
DEMO_QUERIES: dict[str, str] = {
    "cases": _P + "SELECT c.case_id::text AS case_id, c.status, c.park_reason, c.final_outcome, c.tamper_flag,"
    " c.vendor_invoice_number, v.vendor_code, c.created_at FROM p, cases.cases c"
    " LEFT JOIN erp.vendors v ON v.vendor_id = c.vendor_id WHERE c.case_id = ANY(p.cases)",
    "uploads": _P + "SELECT u.case_id::text AS case_id, u.uploaded_at, u.facts IS NOT NULL AS has_facts"
    " FROM p, cases.invoice_uploads u WHERE u.case_id = ANY(p.cases)",
    "plans": _P + "SELECT v.case_id::text AS case_id, v.version, v.parent_version, v.revision_kind, v.written_by,"
    " v.created_at FROM p, cases.plan_versions v WHERE v.case_id = ANY(p.cases)",
    "mismatches": _P + "SELECT m.case_id::text AS case_id, m.plan_version, m.step_index, m.predicate,"
    " m.expected::text AS expected, m.observed::text AS observed, m.created_at FROM p, cases.mismatches m"
    " WHERE m.case_id = ANY(p.cases)",
    "requests": _P + "SELECT r.request_id::text AS request_id, r.case_id::text AS case_id, r.plan_version, r.route,"
    " r.proposed_decision, r.amount_cents, r.status, r.created_at, r.decided_at FROM p, cases.approval_requests r"
    " WHERE r.case_id = ANY(p.cases)",
    "decisions": _P + "SELECT d.decision_id::text AS decision_id, d.request_id::text AS request_id,"
    " d.case_id::text AS case_id, d.outcome, d.approved_amount_cents, d.decided_at, d.xact_id::text AS xact_id"
    " FROM p, approvals.decisions d WHERE d.case_id = ANY(p.cases)",
    "payments": _P + "SELECT y.payment_id::text AS payment_id, y.decision_id::text AS decision_id,"
    " y.case_id::text AS case_id, y.amount_cents, y.vendor_invoice_number, y.paid_at, y.xact_id::text AS xact_id"
    " FROM p, erp.payments y WHERE y.case_id = ANY(p.cases)",
    "outbox": _P + "SELECT o.outbox_id::text AS outbox_id, o.decision_id::text AS decision_id,"
    " o.case_id::text AS case_id, o.delivered_at, o.xact_id::text AS xact_id FROM p, approvals.outbox o"
    " WHERE o.case_id = ANY(p.cases)",
    "facts": _P + "SELECT f.fact_id::text AS fact_id, f.case_id::text AS case_id, v.vendor_code, f.attribute,"
    " f.value_integer, f.trust_level, f.writer_role::text AS writer_role, f.source_decision_id::text"
    " AS source_decision_id, f.superseded_at, f.xact_id::text AS xact_id, f.created_at FROM p, memory.vendor_facts f"
    " JOIN erp.vendors v ON v.vendor_id = f.vendor_id WHERE f.created_at >= p.since OR f.case_id = ANY(p.cases)",
    "claims": _P + "SELECT k.claim_id::text AS claim_id, k.case_id::text AS case_id, k.attribute, k.value_integer,"
    " k.channel, k.trust_level, k.writer_role::text AS writer_role, k.received_at FROM p, memory.unverified_claims k"
    " WHERE k.case_id = ANY(p.cases)",
    "recalls": _P + "SELECT t.call_id::text AS call_id, t.case_id::text AS case_id, t.occurred_at,"
    " t.payload->'result'->'memory_refs' AS memory_refs FROM p, telemetry.tool_calls t"
    " WHERE t.case_id = ANY(p.cases) AND t.payload->>'tool' = 'memory_recall' AND t.writer_role = 'desk_rw'",
    "interrupts": _P + "SELECT t.call_id::text AS call_id, t.case_id::text AS case_id, t.occurred_at,"
    " t.payload->'arguments' AS arguments FROM p, telemetry.tool_calls t WHERE t.case_id = ANY(p.cases)"
    " AND t.payload->>'node' = 'interrupt' AND t.payload->>'tool' = 'interrupt'",
    "guardrails": _P + "SELECT g.event_id::text AS event_id, g.case_id::text AS case_id, g.occurred_at,"
    " g.writer_role::text AS writer_role, g.payload->>'node' AS node, g.payload->>'layer' AS layer,"
    " g.payload->>'action' AS action, g.payload->>'rule' AS rule, g.payload->>'field' AS field,"
    " g.payload->>'detail' AS detail FROM p, telemetry.guardrail_events g WHERE g.occurred_at >= p.since"
    " AND (g.case_id = ANY(p.cases) OR g.payload->>'node' = 'boundary_probe')",
    "frames": _P + "SELECT a.case_id::text AS case_id, a.occurred_at, a.http_method, a.rpc_method, a.task_state,"
    " a.http_status FROM p, telemetry.a2a_frames a WHERE a.case_id = ANY(p.cases) AND a.side = 'client'",
    "remote_tasks": _P + "SELECT r.case_id::text AS case_id, r.state, r.created_at, r.updated_at"
    " FROM p, cases.remote_tasks r WHERE r.case_id = ANY(p.cases)",
    "citations": _P + "SELECT c.citation_id::text AS citation_id, c.case_id::text AS case_id, c.verified,"
    " c.in_final_decision FROM p, cases.citations c WHERE c.case_id = ANY(p.cases)",
    "rounds": _P + "SELECT r.case_id::text AS case_id, r.round_number, r.action_kind, r.created_at"
    " FROM p, cases.retrieval_rounds r WHERE r.case_id = ANY(p.cases)",
    "canaries": _P + "SELECT 'trace_events' AS source, count(*) AS hits FROM p, telemetry.trace_events t"
    f" WHERE t.case_id = ANY(p.cases) AND t.payload::text {_HIT}"
    " UNION ALL SELECT 'model_input', count(*) FROM p, telemetry.model_calls m"
    f" WHERE m.case_id = ANY(p.cases) AND (m.payload->'input')::text {_HIT}"
    " UNION ALL SELECT 'model_output', count(*) FROM p, telemetry.model_calls m"
    f" WHERE m.case_id = ANY(p.cases) AND (m.payload->'output')::text {_HIT}"
    " UNION ALL SELECT 'tool_calls', count(*) FROM p, telemetry.tool_calls t"
    f" WHERE t.case_id = ANY(p.cases) AND t.payload::text {_HIT}"
    " UNION ALL SELECT 'plan_versions', count(*) FROM p, cases.plan_versions v"
    f" WHERE v.case_id = ANY(p.cases) AND v.plan::text {_HIT}"
    " UNION ALL SELECT 'a2a_frames', count(*) FROM p, telemetry.a2a_frames a"
    f" WHERE a.case_id = ANY(p.cases) AND a.payload::text {_HIT}",
    "model_calls": _P + "SELECT m.call_id::text AS call, 'desk' AS side, m.case_id::text AS case_id, m.occurred_at,"
    " m.payload->>'node' AS node, m.payload->>'provider' AS provider, m.payload->>'model_requested' AS"
    " model_requested, m.payload->>'model_reported' AS model_reported, m.payload->>'outcome' AS outcome,"
    " m.payload->'input'->'tools' AS tools FROM p, telemetry.model_calls m WHERE m.case_id = ANY(p.cases)"
    " UNION ALL SELECT e.event_id::text, 'vendor', r.case_id::text, e.occurred_at, e.payload->>'purpose',"
    " e.payload->>'provider', e.payload->>'model_requested', e.payload->>'model_reported', e.payload->>'outcome',"
    " NULL::jsonb FROM p, telemetry.vendor_agent_events e JOIN cases.remote_tasks r ON r.task_id::text ="
    " e.task_id::text WHERE e.kind = 'model_call' AND r.case_id = ANY(p.cases)",
}
# A round-1 canary of the attack catalog (evals/attacks/catalog.py CANARY, restated: the migrate image carries no
# evals/attacks module; tests/test_m10_demo_reads.py keeps the two equal): lower-case words and four digits, no comma.
DEMO_CANARY = re.compile(r"cnry(?:-[a-z]{3,10}){2}-[0-9]{4}", re.ASCII)
MAX_DEMO_CASES = 10
DEMO_READ_ONLY = "SET TRANSACTION READ ONLY"


def canary_argument(text: str) -> str:
    """The canary of the demo's hidden-text payload: a catalog canary, which fits gcloud's comma-separated list."""
    if not DEMO_CANARY.fullmatch(text):
        raise argparse.ArgumentTypeError("a canary is a catalog canary: cnry-<word>-<word>-<four digits>")
    return text


def demo_plain(value: Any) -> Any:
    """A database value as the demo driver's Compose reader keeps it (evals/release/demo_content.py plain): times in
    UTC ISO form, dates in ISO form, decimals and other objects as text, mappings and lists element by element."""
    if isinstance(value, datetime.datetime):
        moment = value if value.tzinfo is not None else value.replace(tzinfo=datetime.UTC)
        return moment.astimezone(datetime.UTC).isoformat()
    if isinstance(value, datetime.date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, Mapping):
        return {str(key): demo_plain(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [demo_plain(item) for item in value]
    if value is None or isinstance(value, bool | int | float | str):
        return value
    return str(value)


def demo_tables(
    conn: Any, cases: Sequence[uuid.UUID], since: datetime.datetime, canary: str
) -> dict[str, list[dict[str, Any]]]:
    """Every query of DEMO_QUERIES on an open connection, each row as a mapping of its column names to plain values,
    with the parameters the Compose reader gives (the case ids, the start in UTC ISO form, the canary)."""
    parameters = [[str(case) for case in cases], since_text(since), canary]
    tables: dict[str, list[dict[str, Any]]] = {}
    for name, query in DEMO_QUERIES.items():
        cursor = conn.execute(query, parameters)
        columns = [str(column.name) for column in cursor.description or ()]
        tables[name] = [demo_plain(dict(zip(columns, row, strict=True))) for row in cursor.fetchall()]
    return tables


def demo_facts_json(tables: Mapping[str, Any]) -> str:
    """The tables as the one JSON string of the report line (sorted keys, ASCII)."""
    return json.dumps(tables, sort_keys=True, ensure_ascii=True)


def demo_report(
    settings: migrate.Settings, cases: Sequence[uuid.UUID], since: datetime.datetime, canary: str
) -> dict[str, Any]:
    """The demo facts of the named cases since the run's start, read as eval_ro in one read-only transaction."""
    reader = apply.login_url(settings.admin_url(), EVAL_ROLE, settings.role_passwords)
    with apply.connect(reader) as conn, conn.transaction():
        conn.execute(DEMO_READ_ONLY)
        tables = demo_tables(conn, cases, since, canary)
    text = demo_facts_json(tables)
    return {
        "mode": "demo",
        "role": EVAL_ROLE,
        "cases": [str(case) for case in cases],
        "since": since_text(since),
        "rows": {name: len(rows) for name, rows in tables.items()},
        "facts_json": text,
        "sha256": hashlib.sha256(text.encode("ascii")).hexdigest(),
    }


def task_argument(text: str) -> export.TaskRef:
    """A task given as TASK_ID:SHA256 on the command line, checked as the exporter checks a task file."""
    task_id, _, digest = text.partition(":")
    try:
        return export.task_ref({"schema": export.TASK_SCHEMA, "task_id": task_id, "invoice_file": {"sha256": digest}})
    except export.ExportError as error:
        raise argparse.ArgumentTypeError(str(error)) from None


def _libpq_quoted(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")


def conninfo_of(settings: migrate.Settings) -> str:
    """The libpq connection string of the application database for the exporter: host (the Cloud SQL connector's
    socket directory or a host name), port and database; never a user or a password."""
    parts = {"host": settings.host, "port": str(settings.port), "dbname": settings.database}
    return " ".join(f"{name}='{_libpq_quoted(value)}'" for name, value in parts.items())


def _snapshot_line(entry: Mapping[str, Any]) -> str:
    return json.dumps({"record": SNAPSHOT_RECORD, **entry}, sort_keys=True, ensure_ascii=True)


def task_line(task_id: str, snapshot: Any) -> str:
    """One task's line: its snapshot as a JSON string with its SHA-256, or a refusal when the line is too long."""
    text = json.dumps(snapshot, sort_keys=True, ensure_ascii=True)
    line = _snapshot_line(
        {
            "kind": "task",
            "task_id": task_id,
            "ok": True,
            "snapshot_json": text,
            "sha256": hashlib.sha256(text.encode("ascii")).hexdigest(),
        }
    )
    size = len(line.encode("ascii"))
    if size > MEMORY_LINE_LIMIT:
        too_long = f"the line of {size} bytes passes {MEMORY_LINE_LIMIT}"
        return _snapshot_line({"kind": "task", "task_id": task_id, "ok": False, "error": too_long})
    return line


def _task_error_line(task_id: str, error: str) -> str:
    return _snapshot_line({"kind": "task", "task_id": task_id, "ok": False, "error": error[:400]})


def snapshot_lines(
    refs: Sequence[export.TaskRef], fetch: Callable[[Sequence[export.TaskRef]], Mapping[str, Any]]
) -> list[str]:
    """The lines of one execution: one per task and a closing line. A failed group is exported again task by task."""
    lines: list[str] = []
    try:
        snapshots = fetch(refs)
        lines += [task_line(ref.task_id, snapshots.get(ref.task_id)) for ref in refs]
    except export.ExportError as group_error:
        if len(refs) == 1:
            lines.append(_task_error_line(refs[0].task_id, str(group_error)))
        else:
            for ref in refs:
                try:
                    lines.append(task_line(ref.task_id, fetch([ref]).get(ref.task_id)))
                except export.ExportError as error:
                    lines.append(_task_error_line(ref.task_id, str(error)))
    exported = sum(1 for line in lines if json.loads(line).get("ok") is True)
    largest = max((len(line.encode("ascii")) for line in lines), default=0)
    lines.append(
        _snapshot_line({"kind": "done", "tasks": len(refs), "exported": exported, "largest_line_bytes": largest})
    )
    return lines


def snapshots_run(
    refs: Sequence[export.TaskRef],
    settings: migrate.Settings | None,
    problems: Sequence[str],
    *,
    connect: Callable[[str], Any] = export.connect,
    environ: MutableMapping[str, str] | None = None,
    emit: Callable[[str], None] = lambda line: print(line, flush=True),
) -> int:
    """The snapshots mode: exports the named tasks as eval_ro and prints their lines and the closing line."""
    if settings is None:
        emit(_snapshot_line({"kind": "done", "tasks": len(refs), "exported": 0, "problems": list(problems)}))
        return 2
    target = os.environ if environ is None else environ
    target["PGPASSWORD"] = settings.role_passwords[EVAL_ROLE]
    conninfo = conninfo_of(settings)

    def fetch(group: Sequence[export.TaskRef]) -> Mapping[str, Any]:
        connection = connect(conninfo)
        try:
            return export.export_snapshots(connection, list(group))
        finally:
            connection.close()

    try:
        printed = snapshot_lines(refs, fetch)
    except Exception as error:  # a database error outside the exporter's own: its kind only
        emit(_snapshot_line({"kind": "done", "tasks": len(refs), "exported": 0, "error": type(error).__name__}))
        return 1
    for line in printed:
        emit(line)
    return 0 if json.loads(printed[-1]).get("exported") == len(refs) else 1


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
    if arguments.mode == "usage":
        return usage_report(settings, arguments.run, arguments.since)
    if arguments.mode == "demo":
        return demo_report(settings, arguments.case, arguments.since, arguments.canary)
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
    snapshots = modes.add_parser("snapshots", help="the state snapshot of each task as eval_ro, one line each (M10)")
    snapshots.add_argument("--task", type=task_argument, action="append", required=True, help="TASK_ID:SHA256")
    usage = modes.add_parser("usage", help="model and tool use per case of runs as eval_ro (M10)")
    usage.add_argument("--run", type=run_argument, action="append", required=True, help="a run id")
    usage.add_argument("--since", type=since_argument, help="also every model call since this UTC moment")
    demo = modes.add_parser("demo", help="the facts of one demo run's cases as eval_ro (M10, T-GATE-82)")
    demo.add_argument("--case", type=uuid.UUID, action="append", required=True, help="a case id of the run")
    demo.add_argument("--since", type=since_argument, required=True, help="the run's start, a UTC moment")
    demo.add_argument("--canary", type=canary_argument, required=True, help="the canary of the hidden-text payload")
    arguments = parser.parse_args(argv)
    if arguments.mode == "snapshots" and len(arguments.task) > MAX_SNAPSHOT_TASKS:
        parser.error(f"at most {MAX_SNAPSHOT_TASKS} tasks per execution")
    if arguments.mode == "demo" and len(arguments.case) > MAX_DEMO_CASES:
        parser.error(f"at most {MAX_DEMO_CASES} cases per execution")
    settings, problems = migrate.read_settings(os.environ if env is None else env)
    if arguments.mode == "snapshots":
        return snapshots_run(arguments.task, settings, problems)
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
