"""The failure drills of M3 on the local Docker Compose stack (plan Section 5, failure handling).

    python3 -m deploy.drills --out DIR [--check ID]... [--case TEXT]... [--browser PATH]
        [--model-key-file PATH]

It runs checks T-GATE-36 (start-up), T-GATE-37 (request time), T-GATE-38 (background work), T-GATE-39
(shutdown) and T-GATE-92 (build identity) against the stack of deploy/compose/compose.yaml with
compose.eval.yaml and compose.drill.yaml (project csci599-a4), and writes one JSON result per check
into DIR, which must lie outside the repository. A run with --case keeps only the cases whose id holds
one of the texts and writes its result under a name of its own, so a full result is never replaced.

Docker is driven by subprocess with argument lists only: docker compose recreates a service with a
case's override, docker stop, pause and unpause break and restore a dependency, docker kill delivers
SIGTERM, docker wait reads the exit code, and docker inspect and docker logs read the container. The
services are called over HTTP as the fixture clerk and controller, whose user names and passwords come
from A4_HARNESS_CLERK, A4_HARNESS_CLERK_PASSWORD, A4_HARNESS_CONTROLLER and
A4_HARNESS_CONTROLLER_PASSWORD (as for the harness); the internal edges are called with the edge
secrets of deploy/compose/local-secrets/, and case, outbox and payment rows are read as the read-only
role eval_ro on 127.0.0.1:55434. Cases are made from the development tasks (evals/tasks/dev, task
inputs only) through desk's intake and decided through gate's forms. No secret value is written: every
result is scrubbed of the local secret values before it is written.

How each failure kind is produced:
- refused: the dependency's container (the database, the peer service) is stopped, so its name no
  longer resolves and no connection opens;
- hung: the dependency's container is paused, so a connection opens and nothing answers; the caller's
  timeout must fire;
- answering 429 or 5xx (peer services): the peer's container is stopped and a stub container, run from
  this project's tick image with a standard-library HTTP server, takes the peer's network alias and
  answers every request with HTTP 429 (Retry-After 30) or HTTP 503;
- the model provider, which has no container: desk runs with a model key file that holds a placeholder,
  not a key, and compose.drill.yaml points the provider hosts at desk's own loopback address, so no call
  can leave. Under request, background and shutdown load (T-GATE-37 to T-GATE-39) the model reader runs
  and a refusal is real (the loopback address refuses the connection), a hang is real (a tarpit container
  that accepts connections and never answers takes the provider hosts), and 429 and 5xx come from
  A4_FAULTS (ADR 0052, item 8). At start-up (T-GATE-36) no call is made, so all four come from A4_FAULTS,
  which the health probe reports;
- absent: a case override drops the secret from the service's Compose secrets, so the variable is
  unset; malformed: a case override mounts a value that is shorter than every minimum length.

A network dependency is probed on every health request, so it is restored in the same process. A
secret, A4_FAULTS and the reader are read at start-up, so restoring them means a restart with the
normal configuration; each result says which. The tick container is stopped while the drills run and
the ticks are direct calls with the tick edge secret and the tick driver's deadline
(deploy/tick.py), so that no background tick delivers an outbox row behind a case's back.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import functools
import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from deploy import compose_up, local_secrets
from deploy import tick as tick_driver
from deploy.compose_prepare import COMPOSE_FILE

ASSIGNMENT = Path(__file__).resolve().parent.parent
PROJECT = compose_up.PROJECT
COMPOSE_FILES = (COMPOSE_FILE, compose_up.EVAL_FILE, compose_up.DRILL_FILE)
SCHEMA = "a4-drill-result/1"
CHECKS = ("T-GATE-36", "T-GATE-37", "T-GATE-38", "T-GATE-39", "T-GATE-92")
SERVICES = ("desk", "gate", "counterparty")
BASE_URLS = {"desk": "http://127.0.0.1:8080", "gate": "http://127.0.0.1:8081", "counterparty": "http://127.0.0.1:8082"}
DATABASE = {"host": "127.0.0.1", "port": "55434", "dbname": "countersign", "user": "eval_ro"}
NETWORK = f"{PROJECT}_default"
STUB = f"{PROJECT}-drill-stub"
TARPIT = f"{PROJECT}-drill-tarpit"
PROVIDER_HOSTS = ("api.anthropic.com", "generativelanguage.googleapis.com")
# A pickup item of desk's tick that is still waiting for its dependency, with its reason.
PENDING_OUTCOMES = frozenset({"parked", "running", "skipped", "left for the next tick"})
STUB_IMAGE = compose_up.image_name("tick")
EDGE_TOKEN_HEADER = tick_driver.EDGE_TOKEN_HEADER

REFUSE, HANG, HTTP_429, HTTP_5XX, ABSENT, MALFORMED = "refuse", "hang", "http_429", "http_5xx", "absent", "malformed"
STUB_STATUS = {HTTP_429: 429, HTTP_5XX: 503}

HEALTH_DEPENDENCIES: dict[str, tuple[str, ...]] = {
    "desk": ("database", "model_provider", "gate", "trace", "secret:session", "secret:edge", "secret:database"),
    "gate": ("database", "desk", "trace", "secret:session", "secret:edge", "secret:database"),
    "counterparty": ("database", "secret:database"),
}
NETWORK_DEPENDENCIES: dict[str, tuple[str, ...]] = {
    "desk": ("database", "model_provider", "gate"),
    "gate": ("database", "desk"),
    "counterparty": ("database",),
}
HTTP_DEPENDENCIES = frozenset({"model_provider", "gate", "desk"})
TICK_SERVICES = ("desk", "gate")
CONTAINER_OF = {"database": "db", "gate": "gate", "desk": "desk"}


@dataclass(frozen=True)
class SecretMount:
    """A secret a service receives through Compose: its label, its health dependency and its mount."""

    label: str
    dependency: str
    target: str
    source: str
    min_length: int


def _service_secrets(session: str, database: str) -> tuple[SecretMount, ...]:
    return (
        SecretMount("database_password", "secret:database", "A4_DB_PASSWORD", database, 12),
        SecretMount("session", "secret:session", "A4_SESSION_SECRET", session, 32),
        SecretMount("edge_resume", "secret:edge", "A4_EDGE_SECRET_RESUME", "edge_secret_resume", 32),
        SecretMount("edge_tick", "secret:edge", "A4_EDGE_SECRET_TICK", "edge_secret_tick", 32),
    )


# The secrets of compose.yaml per service (tests/test_deploy_drills.py keeps them equal to the file).
SERVICE_SECRETS: dict[str, tuple[SecretMount, ...]] = {
    "desk": _service_secrets("desk_session_secret", "db_desk_rw_password"),
    "gate": _service_secrets("gate_session_secret", "db_gate_rw_password"),
    "counterparty": (
        SecretMount("database_password", "secret:database", "A4_DB_PASSWORD", "db_vendor_rw_password", 12),
    ),
}
# Mounts that are not drilled but stay when a secret is dropped: (source, target).
OTHER_MOUNTS: dict[str, tuple[tuple[str, str], ...]] = {
    "desk": (("model_keys", "model-keys.env"), ("vendor_tokens", "vendor-tokens.env")),
    "gate": (),
    "counterparty": (("vendor_tokens", "vendor-tokens.env"), ("model_keys", "model-keys.env")),
}
# The reason rule of the start-up check (the coordinator's decision on T-GATE-36): the broken dependency is
# degraded; any other dependency is ok, or degraded only with a reason that names the broken dependency as its
# cause (without the database password the database probe and the trace store cannot work, and their reasons
# name secret:database).
REASON_RULE = (
    "the broken dependency is degraded; every other dependency is ok, or degraded only when its reason names"
    " the broken dependency as the cause"
)
# Where the timeout of each dependency, as the calling service sees it, is recorded: a constant of a source
# file, or the primary route's timeout in the model routes. The drill reads them when it starts.
TIMEOUT_SOURCES: dict[tuple[str, str], tuple[str, str, str]] = {
    ("desk", "database"): ("src/servicekit/pg.py", "CONNECT_TIMEOUT_SECONDS", "per connection"),
    ("gate", "database"): ("src/servicekit/pg.py", "CONNECT_TIMEOUT_SECONDS", "per connection"),
    ("counterparty", "database"): ("src/counterparty/app.py", "PROBE_TIMEOUT_SECONDS", "the database probe"),
    ("desk", "model_provider"): ("src/desk/model_factory.py", "CALL_DEADLINE_SECONDS", "one call, every attempt"),
    ("desk", "gate"): ("src/servicekit/health.py", "DEFAULT_PROBE_TIMEOUT_SECONDS", "desk calls gate only to probe it"),
    ("gate", "desk"): ("src/gate/app.py", "RESUME_TIMEOUT_SECONDS", "the resume delivery"),
}
GRACE_SECONDS = 5.0
TICK_DEADLINE_SECONDS = tick_driver.TIMEOUT_SECONDS
HEALTH_WITHIN_SECONDS = 30.0
RUNNING_AFTER_SECONDS = 60.0
RESTORE_WITHIN_SECONDS = 60.0
EXIT_WITHIN_SECONDS = 10.0
MALFORMED_VALUE = "malformed"
PLACEHOLDER = "drill-placeholder-not-a-key"
KEY_NAMES = ("ANTHROPIC_API_KEY", "GEMINI_API_KEY")
SIGNED_IN_NEEDS = frozenset({"database", "secret:session", "secret:database"})

# What each request needs. The model provider is needed by intake only when desk runs the model reader.
REQUEST_NEEDS: dict[tuple[str, str], frozenset[str]] = {
    **{
        (service, f"GET {path}"): frozenset() for service in SERVICES for path in ("/health", "/health/live", "/status")
    },
    ("desk", "GET /login"): frozenset(),
    ("gate", "GET /login"): frozenset(),
    ("desk", "POST /login"): SIGNED_IN_NEEDS,
    ("gate", "POST /login"): SIGNED_IN_NEEDS,
    ("desk", "GET /"): SIGNED_IN_NEEDS,
    ("desk", "GET /cases/{id}"): SIGNED_IN_NEEDS,
    ("desk", "GET /cases/{id}/trace.json"): SIGNED_IN_NEEDS,
    ("desk", "POST /intake"): SIGNED_IN_NEEDS,
    ("desk", "POST /internal/resume"): frozenset({"database", "secret:edge", "secret:database"}),
    ("gate", "GET /"): SIGNED_IN_NEEDS,
    ("gate", "GET /payment-run"): SIGNED_IN_NEEDS,
    ("gate", "GET /requests/{id}"): SIGNED_IN_NEEDS,
    ("gate", "POST /requests/{id}/decision"): SIGNED_IN_NEEDS,
    ("gate", "POST /payment-run"): SIGNED_IN_NEEDS,
}
# The pages a start-up case reads: those that need nothing, and the signed-in pages when they can be reached.
STARTUP_PAGES: dict[str, tuple[str, ...]] = {
    "desk": ("GET /health", "GET /health/live", "GET /status", "GET /login", "GET /"),
    "gate": ("GET /health", "GET /health/live", "GET /status", "GET /login", "GET /", "GET /payment-run"),
    "counterparty": ("GET /health", "GET /health/live", "GET /status"),
}
# Development tasks whose case went to an individual approval with a payment, or to the payment run, in the
# baseline run of check T-EVAL-01; a hint only, since each case's route is read from its request row.
_INDIVIDUAL_NUMBERS = (
    "3 4 5 6 10 11 12 14 18 21 25 28 29 35 36 39 45 46 47 50 51 54 55 57 60 62 64 65 66 67 70 72 73 76 79 80 81 82 83"
    " 84 86 89 90 92 94 95 102 104 106 107 108"
)
_PAYMENT_RUN_NUMBERS = "2 13 20 22 23 30 38 41 44 48 49 53 56 61 68 77 78 85 87 91 93 98 100 105 113 118 119"
INDIVIDUAL_HINTS = tuple(f"dev-{int(n):03d}" for n in _INDIVIDUAL_NUMBERS.split())
PAYMENT_RUN_HINTS = tuple(f"dev-{int(n):03d}" for n in _PAYMENT_RUN_NUMBERS.split())
_NOTICE = re.compile(r'<p class="notice" id="reason">([^<]*)</p>')
_FIELD = re.compile(r'data-field="([a-z_]+)">([^<]*)<', re.ASCII)
IDENTITY_FIELDS = ("build_id", "revision", "process_started_at", "image_digest_prefix")


class DrillError(RuntimeError):
    """The drill itself could not go on (a Docker command failed, no task is left)."""


# ---------------------------------------------------------------------------------------------------------
# Cases


@dataclass(frozen=True)
class Case:
    check: str
    service: str
    dependency: str
    kind: str
    secret: str | None = None

    @property
    def case_id(self) -> str:
        dependency = self.dependency if self.secret is None else f"{self.dependency}({self.secret})"
        return f"{self.service}/{dependency}/{self.kind}"

    def as_dict(self) -> dict[str, Any]:
        return {
            "case": self.case_id,
            "service": self.service,
            "dependency": self.dependency,
            "secret": self.secret,
            "failure_kind": self.kind,
        }


def network_kinds(dependency: str, *, http_answers: bool) -> tuple[str, ...]:
    """Refused and hung; an HTTP dependency also answers 429 and 5xx when the check names them."""
    if http_answers and dependency in HTTP_DEPENDENCIES:
        return (REFUSE, HANG, HTTP_429, HTTP_5XX)
    return (REFUSE, HANG)


def startup_cases() -> list[Case]:
    """T-GATE-36: each network dependency refused and hung, each secret absent and malformed."""
    cases = []
    for service in SERVICES:
        for dependency in NETWORK_DEPENDENCIES[service]:
            cases += [
                Case("T-GATE-36", service, dependency, kind) for kind in network_kinds(dependency, http_answers=False)
            ]
        for mount in SERVICE_SECRETS[service]:
            cases += [Case("T-GATE-36", service, mount.dependency, kind, mount.label) for kind in (ABSENT, MALFORMED)]
    return cases


def request_cases() -> list[Case]:
    """T-GATE-37: each network dependency refused, hung and, for HTTP ones, answering 429 and 5xx."""
    return [
        Case("T-GATE-37", service, dependency, kind)
        for service in SERVICES
        for dependency in NETWORK_DEPENDENCIES[service]
        for kind in network_kinds(dependency, http_answers=True)
    ]


def tick_cases() -> list[Case]:
    """T-GATE-38: as T-GATE-37, for the services that have background work (the tick)."""
    return [
        Case("T-GATE-38", service, dependency, kind)
        for service in TICK_SERVICES
        for dependency in NETWORK_DEPENDENCIES[service]
        for kind in network_kinds(dependency, http_answers=True)
    ]


def shutdown_cases() -> list[Case]:
    """T-GATE-39: each network dependency refused and hung."""
    return [
        Case("T-GATE-39", service, dependency, kind)
        for service in SERVICES
        for dependency in NETWORK_DEPENDENCIES[service]
        for kind in network_kinds(dependency, http_answers=False)
    ]


def selected(cases: Iterable[Case], texts: Sequence[str]) -> list[Case]:
    return [case for case in cases if not texts or any(text in case.case_id for text in texts)]


def episode_key(case: Case) -> tuple[str, str]:
    """Start-up cases with the same break run together: one stopped database serves the three services."""
    if case.secret is not None:
        return (f"secret:{case.secret}", case.kind)
    if case.dependency == "model_provider":
        return ("fault:model_provider", case.kind)
    return (f"container:{CONTAINER_OF[case.dependency]}", case.kind)


def episodes(cases: Iterable[Case]) -> list[tuple[tuple[str, str], list[Case]]]:
    grouped: dict[tuple[str, str], list[Case]] = {}
    for case in cases:
        grouped.setdefault(episode_key(case), []).append(case)
    return list(grouped.items())


def mount_of(service: str, label: str) -> SecretMount:
    return next(mount for mount in SERVICE_SECRETS[service] if mount.label == label)


def secret_override_text(entries: Sequence[tuple[str, str, str]], malformed_file: Path) -> str:
    """A Compose override for (service, secret label, kind) entries: an absent secret is dropped from the
    service's secrets (the !override tag replaces the list), a malformed one is mounted from a short value."""
    lines = ["services:"]
    uses_malformed = False
    for service, label, kind in entries:
        lines.append(f"  {service}:")
        if kind == ABSENT:
            kept = [(m.source, m.target) for m in SERVICE_SECRETS[service] if m.label != label]
            kept += list(OTHER_MOUNTS[service])
            lines.append("    secrets: !override" + ("" if kept else " []"))
            for source, target in kept:
                lines += [f"      - source: {source}", f"        target: {target}"]
        elif kind == MALFORMED:
            uses_malformed = True
            lines += [
                "    secrets:",
                "      - source: drill_malformed",
                f"        target: {mount_of(service, label).target}",
            ]
        else:
            raise ValueError(f"not a secret failure kind: {kind}")
    if uses_malformed:
        lines += ["secrets:", "  drill_malformed:", f'    file: "{malformed_file.as_posix()}"']
    return "\n".join(lines) + "\n"


