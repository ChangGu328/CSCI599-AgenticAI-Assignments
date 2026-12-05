"""The configuration of one service, read once at start-up from its own environment.

Each container receives only its own variables (plan Section 9): the database role and password of
its own role, its own session secret, the credentials of the internal edges it is an end of, and,
for desk only, the model keys. Nothing here raises: every problem is collected and shown on the
health endpoint.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from .buildinfo import BuildInfo
from .faults import FaultPlan
from .health import OK, Dependency, DependencyStatus, degraded
from .identity import (
    EdgeCredentials,
    EdgeVerifier,
    GoogleIdentityCredentials,
    GoogleIdentityVerifier,
    SharedSecretCredentials,
    SharedSecretVerifier,
)
from .settings import Limit, Problems, Secret, read_secret

SESSION_SECRET_MIN_LENGTH = 32
EDGE_SECRET_MIN_LENGTH = 32
# The redactor searches for registered secrets of eight characters or more; database passwords are
# generated far longer, and a shorter one is refused as malformed.
DB_PASSWORD_MIN_LENGTH = 12
DB_PORT = Limit("A4_DB_PORT", 5432, 1, 65535)


@dataclass(frozen=True)
class DatabaseSettings:
    user: str
    password: Secret
    host: str
    port: int
    name: str

    def conninfo(self, connect_timeout: int = 2) -> str:
        """A libpq connection string; the password is passed separately (connect_kwargs)."""
        return (
            f"host={self.host} port={self.port} dbname={self.name} user={self.user} connect_timeout={connect_timeout}"
        )


# The health dependency named by the reason of every dependency that cannot work without the database
# password (the database probe and the trace store): a reason names the broken dependency it follows from.
DATABASE_SECRET = "secret:database"


def database_reason(env: Mapping[str, str]) -> str:
    """Why there are no database settings, naming the dependency the database follows from."""
    if not env.get("A4_DB_USER", "").strip():
        return "not configured: A4_DB_USER is absent"
    return f"not configured: {DATABASE_SECRET} (A4_DB_PASSWORD) is absent or malformed"


def database_from_env(env: Mapping[str, str], problems: Problems) -> DatabaseSettings | None:
    user = env.get("A4_DB_USER", "").strip()
    password = read_secret(env, "A4_DB_PASSWORD", problems, min_length=DB_PASSWORD_MIN_LENGTH)
    if not user:
        problems.add("A4_DB_USER is absent")
    if not user or password is None:
        return None
    instance = env.get("A4_DB_INSTANCE", "").strip()
    host = f"/cloudsql/{instance}" if instance else env.get("A4_DB_HOST", "127.0.0.1").strip()
    return DatabaseSettings(
        user=user,
        password=password,
        host=host,
        port=DB_PORT.read(env, problems),
        name=env.get("A4_DB_NAME", "countersign").strip() or "countersign",
    )


@dataclass
class ServiceConfig:
    service: str
    build: BuildInfo
    problems: Problems
    faults: FaultPlan
    database: DatabaseSettings | None
    session_secret: Secret | None
    cookie_secure: bool
    identity_mode: str
    peer_url: str | None
    verifiers: dict[str, EdgeVerifier] = field(default_factory=dict)
    credentials: EdgeCredentials | None = None
    secrets: list[Secret] = field(default_factory=list)
    # Set when database is None: the reason, which names the dependency the database follows from.
    database_reason: str | None = None

    @property
    def problem_list(self) -> list[str]:
        return list(self.problems.items)


def load_config(
    service: str,
    env: Mapping[str, str],
    *,
    inbound_edges: tuple[str, ...],
    outbound: bool,
    peer_variable: str,
    known_dependencies: frozenset[str],
) -> ServiceConfig:
    """The service's configuration; inbound_edges are the internal edges it verifies (resume, tick)."""
    problems = Problems()
    build = BuildInfo.from_env(service, env)
    faults = FaultPlan.from_env(env, known_dependencies, problems)
    database = database_from_env(env, problems)
    session_secret = read_secret(env, "A4_SESSION_SECRET", problems, min_length=SESSION_SECRET_MIN_LENGTH)
    mode = env.get("A4_IDENTITY_MODE", "").strip()
    if mode not in ("google", "shared-secret"):
        problems.add("A4_IDENTITY_MODE must be google or shared-secret; every internal call is refused")
    peer_url = env.get(peer_variable, "").strip().rstrip("/") or None
    if peer_url is None:
        problems.add(f"{peer_variable} is absent")
    config = ServiceConfig(
        service=service,
        build=build,
        problems=problems,
        faults=faults,
        database=database,
        session_secret=session_secret,
        cookie_secure=env.get("A4_COOKIE_SECURE", "1").strip() != "0",
        identity_mode=mode,
        peer_url=peer_url,
        database_reason=None if database is not None else database_reason(env),
    )
    for secret in (session_secret, database.password if database else None):
        if secret is not None:
            config.secrets.append(secret)
    if mode == "google":
        audience = env.get("A4_SELF_URL", "").strip().rstrip("/") or None
        if audience is None:
            problems.add("A4_SELF_URL is absent; every internal call is refused")
        for edge in inbound_edges:
            # Each edge has its own allowed callers: the scheduler's account opens the tick, never the resume.
            variable = f"A4_ALLOWED_CALLERS_{edge.upper()}"
            allowed = frozenset(item.strip() for item in env.get(variable, "").split(",") if item.strip())
            if not allowed:
                problems.add(f"{variable} is absent; every call on the {edge} edge is refused")
            config.verifiers[edge] = GoogleIdentityVerifier(audience, allowed)
        if outbound:
            config.credentials = GoogleIdentityCredentials()
    elif mode == "shared-secret":
        for edge in inbound_edges:
            secret = read_secret(env, f"A4_EDGE_SECRET_{edge.upper()}", problems, min_length=EDGE_SECRET_MIN_LENGTH)
            config.verifiers[edge] = SharedSecretVerifier(edge, secret)
            if secret is not None:
                config.secrets.append(secret)
        if outbound:
            secret = read_secret(env, "A4_EDGE_SECRET_RESUME", problems, min_length=EDGE_SECRET_MIN_LENGTH)
            config.credentials = SharedSecretCredentials(secret)
            if secret is not None:
                config.secrets.append(secret)
    return config


