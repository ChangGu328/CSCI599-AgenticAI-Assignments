"""Build the application database: bootstrap, schema files, grants and a world.

The steps follow the M2 database design (ADR 0041) and serve T-SAFE-01, whose
method applies the per-schema SQL files to a fresh local PostgreSQL as the
migration role, regenerates and diffs the grants and loads the world:

- bootstrap: as the administrator, db/bootstrap.sql (the vector extension, the
  five roles and the database privileges);
- migrate: as migrator, the seven schema files in apply order; each file runs
  as one implicit transaction, so it applies completely or not at all;
- grants: as migrator, db/grants.sql, after checking that it is byte-equal to
  what db/grants.py generates from the schema files;
- load: as migrator, every tables/<schema>.<table>.jsonl of a world package by
  COPY, in foreign-key order computed from the catalog, in one transaction that
  any error aborts; the package's manifest pins the digest of every table file
  and the loader checks each one;
- fresh: create a uniquely named database and run all of the above; drop
  removes such a database again.

The administrator URL comes from A4_TEST_DATABASE_URL, which only the command
line reads. The URL of each role is derived from it by replacing the user name
and dropping any password: locally and in CI the roles log in by trust
authentication. psycopg is imported only inside the functions that connect, so
the URL and world-package helpers need the standard library alone.

Commands, from assignment4/ (each prints a JSON report):

    python3 -m db.apply bootstrap
    python3 -m db.apply migrate
    python3 -m db.apply grants
    python3 -m db.apply load --world evals/worlds/dev
    python3 -m db.apply fresh [--world evals/worlds/dev]
    python3 -m db.apply drop <database>
"""

from __future__ import annotations

import argparse
import graphlib
import hashlib
import json
import os
import re
import secrets
import sys
import urllib.parse
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from db import grants

if TYPE_CHECKING:
    import psycopg
    from psycopg import sql

ADMIN_URL_VARIABLE: Final = "A4_TEST_DATABASE_URL"
CONNECT_TIMEOUT_SECONDS: Final = 10
MANIFEST_SCHEMA: Final = "a4-world-manifest/1"
# A world package fills tables of these schemas only, and never a table that
# only a service writes at run time: every payment carries a controller's
# decision, so the world's paid history is erp.payment_history.
WORLD_SCHEMAS: Final = ("erp", "kb", "vendor")
RUNTIME_TABLES: Final = frozenset({"erp.payments"})
FRESH_PREFIX: Final = "a4_fresh_"

_FRESH_NAME: Final = re.compile(r"a4_fresh_[0-9a-f]{12}", re.ASCII)
_TABLE_FILE: Final = re.compile(r"tables/([a-z_][a-z0-9_]*)\.([a-z_][a-z0-9_]*)\.jsonl", re.ASCII)
_SCHEMES: Final = ("postgresql", "postgres")

_COLUMNS_QUERY: Final = """
    SELECT n.nspname || '.' || c.relname, a.attname
    FROM pg_catalog.pg_attribute AS a
    JOIN pg_catalog.pg_class AS c ON c.oid = a.attrelid
    JOIN pg_catalog.pg_namespace AS n ON n.oid = c.relnamespace
    WHERE a.attnum > 0 AND NOT a.attisdropped AND c.relkind IN ('r', 'p') AND n.nspname = ANY(%(schemas)s)
    ORDER BY n.nspname, c.relname, a.attnum
"""

# (referencing table, referenced table) of every foreign key in the database.
_REFERENCES_QUERY: Final = """
    SELECT cn.nspname || '.' || c.relname, pn.nspname || '.' || p.relname
    FROM pg_catalog.pg_constraint AS k
    JOIN pg_catalog.pg_class AS c ON c.oid = k.conrelid
    JOIN pg_catalog.pg_namespace AS cn ON cn.oid = c.relnamespace
    JOIN pg_catalog.pg_class AS p ON p.oid = k.confrelid
    JOIN pg_catalog.pg_namespace AS pn ON pn.oid = p.relnamespace
    WHERE k.contype = 'f'
"""


class ApplyError(Exception):
    """A step cannot run or failed; the message names the step and the cause."""


@dataclass(frozen=True)
class WorldTable:
    """The rows of one table file of a world package."""

    schema: str
    name: str
    rows: tuple[Mapping[str, object], ...]
    sha256: str

    @property
    def qualified(self) -> str:
        return f"{self.schema}.{self.name}"


@dataclass(frozen=True)
class FreshDatabase:
    """A database that fresh created and prepared; drop_database removes it."""

    name: str
    url: str  # the administrator's URL for this database
    steps: Mapping[str, object]


def _split_url(url: str) -> tuple[urllib.parse.SplitResult, str, str, list[tuple[str, str]]]:
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in _SCHEMES:
        raise ApplyError("a database URL starts with postgresql:// or postgres://")
    userinfo, at, hosts = parts.netloc.rpartition("@")
    return parts, userinfo if at else "", hosts, urllib.parse.parse_qsl(parts.query, keep_blank_values=True)