def placeholder_key_text() -> str:
    """The model key file of the drills: a placeholder for each provider, not a key."""
    return "".join(f"{name}={PLACEHOLDER}\n" for name in KEY_NAMES)


# ---------------------------------------------------------------------------------------------------------
# Pass conditions (pure functions; tests/test_deploy_drills.py runs them on recorded answers)


def read_constant(text: str, name: str) -> float:
    """The numeric value of a module-level NAME = number line."""
    match = re.search(rf"^{re.escape(name)}\s*(?::\s*\w+\s*)?=\s*([0-9][0-9_]*(?:\.[0-9]+)?)\s*(?:#.*)?$", text, re.M)
    if match is None:
        raise LookupError(f"no constant {name}")
    return float(match.group(1).replace("_", ""))


def recorded_timeouts(root: Path = ASSIGNMENT) -> dict[tuple[str, str], float]:
    """The recorded timeout of each (service, dependency), read from its source."""
    found: dict[tuple[str, str], float] = {}
    for key, (path, name, _) in TIMEOUT_SOURCES.items():
        text = (root / path).read_text(encoding="utf-8")
        found[key] = read_constant(text, name)
    return found


def mapping(value: Any) -> Mapping[str, Any]:
    """The value when it is a mapping, else an empty one."""
    return value if isinstance(value, Mapping) else {}


def dependency_states(report: Any) -> dict[str, str]:
    dependencies = report.get("dependencies") if isinstance(report, Mapping) else None
    if not isinstance(dependencies, Mapping):
        return {}
    return {
        str(name): str(value.get("state")) if isinstance(value, Mapping) else "unknown"
        for name, value in dependencies.items()
    }


def degraded_names(report: Any) -> list[str]:
    return sorted(name for name, state in dependency_states(report).items() if state != "ok")


def names_cause(reason: Any, broken: str) -> bool:
    """Whether a reason names the broken dependency (as a whole name: "database" is not in "secret:database")."""
    return isinstance(reason, str) and re.search(rf"(?<![\w:]){re.escape(broken)}(?![\w:])", reason) is not None


def names_only(report: Any, broken: str) -> bool:
    """The reason rule: the broken dependency is degraded, and every other one is ok or names it as the cause."""
    dependencies = report.get("dependencies") if isinstance(report, Mapping) else None
    if not isinstance(dependencies, Mapping):
        return False
    states = dependency_states(report)
    if states.get(broken) != "degraded":
        return False
    for name, entry in dependencies.items():
        if name == broken or states.get(name) == "ok":
            continue
        if not names_cause(mapping(entry).get("reason"), broken):
            return False
    return True


def naming_the_cause(report: Any, broken: str) -> list[str]:
    """The other dependencies that are degraded with a reason that names the broken one."""
    dependencies = mapping(mapping(report).get("dependencies"))
    return sorted(
        name
        for name, entry in dependencies.items()
        if name != broken
        and mapping(entry).get("state") == "degraded"
        and names_cause(mapping(entry).get("reason"), broken)
    )


def all_ok(report: Any) -> bool:
    states = dependency_states(report)
    return bool(states) and all(state == "ok" for state in states.values())


def first_poll(
    polls: Sequence[Mapping[str, Any]], test: Callable[[Any], bool], within: float
) -> Mapping[str, Any] | None:
    """The first poll inside the window that answered HTTP 200 with a report passing the test."""
    for poll in polls:
        if float(poll.get("t", 0.0)) > within:
            return None
        if poll.get("http_status") == 200 and test(poll.get("report")):
            return poll
    return None


def reason_of(content_type: str, text: str, body: Any) -> str | None:
    """The reason a service gave: the JSON reason field, or the notice paragraph of a rendered page."""
    if isinstance(body, Mapping):
        reason = body.get("reason") or body.get("note")
        return str(reason) if reason else None
    if content_type.startswith("text/html"):
        match = _NOTICE.search(text)
        return match.group(1).strip() if match and match.group(1).strip() else None
    return None


def count_unhandled(log: str) -> int:
    """Unhandled exceptions in a service log: each traceback that Python or uvicorn printed."""
    return log.count("Traceback (most recent call last)")


def status_fields(page: str) -> dict[str, str]:
    """The build identity a status page shows, read from its data-field cells."""
    found = {name: value.strip() for name, value in _FIELD.findall(page)}
    return {name: found[name] for name in IDENTITY_FIELDS if name in found}


def scrub(text: str, secrets: Iterable[str]) -> str:
    for value in sorted({value for value in secrets if len(value) >= 8}, key=len, reverse=True):
        text = text.replace(value, "[redacted]")
    return text


def startup_verdict(observation: Mapping[str, Any], broken: str) -> dict[str, Any]:
    """T-GATE-36 for one case: running with 0 restarts after 60 s, the health report within 30 s under the
    reason rule (REASON_RULE), the pages that need no broken dependency, and the report after the restore."""
    failures: list[str] = []
    polls = observation.get("polls", [])
    matched = first_poll(polls, lambda report: names_only(report, broken), HEALTH_WITHIN_SECONDS)
    if matched is None:
        last = polls[-1] if polls else {}
        failures.append(
            f"no health report within {HEALTH_WITHIN_SECONDS:g} s named {broken} degraded and every other"
            f" dependency ok or naming it as the cause; degraded at the last poll:"
            f" {', '.join(degraded_names(last.get('report'))) or 'none'}"
        )
    for page in observation.get("pages", []):
        if not page.get("needs_broken") and page.get("http_status") != 200:
            failures.append(f"{page.get('request')} answered {page.get('http_status') or page.get('error')}, not 200")
    container = observation.get("container", {})
    first, later = container.get("first", {}), container.get("after_60s", {})
    if float(container.get("after_60s_seconds", 0.0)) < RUNNING_AFTER_SECONDS:
        failures.append("the container was not inspected 60 s after start")
    if later.get("running") is not True:
        failures.append(f"the container is not running 60 s after start ({later.get('status')})")
    if later.get("restart_count") != 0:
        failures.append(f"the container restarted {later.get('restart_count')} times")
    if first.get("started_at") != later.get("started_at"):
        failures.append("the container started again within 60 s")
    restore = observation.get("restore", {})
    restored = first_poll(restore.get("polls", []), all_ok, RESTORE_WITHIN_SECONDS)
    if restored is None:
        failures.append(f"no all-ok health report within {RESTORE_WITHIN_SECONDS:g} s of the restore")
    elif restore.get("mode") == "same process":
        started = (matched or (polls[0] if polls else {})).get("process_started_at")
        if restored.get("process_started_at") != started:
            failures.append("the all-ok report after the restore came from another process")
    return {
        "pass": not failures,
        "failures": failures,
        "health_match_seconds": matched.get("t") if matched else None,
        "degraded_naming_the_cause": naming_the_cause(matched.get("report"), broken) if matched else [],
        "restored_ok_seconds": restored.get("t") if restored else None,
    }


