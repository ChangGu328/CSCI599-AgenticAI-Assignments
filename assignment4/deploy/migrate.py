"""The one-off migration job: bootstrap the database, then apply the schema files, as the migration role.

It runs in its own container (a Cloud Run job, or the `migrate` service of the compose file) under
the migration role `migrate`, so the service roles never run DDL (plan Section 5). It does:

1. create the database when absent (connected to the `postgres` database);
2. create the vector extension;
3. create the service roles `desk_rw` and `gate_rw` with LOGIN and nothing more, or set their
   passwords (`vendor_rw` and `eval_ro` join in later milestones);
4. apply the schema files in file-name order, each in one transaction.

WAITING FOR THE M2 SCHEMA. The schema files and the generated grants file are M2's (`db/`), which is
not on this branch yet. Until they exist, step 4 finds no file, the job reports
"waiting_for": "the M2 schema files (db/*.sql)" and exits with status 0, so the services still start
and answer their health endpoints. No SQL of the schema is written here. Open until M2 merges: that
the file names sort in the order they must run, that each file can run again (this runner keeps no
record of applied files), and where the LangGraph checkpointer's tables live, whose setup joins this
job as a step after the schema files.

Inside the image this file is src/migrate/__main__.py and the schema files are src/migrate/sql/
(deploy/build_context.py copies db/*.sql there); run from the assignment directory it reads db/.

It prints one JSON line, which Cloud Logging keeps. No password appears in it: a failed statement is
reported by its step and SQLSTATE only, since a role statement carries a password.

Environment: A4_DB_USER (migrate), A4_DB_PASSWORD, A4_DB_NAME (default countersign), A4_DB_INSTANCE
(the Cloud SQL connection name; the socket directory is /cloudsql/<connection name>) or A4_DB_HOST
and A4_DB_PORT, and the service roles' passwords A4_DB_DESK_RW_PASSWORD and A4_DB_GATE_RW_PASSWORD.
"""

from __future__ import annotations

import functools
import json
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # psycopg is imported when the job runs, so that the module imports without it
    import psycopg

RECORD_KIND = "a4-migration"
DEFAULT_DATABASE = "countersign"
DEFAULT_PORT = 5432
MIGRATION_ROLE = "migrate"
# The service roles this job creates, with the variable that holds each password.
SERVICE_ROLES: dict[str, str] = {
    "desk_rw": "A4_DB_DESK_RW_PASSWORD",
    "gate_rw": "A4_DB_GATE_RW_PASSWORD",
}
WAITING_FOR_M2 = "the M2 schema files (db/*.sql)"
CONNECT_TIMEOUT_SECONDS = 10


@dataclass(frozen=True)
class Settings:
    user: str
    password: str = field(repr=False)
    database: str
    host: str
    port: int
    role_passwords: Mapping[str, str] = field(repr=False)

    def connect_kwargs(self, database: str | None = None) -> dict[str, Any]:
        """Keyword arguments for psycopg.connect; no connection string holds the password."""
        return {
            "host": self.host,
            "port": self.port,
            "dbname": database or self.database,
            "user": self.user,
            "password": self.password,
            "connect_timeout": CONNECT_TIMEOUT_SECONDS,
            "application_name": "csci599-a4-migrate",
        }


def read_settings(env: Mapping[str, str]) -> tuple[Settings | None, list[str]]:
    """The settings, or None and the list of problems (names only, never values)."""
    problems: list[str] = []
    user = env.get("A4_DB_USER", "").strip()
    password = env.get("A4_DB_PASSWORD", "")
    if not user:
        problems.append("A4_DB_USER is absent")
    if not password:
        problems.append("A4_DB_PASSWORD is absent")
    instance = env.get("A4_DB_INSTANCE", "").strip()
    host = f"/cloudsql/{instance}" if instance else env.get("A4_DB_HOST", "").strip()
    if not host:
        problems.append("neither A4_DB_INSTANCE nor A4_DB_HOST is set")
    port = DEFAULT_PORT
    raw_port = env.get("A4_DB_PORT", "").strip()
    if raw_port and not instance:
        if raw_port.isdigit() and 0 < int(raw_port) < 65536:
            port = int(raw_port)
        else:
            problems.append("A4_DB_PORT is not a port number")
    role_passwords = {role: env.get(variable, "") for role, variable in SERVICE_ROLES.items()}
    problems.extend(f"{SERVICE_ROLES[role]} is absent" for role, value in role_passwords.items() if not value)
    if problems:
        return None, problems
    database = env.get("A4_DB_NAME", "").strip() or DEFAULT_DATABASE
    return Settings(user, password, database, host, port, role_passwords), []