EDGE_VARIABLES = ("A4_EDGE_SECRET", "A4_ALLOWED_CALLERS", "A4_SELF_URL", "A4_IDENTITY_MODE")


def edges_configured(config: ServiceConfig, *, outbound: bool) -> bool:
    """Whether every internal edge of the service has its credential configuration."""
    if not config.verifiers or (outbound and config.credentials is None):
        return False
    return not any(variable in problem for problem in config.problem_list for variable in EDGE_VARIABLES)


def static_dependency(name: str, status: DependencyStatus) -> Dependency:
    async def probe() -> DependencyStatus:
        return status

    return Dependency(name=name, probe=probe)


def secret_dependency(name: str, present: bool, reason: str) -> Dependency:
    return static_dependency(name, OK if present else degraded(reason))


def trace_status(available: bool, database_reason: str | None) -> DependencyStatus:
    """The trace store's state: its sink is the database, so without database settings it is degraded with a
    reason that names why (and through it the broken dependency, such as the database password secret)."""
    if available:
        return OK
    return degraded(f"no trace store: the database is {database_reason or 'not configured'}")


# Each (table, privilege) of a list, held by the connected role or not; a table that does not exist is not held.
PRIVILEGES_HELD_SQL = """
SELECT r.table_name, r.privilege,
    CASE WHEN to_regclass(r.table_name) IS NULL THEN false
         ELSE has_table_privilege(r.table_name, r.privilege) END AS held
FROM unnest(%s::text[], %s::text[]) AS r(table_name, privilege)
"""


def missing_privileges(connection: Any, required: Sequence[tuple[str, str]]) -> list[str]:
    """The (table, privilege) pairs of the list that the connected role does not hold, as "table PRIVILEGE"."""
    if not required:
        return []
    rows = connection.execute(
        PRIVILEGES_HELD_SQL, [[table for table, _ in required], [privilege for _, privilege in required]]
    ).fetchall()
    return [f"{row[0]} {row[1]}" for row in rows if not row[2]]


def database_dependency(
    settings: DatabaseSettings | None, reason: str | None = None, required: Sequence[tuple[str, str]] = ()
) -> Dependency:
    """Connects as the service's own role and runs `select 1`; the probe's timeout bounds a hang. Without
    settings it is degraded with the reason that names their cause.

    required lists the table privileges that the service's guardrails read through (check T-SAFE-19): a privilege
    that is revoked, or a table that is gone, degrades the dependency with a reason that names each, so that a
    guardrail refusing its protected action for that cause is also named on the health endpoint."""

    def connect() -> DependencyStatus:
        import psycopg

        assert settings is not None
        with psycopg.connect(settings.conninfo(), password=settings.password.reveal()) as connection:
            connection.execute("select 1")
            missing = missing_privileges(connection, required)
        if missing:
            return degraded("a guardrail dependency is not usable: " + ", ".join(missing))
        return OK

    async def probe() -> DependencyStatus:
        if settings is None:
            return degraded(reason or "not configured")
        return await asyncio.to_thread(connect)

    return Dependency(name="database", probe=probe, network=True)


def peer_dependency(name: str, url: str | None, transport: Any = None) -> Dependency:
    """Reads the peer's liveness endpoint, which probes nothing (a probe of the peer's full health endpoint
    would call back into this service's health endpoint without end); only a 2xx answer means up, so a peer
    answering 429 or 5xx (or anything else) is degraded with the status it answered."""

    async def probe() -> DependencyStatus:
        import httpx

        if url is None:
            return degraded("not configured")
        async with httpx.AsyncClient(timeout=1.5, transport=transport) as client:
            answer = await client.get(f"{url}/health/live")
        return OK if 200 <= answer.status_code < 300 else degraded(f"answered HTTP {answer.status_code}")

    return Dependency(name=name, probe=probe, network=True)
