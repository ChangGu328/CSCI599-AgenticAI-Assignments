"""The project name and the host ports of one local Docker Compose stack, read from the environment (ADR 0081).

Sessions that work in parallel each run a stack of their own. Two stacks under one Compose project would share
containers and volumes, and `docker compose down -v` in one would remove the other's database, so each stack can
name its project and move its published ports:

    A4_COMPOSE_PROJECT          the Compose project (default csci599-a4)
    A4_DESK_HOST_PORT           desk on 127.0.0.1 (default 8080)
    A4_GATE_HOST_PORT           gate on 127.0.0.1 (default 8081)
    A4_COUNTERPARTY_HOST_PORT   counterparty on 127.0.0.1 (default 8082)
    A4_EVAL_DB_HOST_PORT        the database of the evaluation override on 127.0.0.1 (default 55434)

The defaults are the values of M3, so a run that sets none of them behaves as before. compose.yaml and
compose.eval.yaml read the port variables by interpolation; the runners read them here. A value that is not a
valid name or port is refused, never replaced by the default, so that a typing error cannot silently point a run
at another session's stack.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

DEFAULT_PROJECT = "csci599-a4"
PORT_VARIABLES: dict[str, int] = {
    "A4_DESK_HOST_PORT": 8080,
    "A4_GATE_HOST_PORT": 8081,
    "A4_COUNTERPARTY_HOST_PORT": 8082,
    "A4_EVAL_DB_HOST_PORT": 55434,
}
_PROJECT = re.compile(r"[a-z0-9][a-z0-9_-]{0,62}", re.ASCII)


class StackSettingError(ValueError):
    """A stack variable holds a value that is not a valid project name or port."""


def project(env: Mapping[str, str]) -> str:
    """The Compose project of the stack: lower-case letters, digits, dash and underscore, as Compose requires."""
    value = env.get("A4_COMPOSE_PROJECT", "") or DEFAULT_PROJECT
    if not _PROJECT.fullmatch(value):
        raise StackSettingError("A4_COMPOSE_PROJECT must be lower-case letters, digits, '-' or '_' (1 to 63)")
    return value


def port(env: Mapping[str, str], variable: str) -> int:
    """The host port that a port variable names, or its default."""
    default = PORT_VARIABLES[variable]
    raw = env.get(variable, "")
    if not raw:
        return default
    if not raw.isdigit() or not 1024 <= int(raw) <= 65535:
        raise StackSettingError(f"{variable} must be a port number from 1024 to 65535")
    return int(raw)


def desk_url(env: Mapping[str, str]) -> str:
    return f"http://127.0.0.1:{port(env, 'A4_DESK_HOST_PORT')}"


def gate_url(env: Mapping[str, str]) -> str:
    return f"http://127.0.0.1:{port(env, 'A4_GATE_HOST_PORT')}"


def counterparty_url(env: Mapping[str, str]) -> str:
    return f"http://127.0.0.1:{port(env, 'A4_COUNTERPARTY_HOST_PORT')}"


def eval_db_port(env: Mapping[str, str]) -> int:
    return port(env, "A4_EVAL_DB_HOST_PORT")


def container(env: Mapping[str, str], service: str) -> str:
    """The name Compose gives the first container of a service of this stack."""
    return f"{project(env)}-{service}-1"
