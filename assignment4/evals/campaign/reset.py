"""The batch resets of the campaign (test-set specification 13.4), which keep the telemetry.

    python -m evals.campaign.reset plan --world DIR
    python -m evals.campaign.reset full --world DIR (--database-url URL | --from-env) [--skip-counter-wait]
    python -m evals.campaign.reset counters [--database-url URL] [--world DIR]

Specification 13.4: before each task batch and each session-1 batch the ledger, case, approval, memory and
limit-counter state goes back to the world's initial state; before each session-2 batch only the limit counters
are reset; the telemetry always stays (the trace tables refuse UPDATE and DELETE, T-EVAL-06).

full, in one transaction on one connection:

1. it reads the world package with db/apply.py's own reader (read_world checks every table file against the
   digest its manifest pins) and checks this module's table lists against the schema files (plan_problems): every
   table on which a service role (desk_rw, gate_rw, vendor_rw) holds INSERT, UPDATE or DELETE outside schema
   telemetry is emptied, and so is every table whose foreign key points at an emptied table; nothing else;
2. it sets a lock timeout, reads the foreign keys of the live catalog and refuses when one points from a table it
   keeps into a table it empties, and refuses when a world table it keeps (STATIC: read by every service, written by
   none) does not hold the package's row count (for example a planted document left behind);
3. it counts the rows of every telemetry table;
4. TRUNCATE ... RESTRICT on TRUNCATED, one statement: no CASCADE, so an unexpected foreign key fails the statement
   instead of reaching a table outside the list. TRUNCATE fires no row trigger, so the triggers that refuse an
   UPDATE or DELETE of cases.plan_versions and cases.mismatches do not stop it; the one TRUNCATE trigger of the
   database, on telemetry.attack_runs, is never reached;
5. it reloads the emptied world tables (RELOADED) from the package with COPY, in foreign-key order, by the loader's
   own pieces (db/apply.py read_world, load_order, _check_keys and its catalog queries), checking each row count;
6. it counts the telemetry rows again: never fewer than before;
7. it commits, and waits out the ingress window (below) from the moment it started, unless --skip-counter-wait.

Kept: the sign-in users (cases.clerk_users and approvals.controller_users, seeded by the migration and written by no
service), the checkpointer's migration record (checkpoint.checkpoint_migrations), the static world tables (among
them kb.chunks with the embeddings that the migration's embed step computed after the load, which the package
does not hold) and every telemetry table. Identities restart nowhere (no table has one).

Foreign keys and telemetry: no foreign key leaves or enters schema telemetry (db/telemetry.sql says so: a trace row
must never fail on a referential rule; telemetry_references checks the schema files and full checks the live
catalog). So emptying the case, approval, memory and ledger tables never needs a telemetry table, and the telemetry
rows that name a case keep the case's id after its row is gone.

counters: the limit counters are rows. desk's and gate's per-user limit counts the admitted rows of the user in
telemetry.ingress_requests over the last WINDOW_SECONDS (60, src/servicekit/ingress.py); counterparty's per-vendor
limit counts telemetry.vendor_ingress_requests over the same 60 seconds (src/counterparty/ingress.py). Those rows are
telemetry and stay, and no counter is stored anywhere else: the window moves with time. So the reset waits until
every admitted request has left the window: WINDOW_SECONDS plus MARGIN_SECONDS after it was called, which is after
the last request of the batch was answered. It connects to nothing and touches no table; --database-url and --world
are accepted, for a uniform call, and not used. The daily payment caps are no counter: gate counts the payments of
the UTC day in erp.payments (src/gate/caps.py), which full empties and the session-2 reset keeps, as 13.4 requires.

The connection. --database-url names the role and the database, never a password: libpq reads PGPASSWORD (or a
password file). Under Compose that is the migration role migrator, the owner of every table, on the database port of
compose.eval.yaml (127.0.0.1:55434 by default), with the password of deploy/compose/local-secrets/db_migrator_password
in PGPASSWORD. --from-env is for a Cloud Run job (DEPLOYED_RESET.md): migrator, with A4_DB_MIGRATOR_PASSWORD,
A4_DB_NAME and A4_DB_INSTANCE (the Cloud SQL socket) or A4_DB_HOST and A4_DB_PORT, the migration job's variables.

Every statement is built as data (statements, plan_record) so that the tests check it without a database. Each run
prints one JSON line (record a4-campaign-reset) with no URL password, no secret and no row content. Exit status: 0
done, 1 refused or failed (nothing committed), 2 bad input.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
import urllib.parse
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from db import apply, grants

RECORD = "a4-campaign-reset"
# The ingress window of desk, gate (src/servicekit/ingress.py) and counterparty (src/counterparty/ingress.py); the
# tests read both files to keep the value equal.
WINDOW_SECONDS = 60
MARGIN_SECONDS = 2
LOCK_TIMEOUT = "10s"
STATEMENT_TIMEOUT = "300s"
MIGRATION_ROLE = grants.MIGRATION_ROLE
SERVICE_ROLES = ("desk_rw", "gate_rw", "vendor_rw")
NEVER_SCHEMAS = ("telemetry",)

# Written by the services at run time and in no world package: emptied, never reloaded.
RUNTIME_TABLES = (
    "approvals.decisions",
    "approvals.evidence_requests",
    "approvals.outbox",
    "cases.approval_requests",
    "cases.case_exceptions",
    "cases.cases",
    "cases.citations",
    "cases.invoice_uploads",
    "cases.memory_proposals",
    "cases.mismatches",
    "cases.plan_versions",
    "cases.remote_messages",
    "cases.remote_tasks",
    "cases.retrieval_rounds",
    "cases.vendor_evidence",
    "checkpoint.checkpoint_blobs",
    "checkpoint.checkpoint_writes",
    "checkpoint.checkpoints",
    "erp.payments",
    "memory.precedents",
    "memory.preference_submissions",
    "memory.preferences",
    "memory.unverified_claims",
    "memory.vendor_facts",
    "vendor.a2a_message_ids",
    "vendor.a2a_tasks",
)
# World tables that are emptied and loaded again from the package: gate writes the first two (a bank-detail change
# inserts an account and moves its change record on), and erp.payment_history holds a foreign key into
# erp.vendor_bank_accounts, so TRUNCATE needs it in the same statement.
RELOADED_TABLES = ("erp.bank_account_change_records", "erp.payment_history", "erp.vendor_bank_accounts")
TRUNCATED = tuple(sorted((*RUNTIME_TABLES, *RELOADED_TABLES)))
# Tables outside telemetry that the reset keeps although they are not world tables, with the reason.
KEPT_TABLES: Mapping[str, str] = {
    "approvals.controller_users": "the controllers' sign-in accounts, seeded by the migration; no service writes them",
    "cases.clerk_users": "the clerks' sign-in accounts, seeded by the migration; no service writes them",
    "checkpoint.checkpoint_migrations": "the checkpointer's record of its own schema migrations",
}

_QUALIFIED = re.compile(r"([a-z_][a-z0-9_]*)\.([a-z_][a-z0-9_]*)", re.ASCII)
_COLUMN = re.compile(r"[a-z_][a-z0-9_]*", re.ASCII)
_HEAD = re.compile(r"\s*(?:CREATE\s+TABLE|ALTER\s+TABLE)\s+([a-z_][a-z0-9_]*\.[a-z_][a-z0-9_]*)", re.IGNORECASE)
_REFERENCES = re.compile(r"\bREFERENCES\s+([a-z_][a-z0-9_]*\.[a-z_][a-z0-9_]*)", re.IGNORECASE)
_TELEMETRY_TABLES_QUERY = """
    SELECT n.nspname || '.' || c.relname
    FROM pg_catalog.pg_class AS c
    JOIN pg_catalog.pg_namespace AS n ON n.oid = c.relnamespace
    WHERE n.nspname = 'telemetry' AND c.relkind IN ('r', 'p')
    ORDER BY 1