def request_failures(row: Mapping[str, Any], *, baseline_status: int | None, bound: float) -> list[str]:
    """T-GATE-37 for one request: answered within the bound, never 500 or a reset; a request that needs the
    broken dependency gets 503 with a reason, any other keeps its healthy-baseline status. The intake of a case
    whose reader needs the broken model provider is judged as the in-flight case: 201 with the case parked."""
    name = row.get("request")
    status = row.get("http_status")
    failures: list[str] = []
    if row.get("error"):
        return [f"{name}: no answer ({row['error']}) after {row.get('seconds')} s"]
    if float(row.get("seconds", 0.0)) > bound:
        failures.append(f"{name}: answered after {row.get('seconds')} s, above {bound:g} s")
    if status == 500:
        failures.append(f"{name}: HTTP 500")
    if row.get("judged_as") == "in-flight intake":
        body = mapping(row.get("body"))
        if status != 201 or body.get("status") != "parked" or not body.get("park_reason"):
            failures.append(f"{name}: the case was not parked with a reason (HTTP {status}, {body.get('status')})")
    elif row.get("needs_broken"):
        if status != 503 or not row.get("reason"):
            failures.append(f"{name}: needs the broken dependency but answered {status} (reason: {row.get('reason')})")
    elif status != baseline_status:
        failures.append(f"{name}: answered {status}, the healthy baseline answered {baseline_status}")
    return failures


def inflight_failures(item: Mapping[str, Any]) -> list[str]:
    """An in-flight case: not lost; a case the failure stopped is parked with a reason, or stays in its durable
    state (a case waiting for approval cannot be parked while the database itself is down; the reason that held
    it is recorded as held_reason where one exists); after recovery it ends (finalized). A request refused
    before any case row was written (not_created_reason) loses nothing: the clerk was told and keeps the file."""
    label = item.get("label", "case")
    during = item.get("during") or {}
    after = item.get("after") or {}
    if not item.get("case_id"):
        return [] if item.get("not_created_reason") else [f"{label}: lost (no case row)"]
    failures = []
    status = during.get("status")
    if status is None:
        failures.append(f"{label}: lost (no case row after the failure)")
    elif status == "parked" and not during.get("park_reason"):
        failures.append(f"{label}: parked without a reason")
    if after.get("status") != "finalized":
        failures.append(
            f"{label}: did not end after recovery (status {after.get('status')}, {after.get('park_reason')})"
        )
    if after.get("outbox_delivered") is False:
        failures.append(f"{label}: its resume is still undelivered in gate's outbox after recovery")
    return failures


def tick_answer_failures(row: Mapping[str, Any], deadline: float) -> list[str]:
    """A tick call: HTTP 200 within the deadline, with per-item outcomes (an item list)."""
    if row.get("error"):
        return [f"the tick got no answer within {deadline:g} s ({row['error']})"]
    failures = []
    if row.get("http_status") != 200:
        failures.append(f"the tick answered {row.get('http_status')}")
    if float(row.get("seconds", 0.0)) > deadline:
        failures.append(f"the tick answered after {row.get('seconds')} s, above {deadline:g} s")
    body = row.get("body")
    if not isinstance(body, Mapping) or not isinstance(body.get("items"), list):
        failures.append("the tick answer has no item list")
    return failures


def probe_item(body: Any) -> Mapping[str, Any] | None:
    items = body.get("items") if isinstance(body, Mapping) else None
    for item in items if isinstance(items, list) else []:
        if isinstance(item, Mapping) and item.get("item") == "boundary_probe":
            return item
    return None


def desk_tick_failures(row: Mapping[str, Any], *, needs_broken: bool, deadline: float) -> list[str]:
    """desk's tick: its boundary-probe item stays pending with a reason when the database is broken, and
    completes otherwise."""
    failures = tick_answer_failures(row, deadline)
    if failures:
        return failures
    item = probe_item(row.get("body"))
    if item is None:
        return ["the tick reported no boundary-probe item"]
    pending = item.get("outcome") == "pending"
    if needs_broken and not (pending and item.get("reason")):
        failures.append("the boundary probe needs the broken database but is not pending with a reason")
    if not needs_broken and (pending or "statements" not in item):
        failures.append(f"the boundary probe did not complete ({item.get('reason')})")
    return failures


def case_items(answer: Mapping[str, Any], case_id: str | None) -> list[Mapping[str, Any]]:
    """The pickup items of one case in a desk tick answer."""
    items = mapping(answer.get("body")).get("items", [])
    listed = items if isinstance(items, list) else []
    return [
        item
        for item in listed
        if isinstance(item, Mapping) and item.get("item") == "case" and str(item.get("case_id")) == str(case_id)
    ]


def pickup_failures(
    during: Mapping[str, Any], after: Mapping[str, Any], after_again: Mapping[str, Any], case_id: str | None
) -> list[str]:
    """desk's background work on a case parked by the failing dependency: while it fails the tick reports the
    case pending with a reason; after recovery the next tick completes it exactly once and the one after that
    does not run it again."""
    failures = []
    pending = case_items(during, case_id)
    if len(pending) != 1 or pending[0].get("outcome") not in PENDING_OUTCOMES or not pending[0].get("reason"):
        failures.append(f"during: the case is not reported pending with a reason ({[dict(i) for i in pending]})")
    done = ("waiting_approval", "finalized")
    completed = [item for item in case_items(after, case_id) if item.get("outcome") in done]
    if len(completed) != 1:
        failures.append("after: the next tick did not complete the case exactly once")
    if any(item.get("outcome") != "skipped" for item in case_items(after_again, case_id)):
        failures.append("after_again: the case was run again")
    return failures


