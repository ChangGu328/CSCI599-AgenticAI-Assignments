"""The counterparty web service (M3 skeleton; ADR 0054, item 8): health, liveness and status.

- GET /health always answers HTTP 200 with the build identity (service, build identifier, commit,
  revision, process start time, image digest prefix) and every dependency, ok or degraded with a reason: the
  database, reached as the role vendor_rw (connect and SELECT 1), and the secret A4_DB_PASSWORD. The
  database probe runs on every request under a 2-second timeout, so a refused or hung database
  degrades the report instead of failing it, and a restored one reads ok on the next request
  (check T-GATE-36; plan Section 5, failure handling). Without a usable password no login is
  attempted, and the database's reason names secret:database as the cause.
- GET /health/live answers HTTP 200 with the build identity and probes nothing.
- GET /status is an HTML page with the same build identity as the health endpoint (check T-GATE-92).

The build identifier is baked into the image (A4_BUILD_ID); the commit is A4_BUILD_COMMIT (40 hex
characters; check T-GATE-33); the revision comes from Cloud Run (K_REVISION) or its Compose stand-in
(A4_REVISION); the image digest is set by the deploy (A4_IMAGE_DIGEST). An absent or unsafe value reads
"unknown", and a missing secret or database leaves the service running: it degrades and reports. No
response holds a password or a URL.

This module is the counterparty's own: it imports nothing from desk, gate or servicekit (check
T-A2A-02), so its build identity and health report are written here rather than shared.
"""

from __future__ import annotations

import asyncio
import contextlib
import html
import os
import re
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse
from starlette.routing import Route

SERVICE = "counterparty"
EXPECTED_ROLE = "vendor_rw"
UNKNOWN = "unknown"
PROBE_TIMEOUT_SECONDS = 2.0
CONNECT_TIMEOUT_SECONDS = 2
PASSWORD_MIN_LENGTH = 12
DEFAULT_DATABASE = "countersign"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 5432
DIGEST_PREFIX_LENGTH = 12
IDENTITY_FIELDS = ("service", "build_id", "commit", "revision", "process_started_at", "image_digest_prefix")
_LABEL = re.compile(r"[A-Za-z0-9._:+-]{1,80}", re.ASCII)
_DIGEST = re.compile(r"sha256:([0-9a-f]{64})", re.ASCII)
_COMMIT = re.compile(r"[0-9a-f]{40}", re.ASCII)
_PRINTABLE = re.compile(r"[\x21-\x7e]+", re.ASCII)


def _label(value: str) -> str:
    """A label that is safe to show: short printable ASCII without spaces; anything else is unknown."""
    value = value.strip()
    return value if _LABEL.fullmatch(value) else UNKNOWN


@dataclass(frozen=True)
class BuildIdentity:
    """The identity of the build and of the process that serves a response."""

    build_id: str
    commit: str
    revision: str
    image_digest_prefix: str
    process_started_at: str

    @classmethod
    def from_env(cls, env: Mapping[str, str], started_at: datetime) -> BuildIdentity:
        digest = _DIGEST.fullmatch(env.get("A4_IMAGE_DIGEST", "").strip())
        commit = env.get("A4_BUILD_COMMIT", "").strip().lower()
        return cls(
            build_id=_label(env.get("A4_BUILD_ID", "")),
            commit=commit if _COMMIT.fullmatch(commit) else UNKNOWN,
            revision=_label(env.get("K_REVISION", "") or env.get("A4_REVISION", "")),
            image_digest_prefix=digest.group(1)[:DIGEST_PREFIX_LENGTH] if digest else UNKNOWN,
            process_started_at=started_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
        )

    def as_dict(self) -> dict[str, str]:
        return {
            "service": SERVICE,
            "build_id": self.build_id,
            "commit": self.commit,
            "revision": self.revision,
            "process_started_at": self.process_started_at,
            "image_digest_prefix": self.image_digest_prefix,
        }


@dataclass(frozen=True)
class Status:
    """A dependency's state, "ok" or "degraded", with the reason of a degraded one."""

    state: str
    reason: str | None = None

    def as_dict(self) -> dict[str, str | None]:
        return {"state": self.state, "reason": self.reason}


OK = Status("ok")


def degraded(reason: str) -> Status:
    return Status("degraded", reason)


@dataclass(frozen=True)
class DatabaseSettings:
    """How to reach the database as the counterparty's role; the password is never shown."""

    user: str
    password: str = field(repr=False)
    name: str
    host: str
    port: int


