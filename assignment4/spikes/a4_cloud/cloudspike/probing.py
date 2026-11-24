"""Shared parts of the local probe clients: context, gcloud reads, calls, summaries and the gate.

The probes run on the coordinator's machine. They call the services with the identity token of the
person who runs them (`gcloud auth print-identity-token`), held in memory only, and read the cloud
with read-only gcloud commands. Two probes also act: A-1 forces one new revision of gate and A-8
executes the scheduler stand-in job, both resources of the approved list.
"""

from __future__ import annotations

import json
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from importlib import metadata
from typing import Any, TextIO

import httpx

from . import commands, names
from .commands import Argv
from .evidence import SCHEMA, Redactor, project_redactor, utc_now
from .runner import Runner, shown

SERVICE_HEADER = "x-spike-service"
REVISION_HEADER = "x-spike-revision"
# The text of an answer that is not JSON (an error page, as a rule) is kept to this many characters,
# after redaction.
BODY_TEXT_LIMIT = 500
# The fields of the services' health answer that the container writes itself (service.Endpoints.health).
HEALTH_FIELDS = ("service", "role", "revision", "process", "uptime_seconds", "requests_before")


class ProbeError(RuntimeError):
    """A probe could not continue; the message names the command or call that failed."""


@dataclass(frozen=True)
class Condition:
    """One condition of a numeric gate, with what was observed."""

    name: str
    description: str
    passed: bool
    observed: Any = None


def gate(conditions: Sequence[Condition]) -> dict[str, Any]:
    return {
        "passed": bool(conditions) and all(condition.passed for condition in conditions),
        "conditions": [asdict(condition) for condition in conditions],
    }


@dataclass(frozen=True)
class Answer:
    """A service's answer to one probe call."""

    status: int
    body: Any
    elapsed_ms: float
    served_by: str | None
    revision: str | None


def dig(data: Any, *keys: str) -> Any:
    """data[k1][k2]... or None when a level is missing or not a mapping."""
    for key in keys:
        if not isinstance(data, Mapping):
            return None
        data = data.get(key)
    return data


def mapping(value: Any) -> Mapping[str, Any]:
    """The value when it is a mapping, else an empty one: a record holds whatever a service answered."""
    return value if isinstance(value, Mapping) else {}


@dataclass
class ProbeContext:
    project: str
    runner: Runner
    http: httpx.Client
    token: str = field(repr=False)
    urls: dict[str, str]
    project_number: str
    out: TextIO = sys.stdout
    sleep: Callable[[float], None] = time.sleep

    def say(self, line: str) -> None:
        print(line, file=self.out, flush=True)

    def gcloud_text(self, argv: Argv) -> str:
        outcome = self.runner.run(argv)
        if not outcome.ok:
            raise ProbeError(f"{shown(argv)} failed with exit status {outcome.returncode}\n{outcome.error_tail()}")
        return outcome.stdout.strip()

    def gcloud_json(self, argv: Argv) -> Any:
        text = self.gcloud_text(argv)
        try:
            return json.loads(text) if text else None
        except ValueError as error:
            raise ProbeError(f"{shown(argv)} did not print JSON") from error

    def call(
        self, service: str, method: str, path: str, payload: Mapping[str, Any] | None = None, timeout: float = 120.0
    ) -> Answer:
        url = self.urls[service].rstrip("/") + path
        started = time.perf_counter()
        try:
            response = self.http.request(
                method, url, json=payload, headers={"Authorization": f"Bearer {self.token}"}, timeout=timeout
            )
        except httpx.HTTPError as error:
            raise ProbeError(f"{method} {path} on {service} failed: {type(error).__name__}") from error
        elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
        try:
            body: Any = response.json()
        except ValueError:  # redacted before it is cut, so that an identifier across the cut is replaced whole
            body = {"text": self.redactor().excerpt(response.text, BODY_TEXT_LIMIT)}
        return Answer(
            response.status_code,
            body,
            elapsed_ms,
            response.headers.get(SERVICE_HEADER),
            response.headers.get(REVISION_HEADER),
        )

    def redactor(self) -> Redactor:
        return project_redactor(self.project, self.project_number, _by_role(self.urls))


def _by_role(urls: Mapping[str, str]) -> dict[str, str]:
    """The service URLs keyed by role, which names their placeholders (<desk-url>, <gate-host>)."""
    return {commands.ROLE_OF_SERVICE.get(service, service): url for service, url in urls.items()}


@dataclass
class Identity:
    """What the redactor of a record must know. open_context fills it as it reads, so that a probe
    that stops before its context is complete still redacts everything it read."""

    project: str
    project_number: str | None = None
    urls: dict[str, str] = field(default_factory=dict)

    def redactor(self) -> Redactor:
        return project_redactor(self.project, self.project_number, _by_role(self.urls))


def context_plan(project: str) -> list[str]:
    """The dry-run lines of what every probe reads first: open_context, then the service descriptions."""
    return [
        f"read: {shown(commands.project_number(project))}",
        *(f"read: {shown(commands.service_url(project, service))}" for service in names.SERVICES),
        f"read: {shown(commands.identity_token())} (the token is kept in memory only)",
        *(f"read: {shown(commands.describe_service(project, service))}" for service in names.SERVICES),
    ]


