"""Configuration of the services and jobs, read from the environment that the deploy sets.

A missing or malformed value never stops a service: it starts, reports the problem on its health
endpoint and answers what it still can (degrade and report, owner priority 4). Passwords stay out of
repr.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field

from . import names

ROLES = ("desk", "gate")
# desk runs the LangGraph checkpointer, whose tables sit in the checkpoint schema; gate's own
# queries name their schemas, and its A2A task store reads the vendor schema.
SEARCH_PATH_BY_ROLE = {"desk": "checkpoint", "gate": "public"}
TASK_STORE_SEARCH_PATH = "vendor"


@dataclass(frozen=True)
class DatabaseSettings:
    user: str
    password: str = field(repr=False)
    host: str = "127.0.0.1"  # a socket directory such as /cloudsql/<connection name>, or a TCP host
    port: int = 5432
    name: str = names.DATABASE
    search_path: str = "public"
    pool_max: int = 3
    task_store_pool: int = 0

    @property
    def uses_socket(self) -> bool:
        return self.host.startswith("/")

    @property
    def per_instance_ceiling(self) -> int:
        """The most connections one instance opens: its psycopg pool and its task store pool."""
        return self.pool_max + self.task_store_pool


def _integer(env: Mapping[str, str], key: str, default: int, problems: list[str]) -> int:
    raw = env.get(key, "")
    if not raw:
        return default
    if not raw.isdigit():
        problems.append(f"{key} is not a non-negative integer; using {default}")
        return default
    return int(raw)


def database_from_env(
    env: Mapping[str, str],
    problems: list[str],
    *,
    password_key: str = "SPIKE_DB_PASSWORD",
    search_path: str = "public",
) -> DatabaseSettings | None:
    """The database settings, or None (with a problem noted) when the user or password is missing."""
    user = env.get("SPIKE_DB_USER", "")
    password = env.get(password_key, "")
    if not user or not password:
        problems.append(f"the database is not configured: SPIKE_DB_USER or {password_key} is missing")
        return None
    instance = env.get("SPIKE_DB_INSTANCE", "")
    return DatabaseSettings(
        user=user,
        password=password,
        host=names.socket_directory(instance) if instance else env.get("SPIKE_DB_HOST", "127.0.0.1"),
        port=_integer(env, "SPIKE_DB_PORT", 5432, problems),
        name=env.get("SPIKE_DB_NAME", names.DATABASE),
        search_path=search_path,
        pool_max=max(1, _integer(env, "SPIKE_POOL_MAX", 3, problems)),
        task_store_pool=_integer(env, "SPIKE_TASK_STORE_POOL", 0, problems),
    )


@dataclass(frozen=True)
class ServiceSettings:
    role: str
    service: str
    revision: str
    database: DatabaseSettings | None
    problems: tuple[str, ...] = ()

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> ServiceSettings:
        source = os.environ if env is None else env
        problems: list[str] = []
        role = source.get("SPIKE_ROLE", "")
        if role not in ROLES:
            problems.append(f"SPIKE_ROLE must be one of: {', '.join(ROLES)}")
            role = ""  # served as "unknown": the health endpoint only
        database = database_from_env(source, problems, search_path=SEARCH_PATH_BY_ROLE.get(role, "public"))
        return cls(
            role=role,
            service=source.get("K_SERVICE", f"local-{role or 'unknown'}"),
            revision=source.get("K_REVISION", "local"),
            database=database,
            problems=tuple(problems),
        )


def is_service_url(url: str, service: str) -> bool:
    """Whether the URL is a Cloud Run URL of the named spike service (either URL form Cloud Run uses)."""
    pattern = rf"https://{re.escape(service)}-[a-z0-9-]+(?:\.[a-z0-9-]+)*\.run\.app/?"
    return re.fullmatch(pattern, url) is not None
