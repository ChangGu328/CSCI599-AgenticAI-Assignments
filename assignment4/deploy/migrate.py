"""The one-off migration job: M2's database steps (db/apply.py), the role passwords, a world and the users.

It runs in its own container (the `migrate` service of the compose file, or a Cloud Run job), never
in a service, so no service role runs DDL (plan Section 5; ADR 0054, item 9). In order:

1. as the administrator, connected to the maintenance database postgres, create the application
   database when it is absent; when A4_RECREATE_DATABASE names the application database, drop it
   first (WITH (FORCE), which ends its sessions), so the job rebuilds it with the current schema:
   the owner's decision for a deployed database that cannot take a schema change in place
   (prompt record 2026-11-25T09:41:02Z), never a default;
2. bootstrap: db/bootstrap.sql as the administrator (the vector extension, the five roles
   migrator, desk_rw, gate_rw, vendor_rw and eval_ro, and the database privileges);
3. as the administrator, set the password of each of the five roles from its secret, as the SCRAM
   verifier that the client computes, so no password reaches the server in clear text;
4. seal: as the administrator, revoke PUBLIC's CONNECT and TEMPORARY on every other database
   (ADR 0037);
5. migrate: as migrator, the schema files with the checkpointer's setup when none of the
   application schemas exists; when all of them exist (a rerun on a kept volume), only the
   checkpointer's setup, which applies the migrations it has not recorded, after checking that
   every table of the schema files exists; any other state stops the job;
6. grants: db/grants.sql as migrator, which starts each schema from REVOKE ALL and can run again;
7. load: the world package that A4_WORLD names (dev under Compose) as migrator, unless a world
   table already holds rows (the load is one transaction, so rows mean it ran before);
8. embed: as migrator, db/embed.py fills kb.chunks.embedding with the pinned embedder (the weights
   in the image's models/ directory, checked against their pins), unless every chunk already holds
   a vector of that embedder (ADR 0056, item 7); an embedder that cannot be loaded is reported and
   the job goes on, so the services run without vectors (AGENTS.md, owner priority 4);
9. seed: the sign-in users of A4_SEED_USERS as migrator (deploy/seed_users.py); without the
   variable no user is seeded, and the report says so.

The administrator is the image superuser under Compose and the postgres user on Cloud SQL. Under
Compose every role logs in with scram-sha-256 over the network (deploy/compose/pg_hba.conf), so the
job receives every role's password and each service only its own.

Inside the migrate image this file is src/deploy/migrate.py beside src/deploy/seed_users.py, the
database tools are src/db/ (db/__init__.py, apply.py, grants.py, catalog.py, embed.py and the SQL
files), the pinned embedder is src/desk/embedding/ with its weights in models/, and the world
packages are src/migrate/worlds/<name>/ (manifest.json and tables/), as deploy/build_context.py
stages them; run from the assignment directory, it reads db/ and evals/worlds/.

It prints one JSON line, which Cloud Logging keeps. No password and no URL appears in it: a failed
statement of this module is reported by its step and SQLSTATE only, and db/apply.py redacts URLs.

Environment: A4_DB_ADMIN_USER (default postgres), A4_DB_ADMIN_PASSWORD, A4_DB_NAME (default
countersign), A4_DB_INSTANCE (the Cloud SQL connection name; the socket directory is
/cloudsql/<connection name>) or A4_DB_HOST and A4_DB_PORT, the five role passwords
A4_DB_MIGRATOR_PASSWORD, A4_DB_DESK_RW_PASSWORD, A4_DB_GATE_RW_PASSWORD,
A4_DB_VENDOR_RW_PASSWORD and A4_DB_EVAL_RO_PASSWORD, A4_WORLD (default dev), A4_SEED_USERS and,
for one run only, A4_RECREATE_DATABASE (equal to the database name, or the job refuses to start).
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.parse
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from db import apply, embed, grants
from deploy import seed_users

if TYPE_CHECKING:
    from desk.embedding import Embedder

RECORD_KIND = "a4-migration"
DEFAULT_ADMIN = "postgres"
DEFAULT_DATABASE = "countersign"
DEFAULT_PORT = 5432
DEFAULT_WORLD = "dev"
MAINTENANCE_DATABASE = "postgres"
PASSWORD_MIN_LENGTH = 12
# The five roles of the bootstrap, with the variable that holds each password.
ROLE_PASSWORDS: dict[str, str] = {
    "migrator": "A4_DB_MIGRATOR_PASSWORD",
    "desk_rw": "A4_DB_DESK_RW_PASSWORD",
    "gate_rw": "A4_DB_GATE_RW_PASSWORD",
    "vendor_rw": "A4_DB_VENDOR_RW_PASSWORD",
    "eval_ro": "A4_DB_EVAL_RO_PASSWORD",
}
WORLD_NAME = re.compile(r"[a-z][a-z0-9_-]{0,31}", re.ASCII)
RECREATE_VARIABLE = "A4_RECREATE_DATABASE"


@dataclass(frozen=True)
class Settings:
    admin_user: str
    admin_password: str = field(repr=False)
    database: str
    host: str
    port: int
    role_passwords: Mapping[str, str] = field(repr=False)
    world: str
    users: str | None = field(repr=False)
    recreate: bool = False

    def admin_url(self, database: str | None = None) -> str:
        """The administrator's URL for a database; it holds the password, so it is never printed."""
        user = urllib.parse.quote(self.admin_user, safe="")
        password = urllib.parse.quote(self.admin_password, safe="")
        name = urllib.parse.quote(database or self.database, safe="")
        if self.host.startswith("/"):
            return f"postgresql://{user}:{password}@/{name}?host={urllib.parse.quote(self.host, safe='')}"
        return f"postgresql://{user}:{password}@{self.host}:{self.port}/{name}"