def read_settings(env: Mapping[str, str]) -> tuple[DatabaseSettings, Status, list[str]]:
    """The database settings, the state of the password secret and the configuration problems (names only)."""
    problems: list[str] = []
    user = env.get("A4_DB_USER", "").strip()
    if not user:
        problems.append("A4_DB_USER is absent")
    elif user != EXPECTED_ROLE:
        problems.append(f"A4_DB_USER is not {EXPECTED_ROLE}")
    password = env.get("A4_DB_PASSWORD", "")
    if not password:
        secret = degraded("absent: A4_DB_PASSWORD is not set")
    elif len(password) < PASSWORD_MIN_LENGTH or not _PRINTABLE.fullmatch(password):
        secret = degraded(f"malformed: A4_DB_PASSWORD is not {PASSWORD_MIN_LENGTH} or more printable characters")
    else:
        secret = OK
    instance = env.get("A4_DB_INSTANCE", "").strip()
    host = f"/cloudsql/{instance}" if instance else (env.get("A4_DB_HOST", "").strip() or DEFAULT_HOST)
    port = DEFAULT_PORT
    raw_port = env.get("A4_DB_PORT", "").strip()
    if raw_port and not instance:
        if raw_port.isdigit() and 0 < int(raw_port) < 65536:
            port = int(raw_port)
        else:
            problems.append("A4_DB_PORT is not a port number")
    name = env.get("A4_DB_NAME", "").strip() or DEFAULT_DATABASE
    return DatabaseSettings(user, password, name, host, port), secret, problems


DatabaseProbe = Callable[[DatabaseSettings], Awaitable[Status]]
# The table privileges of vendor_rw that the ingress limits of the vendor endpoints read through (check T-SAFE-19):
# the database probe names each one that is revoked or gone.
GUARDRAIL_TABLES: tuple[tuple[str, str], ...] = (
    ("telemetry.vendor_ingress_requests", "INSERT"),
    ("telemetry.vendor_ingress_requests", "SELECT"),
)


async def probe_database(settings: DatabaseSettings) -> Status:
    """Connect as the configured role and run SELECT 1; a failure is a degraded status, never raised."""
    if not settings.user:
        return degraded("no role to log in as: A4_DB_USER is absent")
    if not settings.password:
        return degraded("no password to log in with: A4_DB_PASSWORD is absent")
    try:
        import psycopg
    except ImportError:
        return degraded("the database driver is not installed")

    def attempt() -> Status:
        try:
            with psycopg.connect(
                host=settings.host,
                port=settings.port,
                dbname=settings.name,
                user=settings.user,
                password=settings.password,
                connect_timeout=CONNECT_TIMEOUT_SECONDS,
                application_name=f"csci599-a4-{SERVICE}",
            ) as conn:
                conn.execute("SELECT 1")
                held = conn.execute(
                    "SELECT r.table_name, r.privilege, CASE WHEN to_regclass(r.table_name) IS NULL THEN false"
                    " ELSE has_table_privilege(r.table_name, r.privilege) END"
                    " FROM unnest(%s::text[], %s::text[]) AS r(table_name, privilege)",
                    [[table for table, _ in GUARDRAIL_TABLES], [privilege for _, privilege in GUARDRAIL_TABLES]],
                ).fetchall()
        except psycopg.Error as error:
            state = error.sqlstate
            if state and state.startswith("28"):
                return degraded(f"login refused (SQLSTATE {state})")
            return degraded("connection failed" + (f" (SQLSTATE {state})" if state else ""))
        missing = [f"{row[0]} {row[1]}" for row in held if not row[2]]
        if missing:
            return degraded("a guardrail dependency is not usable: " + ", ".join(missing))
        return OK

    return await asyncio.to_thread(attempt)


async def run_probe(probe: Callable[[], Awaitable[Status]], timeout: float) -> Status:
    """The probe's status under a timeout; a hung probe degrades like a refused one."""
    try:
        return await asyncio.wait_for(probe(), timeout=timeout)
    except TimeoutError:
        return degraded(f"no answer within {timeout:g} s")
    except ConnectionRefusedError:
        return degraded("connection refused")
    except Exception as error:  # a probe never raises past this point
        return degraded(f"probe failed: {type(error).__name__}")