def _join_url(
    parts: urllib.parse.SplitResult, userinfo: str, hosts: str, query: list[tuple[str, str]], path: str
) -> str:
    netloc = f"{userinfo}@{hosts}" if userinfo else hosts
    return urllib.parse.urlunsplit((parts.scheme, netloc, path, urllib.parse.urlencode(query), parts.fragment))


def role_url(url: str, role: str, database: str | None = None) -> str:
    """url with the user name replaced by role and any password dropped; optionally another database."""
    parts, _userinfo, hosts, query = _split_url(url)
    kept = [(key, value) for key, value in query if key not in ("user", "password")]
    path = parts.path
    if database is not None:
        path = "/" + urllib.parse.quote(database, safe="")
        kept = [(key, value) for key, value in kept if key != "dbname"]
    return _join_url(parts, urllib.parse.quote(role, safe=""), hosts, kept, path)


def database_url(url: str, database: str) -> str:
    """url with the same user and password, pointing at another database."""
    parts, userinfo, hosts, query = _split_url(url)
    kept = [(key, value) for key, value in query if key != "dbname"]
    return _join_url(parts, userinfo, hosts, kept, "/" + urllib.parse.quote(database, safe=""))


def redacted_url(url: str) -> str:
    """url without any password, for messages and reports."""
    parts, userinfo, hosts, query = _split_url(url)
    kept = [(key, value) for key, value in query if key != "password"]
    return _join_url(parts, userinfo.partition(":")[0], hosts, kept, parts.path)


def user_name(url: str) -> str:
    """The user name that url logs in as (a user parameter in the query wins, as in libpq)."""
    _parts, userinfo, _hosts, query = _split_url(url)
    named = dict(query).get("user") or urllib.parse.unquote(userinfo.partition(":")[0])
    if not named:
        raise ApplyError("the database URL names no user")
    return named


def _failure(error: Exception) -> str:
    sqlstate = getattr(error, "sqlstate", None)
    return f"SQLSTATE {sqlstate}: {error}" if sqlstate else str(error)


def connect(url: str) -> psycopg.Connection[Any]:
    """An autocommit connection: each step opens the transactions it needs."""
    import psycopg

    try:
        return psycopg.connect(url, autocommit=True, connect_timeout=CONNECT_TIMEOUT_SECONDS)
    except psycopg.Error as error:
        raise ApplyError(f"cannot connect to {redacted_url(url)}: {_failure(error)}") from error


def _execute(conn: psycopg.Connection[Any], statement: sql.Composed, what: str) -> None:
    import psycopg

    try:
        conn.execute(statement)
    except psycopg.Error as error:
        raise ApplyError(f"{what} failed: {_failure(error)}") from error


def _run_script(url: str, path: Path) -> dict[str, str]:
    """Run one SQL file in a single call, so that it is one implicit transaction."""
    import psycopg

    data = path.read_bytes()
    if not data.isascii():
        raise ApplyError(f"db/{path.name} is not ASCII")
    role = user_name(url)
    with connect(url) as conn:
        try:
            conn.execute(data.decode("ascii"))
        except psycopg.Error as error:
            raise ApplyError(f"db/{path.name} failed as {role}: {_failure(error)}") from error
    return {"file": f"db/{path.name}", "role": role, "sha256": hashlib.sha256(data).hexdigest()}


def bootstrap(url: str) -> dict[str, str]:
    """Run db/bootstrap.sql as the user of url, who must be the administrator."""
    return _run_script(url, grants.DB_DIR / "bootstrap.sql")


def migrate(url: str) -> list[dict[str, str]]:
    """Apply the schema files in apply order as migrator."""
    migrator = role_url(url, grants.MIGRATION_ROLE)
    return [_run_script(migrator, grants.DB_DIR / f"{schema}.sql") for schema in grants.SCHEMA_ORDER]


def apply_grants(url: str, db_dir: Path = grants.DB_DIR) -> dict[str, str]:
    """Apply db/grants.sql as migrator, refusing a file that the schema files no longer generate."""
    path = db_dir / grants.GRANTS_FILE
    generated = grants.generate(grants.read_schema_files(db_dir)).encode("ascii")
    if path.read_bytes() != generated:
        raise ApplyError(f"db/{grants.GRANTS_FILE} differs from the schema files; run: python3 -m db.grants --write")
    return _run_script(role_url(url, grants.MIGRATION_ROLE), path)