def read_settings(env: Mapping[str, str]) -> tuple[Settings | None, list[str]]:
    """The settings, or None and the list of problems (names only, never values)."""
    problems: list[str] = []
    admin = env.get("A4_DB_ADMIN_USER", "").strip() or DEFAULT_ADMIN
    admin_password = env.get("A4_DB_ADMIN_PASSWORD", "")
    if not admin_password:
        problems.append("A4_DB_ADMIN_PASSWORD is absent")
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
    passwords = {role: env.get(variable, "") for role, variable in ROLE_PASSWORDS.items()}
    for role, value in passwords.items():
        if not value:
            problems.append(f"{ROLE_PASSWORDS[role]} is absent")
        elif len(value) < PASSWORD_MIN_LENGTH:
            problems.append(f"{ROLE_PASSWORDS[role]} is shorter than {PASSWORD_MIN_LENGTH} characters")
    world = env.get("A4_WORLD", "").strip() or DEFAULT_WORLD
    if not WORLD_NAME.fullmatch(world):
        problems.append("A4_WORLD is not a world package name")
    if problems:
        return None, problems
    database = env.get("A4_DB_NAME", "").strip() or DEFAULT_DATABASE
    users = env.get("A4_SEED_USERS") or None
    recreate = env.get(RECREATE_VARIABLE, "").strip()
    if recreate and recreate != database:
        return None, [f"{RECREATE_VARIABLE} must name the application database or be unset"]
    return Settings(admin, admin_password, database, host, port, passwords, world, users, bool(recreate)), []


def world_directory(name: str, here: Path | None = None) -> Path | None:
    """The world package: src/migrate/worlds/<name> inside the image, evals/worlds/<name> in the assignment."""
    base = (here or Path(__file__)).resolve().parent
    for candidate in (base.parent / "migrate" / "worlds" / name, base.parent / "evals" / "worlds" / name):
        if (candidate / "manifest.json").is_file():
            return candidate
    return None


class MigrationError(RuntimeError):
    """A step failed; the message names the step and an SQLSTATE or a cause that holds no secret."""

    def __init__(self, step: str, cause: str) -> None:
        super().__init__(f"{step}: {cause}")
        self.step = step
        self.cause = cause


def _sqlstate(error: Exception) -> str:
    state = getattr(error, "sqlstate", None)
    return f"SQLSTATE {state}" if state else type(error).__name__


def drop_database(settings: Settings) -> str:
    """Drop the application database, ending its sessions; "dropped" or "absent"."""
    import psycopg
    from psycopg import sql

    try:
        with apply.connect(settings.admin_url(MAINTENANCE_DATABASE)) as conn:
            found = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (settings.database,)).fetchone()
            if found is None:
                return "absent"
            conn.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(settings.database)))
    except psycopg.Error as error:
        raise MigrationError("drop the database", _sqlstate(error)) from None
    return "dropped"