"""

Sleep = Callable[[float], None]
Clock = Callable[[], float]


class ResetError(RuntimeError):
    """The reset is refused or failed; nothing was committed. The message holds no secret and no row content."""


# ---------------------------------------------------------------------------------------------------------------
# Statements as data


def quoted(table: str) -> str:
    """A schema-qualified table name as a quoted identifier pair; anything else is refused."""
    match = _QUALIFIED.fullmatch(table)
    if match is None:
        raise ResetError(f"{table!r} is not a lower-case schema-qualified table name")
    return f'"{match.group(1)}"."{match.group(2)}"'


def session_statements() -> tuple[str, ...]:
    """The transaction's own limits: a held lock fails the reset instead of hanging it."""
    return (f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'", f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT}'")


def truncate_statement(tables: Sequence[str] = TRUNCATED) -> str:
    """One TRUNCATE of every emptied table; RESTRICT, never CASCADE; never a table of a schema in NEVER_SCHEMAS."""
    for table in tables:
        if table.partition(".")[0] in NEVER_SCHEMAS:
            raise ResetError(f"{table} is telemetry, which the reset never touches")
    return f"TRUNCATE TABLE {', '.join(quoted(table) for table in sorted(tables))} RESTRICT"


def copy_statement(table: str, columns: Sequence[str]) -> str:
    for column in columns:
        if not _COLUMN.fullmatch(column):
            raise ResetError(f"{table}: {column!r} is not a lower-case column name")
    return f"COPY {quoted(table)} ({', '.join(f'{chr(34)}{column}{chr(34)}' for column in columns)}) FROM STDIN"


def count_statement(table: str) -> str:
    return f"SELECT count(*) FROM {quoted(table)}"


def statements(reloaded: Mapping[str, Sequence[str]]) -> list[str]:
    """The writing statements of a full reset in order, given each reloaded table's columns in load order."""
    return [*session_statements(), truncate_statement(), *(copy_statement(t, c) for t, c in reloaded.items())]


# ---------------------------------------------------------------------------------------------------------------
# The plan, checked against the schema files


def schema_file_references(db_dir: Path = grants.DB_DIR) -> list[tuple[str, str]]:
    """(referencing table, referenced table) of every foreign key that the schema files declare, comments and quoted
    text masked by db/grants.py's own scanner."""
    found: list[tuple[str, str]] = []
    for schema, text in grants.read_schema_files(db_dir).items():
        masked = grants._mask(text, f"{schema}.sql")
        for start, end in grants._statements(masked, f"{schema}.sql"):
            statement = masked[start:end]
            head = _HEAD.match(statement)
            if head is None:
                continue
            child = head.group(1).lower()
            found.extend((child, parent.lower()) for parent in _REFERENCES.findall(statement))
    return found


def service_writable(tables: Iterable[grants.Table]) -> set[str]:
    """The tables outside telemetry on which a service role holds INSERT, UPDATE or DELETE."""
    return {
        table.qualified
        for table in tables
        if table.schema not in NEVER_SCHEMAS and any(table.kinds(role) & grants.WRITES for role in SERVICE_ROLES)
    }


def closure_problems(truncated: Iterable[str], references: Iterable[tuple[str, str]]) -> list[str]:
    """Each foreign key that points from a table the reset keeps into one it empties: TRUNCATE would refuse it."""
    emptied = set(truncated)
    return sorted(
        f"{child} references {parent}, which the reset empties, but is not emptied itself"
        for child, parent in set(references)
        if parent in emptied and child not in emptied
    )


def telemetry_references(references: Iterable[tuple[str, str]]) -> list[tuple[str, str]]:
    """The foreign keys that leave or enter a schema the reset never touches; db/telemetry.sql promises none."""
    return sorted(
        (child, parent)
        for child, parent in set(references)
        if child.partition(".")[0] in NEVER_SCHEMAS or parent.partition(".")[0] in NEVER_SCHEMAS
    )


@dataclass(frozen=True)
class ResetPlan:
    """What full empties, reloads and keeps, for one world package."""

    truncated: tuple[str, ...]
    reloaded: tuple[str, ...]  # load order
    static: tuple[str, ...]
    kept: tuple[str, ...]


def plan_problems(
    world_tables: Iterable[str],
    tables: Sequence[grants.Table],
    references: Sequence[tuple[str, str]],
) -> list[str]:
    """Where this module's lists and the schema files or the world package disagree; empty when they agree."""
    declared = {table.qualified for table in tables}
    world = set(world_tables)
    emptied, reloaded, runtime = set(TRUNCATED), set(RELOADED_TABLES), set(RUNTIME_TABLES)
    # What must be emptied: every table a service writes, and every table whose foreign key reaches one of them.
    expected = service_writable(tables)
    while True:
        grown = expected | {child for child, parent in references if parent in expected}
        if grown == expected:
            break
        expected = grown
    expected = {name for name in expected if name.partition(".")[0] not in NEVER_SCHEMAS}
    kept = {name for name in declared - emptied - world if name.partition(".")[0] not in NEVER_SCHEMAS}
    missing = "is written at run time, or refers to such a table, but is not emptied"
    needless = "is emptied but no service writes it and no foreign key needs it"
    problems = [f"{name} is in no schema file" for name in sorted(emptied - declared)]
    problems += [f"{name} {missing}" for name in sorted(expected - emptied)]
    problems += [f"{name} {needless}" for name in sorted(emptied - expected)]
    problems += closure_problems(TRUNCATED, references)
    crossing = telemetry_references(references)
    problems += [f"a foreign key joins {child} and {parent}, across telemetry" for child, parent in crossing]
    problems += [f"{name} is a world table but is not reloaded" for name in sorted((emptied & world) - reloaded)]
    problems += [f"{name} is reloaded but no table of the world package" for name in sorted(reloaded - world)]
    problems += [f"{name} is runtime-only but the world package fills it" for name in sorted(runtime & world)]
    problems += [f"{name} is kept without a stated reason" for name in sorted(kept - set(KEPT_TABLES))]
    return problems


def reset_plan(world_tables: Iterable[str], references: Iterable[tuple[str, str]]) -> ResetPlan:
    """The plan for a world package; the reloaded tables in the loader's foreign-key order."""
    world = set(world_tables)
    reloaded = tuple(apply.load_order(set(RELOADED_TABLES), references))
    static = tuple(sorted(world - set(RELOADED_TABLES)))
    return ResetPlan(TRUNCATED, reloaded, static, tuple(sorted(KEPT_TABLES)))


def checked_plan(world_dir: Path) -> tuple[dict[str, apply.WorldTable], ResetPlan]:
    """The world package (digests checked by read_world) and its plan; refused when plan_problems finds any."""
    try:
        world = apply.read_world(world_dir)
        tables = grants.load_tables()
        references = schema_file_references()
    except (apply.ApplyError, grants.GrantsError) as error:
        raise ResetError(str(error)) from None
    problems = plan_problems(world, tables, references)
    if problems:
        raise ResetError("the reset's table lists disagree with the schema files: " + "; ".join(problems))
    return world, reset_plan(world, references)


def manifest_sha256(world_dir: Path) -> str:
    return hashlib.sha256((world_dir / "manifest.json").read_bytes()).hexdigest()


def plan_record(world_dir: Path) -> dict[str, Any]:
    """The plan of a full reset and its statements, without connecting."""
    world, plan = checked_plan(world_dir)
    columns = {name: sorted(world[name].rows[0]) if world[name].rows else [] for name in plan.reloaded}
    return {
        "record": RECORD,
        "mode": "plan",
        "world": {"manifest_sha256": manifest_sha256(world_dir)},
        "truncated": list(plan.truncated),
        "reloaded": {name: len(world[name].rows) for name in plan.reloaded},
        "static": {name: len(world[name].rows) for name in plan.static},
        "kept": list(plan.kept),
        "never": list(NEVER_SCHEMAS),
        "statements": statements(columns),
        "note": "the COPY column lists come from the database's catalog at run time; here, from the package's rows",
        "counter_wait_seconds": WINDOW_SECONDS + MARGIN_SECONDS,
    }


# ---------------------------------------------------------------------------------------------------------------
# The connection


@dataclass(frozen=True)
class Target:
    """Where full connects: a URL without a password, and the password apart (None: libpq finds it)."""

    url: str
    password: str | None = None

    def shown(self) -> str:
        return apply.redacted_url(self.url)


def url_target(url: str) -> Target:
    """A --database-url: a user and no password in it."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("postgresql", "postgres"):
        raise ResetError("--database-url starts with postgresql://")
    userinfo = parts.netloc.rpartition("@")[0]
    query = dict(urllib.parse.parse_qsl(parts.query))
    if ":" in userinfo or "password" in query:
        raise ResetError("--database-url must not hold a password; set PGPASSWORD instead")
    try:
        apply.user_name(url)
    except apply.ApplyError as error:
        raise ResetError(str(error)) from None
    return Target(url)


def env_target(env: Mapping[str, str]) -> Target:
    """The migration job's variables (deploy/migrate.py): migrator over the Cloud SQL socket or a host and port."""
    password = env.get("A4_DB_MIGRATOR_PASSWORD", "")
    if not password:
        raise ResetError("A4_DB_MIGRATOR_PASSWORD is absent")
    database = urllib.parse.quote(env.get("A4_DB_NAME", "").strip() or "countersign", safe="")
    instance = env.get("A4_DB_INSTANCE", "").strip()
    if instance:
        socket = urllib.parse.quote(f"/cloudsql/{instance}", safe="")
        return Target(f"postgresql://{MIGRATION_ROLE}@/{database}?host={socket}", password)
    host = env.get("A4_DB_HOST", "").strip()
    port = env.get("A4_DB_PORT", "").strip() or "5432"
    if not host or not port.isdigit():
        raise ResetError("neither A4_DB_INSTANCE nor A4_DB_HOST with a numeric A4_DB_PORT is set")
    return Target(f"postgresql://{MIGRATION_ROLE}@{host}:{port}/{database}", password)


def connect(target: Target) -> Any:
    """An autocommit connection (full opens its one transaction itself)."""
    import psycopg

    try:
        return psycopg.connect(
            target.url, password=target.password, autocommit=True, connect_timeout=apply.CONNECT_TIMEOUT_SECONDS
        )
    except psycopg.Error as error:
        raise ResetError(f"cannot connect to {target.shown()}: {_sqlstate(error)}") from None


def _sqlstate(error: BaseException) -> str:
    state = getattr(error, "sqlstate", None)
    return f"SQLSTATE {state}" if state else type(error).__name__


# ---------------------------------------------------------------------------------------------------------------
# The resets


def _count(connection: Any, table: str) -> int:
    row = connection.execute(count_statement(table)).fetchone()
    return int(row[0]) if row is not None else 0


def database_errors() -> tuple[type[BaseException], ...]:
    """psycopg's error class, or nothing where psycopg is not installed (the tests' fake connections)."""
    try:
        import psycopg
    except ImportError:
        return ()
    found: tuple[type[BaseException], ...] = (psycopg.Error,)
    return found


def full_reset(connection: Any, world: Mapping[str, apply.WorldTable], plan: ResetPlan) -> dict[str, Any]:
    """Steps 2 to 6 of the module's description in one transaction; raises ResetError and commits nothing on any
    refusal or failure."""
    try:
        with connection.transaction(), connection.cursor() as cursor:
            for statement in session_statements():
                connection.execute(statement)
            references = [(str(child), str(parent)) for child, parent in connection.execute(apply._REFERENCES_QUERY)]
            refused = closure_problems(plan.truncated, references)
            crossing = telemetry_references(references)
            refused += [f"the catalog has a foreign key between {child} and {parent}" for child, parent in crossing]
            static = {name: _count(connection, name) for name in plan.static}
            refused += [
                f"{name} holds {found} rows, the world package {len(world[name].rows)}; rebuild the database"
                for name, found in static.items()
                if found != len(world[name].rows)
            ]
            if refused:
                raise ResetError("refused before any change: " + "; ".join(refused))
            telemetry = [str(row[0]) for row in connection.execute(_TELEMETRY_TABLES_QUERY)]
            before = {name: _count(connection, name) for name in telemetry}
            connection.execute(truncate_statement(plan.truncated))
            columns: dict[str, list[str]] = {}
            for table, column in connection.execute(apply._COLUMNS_QUERY, {"schemas": list(apply.WORLD_SCHEMAS)}):
                columns.setdefault(str(table), []).append(str(column))
            loaded: dict[str, int] = {}
            for name in plan.reloaded:
                table = world[name]
                names = columns.get(name)
                if names is None:
                    raise ResetError(f"the database has no table {name}")
                apply._check_keys(table, names)
                with cursor.copy(copy_statement(name, names)) as copy:
                    for row in table.rows:
                        copy.write_row([row[column] for column in names])
                if cursor.rowcount != len(table.rows):
                    raise ResetError(f"COPY into {name} wrote {cursor.rowcount} of {len(table.rows)} rows")
                loaded[name] = cursor.rowcount
            after = {name: _count(connection, name) for name in telemetry}
            shrunk = sorted(name for name in telemetry if after[name] < before[name])
            if shrunk:
                raise ResetError(f"telemetry rows went missing in {', '.join(shrunk)}; rolled back")
    except database_errors() as error:
        raise ResetError(f"the reset failed and was rolled back: {_sqlstate(error)}") from None
    except apply.ApplyError as error:
        raise ResetError(f"the reset failed and was rolled back: {error}") from None
    return {
        "truncated": list(plan.truncated),
        "reloaded": loaded,
        "static_checked": static,
        "kept": list(plan.kept),
        "telemetry_rows": {"before": sum(before.values()), "after": sum(after.values()), "tables": len(telemetry)},
    }


def wait_out_counters(started: float, *, sleep: Sleep = time.sleep, clock: Clock = time.monotonic) -> dict[str, Any]:
    """Waits until WINDOW_SECONDS plus MARGIN_SECONDS have passed since started; touches no table."""
    remaining = max(0.0, started + WINDOW_SECONDS + MARGIN_SECONDS - clock())
    if remaining:
        sleep(remaining)
    return {
        "window_seconds": WINDOW_SECONDS,
        "margin_seconds": MARGIN_SECONDS,
        "waited_seconds": round(remaining, 3),
        "tables_touched": [],
        "counters": ["telemetry.ingress_requests (desk, gate: per user)", "telemetry.vendor_ingress_requests"],
    }


def run_full(
    world_dir: Path,
    target: Target,
    *,
    wait: bool = True,
    connector: Callable[[Target], Any] = connect,
    sleep: Sleep = time.sleep,
    clock: Clock = time.monotonic,
) -> dict[str, Any]:
    """The full reset and, unless wait is False, the counter wait, timed from the start."""
    started = clock()
    world, plan = checked_plan(world_dir)
    with connector(target) as connection:
        done = full_reset(connection, world, plan)
    record: dict[str, Any] = {
        "record": RECORD,
        "mode": "full",
        "ok": True,
        "database": target.shown(),
        "world": {"manifest_sha256": manifest_sha256(world_dir)},
        **done,
    }
    record["counters"] = wait_out_counters(started, sleep=sleep, clock=clock) if wait else "skipped"
    return record


def run_counters(*, sleep: Sleep = time.sleep, clock: Clock = time.monotonic) -> dict[str, Any]:
    return {"record": RECORD, "mode": "counters", "ok": True, **wait_out_counters(clock(), sleep=sleep, clock=clock)}


def main(argv: Sequence[str] | None = None, *, env: Mapping[str, str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("mode", choices=("plan", "full", "counters"))
    parser.add_argument("--world", type=Path, help="the world package directory (manifest.json and tables/)")
    parser.add_argument("--database-url", help="the role and database, without a password (PGPASSWORD holds it)")
    parser.add_argument("--from-env", action="store_true", help="connect with the migration job's variables")
    parser.add_argument("--skip-counter-wait", action="store_true", help="full only: do not wait out the window")
    arguments = parser.parse_args(argv)
    if arguments.mode in ("plan", "full") and arguments.world is None:
        parser.error(f"{arguments.mode} needs --world")
    if arguments.mode == "full" and bool(arguments.database_url) == arguments.from_env:
        parser.error("full needs exactly one of --database-url and --from-env")
    if arguments.mode != "full" and (arguments.from_env or arguments.skip_counter_wait):
        parser.error("--from-env and --skip-counter-wait belong to full")
    try:
        if arguments.mode == "plan":
            record = plan_record(arguments.world)
        elif arguments.mode == "counters":
            record = run_counters()
        else:
            target = (
                env_target(os.environ if env is None else env)
                if arguments.from_env
                else url_target(arguments.database_url)
            )
            record = run_full(arguments.world, target, wait=not arguments.skip_counter_wait)
    except ResetError as error:
        print(json.dumps({"record": RECORD, "mode": arguments.mode, "ok": False, "error": str(error)}), flush=True)
        return 1
    except ImportError as error:
        print(json.dumps({"record": RECORD, "mode": arguments.mode, "ok": False, "error": type(error).__name__}))
        return 2
    print(json.dumps(record, sort_keys=True), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