def _pinned_table_files(world_dir: Path) -> dict[str, str]:
    """The table files that the package's manifest pins, path to SHA-256."""
    path = world_dir / "manifest.json"
    try:
        manifest = json.loads(path.read_bytes())
    except OSError as error:
        raise ApplyError(f"cannot read {path}: {error.strerror}") from error
    except ValueError as error:
        raise ApplyError(f"{path} is not JSON: {error}") from error
    if not isinstance(manifest, dict) or manifest.get("schema") != MANIFEST_SCHEMA:
        raise ApplyError(f"{path} is not a world manifest ({MANIFEST_SCHEMA})")
    files = manifest.get("files")
    if not isinstance(files, list):
        raise ApplyError(f"{path} has no list of files")
    pinned: dict[str, str] = {}
    for entry in files:
        if not (
            isinstance(entry, dict) and isinstance(entry.get("path"), str) and isinstance(entry.get("sha256"), str)
        ):
            raise ApplyError(f"{path}: every entry of files has a path and a sha256")
        if entry["path"].startswith("tables/") and entry["path"].endswith(".jsonl"):
            pinned[entry["path"]] = entry["sha256"]
    return pinned


def _rows(data: bytes, where: str) -> tuple[Mapping[str, object], ...]:
    """Parse JSON Lines: one object per line, values strings, integers, booleans, null or arrays of strings.

    An array of strings is the value of a text[] column, such as
    erp.invoice_lines.delivery_note_numbers (contract 11.6); COPY loads it as
    a PostgreSQL array.
    """
    if not data.isascii():
        raise ApplyError(f"{where} is not ASCII")
    text = data.decode("ascii")
    if text and not text.endswith("\n"):
        raise ApplyError(f"{where} does not end with a newline")
    rows: list[Mapping[str, object]] = []
    for number, line in enumerate(text.split("\n")[:-1], 1):
        try:
            row = json.loads(line)
        except ValueError as error:
            raise ApplyError(f"{where}:{number}: not JSON: {error}") from error
        if not isinstance(row, dict):
            raise ApplyError(f"{where}:{number}: a row is a JSON object")
        for column, value in row.items():
            strings = isinstance(value, list) and all(isinstance(item, str) for item in value)
            if value is not None and not isinstance(value, str | int) and not strings:
                raise ApplyError(
                    f"{where}:{number}: {column} holds a {type(value).__name__}; "
                    "values are strings, integers, booleans, null or arrays of strings"
                )
        rows.append(row)
    return tuple(rows)


def read_world(world_dir: Path) -> dict[str, WorldTable]:
    """Read and check the table files of a world package, keyed by schema.table."""
    pinned = _pinned_table_files(world_dir)
    tables_dir = world_dir / "tables"
    found = {f"tables/{path.name}": path for path in sorted(tables_dir.glob("*.jsonl"))} if tables_dir.is_dir() else {}
    if set(found) != set(pinned):
        raise ApplyError(
            f"the table files of {world_dir} and its manifest disagree: on disk only "
            f"{sorted(set(found) - set(pinned))}, in the manifest only {sorted(set(pinned) - set(found))}"
        )
    world: dict[str, WorldTable] = {}
    for relative, path in found.items():
        match = _TABLE_FILE.fullmatch(relative)
        if match is None:
            raise ApplyError(f"{relative}: a table file is named tables/<schema>.<table>.jsonl in lowercase")
        schema, name = match.groups()
        qualified = f"{schema}.{name}"
        if schema not in WORLD_SCHEMAS:
            raise ApplyError(f"{relative}: a world package fills only the schemas {', '.join(WORLD_SCHEMAS)}")
        if qualified in RUNTIME_TABLES:
            raise ApplyError(f"{relative}: {qualified} is written only at run time and is never loaded")
        data = path.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if digest != pinned[relative]:
            raise ApplyError(f"{relative}: its SHA-256 differs from the one the manifest pins")
        world[qualified] = WorldTable(schema, name, _rows(data, relative), digest)
    return world


def load_order(tables: Iterable[str], references: Iterable[tuple[str, str]]) -> list[str]:
    """Order tables so that each follows every table it references; ties go by name."""
    names = sorted(set(tables))
    present = set(names)
    graph: dict[str, set[str]] = {name: set() for name in names}
    for child, parent in references:
        if child in present and parent in present and child != parent:
            graph[child].add(parent)
    sorter = graphlib.TopologicalSorter(graph)
    try:
        sorter.prepare()
    except graphlib.CycleError as error:
        raise ApplyError(f"the foreign keys among the world tables form a cycle: {error.args[1]}") from error
    order: list[str] = []
    while sorter.is_active():
        ready = sorted(sorter.get_ready())
        order.extend(ready)
        sorter.done(*ready)
    return order


def _check_keys(table: WorldTable, columns: Sequence[str]) -> None:
    expected = set(columns)
    for number, row in enumerate(table.rows, 1):
        if set(row) != expected:
            raise ApplyError(
                f"tables/{table.qualified}.jsonl:{number}: the keys differ from the columns of {table.qualified} "
                f"(missing {sorted(expected - set(row))}, unknown {sorted(set(row) - expected)})"
            )