def ensure_database(settings: Settings) -> str:
    """Create the application database when absent; "created" or "kept"."""
    import psycopg
    from psycopg import sql

    try:
        with apply.connect(settings.admin_url(MAINTENANCE_DATABASE)) as conn:
            found = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (settings.database,)).fetchone()
            if found is not None:
                return "kept"
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(settings.database)))
    except psycopg.Error as error:
        raise MigrationError("create the database", _sqlstate(error)) from None
    return "created"


def set_role_passwords(url: str, passwords: Mapping[str, str]) -> list[str]:
    """As the administrator, give each role its password as a SCRAM verifier; the roles set."""
    import psycopg
    from psycopg import sql

    done = []
    with apply.connect(url) as conn:
        for role, password in passwords.items():
            try:
                verifier = conn.pgconn.encrypt_password(password.encode(), role.encode(), b"scram-sha-256")
                conn.execute(
                    sql.SQL("ALTER ROLE {} PASSWORD {}").format(sql.Identifier(role), sql.Literal(verifier.decode()))
                )
            except psycopg.Error as error:
                raise MigrationError(f"set the password of {role}", _sqlstate(error)) from None
            done.append(role)
    return done


_SCHEMAS_PRESENT = "SELECT nspname FROM pg_catalog.pg_namespace WHERE nspname = ANY(%(schemas)s)"
_TABLE_PRESENT = "SELECT pg_catalog.to_regclass(%(table)s) IS NOT NULL"


def _true(conn: Any, query: str, parameters: Mapping[str, object] | None = None) -> bool:
    """Whether the first value of the first row of a query is true."""
    row = conn.execute(query, parameters).fetchone()
    return row is not None and bool(row[0])


# The checks that hold the provenance of trusted memory (M8, stage B): a database made before them has the same tables
# and would run without them.
REQUIRED_TRIGGERS = (
    "vendor_facts_check_source",
    "vendor_facts_check_supersession",
    "precedents_check_source",
    "preferences_check_source",
    "preferences_check_supersession",
)
_TRIGGER_PRESENT = (
    "SELECT EXISTS (SELECT FROM pg_catalog.pg_trigger t JOIN pg_catalog.pg_class c ON c.oid = t.tgrelid"
    " JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace"
    " WHERE n.nspname = 'memory' AND t.tgname = %(trigger)s AND NOT t.tgisinternal)"
)


def schema_state(url: str) -> str:
    """Whether the application schemas are "absent" or "present"; anything in between stops the job."""
    with apply.connect(url) as conn:
        present = {str(row[0]) for row in conn.execute(_SCHEMAS_PRESENT, {"schemas": list(grants.SCHEMA_ORDER)})}
        if not present:
            return "absent"
        missing = sorted(set(grants.SCHEMA_ORDER) - present)
        if missing:
            raise MigrationError("read the schema state", f"the schemas {', '.join(missing)} are missing")
        tables = [
            table.qualified
            for table in grants.load_tables()
            if not _true(conn, _TABLE_PRESENT, {"table": table.qualified})
        ]
        triggers = [name for name in REQUIRED_TRIGGERS if not _true(conn, _TRIGGER_PRESENT, {"trigger": name})]
    if tables:
        raise MigrationError(
            "read the schema state",
            f"the database holds an older schema without {', '.join(tables)}; rebuild it on a new volume",
        )
    if triggers:
        raise MigrationError(
            "read the schema state",
            f"the database holds an older schema without the checks {', '.join(triggers)}; rebuild it on a new volume",
        )
    return "present"


def world_loaded(url: str, world_dir: Path) -> bool:
    """Whether any table of the world package already holds rows."""
    names = apply.read_world(world_dir)
    with apply.connect(url) as conn:
        return any(_true(conn, f"SELECT EXISTS (SELECT FROM {name})") for name in sorted(names))


EmbedderLoader = Callable[[], "Embedder"]
_STALE_CHUNKS = """
    SELECT count(*) FILTER (WHERE embedding IS NULL OR embedding_model IS DISTINCT FROM %(label)s), count(*)
    FROM kb.chunks
"""


class EmbedderUnavailableError(Exception):
    """The pinned embedder cannot be imported or loaded; the message says why, without file content."""


def load_pinned_embedder() -> Embedder:
    """The pinned embedder from the image's models directory (or the build cache when run locally)."""
    if str(embed.SRC_DIR) not in sys.path:
        sys.path.insert(0, str(embed.SRC_DIR))
    try:
        from desk.embedding import EmbeddingUnavailableError
        from desk.embedding import load_pinned_embedder as load
    except ImportError as error:
        raise EmbedderUnavailableError(f"the embedder cannot be imported: {type(error).__name__}") from None
    try:
        return load()
    except EmbeddingUnavailableError as error:
        raise EmbedderUnavailableError(str(error)) from None