def status_page(identity: BuildIdentity) -> str:
    """The HTML of the status page: the build identity, each value escaped and marked by its field."""
    rows = "\n".join(
        f'      <dt>{name}</dt><dd data-field="{name}">{html.escape(value)}</dd>'
        for name, value in identity.as_dict().items()
    )
    return (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "  <head>\n"
        '    <meta charset="utf-8">\n'
        "    <title>Countersign counterparty status</title>\n"
        "  </head>\n"
        "  <body>\n"
        "    <h1>Countersign counterparty</h1>\n"
        "    <p>The build and the process that serve this page.</p>\n"
        "    <dl>\n"
        f"{rows}\n"
        "    </dl>\n"
        '    <p>Dependencies: <a href="/health">/health</a></p>\n'
        "  </body>\n"
        "</html>\n"
    )


def vendor_link(
    environment: Mapping[str, str],
    settings: DatabaseSettings,
    secret: Status,
    identity: BuildIdentity,
    overrides: Mapping[str, Any],
) -> tuple[Any, Any, Status]:
    """The A2A link of the vendor agents (counterparty.link), its engine and its health; it degrades, never fails.

    The engine opens no connection here. Without a usable database password the link serves no task;
    without a2a-sdk installed it is absent and the health endpoint says so.
    """
    try:
        from .database import make_engine
        from .link import build_vendor_link
    except ImportError as error:
        return None, None, degraded(f"the A2A link is not available: {type(error).__name__}")
    engine = overrides.get("engine")
    if engine is None and secret.state == OK.state and settings.user == EXPECTED_ROLE:
        engine = make_engine(settings.user, settings.password, settings.name, settings.host, settings.port)
    keyword = {
        name: overrides[name]
        for name in ("events", "voice", "frame_sink", "task_store", "counter")
        if name in overrides
    }
    link = build_vendor_link(environment, engine, identity.build_id, **keyword)
    return link, engine, Status(**link.health())


def create_app(
    env: Mapping[str, str] | None = None,
    *,
    database_probe: DatabaseProbe | None = None,
    probe_timeout: float = PROBE_TIMEOUT_SECONDS,
    started_at: datetime | None = None,
    link_overrides: Mapping[str, Any] | None = None,
) -> Starlette:
    """The counterparty application; env defaults to the process environment, read once at start.

    link_overrides replaces parts of the A2A link in tests (engine, events, voice, frame_sink, task_store, and the
    ingress counter), each a labelled test double or a test database.
    """
    environment = dict(os.environ if env is None else env)
    identity = BuildIdentity.from_env(environment, started_at or datetime.now(UTC))
    settings, secret, problems = read_settings(environment)
    probe = database_probe or probe_database
    link, engine, _ = vendor_link(environment, settings, secret, identity, link_overrides or {})

    async def health(request: Request) -> JSONResponse:
        del request
        if secret.state != OK.state:
            # The database needs the password: its reason names the broken dependency instead of a login error.
            database = degraded(f"no login attempted: secret:database is {secret.reason}")
        else:
            database = await run_probe(lambda: probe(settings), probe_timeout)
        link_status = Status(**link.health()) if link is not None else degraded("the A2A link is not available")
        if secret.state != OK.state and link_status.state != OK.state:
            # The link has no database because the password is broken: its reason names that cause (ADR 0168).
            link_status = degraded(f"secret:database is {secret.reason}: {link_status.reason}")
        dependencies = {"database": database, "secret:database": secret, "a2a_link": link_status}
        healthy = all(status.state == OK.state for status in dependencies.values()) and not problems
        body: dict[str, Any] = {
            **identity.as_dict(),
            "status": "ok" if healthy else "degraded",
            "database_role": settings.user or None,
            "dependencies": {name: status.as_dict() for name, status in dependencies.items()},
            "configuration_problems": list(problems),
        }
        return JSONResponse(body, status_code=200)

    async def live(request: Request) -> JSONResponse:
        del request
        return JSONResponse({**identity.as_dict(), "status": "alive"}, status_code=200)

    async def status(request: Request) -> HTMLResponse:
        del request
        return HTMLResponse(status_page(identity), status_code=200)

    @contextlib.asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        del app
        try:
            yield
        finally:
            if link is not None:
                await link.close()
            if engine is not None and not (link_overrides or {}).get("engine"):
                await engine.dispose()

    return Starlette(
        routes=[
            Route("/health", health, methods=["GET"]),
            Route("/health/live", live, methods=["GET"]),
            Route("/status", status, methods=["GET"]),
            *(link.routes if link is not None else []),
        ],
        middleware=list(link.middleware) if link is not None else [],
        lifespan=lifespan,
    )