def schema_directory(here: Path | None = None) -> Path | None:
    """sql/ beside this file inside the image, or db/ of the assignment when run from deploy/."""
    base = (here or Path(__file__)).resolve().parent
    for candidate in (base / "sql", base.parent / "db"):
        if candidate.is_dir():
            return candidate
    return None


def schema_files(directory: Path | None) -> list[Path]:
    """The schema files in the order they run: file-name order (to be confirmed when M2 merges)."""
    if directory is None:
        return []
    return sorted(path for path in directory.glob("*.sql") if path.is_file())


class MigrationError(RuntimeError):
    def __init__(self, step: str, sqlstate: str | None) -> None:
        super().__init__(f"{step}: failed" + (f" with SQLSTATE {sqlstate}" if sqlstate else ""))
        self.step = step
        self.sqlstate = sqlstate


def _guarded(step: str, action: Callable[[], object], done: list[str]) -> None:
    """Runs one step; a database error becomes a MigrationError without the statement's text."""
    import psycopg

    try:
        action()
    except psycopg.Error as error:
        raise MigrationError(step, error.sqlstate) from None
    done.append(step)


def _ensure_database(conn: psycopg.Connection[Any], name: str) -> None:
    from psycopg import sql

    if conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone() is None:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))


def _ensure_roles(conn: psycopg.Connection[Any], passwords: Mapping[str, str]) -> None:
    """CREATE or ALTER each service role with LOGIN and no other attribute; the password is a
    literal of the statement, so a failure is reported by its SQLSTATE only."""
    from psycopg import sql

    for role, password in passwords.items():
        exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone() is not None
        verb = sql.SQL("ALTER" if exists else "CREATE")
        conn.execute(
            sql.SQL("{} ROLE {} WITH LOGIN PASSWORD {}").format(verb, sql.Identifier(role), sql.Literal(password))
        )


def _apply_file(conn: psycopg.Connection[Any], path: Path) -> None:
    with conn.transaction():
        conn.execute(path.read_bytes())


def run_migration(settings: Settings, files: Sequence[Path]) -> dict[str, Any]:
    import psycopg

    done: list[str] = []
    with psycopg.connect(**settings.connect_kwargs("postgres"), autocommit=True) as conn:
        _guarded("create the database", lambda: _ensure_database(conn, settings.database), done)
    with psycopg.connect(**settings.connect_kwargs(), autocommit=True) as conn:
        _guarded("create the vector extension", lambda: conn.execute("CREATE EXTENSION IF NOT EXISTS vector"), done)
        _guarded("create or update the service roles", lambda: _ensure_roles(conn, settings.role_passwords), done)
        for path in files:
            _guarded(f"apply {path.name}", functools.partial(_apply_file, conn, path), done)
    summary: dict[str, Any] = {"steps": done, "schema_files": [path.name for path in files]}
    if not files:
        summary["waiting_for"] = WAITING_FOR_M2
    return summary


def main(argv: Sequence[str] | None = None) -> int:
    del argv
    settings, problems = read_settings(os.environ)
    if settings is None:
        print(json.dumps({"record": RECORD_KIND, "ok": False, "problems": problems}), flush=True)
        return 2
    import psycopg

    files = schema_files(schema_directory())
    try:
        summary = run_migration(settings, files)
    except MigrationError as error:
        print(json.dumps({"record": RECORD_KIND, "ok": False, "step": error.step, "sqlstate": error.sqlstate}))
        return 1
    except psycopg.OperationalError as error:
        print(json.dumps({"record": RECORD_KIND, "ok": False, "step": "connect", "sqlstate": error.sqlstate}))
        return 1
    print(json.dumps({"record": RECORD_KIND, "ok": True, "role": settings.user, **summary}), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