def embed_knowledge_base(url: str, passwords: Mapping[str, str], load: EmbedderLoader) -> dict[str, Any]:
    """Step 8: fill kb.chunks.embedding as migrator unless every chunk holds a vector of the embedder."""
    import psycopg

    try:
        embedder = load()
    except EmbedderUnavailableError as error:
        return {"state": "unavailable", "reason": str(error)}
    migrator = apply.login_url(url, grants.MIGRATION_ROLE, passwords)
    try:
        with apply.connect(migrator) as conn:
            found = conn.execute(_STALE_CHUNKS, {"label": embedder.label}).fetchone()
    except psycopg.Error as error:
        raise MigrationError("embed the knowledge base", _sqlstate(error)) from None
    stale, total = (int(value) for value in found) if found is not None else (0, 0)
    if total == 0:
        return {"state": "no chunks", "embedding_model": embedder.label}
    if stale == 0:
        return {"state": "kept", "chunks": total, "embedding_model": embedder.label}
    return {"state": "embedded", **embed.embed_chunks(url, embedder, passwords)}


def run_migration(
    settings: Settings, world_dir: Path, *, load_embedder: EmbedderLoader | None = None
) -> dict[str, Any]:
    """Every step in order; raises MigrationError or apply.ApplyError at the first failure.

    load_embedder defaults to the pinned embedder (load_pinned_embedder); a test passes its double.
    """
    import psycopg

    url = settings.admin_url()
    passwords = settings.role_passwords
    summary: dict[str, Any] = {}
    if settings.recreate:
        summary["recreate"] = drop_database(settings)
    summary["database"] = ensure_database(settings)
    summary["bootstrap"] = apply.bootstrap(url)["sha256"]
    summary["passwords_set"] = set_role_passwords(url, passwords)
    summary["seal"] = apply.seal(url)
    state = schema_state(url)
    if state == "absent":
        migrated = apply.migrate(url, passwords)
        summary["schema"] = "created"
        summary["checkpointer"] = migrated[-1]["checkpointer"]
    else:
        summary["schema"] = "kept"
        summary["checkpointer"] = apply.setup_checkpointer(url, passwords)
    summary["grants"] = apply.apply_grants(url, passwords=passwords)["sha256"]
    migrator = apply.login_url(url, grants.MIGRATION_ROLE, passwords)
    if world_loaded(migrator, world_dir):
        summary["world"] = {"name": settings.world, "load": "kept"}
    else:
        summary["world"] = {"name": settings.world, "load": apply.load_world(url, world_dir, passwords)}
    summary["embeddings"] = embed_knowledge_base(url, passwords, load_embedder or load_pinned_embedder)
    if settings.users is None:
        summary["users"] = "none: A4_SEED_USERS is absent, so no clerk or controller can sign in"
    else:
        users = seed_users.parse_users(settings.users)
        try:
            with apply.connect(migrator) as conn:
                summary["users"] = seed_users.seed(conn, users)
        except psycopg.Error as error:
            raise MigrationError("seed the sign-in users", _sqlstate(error)) from None
    return summary


def main(argv: Sequence[str] | None = None) -> int:
    del argv
    settings, problems = read_settings(os.environ)
    if settings is None:
        print(json.dumps({"record": RECORD_KIND, "ok": False, "problems": problems}), flush=True)
        return 2
    world_dir = world_directory(settings.world)
    if world_dir is None:
        print(json.dumps({"record": RECORD_KIND, "ok": False, "problems": ["the world package is missing"]}))
        return 2
    try:
        summary = run_migration(settings, world_dir)
    except ImportError as error:
        print(json.dumps({"record": RECORD_KIND, "ok": False, "step": "import", "error": type(error).__name__}))
        return 1
    except MigrationError as error:
        print(json.dumps({"record": RECORD_KIND, "ok": False, "step": error.step, "error": error.cause}))
        return 1
    except (apply.ApplyError, grants.GrantsError, seed_users.SeedError) as error:
        print(json.dumps({"record": RECORD_KIND, "ok": False, "error": str(error)}))
        return 1
    record = {"record": RECORD_KIND, "ok": True, "administrator": settings.admin_user, **summary}
    print(json.dumps(record, sort_keys=True), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