def open_context(
    project: str, runner: Runner, http: httpx.Client, out: TextIO = sys.stdout, identity: Identity | None = None
) -> ProbeContext:
    """Reads the project number, the two service URLs and the caller's identity token, keeping the
    first two in `identity` as soon as each is read (the token is never kept there)."""
    known = identity if identity is not None else Identity(project)

    def read(argv: Argv) -> str:
        outcome = runner.run(argv)
        if not outcome.ok or not outcome.stdout.strip():
            raise ProbeError(f"{shown(argv)} failed with exit status {outcome.returncode}\n{outcome.error_tail()}")
        return outcome.stdout.strip()

    number = read(commands.project_number(project))
    known.project_number = number
    for service in names.SERVICES:
        known.urls[service] = read(commands.service_url(project, service))
    token = read(commands.identity_token())
    return ProbeContext(
        project=project, runner=runner, http=http, token=token, urls=dict(known.urls), project_number=number, out=out
    )


def package_versions(packages: Sequence[str] = ("a2a-sdk", "google-auth", "httpx")) -> dict[str, str]:
    versions = {}
    for package in packages:
        try:
            versions[package] = metadata.version(package)
        except metadata.PackageNotFoundError:
            versions[package] = "not installed"
    return versions


def new_record(spike: str, check_ids: Sequence[str]) -> dict[str, Any]:
    """The envelope every spike record shares; T-DEP-02 compares the service names across records."""
    return {
        "schema": SCHEMA,
        "spike": spike,
        "check_ids": list(check_ids),
        "mode": "live",
        "region": names.REGION,
        "services": list(names.SERVICES),
        "started_at_utc": utc_now(),
        "probe_package_versions": package_versions(),
    }


def service_summary(description: Mapping[str, Any]) -> dict[str, Any]:
    """The fields of a service description that the checks read, and nothing else: no creator,
    no raw annotations. cpu_throttling is kept as gcloud wrote it; check T-DEP-02 requires the
    string "true" there (CPU only during requests) and fails every other value."""
    template = dig(description, "spec", "template") or {}
    annotations = dig(template, "metadata", "annotations") or {}
    service_annotations = dig(description, "metadata", "annotations") or {}
    containers = dig(template, "spec", "containers") or [{}]
    container = containers[0] if isinstance(containers, list) and containers else {}
    labels = dig(description, "metadata", "labels") or {}
    return {
        "name": dig(description, "metadata", "name"),
        "created_at": dig(description, "metadata", "creationTimestamp"),
        "labels": {key: labels[key] for key in names.LABELS if key in labels},
        "latest_ready_revision": dig(description, "status", "latestReadyRevisionName"),
        "cpu_throttling": annotations.get("run.googleapis.com/cpu-throttling"),
        "startup_cpu_boost": annotations.get("run.googleapis.com/startup-cpu-boost"),
        "min_scale": annotations.get("autoscaling.knative.dev/minScale"),
        "max_scale": annotations.get("autoscaling.knative.dev/maxScale"),
        "ingress": service_annotations.get("run.googleapis.com/ingress"),
        "invoker_iam_disabled": service_annotations.get("run.googleapis.com/invoker-iam-disabled"),
        "service_account": dig(template, "spec", "serviceAccountName"),
        "container_concurrency": dig(template, "spec", "containerConcurrency"),
        "image": dig(container, "image"),
        "cpu_limit": dig(container, "resources", "limits", "cpu"),
        "memory_limit": dig(container, "resources", "limits", "memory"),
    }


def describe_services(ctx: ProbeContext) -> list[dict[str, Any]]:
    return [
        service_summary(ctx.gcloud_json(commands.describe_service(ctx.project, service))) for service in names.SERVICES
    ]


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def health_answer_problem(service: str, answer: Answer) -> str | None:
    """Why an answer to GET names.HEALTH_PATH did not come from the service's own container, or None
    when it did. Cloud Run's front end answers some paths itself, with its own error page: such an
    answer lacks the header that the container sets on every response, and its body lacks the
    fields of the health endpoint."""
    role = commands.ROLE_OF_SERVICE.get(service, service)
    if answer.served_by is None:
        return (
            f"HTTP {answer.status} without the {SERVICE_HEADER} header that the container sets on every "
            "response: the platform answered, not the container"
        )
    if answer.served_by != role:
        return f"the container that answered names the role {answer.served_by!r}, not {role!r}"
    if answer.status != 200:
        return f"the container answered HTTP {answer.status}"
    body = answer.body
    if not isinstance(body, Mapping):
        return "the answer is not a JSON object"
    missing = [name for name in HEALTH_FIELDS if name not in body]
    if missing:
        return f"the body lacks the health endpoint's own fields: {', '.join(missing)}"
    if body.get("service") != service or body.get("role") != role:
        return f"the body names the service {body.get('service')!r} and the role {body.get('role')!r}"
    if not _is_number(body.get("uptime_seconds")):
        return "uptime_seconds is not a number"
    requests_before = body.get("requests_before")
    if not (isinstance(requests_before, int) and not isinstance(requests_before, bool) and requests_before >= 0):
        return "requests_before is not a non-negative integer"
    return None


def health(ctx: ProbeContext) -> dict[str, Any]:
    """Each service's answer to GET names.HEALTH_PATH, with the package versions it runs: the body when
    the service's own container answered, otherwise what came back, marked as not measured with the
    reason."""
    results: dict[str, Any] = {}
    for service in names.SERVICES:
        answer = ctx.call(service, "GET", names.HEALTH_PATH)
        problem = health_answer_problem(service, answer)
        if problem is None:
            results[service] = answer.body
        else:
            results[service] = {"measured": False, "reason": problem, "status": answer.status, "body": answer.body}
    return results