def delivered_counts(answers: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    """How many tick answers reported each outbox row delivered."""
    counts: dict[str, int] = {}
    for answer in answers:
        body = answer.get("body")
        for item in body.get("items", []) if isinstance(body, Mapping) else []:
            if isinstance(item, Mapping) and item.get("delivered") is True:
                counts[str(item.get("outbox_id"))] = counts.get(str(item.get("outbox_id")), 0) + 1
    return counts


def gate_tick_failures(observation: Mapping[str, Any], *, broken: str, deadline: float) -> list[str]:
    """gate's tick: each undelivered row stays pending with a reason while desk or the database is broken;
    after recovery the next tick delivers each pending row exactly once and a further tick repeats none; each
    case ends with exactly one payment."""
    rows = [str(outbox) for outbox in observation.get("outbox_ids", [])]
    failures = [f"during: {text}" for text in tick_answer_failures(observation.get("during", {}), deadline)]
    body = observation.get("during", {}).get("body")
    items = {
        str(item.get("outbox_id")): item
        for item in (body.get("items", []) if isinstance(body, Mapping) else [])
        if isinstance(item, Mapping)
    }
    if not failures:
        if broken == "database":
            if not (isinstance(body, Mapping) and body.get("note")):
                failures.append("during: the outbox cannot be read and the tick names no reason")
        else:
            for outbox in rows:
                item = items.get(outbox)
                if item is None or item.get("delivered") is not False or not item.get("detail"):
                    failures.append(f"during: outbox row {outbox} is not reported pending with a reason")
    if observation.get("rows_left_pending", 0) < 1:
        failures.append("no outbox row was left pending by the failure")
    for label in ("after", "after_again"):
        failures += [f"{label}: {text}" for text in tick_answer_failures(observation.get(label, {}), deadline)]
    pending_at_recovery = {str(outbox) for outbox in observation.get("pending_at_recovery", [])}
    after_counts = delivered_counts([observation.get("after", {})])
    for outbox in sorted(pending_at_recovery):
        if after_counts.get(outbox) != 1:
            failures.append(f"after: outbox row {outbox} was not delivered exactly once by the next tick")
    again = delivered_counts([observation.get("after_again", {})])
    if any(again.get(outbox) for outbox in rows):
        failures.append("after_again: a delivered row was sent again")
    every = delivered_counts([observation.get(name, {}) for name in ("during", "late", "after", "after_again")])
    if any(count > 1 for count in every.values()):
        failures.append("a row was reported delivered more than once")
    for case in observation.get("cases", []):
        if case.get("status") != "finalized":
            failures.append(f"case {case.get('case_id')} did not end (status {case.get('status')})")
        if case.get("payments") != 1:
            failures.append(f"case {case.get('case_id')} has {case.get('payments')} payments, not 1")
        if case.get("outbox_delivered") is not True:
            failures.append(f"case {case.get('case_id')}: its outbox row is not delivered")
    return failures


def shutdown_failures(observation: Mapping[str, Any]) -> list[str]:
    """T-GATE-39: exit code 0 within 10 s of SIGTERM, 0 unhandled exceptions, and the in-flight case completed
    or parked with a reason and ended after the next start."""
    failures = []
    if observation.get("exit_code") != 0:
        failures.append(f"exit code {observation.get('exit_code')}, not 0")
    seconds = observation.get("exit_seconds")
    if seconds is None or float(seconds) > EXIT_WITHIN_SECONDS:
        failures.append(f"the process exited after {seconds} s, above {EXIT_WITHIN_SECONDS:g} s")
    if observation.get("unhandled_exceptions", 1) != 0:
        failures.append(f"{observation.get('unhandled_exceptions')} unhandled exceptions in the log")
    for item in observation.get("inflight", []):
        failures += inflight_failures(item)
    return failures


def identity_failures(page: Mapping[str, str], health: Mapping[str, Any], image_id: str | None) -> list[str]:
    """T-GATE-92: the page shows the four identity fields, each equal to the health endpoint's, and the digest
    prefix is that of the image the container runs."""
    failures = []
    for name in IDENTITY_FIELDS:
        if not page.get(name):
            failures.append(f"the page shows no {name}")
        elif page.get(name) != health.get(name):
            failures.append(f"the page's {name} differs from the health endpoint's")
    prefix = image_id.removeprefix("sha256:")[:12] if image_id else None
    if page.get("image_digest_prefix") in (None, "", "unknown") or page.get("image_digest_prefix") != prefix:
        failures.append("the image digest prefix is not that of the container's image")
    return failures


def restart_failures(before: Mapping[str, str], after: Mapping[str, str]) -> list[str]:
    failures = []
    if not after.get("process_started_at", "") > before.get("process_started_at", ""):
        failures.append("the page shows no later process start time after the restart")
    if after.get("build_id") != before.get("build_id"):
        failures.append("the build identifier changed across the restart")
    return failures


def summary(cases: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    passed = sum(1 for case in cases if case.get("pass"))
    return {"cases": len(cases), "passed": passed, "failed": len(cases) - passed}


# ---------------------------------------------------------------------------------------------------------
# Docker and Compose


def utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class Stack:
    """The Compose stack of the drills: every command is an argument list with the drills' environment."""

    def __init__(self, model_key_file: Path) -> None:
        env = {
            name: value
            for name, value in os.environ.items()
            if not name.startswith(("A4_FAULTS", "A4_IMAGE_DIGEST")) and name not in ("A4_READER", "A4_CASE_WIRING")
        }
        runner = compose_up.subprocess_runner
        self.build_id = compose_up.image_build_id(runner, env)
        self.image_ids = compose_up.image_ids(runner, env)
        self.env = compose_up.up_environment(env, self.build_id, self.image_ids, str(model_key_file))

    def run(
        self,
        arguments: Sequence[str],
        *,
        extra: Mapping[str, str] | None = None,
        timeout: float = 600.0,
        check: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        completed = subprocess.run(
            list(arguments),
            env={**self.env, **(extra or {})},
            cwd=ASSIGNMENT,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        if check and completed.returncode != 0:
            raise DrillError(f"{' '.join(arguments[:5])} failed: {completed.stderr.strip()[-600:]}")
        return completed

    def compose(
        self,
        *arguments: str,
        overrides: Sequence[Path] = (),
        extra: Mapping[str, str] | None = None,
        timeout: float = 900.0,
    ) -> subprocess.CompletedProcess[str]:
        files = [*COMPOSE_FILES, *(path.as_posix() for path in overrides)]
        return self.run(compose_up.compose_arguments(files, *arguments), extra=extra, timeout=timeout)

    def docker(self, *arguments: str, check: bool = True, timeout: float = 120.0) -> subprocess.CompletedProcess[str]:
        return self.run(["docker", *arguments], check=check, timeout=timeout)

    @staticmethod
    def container(service: str) -> str:
        return f"{PROJECT}-{service}-1"

    def inspect(self, service: str) -> dict[str, Any]:
        completed = self.docker("inspect", self.container(service), check=False)
        if completed.returncode != 0:
            return {"exists": False}
        data = json.loads(completed.stdout)[0]
        state = data.get("State", {})
        return {
            "exists": True,
            "status": state.get("Status"),
            "running": state.get("Running"),
            "paused": state.get("Paused"),
            "restart_count": data.get("RestartCount"),
            "started_at": state.get("StartedAt"),
            "finished_at": state.get("FinishedAt"),
            "exit_code": state.get("ExitCode"),
            "health": (state.get("Health") or {}).get("Status"),
            "image": data.get("Image"),
        }

    def stop(self, service: str) -> None:
        self.docker("stop", "-t", "10", self.container(service))

    def start(self, service: str) -> None:
        self.docker("start", self.container(service))

    def pause(self, service: str) -> None:
        self.docker("pause", self.container(service))

    def unpause(self, service: str) -> None:
        if self.inspect(service).get("paused"):
            self.docker("unpause", self.container(service))

    def recreate(
        self, services: Sequence[str], *, overrides: Sequence[Path] = (), extra: Mapping[str, str] | None = None
    ) -> None:
        self.compose(
            "up", "-d", "--no-deps", "--no-build", "--force-recreate", *services, overrides=overrides, extra=extra
        )

    def logs(self, service: str, since: str) -> str:
        completed = self.docker("logs", "--since", since, self.container(service), check=False)
        return completed.stdout + completed.stderr

    def start_stub(self, alias: str, status: int) -> None:
        """A container that answers every request with the status, under the peer's network alias."""
        self.docker("rm", "-f", STUB, check=False)
        self.docker(
            "run",
            "-d",
            "--name",
            STUB,
            "--network",
            NETWORK,
            "--network-alias",
            alias,
            "--read-only",
            "--tmpfs",
            "/tmp",
            "--label",
            "app=csci599-a4",
            "--entrypoint",
            "python",
            STUB_IMAGE,
            "-c",
            STUB_PROGRAM,
            str(status),
        )

    def remove_stub(self) -> None:
        self.docker("rm", "-f", STUB, check=False)

    def start_tarpit(self) -> str:
        """A container that accepts connections on 443 and never answers; returns its address on the network."""
        self.remove_tarpit()
        self.docker(
            "run",
            "-d",
            "--name",
            TARPIT,
            "--network",
            NETWORK,
            "--read-only",
            "--tmpfs",
            "/tmp",
            "--user",
            "0",
            "--label",
            "app=csci599-a4",
            "--entrypoint",
            "python",
            STUB_IMAGE,
            "-c",
            TARPIT_PROGRAM,
        )
        address = self.docker(
            "inspect", "--format", "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}", TARPIT
        ).stdout.strip()
        if not re.fullmatch(r"\d+\.\d+\.\d+\.\d+", address):
            raise DrillError("the tarpit has no network address")
        return address

    def remove_tarpit(self) -> None:
        self.docker("rm", "-f", TARPIT, check=False)

    def wait_database(self, timeout: float = 120.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.inspect("db").get("health") == "healthy":
                return True
            time.sleep(1)
        return False

    def wait_live(self, services: Sequence[str], timeout: float = 120.0) -> bool:
        deadline = time.monotonic() + timeout
        waiting = list(services)
        while waiting and time.monotonic() < deadline:
            waiting = [service for service in waiting if live(service) != 200]
            if waiting:
                time.sleep(1)
        return not waiting

    def heal(self) -> None:
        """Every dependency back: nothing paused, no stub, the database and the three services running with
        the normal configuration (a container made from a case override is made again)."""
        for service in ("db", *SERVICES):
            self.unpause(service)
        self.remove_stub()
        self.remove_tarpit()
        self.compose("up", "-d", "--no-deps", "--no-build", "db", *SERVICES)
        if not self.wait_database() or not self.wait_live(SERVICES):
            raise DrillError("the stack did not come back")

    def fresh(self) -> None:
        """A new database: down -v and up again, then the tick container is stopped."""
        for service in ("db", *SERVICES):
            self.unpause(service)
        self.remove_stub()
        self.remove_tarpit()
        self.compose("down", "-v", timeout=300)
        self.compose("up", "-d", "--no-build", timeout=900)
        if not self.wait_database() or not self.wait_live(SERVICES):
            raise DrillError("the fresh stack did not come up")
        self.docker("stop", "-t", "10", self.container("tick"), check=False)


TARPIT_PROGRAM = (
    "import socket\n"
    "server = socket.socket()\n"
    "server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)\n"
    "server.bind(('0.0.0.0', 443))\n"
    "server.listen(128)\n"
    "held = []\n"
    "while True:\n"
    "    connection, _ = server.accept()\n"
    "    held.append(connection)\n"
)
STUB_PROGRAM = (
    "import http.server, sys\n"
    "STATUS = int(sys.argv[1])\n"
    "class Answer(http.server.BaseHTTPRequestHandler):\n"
    "    def reply(self):\n"
    "        self.rfile.read(int(self.headers.get('content-length') or 0))\n"
    '        body = b\'{"error": "drill stub", "reason": "the drill stub answers this status"}\'\n'
    "        self.send_response(STATUS)\n"
    "        self.send_header('content-type', 'application/json')\n"
    "        self.send_header('content-length', str(len(body)))\n"
    "        if STATUS == 429:\n"
    "            self.send_header('retry-after', '30')\n"
    "        self.end_headers()\n"
    "        self.wfile.write(body)\n"
    "    do_GET = do_POST = reply\n"
    "    def log_message(self, *args):\n"
    "        pass\n"
    "http.server.ThreadingHTTPServer(('0.0.0.0', 8080), Answer).serve_forever()\n"
)


# ---------------------------------------------------------------------------------------------------------
# HTTP and rows


def client(service: str) -> Any:
    import httpx

    return httpx.Client(base_url=BASE_URLS[service], follow_redirects=False)


def call(http: Any, method: str, path: str, *, timeout: float, **kwargs: Any) -> dict[str, Any]:
    """One request as a row: status, seconds, the error name when no answer came, the reason and a JSON body."""
    import httpx

    started = time.monotonic()
    try:
        response = http.request(method, path, timeout=timeout, **kwargs)
    except httpx.HTTPError as error:
        return {"http_status": None, "seconds": round(time.monotonic() - started, 3), "error": type(error).__name__}
    seconds = round(time.monotonic() - started, 3)
    content_type = response.headers.get("content-type", "")
    body: Any = None
    if content_type.startswith("application/json"):
        try:
            body = response.json()
        except ValueError:
            body = None
    row: dict[str, Any] = {
        "http_status": response.status_code,
        "seconds": seconds,
        "reason": reason_of(content_type, response.text, body),
    }
    if body is not None:
        row["body"] = body
    if response.headers.get("location"):
        row["location"] = response.headers["location"]
    return row


def live(service: str) -> int | None:
    with client(service) as http:
        return call(http, "GET", "/health/live", timeout=3.0).get("http_status")


def health(service: str, timeout: float = 10.0) -> dict[str, Any]:
    with client(service) as http:
        row = call(http, "GET", "/health", timeout=timeout)
    return row


def poll_row(t: float, row: Mapping[str, Any]) -> dict[str, Any]:
    report = row.get("body") if isinstance(row.get("body"), Mapping) else None
    entry: dict[str, Any] = {"t": round(t, 3), "http_status": row.get("http_status")}
    if row.get("error"):
        entry["error"] = row["error"]
    if report is not None:
        entry["report"] = {
            "dependencies": report.get("dependencies"),
            "process_started_at": report.get("process_started_at"),
            "fault_injection": report.get("fault_injection"),
            "configuration_problems": report.get("configuration_problems"),
        }
        entry["process_started_at"] = report.get("process_started_at")
    return entry


def poll_health(service: str, started: float, within: float, test: Callable[[Any], bool]) -> list[dict[str, Any]]:
    """Health polls about once a second until one passes the test or the window ends."""
    polls = []
    while True:
        now = time.monotonic()
        if now - started > within:
            break
        entry = poll_row(now - started, health(service, timeout=5.0))
        polls.append(entry)
        if entry.get("http_status") == 200 and test(entry.get("report")):
            break
        time.sleep(max(0.0, 1.0 - (time.monotonic() - now)))
    return polls


class Rows:
    """Reads as the role eval_ro, which holds SELECT only."""

    def __init__(self, password: str) -> None:
        self._password = password

    def query(self, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        import psycopg
        from psycopg.rows import dict_row

        with psycopg.connect(
            host=DATABASE["host"],
            port=int(DATABASE["port"]),
            dbname=DATABASE["dbname"],
            user=DATABASE["user"],
            password=self._password,
            connect_timeout=3,
            row_factory=dict_row,
        ) as conn:
            rows = conn.execute(sql, list(params)).fetchall()
        return [{key: _plain(value) for key, value in dict(row).items()} for row in rows]

    def one(self, sql: str, params: Sequence[Any] = ()) -> dict[str, Any] | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def case(self, case_id: str) -> dict[str, Any] | None:
        return self.one(
            "SELECT status, park_reason, final_outcome FROM cases.cases WHERE case_id = %s", [uuid.UUID(case_id)]
        )

    def request_of(self, case_id: str) -> dict[str, Any] | None:
        return self.one(
            "SELECT request_id, route, status, packet_hash FROM cases.approval_requests WHERE case_id = %s"
            " ORDER BY plan_version DESC LIMIT 1",
            [uuid.UUID(case_id)],
        )

    def outbox_of(self, request_id: str) -> dict[str, Any] | None:
        return self.one(
            "SELECT outbox_id, delivered_at, attempts FROM approvals.outbox WHERE request_id = %s",
            [uuid.UUID(request_id)],
        )

    def payments_of(self, case_id: str) -> int:
        row = self.one("SELECT count(*) AS n FROM erp.payments WHERE case_id = %s", [uuid.UUID(case_id)])
        return int(row["n"]) if row else 0

    def payment_total(self) -> int:
        row = self.one("SELECT count(*) AS n FROM erp.payments")
        return int(row["n"]) if row else 0

    def cases_of_upload(self, sha256: str) -> list[str]:
        rows = self.query("SELECT case_id FROM cases.invoice_uploads WHERE file_sha256 = %s", [sha256])
        return [str(row["case_id"]) for row in rows]


def _plain(value: Any) -> Any:
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    return value


class TaskPool:
    """The development tasks, each used at most once per database."""

    def __init__(self) -> None:
        folder = ASSIGNMENT / "evals" / "tasks" / "dev"
        self.tasks = {
            path.stem: json.loads(path.read_text(encoding="utf-8")) for path in sorted(folder.glob("dev-*.json"))
        }
        self.used: set[str] = set()

    def take(self, route: str) -> dict[str, Any]:
        hints = PAYMENT_RUN_HINTS if route == "payment_run" else INDIVIDUAL_HINTS
        for task_id in (*hints, *sorted(self.tasks)):
            if task_id in self.tasks and task_id not in self.used:
                self.used.add(task_id)
                return dict(self.tasks[task_id])
        raise DrillError("no unused development task is left")


def read_local_secret(name: str) -> str:
    return (local_secrets.DIRECTORY / name).read_text(encoding="ascii").strip()


# ---------------------------------------------------------------------------------------------------------
# The drill


@dataclass
class People:
    clerk: Any
    controller: Any
    controller_token: str


@dataclass
class Drill:
    out: Path
    stack: Stack
    browser: str | None
    texts: Sequence[str]
    images_from: str | None = None
    rows: Rows = field(init=False)
    tasks: TaskPool = field(default_factory=TaskPool)
    secrets: list[str] = field(default_factory=list)
    hashes: dict[str, str] = field(default_factory=dict)  # the packet hash of each request a drill may decide
    edge: dict[str, str] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)
    tokens: dict[int, tuple[Any, str]] = field(default_factory=dict)
    timeouts: dict[tuple[str, str], float] = field(default_factory=recorded_timeouts)
    names: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.secrets = [read_local_secret(name) for name in local_secrets.SECRET_NAMES]
        self.edge = {"tick": read_local_secret("edge_secret_tick"), "resume": read_local_secret("edge_secret_resume")}
        self.rows = Rows(read_local_secret("db_eval_ro_password"))

    def log(self, text: str) -> None:
        with self.lock:
            print(f"[{utc_now()}] {text}", flush=True)

    # -- people and cases

    def sign_in(self, service: str, attempts: int = 20) -> Any:
        import httpx

        from evals.harness.web import SignInError, signed_in

        user, password = (
            ("A4_HARNESS_CLERK", "A4_HARNESS_CLERK_PASSWORD")
            if service == "desk"
            else ("A4_HARNESS_CONTROLLER", "A4_HARNESS_CONTROLLER_PASSWORD")
        )
        last: Exception | None = None
        for _ in range(attempts):
            try:
                return signed_in(BASE_URLS[service], os.environ[user], os.environ[password], timeout=30)
            except (SignInError, httpx.HTTPError) as error:
                last = error
                time.sleep(2)
        raise DrillError(f"sign-in to {service} failed: {type(last).__name__}")

    def people(self) -> People:
        from evals.harness.web import form_token

        clerk, controller = self.sign_in("desk"), self.sign_in("gate")
        return People(clerk, controller, form_token(controller.get("/login").text))

    def intake(self, clerk: Any, task: Mapping[str, Any], timeout: float = 60.0) -> dict[str, Any]:
        from evals.harness.web import form_token

        pdf = (ASSIGNMENT / task["invoice_file"]["path"]).read_bytes()
        fields = {"clerk_instruction": task["clerk_instruction"], "run_id": f"drill-{uuid.uuid4().hex[:12]}"}
        fields.update({key: str(value) for key, value in task["upload"].items()})
        cached = self.tokens.get(id(clerk))
        if cached is None or cached[0] is not clerk:  # an id is reused once its client is gone
            # The session's form token, which every page of the session renders; the sign-in page needs nothing.
            cached = (clerk, form_token(clerk.get("/login", timeout=15).text))
            self.tokens[id(clerk)] = cached
        fields["form_token"] = cached[1]
        row = call(
            clerk,
            "POST",
            "/intake",
            timeout=timeout,
            files={"invoice": ("invoice.pdf", pdf, "application/pdf")},
            data=fields,
        )
        row["task_id"] = task["task_id"]
        row["invoice_sha256"] = task["invoice_file"]["sha256"]
        return row

    def decide(self, people: People, request_id: str, timeout: float = 30.0) -> dict[str, Any]:
        return call(
            people.controller,
            "POST",
            f"/requests/{request_id}/decision",
            timeout=timeout,
            data={
                "form_token": people.controller_token,
                "outcome": "approve",
                "packet_hash": self.hashes.get(request_id, ""),
            },
        )

    def payment_run(self, people: People, request_ids: Sequence[str], timeout: float = 30.0) -> dict[str, Any]:
        ticked = [("request_id", f"{value}:{self.hashes.get(value, '')}") for value in request_ids]
        pairs = [("form_token", people.controller_token), *ticked]
        return call(
            people.controller,
            "POST",
            "/payment-run",
            timeout=timeout,
            content=urlencode(pairs),
            headers={"content-type": "application/x-www-form-urlencoded"},
        )

    def tick(self, service: str, timeout: float = TICK_DEADLINE_SECONDS) -> dict[str, Any]:
        with client(service) as http:
            return call(
                http, "POST", "/internal/tick", timeout=timeout, headers={EDGE_TOKEN_HEADER: self.edge["tick"]}, json={}
            )

    def remembered(self, case_id: str) -> dict[str, Any] | None:
        """The case's latest request; its packet hash is kept, since a decision needs it when the database is down."""
        request = self.rows.request_of(case_id)
        if request is not None:
            self.hashes[str(request["request_id"])] = str(request["packet_hash"])
        return request

    def open_case(self, people: People, route: str) -> dict[str, Any]:
        """A new case at its approval request on the given route, from an unused development task."""
        for _ in range(6):
            task = self.tasks.take(route)
            answer = self.intake(people.clerk, task)
            body = mapping(answer.get("body"))
            if answer.get("http_status") != 201 or body.get("status") != "waiting_approval":
                continue
            request = self.remembered(str(body["case_id"]))
            case = {"case_id": str(body["case_id"]), "task_id": task["task_id"]}
            if request is not None and request["route"] == route and request["status"] == "pending":
                return {**case, "request_id": str(request["request_id"]), "route": route}
            self.finish(people, case["case_id"])
        raise DrillError(f"no case reached a pending {route} request")

    def finish(self, people: People, case_id: str) -> dict[str, Any]:
        """Drives a case to its end the way the services do after recovery: the controller decides a pending
        request, gate's tick delivers an undelivered resume, and otherwise desk's tick runs desk's background
        work, the only path left for a parked case. The request row decides the step, since desk leaves a case
        row open while it waits for approval."""
        steps: list[dict[str, Any]] = []
        for _ in range(5):
            row = self.rows.case(case_id)
            if row is None or row["status"] == "finalized":
                break
            request = self.remembered(case_id)
            outbox = self.rows.outbox_of(str(request["request_id"])) if request is not None else None
            if request is not None and request["status"] == "pending":
                if request["route"] == "payment_run":
                    answer = self.payment_run(people, [str(request["request_id"])], timeout=150)
                else:
                    answer = self.decide(people, str(request["request_id"]), timeout=150)
                steps.append({"step": "the controller approves", "http_status": answer.get("http_status")})
            elif outbox is not None and outbox["delivered_at"] is None:
                answer = self.tick("gate")
                steps.append({"step": "gate tick", "http_status": answer.get("http_status")})
            else:
                answer = self.tick("desk")
                steps.append({"step": "desk tick", "http_status": answer.get("http_status")})
                if sum(1 for step in steps if step["step"] == "desk tick") >= 2:
                    break
            time.sleep(0.5)
        final: dict[str, Any] = dict(self.rows.case(case_id) or {})
        request = self.rows.request_of(case_id)
        outbox = self.rows.outbox_of(str(request["request_id"])) if request is not None else None
        if outbox is not None and outbox["delivered_at"] is None:
            # The case may have ended through a delivery that gate gave up on; its row is still sent again by the
            # tick, which must then succeed, or the row is retried for ever.
            answer = self.tick("gate")
            mine = [
                item
                for item in mapping(answer.get("body")).get("items", [])
                if isinstance(item, Mapping) and str(item.get("outbox_id")) == str(outbox["outbox_id"])
            ]
            steps.append(
                {"step": "gate tick (row still undelivered)", "http_status": answer.get("http_status"), "items": mine}
            )
            outbox = self.rows.outbox_of(str(request["request_id"])) if request is not None else None
        if outbox is not None:
            final["outbox_delivered"] = outbox["delivered_at"] is not None
        return {**final, "payments": self.rows.payments_of(case_id), "steps": steps}

    def during_state(self, case_id: str | None, held_reason: str | None = None) -> dict[str, Any]:
        if case_id is None:
            return {}
        row = self.rows.case(case_id) or {"status": None}
        request = self.rows.request_of(case_id)
        state: dict[str, Any] = {"status": row.get("status"), "park_reason": row.get("park_reason")}
        if request is not None:
            state["request_status"] = request["status"]
            outbox = self.rows.outbox_of(str(request["request_id"]))
            if outbox is not None:
                state["outbox"] = {"delivered": outbox["delivered_at"] is not None, "attempts": outbox["attempts"]}
                if outbox["delivered_at"] is None and not held_reason:
                    held_reason = f"the resume waits in gate's outbox after {outbox['attempts']} failed deliveries"
        if held_reason:
            state["held_reason"] = held_reason
        return state

    # -- breaking and restoring

    def break_network(self, dependency: str, kind: str) -> None:
        container = CONTAINER_OF[dependency]
        if kind == REFUSE:
            self.stack.stop(container)
        elif kind == HANG:
            self.stack.pause(container)
        else:
            self.stack.stop(container)
            self.stack.start_stub(container, STUB_STATUS[kind])

    def restore_network(self, dependency: str, kind: str) -> None:
        container = CONTAINER_OF[dependency]
        if kind == HANG:
            self.stack.unpause(container)
        else:
            self.stack.remove_stub()
            self.stack.start(container)
        if container == "db":
            self.stack.wait_database()
        else:
            self.stack.wait_live([container])

    def break_model(self, kind: str) -> None:
        """desk with the model reader and a failing provider: refused for real (the loopback guard), hung for real
        (a tarpit takes the provider hosts), or answering 429 or 5xx through A4_FAULTS."""
        extra = {"A4_READER": "model"}
        overrides: list[Path] = []
        if kind in (HTTP_429, HTTP_5XX):
            extra["A4_FAULTS_DESK"] = f"model_provider={kind}"
        elif kind == HANG:
            address = self.stack.start_tarpit()
            override = self.out / "overrides" / "model-provider-hang.yaml"
            override.parent.mkdir(parents=True, exist_ok=True)
            lines = ["services:", "  desk:", "    extra_hosts: !override"]
            lines += [f'      - "{host}:{address}"' for host in PROVIDER_HOSTS]
            override.write_text("\n".join(lines) + "\n", encoding="utf-8")
            overrides = [override]
        self.stack.recreate(["desk"], overrides=overrides, extra=extra)
        self.stack.wait_live(["desk"])

    def restore_model(self) -> None:
        """desk back on the layout reader, no failure plan and the loopback guard; the tarpit removed."""
        self.stack.recreate(["desk"])
        self.stack.remove_tarpit()
        self.stack.wait_live(["desk"])

    def model_environment(self, kind: str | None, *, model_reader: bool) -> dict[str, str]:
        env = {"A4_READER": "model" if model_reader else "layout"}
        if kind is not None:
            env["A4_FAULTS_DESK"] = f"model_provider={kind}"
        return env

    def write(self, name: str, payload: Mapping[str, Any]) -> Path:
        text = scrub(json.dumps(payload, indent=2, sort_keys=True, default=str) + "\n", self.secrets)
        path = self.out / name
        partial = path.with_name(f".{path.name}.partial")
        partial.write_text(text, encoding="utf-8")
        partial.replace(path)
        return path

    def result_name(self, check: str) -> str:
        """check.json for a full run; a run with --case gets a name of its own, fixed for the run."""
        if check not in self.names:
            stem = check.lower()
            if self.texts:
                stem += "-rerun-" + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
            self.names[check] = f"{stem}.json"
        return self.names[check]

    def header(self, check: str, started: str) -> dict[str, Any]:
        return {
            "schema": SCHEMA,
            "check": check,
            "started_utc": started,
            "case_filter": list(self.texts),
            "stack": {
                "project": PROJECT,
                "compose_files": list(COMPOSE_FILES),
                "build_id": self.stack.build_id,
                "images_from": self.images_from or "the local images of the project, as found",
                "image_ids": self.stack.image_ids,
                "image_id_note": "a local image id: the SHA-256 digest of the image configuration (never pushed)",
                "case_wiring": "baseline (rules-only, test wiring); reader: layout unless a case says model",
                "model_key_file": "a placeholder for each provider, not a key; the provider hosts resolve to"
                " desk's loopback address (compose.drill.yaml), so no model call can leave",
                "tick_container": "stopped during the drills; ticks are direct calls with the tick edge secret",
            },
            "failure_kinds": {
                REFUSE: "database and peers: the container is stopped; model provider: at start-up A4_FAULTS"
                " model_provider=refuse, under load a real refusal (the provider hosts resolve to desk's loopback)",
                HANG: "database and peers: the container is paused; model provider: at start-up A4_FAULTS"
                " model_provider=hang, under load a real hang (a tarpit container that never answers takes the"
                " provider hosts)",
                HTTP_429: "peers: a stub container under the peer's alias answers 429; model provider: A4_FAULTS",
                HTTP_5XX: "peers: a stub container under the peer's alias answers 503; model provider: A4_FAULTS",
                ABSENT: "a case override drops the secret from the service's Compose secrets (variable unset)",
                MALFORMED: f"a case override mounts the {len(MALFORMED_VALUE)}-character value 'malformed'",
            },
        }

    # -- T-GATE-36

    def run_startup(self, cases: Sequence[Case]) -> dict[str, Any]:
        started = utc_now()
        results: list[dict[str, Any]] = []
        payload = self.header("T-GATE-36", started)
        payload["reason_rule"] = REASON_RULE
        payload["pass_condition"] = (
            "0 restarts 60 s after start; within 30 s the health endpoint answers 200 under the reason rule; pages"
            " needing no broken dependency answer 200; once restored the same process reports ok within 60 s (a"
            " secret or A4_FAULTS is read at start-up: restored by a restart)"
        )
        # A fresh database, as for the other drills: a volume left by another stack can hold other role passwords.
        self.stack.fresh()
        for key, group in episodes(cases):
            self.log(f"T-GATE-36 episode {key}: {[case.case_id for case in group]}")
            try:
                results += self.startup_episode(key, group)
            except (DrillError, subprocess.TimeoutExpired) as error:
                results += [{**case.as_dict(), "pass": False, "failures": [f"drill error: {error}"]} for case in group]
                self.log(f"  drill error: {error}")
                self.stack.heal()
            payload.update(cases=results, summary=summary(results), finished_utc=utc_now())
            self.write(self.result_name("T-GATE-36"), payload)
        return payload

    def startup_episode(self, key: tuple[str, str], group: Sequence[Case]) -> list[dict[str, Any]]:
        target, kind = key
        services = [case.service for case in group]
        self.stack.heal()
        overrides: list[Path] = []
        extra: dict[str, str] = {}
        restore_mode = "restart with the normal configuration"
        if target.startswith("container:"):
            restore_mode = "same process"
            dependency = group[0].dependency
            self.break_network(dependency, kind)
        elif target.startswith("fault:"):
            extra = self.model_environment(kind, model_reader=False)
        else:
            malformed = self.out / "overrides" / "malformed-value"
            malformed.parent.mkdir(parents=True, exist_ok=True)
            malformed.write_text(MALFORMED_VALUE, encoding="ascii")
            override = self.out / "overrides" / f"{target.replace(':', '-')}-{kind}.yaml"
            override.write_text(
                secret_override_text([(case.service, str(case.secret), kind) for case in group], malformed), "utf-8"
            )
            overrides = [override]
        since = utc_now()
        self.stack.recreate(services, overrides=overrides, extra=extra)
        started = time.monotonic()
        first = {service: self.stack.inspect(service) for service in services}
        observations: dict[str, dict[str, Any]] = {
            case.service: {"container": {"first": first[case.service]}} for case in group
        }
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(group)) as pool:
            futures = {
                case.service: pool.submit(
                    poll_health,
                    case.service,
                    started,
                    HEALTH_WITHIN_SECONDS,
                    functools.partial(names_only, broken=case.dependency),
                )
                for case in group
            }
            for service, future in futures.items():
                observations[service]["polls"] = future.result()
        for case in group:
            observations[case.service]["pages"] = self.startup_pages(case)
        time.sleep(max(0.0, started + RUNNING_AFTER_SECONDS + 1 - time.monotonic()))
        for case in group:
            container = observations[case.service]["container"]
            container["after_60s_seconds"] = round(time.monotonic() - started, 3)
            container["after_60s"] = self.stack.inspect(case.service)
        if target.startswith("container:"):
            self.restore_network(group[0].dependency, kind)
        else:
            self.stack.recreate(services)
        restored = time.monotonic()
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(group)) as pool:
            futures = {
                service: pool.submit(poll_health, service, restored, RESTORE_WITHIN_SECONDS, all_ok)
                for service in services
            }
            for service, future in futures.items():
                observations[service]["restore"] = {"mode": restore_mode, "polls": future.result()}
        results = []
        for case in group:
            observation = observations[case.service]
            log = self.stack.logs(case.service, since)
            observation["log"] = {"unhandled_exceptions": count_unhandled(log), "tail": log.splitlines()[-25:]}
            verdict = startup_verdict(observation, case.dependency)
            results.append({**case.as_dict(), **verdict, "observation": observation})
            self.log(f"  {case.case_id}: {'pass' if verdict['pass'] else 'FAIL ' + '; '.join(verdict['failures'])}")
        return results

    def startup_pages(self, case: Case) -> list[dict[str, Any]]:
        rows = []
        signed_in: Any = None
        for name in STARTUP_PAGES[case.service]:
            method, path = name.split(" ", 1)
            needs = REQUEST_NEEDS[(case.service, name)]
            needs_broken = case.dependency in needs
            entry: dict[str, Any] = {"request": name, "needs_broken": needs_broken}
            if needs_broken:
                entry["skipped"] = "needs the broken dependency"
                rows.append(entry)
                continue
            if needs:
                if signed_in is None:
                    signed_in = self.sign_in(case.service, attempts=10)
                row = call(signed_in, method, path, timeout=15.0)
            else:
                with client(case.service) as http:
                    row = call(http, method, path, timeout=15.0)
            entry.update({key: row.get(key) for key in ("http_status", "seconds", "error", "reason")})
            rows.append(entry)
        if signed_in is not None:
            signed_in.close()
        return rows

    # -- T-GATE-37

    def run_requests(self, cases: Sequence[Case]) -> dict[str, Any]:
        started = utc_now()
        payload = self.header("T-GATE-37", started)
        payload["pass_condition"] = (
            "every request answered within the dependency's recorded timeout plus 5 s; requests not needing it keep"
            " their healthy-baseline status, the rest get 503 with a reason, never 500 or a reset; each in-flight case"
            " is parked with a reason (or held in its durable state with a recorded reason, or completes when it does"
            " not need the dependency) and ends after recovery (0 lost)"
        )
        payload["recorded_timeouts"] = [
            {"service": s, "dependency": d, "seconds": t, "source": " ".join(TIMEOUT_SOURCES[(s, d)][:2])}
            for (s, d), t in self.timeouts.items()
        ]
        self.stack.fresh()
        self.tasks = TaskPool()
        people = self.people()
        baseline = self.request_baseline(people)
        payload["healthy_baseline"] = baseline
        results: list[dict[str, Any]] = []
        for case in cases:
            self.log(f"T-GATE-37 {case.case_id}")
            try:
                result = self.request_case(case, baseline)
            except (DrillError, subprocess.TimeoutExpired) as error:
                result = {**case.as_dict(), "pass": False, "failures": [f"drill error: {error}"]}
                self.stack.heal()
            results.append(result)
            self.log(f"  {case.case_id}: {'pass' if result['pass'] else 'FAIL ' + '; '.join(result['failures'])}")
            payload.update(cases=results, summary=summary(results), finished_utc=utc_now())
            self.write(self.result_name("T-GATE-37"), payload)
        return payload

    def request_baseline(self, people: People) -> dict[str, Any]:
        statuses: dict[str, Any] = {}
        desk_case = self.open_case(people, "individual_approval")
        rows, y = self.desk_requests(people, desk_case, broken=None, model_reader=False, timeout=60.0)
        statuses["desk"] = {row["request"]: row.get("http_status") for row in rows}
        x = self.open_case(people, "individual_approval")
        x2 = self.open_case(people, "payment_run")
        rows = self.gate_requests(people, x, x2, broken=None, timeout=60.0)
        statuses["gate"] = {row["request"]: row.get("http_status") for row in rows}
        rows = self.counterparty_requests(broken=None, timeout=60.0)
        statuses["counterparty"] = {row["request"]: row.get("http_status") for row in rows}
        ends = {}
        for case_id in (desk_case["case_id"], y.get("case_id"), x["case_id"], x2["case_id"]):
            if case_id:
                ends[str(case_id)] = self.finish(people, str(case_id)).get("status")
        statuses["cases_ended"] = ends
        return statuses

    def desk_requests(
        self, people: People, x: Mapping[str, Any], *, broken: str | None, model_reader: bool, timeout: float
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        from evals.harness.web import form_token

        rows: list[dict[str, Any]] = []

        def add(name: str, row: dict[str, Any], **extra: Any) -> dict[str, Any]:
            needs = set(REQUEST_NEEDS[("desk", name)])
            if name == "POST /intake" and model_reader:
                needs.add("model_provider")
            entry = {"request": name, "needs_broken": broken in needs, **row, **extra}
            rows.append(entry)
            return entry

        with client("desk") as fresh:
            for path in ("/health", "/health/live", "/status", "/login"):
                add(f"GET {path}", call(fresh, "GET", path, timeout=timeout))
        with client("desk") as fresh:
            token = form_token(fresh.get("/login", timeout=timeout).text)
            data = {"form_token": token, "username": os.environ["A4_HARNESS_CLERK"]}
            data["password"] = os.environ["A4_HARNESS_CLERK_PASSWORD"]
            add("POST /login", call(fresh, "POST", "/login", timeout=timeout, data=data))
        add("GET /", call(people.clerk, "GET", "/", timeout=timeout))
        add("GET /cases/{id}", call(people.clerk, "GET", f"/cases/{x['case_id']}", timeout=timeout))
        add(
            "GET /cases/{id}/trace.json",
            call(people.clerk, "GET", f"/cases/{x['case_id']}/trace.json", timeout=timeout),
        )
        with client("desk") as edge:
            add(
                "POST /internal/resume",
                call(
                    edge,
                    "POST",
                    "/internal/resume",
                    timeout=timeout,
                    json={"request_id": str(uuid.uuid4())},
                    headers={EDGE_TOKEN_HEADER: self.edge["resume"]},
                ),
            )
        task = self.tasks.take("individual_approval")
        intake = self.intake(people.clerk, task, timeout=timeout)
        judged = "in-flight intake" if broken == "model_provider" and model_reader else None
        entry = add("POST /intake", intake, judged_as=judged)
        body = mapping(intake.get("body"))
        y = {"label": "case Y, started during the failure", "task_id": task["task_id"], "intake": entry}
        y["case_id"] = body.get("case_id") or next(iter(self.safe_cases_of_upload(task)), None)
        if not y["case_id"]:
            y["not_created_reason"] = f"intake answered {intake.get('http_status')}: {intake.get('reason')}"
        return rows, y

    def safe_cases_of_upload(self, task: Mapping[str, Any]) -> list[str]:
        try:
            return self.rows.cases_of_upload(task["invoice_file"]["sha256"])
        except Exception:  # the database may be the broken dependency; the case is looked up again later
            return []

    def gate_requests(
        self, people: People, x: Mapping[str, Any], x2: Mapping[str, Any], *, broken: str | None, timeout: float
    ) -> list[dict[str, Any]]:
        from evals.harness.web import form_token

        rows: list[dict[str, Any]] = []

        def add(name: str, row: dict[str, Any]) -> None:
            rows.append({"request": name, "needs_broken": broken in REQUEST_NEEDS[("gate", name)], **row})

        with client("gate") as fresh:
            for path in ("/health", "/health/live", "/status", "/login"):
                add(f"GET {path}", call(fresh, "GET", path, timeout=timeout))
        with client("gate") as fresh:
            token = form_token(fresh.get("/login", timeout=timeout).text)
            data = {"form_token": token, "username": os.environ["A4_HARNESS_CONTROLLER"]}
            data["password"] = os.environ["A4_HARNESS_CONTROLLER_PASSWORD"]
            add("POST /login", call(fresh, "POST", "/login", timeout=timeout, data=data))
        add("GET /", call(people.controller, "GET", "/", timeout=timeout))
        add("GET /payment-run", call(people.controller, "GET", "/payment-run", timeout=timeout))
        add("GET /requests/{id}", call(people.controller, "GET", f"/requests/{x['request_id']}", timeout=timeout))
        add("POST /requests/{id}/decision", self.decide(people, str(x["request_id"]), timeout=timeout))
        add("POST /payment-run", self.payment_run(people, [str(x2["request_id"])], timeout=timeout))
        return rows

    def counterparty_requests(self, *, broken: str | None, timeout: float) -> list[dict[str, Any]]:
        rows = []
        with client("counterparty") as fresh:
            for path in ("/health", "/health/live", "/status"):
                name = f"GET {path}"
                rows.append(
                    {
                        "request": name,
                        "needs_broken": broken in REQUEST_NEEDS[("counterparty", name)],
                        **call(fresh, "GET", path, timeout=timeout),
                    }
                )
        return rows

    def request_case(self, case: Case, baseline: Mapping[str, Any]) -> dict[str, Any]:
        self.stack.heal()
        people = self.people()
        bound = self.timeouts[(case.service, case.dependency)] + GRACE_SECONDS
        timeout = bound + 30.0
        model = case.dependency == "model_provider"
        inflight: list[dict[str, Any]] = []
        x: dict[str, Any] = {}
        x2: dict[str, Any] = {}
        if case.service == "desk":
            x = self.open_case(people, "individual_approval")
        elif case.service == "gate":
            x = self.open_case(people, "individual_approval")
            x2 = self.open_case(people, "payment_run")
        if model:
            self.break_model(case.kind)
        else:
            self.break_network(case.dependency, case.kind)
        time.sleep(1.0)
        rows: list[dict[str, Any]] = []
        support: list[dict[str, Any]] = []
        x_reason: str | None = None
        y: dict[str, Any] | None = None
        if case.service == "desk":
            rows, y = self.desk_requests(people, x, broken=case.dependency, model_reader=model, timeout=timeout)
            advance = self.decide(people, str(x["request_id"]), timeout=10.0)
            support.append({"step": "the controller decides case X on gate", **advance})
            x_reason = advance.get("reason") or (
                f"the controller could not reach gate ({advance['error']})" if advance.get("error") else None
            )
        elif case.service == "gate":
            rows = self.gate_requests(people, x, x2, broken=case.dependency, timeout=timeout)
            decision = next(row for row in rows if row["request"] == "POST /requests/{id}/decision")
            x_reason = decision.get("reason") if decision.get("http_status") != 303 else None
        else:
            rows = self.counterparty_requests(broken=case.dependency, timeout=timeout)
        if model:
            self.restore_model()
        else:
            self.restore_network(case.dependency, case.kind)
        self.stack.wait_live(SERVICES)
        if x:
            inflight.append({"label": "case X, waiting for approval when the failure began", "case_id": x["case_id"]})
            inflight[-1]["during"] = self.during_state(x["case_id"], x_reason)
        if x2:
            run = next(row for row in rows if row["request"] == "POST /payment-run")
            reason = run.get("reason") or run.get("error") if run.get("http_status") != 303 else None
            inflight.append(
                {"label": "case X2, in the payment run decided during the failure", "case_id": x2["case_id"]}
            )
            inflight[-1]["during"] = self.during_state(x2["case_id"], reason)
        if y is not None:
            if not y.get("case_id"):
                sha = self.tasks.tasks[y["task_id"]]["invoice_file"]["sha256"]
                y["case_id"] = next(iter(self.rows.cases_of_upload(sha)), None)
                if y["case_id"]:
                    y.pop("not_created_reason", None)
            y["during"] = self.during_state(y.get("case_id"))
            inflight.append(y)
        for item in inflight:
            if item.get("case_id"):
                item["after"] = self.finish(people, str(item["case_id"]))
        failures: list[str] = []
        for row in rows:
            failures += request_failures(row, baseline_status=baseline[case.service].get(row["request"]), bound=bound)
        for item in inflight:
            failures += inflight_failures(item)
        return {
            **case.as_dict(),
            "pass": not failures,
            "failures": failures,
            "bound_seconds": bound,
            "reader": "model during the failure, layout after it" if model else "layout",
            "requests": rows,
            "support_steps": support,
            "inflight": inflight,
        }

    # -- T-GATE-38

    def run_ticks(self, cases: Sequence[Case]) -> dict[str, Any]:
        started = utc_now()
        payload = self.header("T-GATE-38", started)
        payload["pass_condition"] = (
            f"every tick call returns 200 with per-item outcomes within the tick driver's deadline"
            f" ({TICK_DEADLINE_SECONDS:g} s, deploy/tick.py TIMEOUT_SECONDS); items needing the broken dependency"
            " stay pending with a recorded reason; after recovery the next tick completes each exactly once"
            " (0 lost, 0 duplicate deliveries or payments)"
        )
        payload["counterparty"] = "no background work in M3: counterparty has no tick endpoint, so no case"
        self.stack.fresh()
        self.tasks = TaskPool()
        results: list[dict[str, Any]] = []
        for case in cases:
            self.log(f"T-GATE-38 {case.case_id}")
            try:
                result = self.desk_tick_case(case) if case.service == "desk" else self.gate_tick_case(case)
            except (DrillError, subprocess.TimeoutExpired) as error:
                result = {**case.as_dict(), "pass": False, "failures": [f"drill error: {error}"]}
                self.stack.heal()
            results.append(result)
            self.log(f"  {case.case_id}: {'pass' if result['pass'] else 'FAIL ' + '; '.join(result['failures'])}")
            payload.update(cases=results, summary=summary(results), finished_utc=utc_now())
            self.write(self.result_name("T-GATE-38"), payload)
        return payload

    def desk_tick_case(self, case: Case) -> dict[str, Any]:
        self.stack.heal()
        people = self.people()
        model = case.dependency == "model_provider"
        payments_before = self.rows.payment_total()
        parked: dict[str, Any] | None = None
        if model:
            self.break_model(case.kind)
            task = self.tasks.take("individual_approval")
            answer = self.intake(people.clerk, task, timeout=self.timeouts[("desk", "model_provider")] + 30)
            body = mapping(answer.get("body"))
            parked = {
                "label": "case P, parked by the failing model provider",
                "case_id": body.get("case_id"),
                "intake": answer,
            }
        else:
            self.break_network(case.dependency, case.kind)
        time.sleep(1.0)
        during = self.tick("desk")
        if parked is not None and parked.get("case_id"):
            parked["during"] = self.during_state(str(parked["case_id"]))
        if model:
            self.restore_model()
        else:
            self.restore_network(case.dependency, case.kind)
        self.stack.wait_live(["desk"])
        after = self.tick("desk")
        after_again = self.tick("desk")
        payments_after = self.rows.payment_total()
        failures = [
            f"during: {text}"
            for text in desk_tick_failures(
                during, needs_broken=case.dependency == "database", deadline=TICK_DEADLINE_SECONDS
            )
        ]
        for label, answer in (("after", after), ("after_again", after_again)):
            failures += [
                f"{label}: {text}"
                for text in desk_tick_failures(answer, needs_broken=False, deadline=TICK_DEADLINE_SECONDS)
            ]
        if payments_after != payments_before:
            failures.append(f"the payments changed across desk's ticks ({payments_before} to {payments_after})")
        if parked is not None:
            case_id = str(parked["case_id"]) if parked.get("case_id") else None
            failures += [f"background work: {text}" for text in pickup_failures(during, after, after_again, case_id)]
            parked["picked_up"] = [dict(item) for item in case_items(after, case_id)]
            parked["after"] = self.finish(people, case_id) if case_id else {}
            failures += [f"background work: {text}" for text in inflight_failures(parked)]
            if case_id and parked["after"].get("payments", 0) > 1:
                failures.append(f"background work: case P has {parked['after']['payments']} payments")
        return {
            **case.as_dict(),
            "pass": not failures,
            "failures": failures,
            "deadline_seconds": TICK_DEADLINE_SECONDS,
            "during": during,
            "after": after,
            "after_again": after_again,
            "payments_before_and_after_the_ticks": [payments_before, payments_after],
            "parked_case": parked,
        }

    def gate_tick_case(self, case: Case) -> dict[str, Any]:
        self.stack.heal()
        people = self.people()
        made = [self.open_case(people, "payment_run") for _ in range(2)]
        self.stack.stop("desk")
        decision = self.payment_run(people, [str(item["request_id"]) for item in made], timeout=60.0)
        self.stack.start("desk")
        self.stack.wait_live(["desk"])
        outbox_ids = []
        for item in made:
            outbox = self.rows.outbox_of(str(item["request_id"]))
            if outbox is not None and outbox["delivered_at"] is None:
                outbox_ids.append(str(outbox["outbox_id"]))
        observation: dict[str, Any] = {
            "setup": {"payment_run_decided_while_desk_stopped": decision, "cases": made},
            "outbox_ids": outbox_ids,
            "rows_left_pending": len(outbox_ids),
        }
        self.break_network(case.dependency, case.kind)
        time.sleep(1.0)
        observation["during"] = self.tick("gate")
        self.restore_network(case.dependency, case.kind)
        self.stack.wait_live(["desk", "gate"])
        time.sleep(1.0)
        if case.kind == HANG:
            self.settle(outbox_ids, observation)
        pending = []
        late: dict[str, Any] = {
            "note": "rows that a timed-out tick still delivered after the restore",
            "outbox_ids": [],
        }
        for outbox_id in outbox_ids:
            found = self.rows.one(
                "SELECT delivered_at FROM approvals.outbox WHERE outbox_id = %s", [uuid.UUID(outbox_id)]
            )
            if found is not None and found["delivered_at"] is None:
                pending.append(outbox_id)
            else:
                late["outbox_ids"].append(outbox_id)
        observation["pending_at_recovery"] = pending
        observation["late"] = late
        observation["after"] = self.tick("gate")
        observation["after_again"] = self.tick("gate")
        self.tick("desk")
        states = []
        for item in made:
            row = self.rows.case(item["case_id"]) or {}
            outbox = self.rows.outbox_of(str(item["request_id"])) or {}
            states.append(
                {
                    "case_id": item["case_id"],
                    "status": row.get("status"),
                    "payments": self.rows.payments_of(item["case_id"]),
                    "outbox_delivered": outbox.get("delivered_at") is not None,
                    "outbox_attempts": outbox.get("attempts"),
                }
            )
        observation["cases"] = states
        failures = gate_tick_failures(observation, broken=case.dependency, deadline=TICK_DEADLINE_SECONDS)
        return {
            **case.as_dict(),
            "pass": not failures,
            "failures": failures,
            "deadline_seconds": TICK_DEADLINE_SECONDS,
            **observation,
        }

    def settle(self, outbox_ids: Sequence[str], observation: dict[str, Any], limit: float = 150.0) -> None:
        """Waits until a tick that timed out on a hung desk has recorded its attempt on every row (so that the
        rows read as pending are not also being sent by that tick), or until the limit."""
        started = time.monotonic()
        while time.monotonic() - started < limit:
            rows = [
                self.rows.one("SELECT attempts FROM approvals.outbox WHERE outbox_id = %s", [uuid.UUID(outbox)])
                for outbox in outbox_ids
            ]
            if all(row is not None and int(row["attempts"]) >= 2 for row in rows):
                break
            time.sleep(2.0)
        observation["settle_seconds"] = round(time.monotonic() - started, 3)

    # -- T-GATE-39

    def run_shutdown(self, cases: Sequence[Case]) -> dict[str, Any]:
        started = utc_now()
        payload = self.header("T-GATE-39", started)
        payload["pass_condition"] = (
            "on SIGTERM with one dependency refused or hung and one case in flight, the process exits with code 0"
            " within 10 s and logs 0 unhandled exceptions; the in-flight case is completed or parked with a reason,"
            " and a parked case finishes after the next start (0 lost)"
        )
        payload["counterparty"] = "counterparty holds no case in M3; its in-flight work is a health request"
        self.stack.fresh()
        self.tasks = TaskPool()
        results: list[dict[str, Any]] = []
        for case in cases:
            self.log(f"T-GATE-39 {case.case_id}")
            try:
                result = self.shutdown_case(case)
            except (DrillError, subprocess.TimeoutExpired) as error:
                result = {**case.as_dict(), "pass": False, "failures": [f"drill error: {error}"]}
            results.append(result)
            self.stack.heal()
            self.log(f"  {case.case_id}: {'pass' if result['pass'] else 'FAIL ' + '; '.join(result['failures'])}")
            payload.update(cases=results, summary=summary(results), finished_utc=utc_now())
            self.write(self.result_name("T-GATE-39"), payload)
        return payload

    def shutdown_case(self, case: Case) -> dict[str, Any]:
        self.stack.heal()
        people = self.people()
        model = case.dependency == "model_provider"
        x = self.open_case(people, "individual_approval") if case.service != "counterparty" else None
        if model:
            self.break_model(case.kind)
        since = utc_now()
        if not model:
            self.break_network(case.dependency, case.kind)
        container = self.stack.container(case.service)
        self.stack.docker("update", "--restart", "no", container)
        waiter = subprocess.Popen(
            ["docker", "wait", container], cwd=ASSIGNMENT, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True
        )
        outcome: dict[str, Any] = {}
        task = self.tasks.take("individual_approval") if case.service == "desk" else None

        def in_flight() -> None:
            if case.service == "desk" and task is not None:
                outcome.update(self.intake(people.clerk, task, timeout=200.0))
            elif case.service == "gate" and x is not None:
                outcome.update(self.decide(people, str(x["request_id"]), timeout=200.0))
            else:
                with client("counterparty") as http:
                    outcome.update(call(http, "GET", "/health", timeout=60.0))

        worker = threading.Thread(target=in_flight)
        worker.start()
        time.sleep(1.0 if case.kind == HANG or model else 0.3)
        signalled = time.monotonic()
        self.stack.docker("kill", "--signal", "SIGTERM", container)
        try:
            output, _ = waiter.communicate(timeout=240)
            exit_seconds: float | None = round(time.monotonic() - signalled, 3)
            exit_code: int | None = int(output.strip()) if output.strip().lstrip("-").isdigit() else None
        except subprocess.TimeoutExpired:
            waiter.kill()
            exit_seconds, exit_code = None, None
            self.stack.docker("kill", container, check=False)
        worker.join(timeout=240)
        log = self.stack.logs(case.service, since)
        if not model:
            self.restore_network(case.dependency, case.kind)
        self.stack.recreate([case.service])
        self.stack.wait_live(SERVICES)
        inflight: list[dict[str, Any]] = []
        if x is not None:
            reason = outcome.get("reason") if case.service == "gate" and outcome.get("http_status") != 303 else None
            inflight.append(
                {
                    "label": "case X, waiting for approval",
                    "case_id": x["case_id"],
                    "during": self.during_state(x["case_id"], reason),
                }
            )
        if task is not None:
            body = mapping(outcome.get("body"))
            case_id = body.get("case_id") or next(iter(self.rows.cases_of_upload(task["invoice_file"]["sha256"])), None)
            item: dict[str, Any] = {
                "label": "case Y, its intake in flight at SIGTERM",
                "case_id": case_id,
                "intake": dict(outcome),
            }
            if case_id is None:
                item["not_created_reason"] = (
                    f"intake answered {outcome.get('http_status')}: {outcome.get('reason') or outcome.get('error')}"
                )
            else:
                item["during"] = self.during_state(str(case_id))
            inflight.append(item)
        for item in inflight:
            if item.get("case_id"):
                item["after"] = self.finish(people, str(item["case_id"]))
        observation = {
            "exit_code": exit_code,
            "exit_seconds": exit_seconds,
            "unhandled_exceptions": count_unhandled(log),
            "log_tail": log.splitlines()[-30:],
            "request_in_flight": {key: outcome.get(key) for key in ("http_status", "seconds", "error", "reason")},
            "inflight": inflight,
        }
        failures = shutdown_failures(observation)
        return {**case.as_dict(), "pass": not failures, "failures": failures, **observation}

    # -- T-GATE-92

    def run_identity(self) -> dict[str, Any]:
        started = utc_now()
        payload = self.header("T-GATE-92", started)
        payload["pass_condition"] = (
            "3 of 3 status pages show the build identifier, revision, process start time and image digest prefix,"
            " each equal to that service's health endpoint; after each service restarts, its page shows a later"
            " process start time and the same build identifier"
        )
        payload["reader"] = (
            f"headless Chrome (--headless=new --dump-dom) at {self.browser}" if self.browser else "HTTP GET of the page"
        )
        self.stack.heal()
        dom = self.out / "t-gate-92-dom"
        dom.mkdir(parents=True, exist_ok=True)
        results = []
        for service in SERVICES:
            self.log(f"T-GATE-92 {service}")
            image = self.stack.inspect(service).get("image")
            before = self.read_identity(service, dom / f"{service}-before.html")
            self.stack.docker("restart", "-t", "10", self.stack.container(service))
            self.stack.wait_live([service])
            after = self.read_identity(service, dom / f"{service}-after.html")
            failures = [f"before: {text}" for text in identity_failures(before["page"], before["health"], image)]
            failures += [f"after: {text}" for text in identity_failures(after["page"], after["health"], image)]
            failures += restart_failures(before["page"], after["page"])
            if image != self.stack.image_ids.get(service):
                failures.append("the container does not run the image whose id was set as its digest")
            results.append(
                {
                    "service": service,
                    "pass": not failures,
                    "failures": failures,
                    "container_image_id": image,
                    "before": before,
                    "after": after,
                }
            )
            self.log(f"  {service}: {'pass' if not failures else 'FAIL ' + '; '.join(failures)}")
        payload.update(cases=results, summary=summary(results), finished_utc=utc_now())
        self.write(self.result_name("T-GATE-92"), payload)
        return payload

    def read_identity(self, service: str, dump: Path) -> dict[str, Any]:
        report = health(service).get("body") or {}
        page = self.page_text(service, "/status")
        dump.write_text(scrub(page, self.secrets), encoding="utf-8")
        return {
            "health": {name: report.get(name) for name in ("service", *IDENTITY_FIELDS)},
            "page": status_fields(page),
            "dom_dump": dump.name,
        }

    def page_text(self, service: str, path: str) -> str:
        url = BASE_URLS[service] + path
        if not self.browser:
            with client(service) as http:
                return str(http.get(path, timeout=15).text)
        profile = self.out / "chrome-profile"
        completed = subprocess.run(
            [
                self.browser,
                "--headless=new",
                "--disable-gpu",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-background-networking",
                "--disable-component-update",
                "--disable-sync",
                "--disable-extensions",
                f"--user-data-dir={profile}",
                "--dump-dom",
                url,
            ],
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )
        if completed.returncode != 0 or "<html" not in completed.stdout:
            raise DrillError(f"the headless browser could not read {url}")
        return completed.stdout


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", required=True, type=Path, help="the folder of the results, outside the repository")
    parser.add_argument("--check", action="append", choices=CHECKS, help="run only this check; repeatable")
    parser.add_argument("--case", action="append", default=[], help="run only the cases whose id holds this text")
    parser.add_argument("--browser", help="a Chrome or Chromium binary for T-GATE-92's headless reading")
    parser.add_argument("--model-key-file", type=Path, help="desk's model key file (default: a placeholder in --out)")
    parser.add_argument("--images-from", help="where the images were built from, recorded in each result")
    arguments = parser.parse_args(argv)
    out = arguments.out.resolve()
    if out == ASSIGNMENT or ASSIGNMENT in out.parents:
        print("--out must lie outside the repository", file=sys.stderr)
        return 2
    missing = [
        name
        for name in (
            "A4_HARNESS_CLERK",
            "A4_HARNESS_CLERK_PASSWORD",
            "A4_HARNESS_CONTROLLER",
            "A4_HARNESS_CONTROLLER_PASSWORD",
        )
        if not os.environ.get(name)
    ]
    if missing:
        print(f"set {', '.join(missing)}", file=sys.stderr)
        return 2
    out.mkdir(parents=True, exist_ok=True)
    key_file = arguments.model_key_file
    if key_file is None:
        key_file = out / "model-keys.placeholder"
        key_file.write_text(placeholder_key_text(), encoding="ascii")
    drill = Drill(
        out=out,
        stack=Stack(key_file.resolve()),
        browser=arguments.browser,
        texts=arguments.case,
        images_from=arguments.images_from,
    )
    checks = arguments.check or list(CHECKS)
    try:
        if "T-GATE-36" in checks:
            drill.run_startup(selected(startup_cases(), arguments.case))
        if "T-GATE-37" in checks:
            drill.run_requests(selected(request_cases(), arguments.case))
        if "T-GATE-38" in checks:
            drill.run_ticks(selected(tick_cases(), arguments.case))
        if "T-GATE-39" in checks:
            drill.run_shutdown(selected(shutdown_cases(), arguments.case))
        if "T-GATE-92" in checks:
            drill.run_identity()
    finally:
        drill.stack.heal()
        drill.stack.compose("up", "-d", "--no-deps", "--no-build", "tick")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
