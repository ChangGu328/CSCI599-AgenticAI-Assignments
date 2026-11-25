"""The shared parts of the live checks of the deployed skeleton (deploy/cloud/live.py).

A live check writes one JSON result (schema a4-live-check/1): the check id, the subcommand, the time,
one entry per criterion of the check's pass condition with the measured values and a pass that is
true, false or null (null: not measured, with the reason), and the overall pass, which is true only
when every criterion passed. The writer redacts the project id, the project number and the service
URLs with records.project_redactor, then replaces any Cloud Run address that is left (a service
answers on two address forms), refuses a result that still holds the project id, the project number
or a run.app address, refuses a value shaped like a credential (records.render) and never
overwrites a file.

Every gcloud read here uses a value-free output: listings projected to names, labels, service
accounts, digests and times, IAM policies (members and roles) and secret metadata. No command of
the live checks reads a secret value; the access and identity tokens that some checks need stay in
memory and never reach a result.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import commands, names
from .records import ASSIGNMENT_DIR, project_redactor, render, utc_now
from .runner import Outcome, Runner, shown

SCHEMA = "a4-live-check/1"
# The record of the complete M3 deploy, whose image digests the inventory compares (T-DEP-13).
DEPLOY_RECORD = Path("planning/evidence/m3-deploy-phase2-record-20261125.json")
ERROR_TAIL_LIMIT = 400
_RUN_APP_URL = re.compile(r"https?://[A-Za-z0-9.-]+\.run\.app")
_RUN_APP_HOST = re.compile(r"[A-Za-z0-9.-]+\.run\.app")
_FRACTION = re.compile(r"\.(\d+)")
_OFFSET = re.compile(r"([+-]\d{2}):?(\d{2})$")


class LiveCheckError(RuntimeError):
    """A live check could not run or its result could not be written safely."""


@dataclass
class Criterion:
    """One clause of a pass condition: what was measured and whether it passed (None: not measured)."""

    id: str
    clause: str
    passed: bool | None
    measured: Any = None
    note: str | None = None

    def as_json(self) -> dict[str, Any]:
        entry: dict[str, Any] = {"id": self.id, "clause": self.clause, "passed": self.passed, "measured": self.measured}
        if self.note:
            entry["note"] = self.note
        return entry


@dataclass
class Live:
    """The project of a live check, the runner of its commands and the reads it made."""

    project: str
    runner: Runner
    number: str | None = None
    urls: dict[str, str] = field(default_factory=dict)
    reads: list[dict[str, Any]] = field(default_factory=list)

    def run(self, argv: Sequence[str], *, keep_error: bool = True) -> Outcome:
        """Runs a command and notes it (command, exit status and, on failure, the redacted error tail)."""
        outcome = self.runner.run(argv)
        entry: dict[str, Any] = {"command": shown(argv), "exit_status": outcome.returncode}
        if not outcome.ok and keep_error:
            entry["error"] = outcome.error_tail(4)[-ERROR_TAIL_LIMIT:]
        self.reads.append(entry)
        return outcome

    def json(self, argv: Sequence[str]) -> tuple[Any, str | None]:
        """The parsed JSON output of a command, or None and the reason."""
        outcome = self.run(argv)
        if not outcome.ok:
            return None, f"exit status {outcome.returncode}: {outcome.error_tail(2)[-ERROR_TAIL_LIMIT:]}"
        try:
            return json.loads(outcome.stdout or "null"), None
        except ValueError:
            return None, "the output is not JSON"

    def value(self, argv: Sequence[str]) -> tuple[str | None, str | None]:
        """The stripped standard output of a command, or None and the reason."""
        outcome = self.run(argv)
        if not outcome.ok:
            return None, f"exit status {outcome.returncode}: {outcome.error_tail(2)[-ERROR_TAIL_LIMIT:]}"
        return outcome.stdout.strip(), None

    def read_number(self) -> str | None:
        """Reads the project number for the redactor; without it every long digit run is redacted."""
        number, _ = self.value(commands.project_number(self.project))
        self.number = number if number and number.isdigit() else None
        return self.number

    def read_urls(self, services: Sequence[str] = names.SERVICES) -> dict[str, str]:
        """Reads the URL of each service (value(status.url)); kept for the requests and the redactor."""
        for service in services:
            url, _ = self.value(commands.service_url(self.project, service))
            if url and url.startswith("https://"):
                self.urls[names.IMAGE_OF_SERVICE[service]] = url.rstrip("/")
        return dict(self.urls)


def dig(data: Any, *keys: str | int) -> Any:
    """The value under the keys of nested mappings and lists, or None."""
    for key in keys:
        if isinstance(key, int):
            if not isinstance(data, list) or not -len(data) <= key < len(data):
                return None
            data = data[key]
        elif isinstance(data, Mapping):
            data = data.get(key)
        else:
            return None
    return data


def items(data: Any) -> list[Mapping[str, Any]]:
    """The mappings of a JSON list (a listing); anything else is empty."""
    return [item for item in data if isinstance(item, Mapping)] if isinstance(data, list) else []


def labels_of(value: Any) -> dict[str, str]:
    return {str(key): str(item) for key, item in value.items()} if isinstance(value, Mapping) else {}


def last_segment(path: str) -> str:
    return path.rstrip("/").rsplit("/", 1)[-1]


def account_id(email: str) -> str:
    return email.split("@", 1)[0]


def parse_time(text: Any) -> datetime | None:
    """A UTC time from the forms gcloud prints (Z or an offset, up to nine fractional digits), or None."""
    if not isinstance(text, str) or not text.strip():
        return None
    value = text.strip().replace("Z", "+00:00")
    value = _OFFSET.sub(lambda match: f"{match.group(1)}:{match.group(2)}", value)
    value = _FRACTION.sub(lambda match: "." + match.group(1)[:6].ljust(6, "0"), value, count=1)
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed.astimezone(UTC) if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def scrub_run_app(text: str) -> str:
    """Replaces every Cloud Run address that the redactor did not know."""
    return _RUN_APP_HOST.sub("<run-app-host>", _RUN_APP_URL.sub("<run-app-url>", text))


def leaks(text: str, project: str, number: str | None) -> list[str]:
    """What a written result must not hold: the project id, the project number, a run.app address."""
    found = []
    if project and project in text:
        found.append("the project id")
    if number and number in text:
        found.append("the project number")
    if "run.app" in text:
        found.append("a run.app address")
    return found


def result(check: str, subcommand: str, criteria: Sequence[Criterion], **extra: Any) -> dict[str, Any]:
    """The result record: passed only when every criterion passed; complete when every one was measured."""
    record: dict[str, Any] = {
        "schema": SCHEMA,
        "check": check,
        "subcommand": subcommand,
        "recorded_at_utc": utc_now(),
        "project": "the dedicated Assignment 4 project; its id, number and service URLs are redacted",
        "criteria": [criterion.as_json() for criterion in criteria],
        "complete": all(criterion.passed is not None for criterion in criteria),
        "passed": bool(criteria) and all(criterion.passed is True for criterion in criteria),
    }
    record.update(extra)
    return record


def write_result(path: Path, record: Mapping[str, Any], live: Live) -> str:
    """Writes the redacted result to a new file and returns its text; raises LiveCheckError when a value
    that must not be kept is left, and records.CredentialShapeError on a credential shape."""
    redactor = project_redactor(live.project, live.number, live.urls)
    text = scrub_run_app(render(record, redactor))
    found = leaks(text, live.project, live.number)
    if found:
        raise LiveCheckError(f"the result still holds {', '.join(found)}; nothing was written")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="ascii") as handle:
        handle.write(text)
    return text


def load_deploy_record(path: Path = DEPLOY_RECORD) -> dict[str, Any]:
    """The redacted deploy record (relative paths are read from the assignment directory)."""
    full = path if path.is_absolute() else ASSIGNMENT_DIR / path
    data = json.loads(full.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise LiveCheckError("the deploy record is not a JSON object")
    return data


def digest_of(image_reference: Any) -> str | None:
    """The sha256 digest of an image reference such as <path>@sha256:<hex>."""
    if not isinstance(image_reference, str) or "@" not in image_reference:
        return None
    digest = image_reference.rsplit("@", 1)[1]
    return digest if digest.startswith("sha256:") else None