def load_world(url: str, world_dir: Path) -> dict[str, int]:
    """Load a world package as migrator in one transaction; rows loaded per table, in load order."""
    import psycopg
    from psycopg import sql

    world = read_world(world_dir)
    with connect(role_url(url, grants.MIGRATION_ROLE)) as conn:
        columns: dict[str, list[str]] = {}
        for table, column in conn.execute(_COLUMNS_QUERY, {"schemas": list(WORLD_SCHEMAS)}):
            columns.setdefault(str(table), []).append(str(column))
        references = [(str(child), str(parent)) for child, parent in conn.execute(_REFERENCES_QUERY)]
        counts: dict[str, int] = {}
        try:
            with conn.transaction(), conn.cursor() as cursor:
                for name in load_order(world, references):
                    table = world[name]
                    names = columns.get(name)
                    if names is None:
                        raise ApplyError(f"tables/{name}.jsonl has no table {name} in the database")
                    _check_keys(table, names)
                    statement = sql.SQL("COPY {} ({}) FROM STDIN").format(
                        sql.Identifier(table.schema, table.name), sql.SQL(", ").join(map(sql.Identifier, names))
                    )
                    with cursor.copy(statement) as copy:
                        for row in table.rows:
                            copy.write_row([row[column] for column in names])
                    if cursor.rowcount != len(table.rows):
                        raise ApplyError(f"COPY into {name} wrote {cursor.rowcount} of {len(table.rows)} rows")
                    counts[name] = cursor.rowcount
        except psycopg.Error as error:
            raise ApplyError(f"the world load failed and was rolled back: {_failure(error)}") from error
    return counts


def create_database(url: str) -> str:
    """Create a uniquely named empty database from template0 and return its name."""
    from psycopg import sql

    name = FRESH_PREFIX + secrets.token_hex(6)
    with connect(url) as conn:
        _execute(conn, sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(name)), "CREATE DATABASE")
    return name


def drop_database(url: str, name: str) -> None:
    """Drop a database that create_database made; any other name is refused before connecting."""
    if not _FRESH_NAME.fullmatch(name):
        raise ApplyError(f"refusing to drop {name!r}: drop removes only a database that fresh created")
    from psycopg import sql

    with connect(url) as conn:
        _execute(conn, sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)), "DROP DATABASE")


def fresh(url: str, world_dir: Path | None = None) -> FreshDatabase:
    """Create a database and run bootstrap, migrate, grants and, given a world, load; drop it on failure."""
    name = create_database(url)
    target = database_url(url, name)
    try:
        steps: dict[str, object] = {
            "bootstrap": bootstrap(target),
            "migrate": migrate(target),
            "grants": apply_grants(target),
        }
        if world_dir is not None:
            steps["load"] = load_world(target, world_dir)
    except BaseException:
        drop_database(url, name)
        raise
    return FreshDatabase(name=name, url=target, steps=steps)


def main(argv: Sequence[str] | None = None) -> int:
    """Run one step against the database that A4_TEST_DATABASE_URL names and print its report."""
    parser = argparse.ArgumentParser(prog="python3 -m db.apply", description="Build the application database.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("bootstrap", help="run db/bootstrap.sql as the administrator")
    commands.add_parser("migrate", help="apply the seven schema files as migrator")
    commands.add_parser("grants", help="apply db/grants.sql as migrator")
    load = commands.add_parser("load", help="load a world package as migrator")
    load.add_argument("--world", type=Path, required=True, help="directory of the world package")
    create = commands.add_parser("fresh", help="create a uniquely named database and run every step")
    create.add_argument("--world", type=Path, help="world package to load into it")
    drop = commands.add_parser("drop", help="drop a database that fresh created")
    drop.add_argument("name", help="name of the database")
    arguments = parser.parse_args(argv)
    url = os.environ.get(ADMIN_URL_VARIABLE, "")
    if not url:
        print(f"error: set {ADMIN_URL_VARIABLE} to the administrator's database URL", file=sys.stderr)
        return 2
    report: object
    try:
        if arguments.command == "bootstrap":
            report = bootstrap(url)
        elif arguments.command == "migrate":
            report = migrate(url)
        elif arguments.command == "grants":
            report = apply_grants(url)
        elif arguments.command == "load":
            report = load_world(url, arguments.world)
        elif arguments.command == "fresh":
            created = fresh(url, arguments.world)
            report = {"database": created.name, "url": redacted_url(created.url), "steps": created.steps}
        else:
            drop_database(url, arguments.name)
            report = {"dropped": arguments.name}
    except ImportError as error:
        print(f"error: psycopg is not available: {error}", file=sys.stderr)
        return 2
    except (ApplyError, grants.GrantsError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
