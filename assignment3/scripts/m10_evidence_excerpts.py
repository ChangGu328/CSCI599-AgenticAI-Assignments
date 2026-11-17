#!/usr/bin/env python3
"""Evidence excerpts of M10 for the submission ZIP (SUBMISSION_CHECKLIST Section 2, items 2
and 8; T-SUB-05, T-MEM-10, T-MEM-12, T-MEM-14, T-DOC-07, T-PRO-09, T-ROUTE-08).

Reads the window export of the M9 window tool (a git-ignored directory
``.artifacts/m9/export-<stamp>/``) and the stored window evidence in ``planning/evidence``,
and writes metadata-only excerpt files into ``deployment-evidence/`` and
``feature-matrix/``. The ``README.md`` of each directory is written by hand; this tool never
writes one.

    python3 scripts/m10_evidence_excerpts.py --export DIR --project-number NUMBER
        [--project-id ID] [--evidence-dir DIR] [--deployment-dir DIR]
        [--feature-dir DIR] [--dry-run]

What it does, in order:

1. Checks every file of the export against the SHA-256 and the record count in its
   ``export.json``, finds the one reconciliation record whose export summary digest is
   that of ``export.json``, and checks that the recorded window bounds are the export's.
2. Builds every output in memory from fixed fields: timestamps, kinds, counts, boot ids,
   reasons, outcomes and model names. The export holds no message body or mail subject,
   and no free-text field of a ledger record is copied.
3. Redacts the state and build bucket names to ``csci599-a3-<role>-<number>``.
4. Checks every output line. A line is refused when it holds the project number, the
   project id (when given), an at sign, ``run.app``, an address of the form 100.x.y.z,
   ``Bearer``, ``BEGIN``, ``PRIVATE KEY``, a key-shaped token, a number of 10 or more
   digits, a URL with a host after its scheme, a non-ASCII character, or (in a ``.json``
   file) the file name of a tool under ``scripts/``. One refused line refuses the run.
5. Writes the files only when every line passed, each through a rename.

The output is deterministic: the same inputs give the same bytes, so a second run with the
same inputs changes nothing.

Exit status: 0 written (with ``--dry-run``: every check passed, nothing written); 2 usage;
3 refused, nothing written. A refusal names the file, the line and the rule, never the
value.

Standard library only. Runs under ``python3`` 3.13 or newer. It sends nothing, starts no
program and runs no cloud command.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import sys
import tempfile
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_EVIDENCE_DIR = ROOT / "planning" / "evidence"
DEFAULT_DEPLOYMENT_DIR = ROOT / "deployment-evidence"
DEFAULT_FEATURE_DIR = ROOT / "feature-matrix"
EVIDENCE_PREFIX = "planning/evidence/"

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_REFUSED = 3

Record = dict[str, Any]

# --- Inputs ------------------------------------------------------------------------------

# Export files this tool reads, as ``<name>.jsonl``. Every file that ``export.json`` lists
# is checked against its SHA-256, whether it is read or not.
REQUIRED_EXPORT_FILES: tuple[str, ...] = (
    "logs-heartbeat",
    "logs-lifecycle",
    "logs-dependency-state",
    "logs-job-run",
    "logs-routing",
    "logs-state-change",
    "logs-sync",
    "logs-platform",
    "logs-requests",
    "logs-audit",
    "instance-conditions",
    "bucket-heartbeat",
    "bucket-snapshots",
    "bucket-markers",
    "ledger-activity",
    "ledger-deliveries",
)
EXPORT_FILE_NAME = re.compile(r"[a-z0-9-]{1,64}")

# Stored evidence read by a fixed name. The reconciliation, the export record and the
# window-end record are found from the export itself (see ``load_context``).
EVIDENCE_FILES: dict[str, str] = {
    "freeze": "m7-freeze-and-window-start-20261115.json",
    "deployed_checks": "m7-deployed-checks-20261115.json",
    "m7_acceptance": "m7-acceptance-20261115.json",
    "m5_open_clauses": "m5-open-clauses-20261113.json",
    "switch_pause": "m9-restart-switch-pause-20261117.json",
    "router_live": "m2-router-live-test-20261111.json",
    "exit_reconciliation": "m1-m3-exit-check-reconciliation-20261112.json",
    "open_clauses": "m1-m3-open-clauses-v2-20261113.json",
    "google_live": "m4-google-live-run-adr-0035-rows-20261114.json",
    "m6_acceptance": "m6-acceptance-20261115.json",
    "calendar_seeds": "m9-window-calendar-seeds-20261116.json",
}
RECONCILIATION_GLOB = "m9-window-reconciliation-*.json"
EXPORT_RECORD_GLOB = "m9-window-export-*.json"
WINDOW_END_NAME = re.compile(r"m9-window-end-[0-9]{8}T[0-9]{6}Z\.json")

# Fields kept from each kind of record. Anything else in a record is dropped.
HEARTBEAT_FIELDS = (
    "ts",
    "kind",
    "bootId",
    "buildId",
    "imageDigest",
    "status",
    "chatAvailable",
    "restartSwitch",
    "uptimeSeconds",
    "dependencies",
    "processes",
    "googleTokenCreated",
)
HEARTBEAT_OBJECT_FIELDS = ("ts", "kind", "bootId", "name")
SNAPSHOT_FIELDS = (
    "ts",
    "kind",
    "event",
    "bootId",
    "outcome",
    "ok",
    "snapshot_id",
    "previous_snapshot_id",
    "files",
    "uploaded_blobs",
    "reused_blobs",
    "carried_forward",
    "duration_ms",
    "error_type",
)
FINAL_SNAPSHOT_FIELDS = ("ts", "kind", "event", "bootId", "outcome", "snapshot_id", "waited_ms")
RESTORE_FIELDS = (
    "ts",
    "kind",
    "bootId",
    "attempt",
    "outcome",
    "degraded",
    "snapshot_id",
    "files_restored",
    "skipped_files_count",
    "skipped_snapshots_count",
    "duration_ms",
    "reason",
    "error_type",
)
JOB_RUN_FIELDS = (
    "ts",
    "bootId",
    "job",
    "source",
    "trigger",
    "operatorPath",
    "outcome",
    "items",
    "catchUp",
    "markerDecision",
    "takenSlot",
    "latencyMs",
    "error",
    "executionId",
)
LEDGER_FIELDS = (
    "ts",
    "kind",
    "job",
    "alert_kind",
    "trigger",
    "trigger_time",
    "channel",
    "shown",
    "catch_up",
    "marker",
    "supersedes",
    "retry_of",
    "delivery_time",
    "outcome",
    "error",
    "execution_id",
    "id",
    "refs",
)
TURN_FIELDS = ("ts", "channel", "label", "tools", "route", "outcome")
REQUEST_FIELDS = ("ts", "kind", "method", "path", "status", "latencySeconds", "userAgentFamily")
ROUTE_FIELDS = (
    "ts",
    "kind",
    "bootId",
    "source",
    "target",
    "reason",
    "model",
    "servedModel",
    "succeeded",
    "latencyMs",
)
CONDITION_FIELDS = ("type", "status", "reason", "severity", "message", "lastTransitionTime")
# Lifecycle kinds of a restart; the per-helper start and stop lines are left out.
LIFECYCLE_KINDS = frozenset(
    {
        "planned_restart",
        "shutdown_begin",
        "shutdown_complete",
        "startup",
        "restore",
        "jobs_registered",
        "gateway_start_aligned",
        "boot_complete",
        "restart_switch",
        "tailscale_recovery",
    }
)
UPTIME_CLIENT = "GoogleStackdriverMonitoring-UptimeChecks"
GAP_LISTED_SECONDS = 70.0
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)

# --- The output guard --------------------------------------------------------------------

PROJECT_NUMBER = re.compile(r"[0-9]{6,20}")
PROJECT_ID = re.compile(r"[a-z][a-z0-9-]{4,28}[a-z0-9]")
BUCKET_NAME = re.compile(r"(csci599-a3-(?:state|build))-[0-9]+(?![0-9])")
ADDRESS_100 = re.compile(r"(?<![0-9.])100\.[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}(?![0-9])")
LONG_NUMBER = re.compile(r"(?<![A-Za-z0-9])[0-9]{10,}(?![A-Za-z0-9])")
URL_WITH_HOST = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://[A-Za-z0-9]")
WORD_RUN = re.compile(r"[A-Za-z0-9_-]{32,}")
BASE64_RUN = re.compile(r"[A-Za-z0-9+/]{40,}={0,2}")
# A compact UTC stamp (20261117T092611Z) in a file name or a snapshot id is not a token;
# it is neutralized before the mixed-case test of long runs.
UTC_STAMP = re.compile(r"[0-9]{8}T[0-9]{6}Z")
CREDENTIAL_WORDS = "|".join(("api[_-]?key", "secret", "token", "password", "passwd", "credential"))
# Known credential shapes: the shapes of the planning ledger tool's scan, and a few more.
KEY_SHAPES: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\btvly-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bAIza[A-Za-z0-9_-]{35}(?![A-Za-z0-9_-])"),
    re.compile(r"\bnvapi-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\btskey-[A-Za-z0-9_-]{16,}"),
    re.compile(r"(?<![A-Za-z0-9_-])[0-9]{6,12}:[A-Za-z0-9_-]{35}(?![A-Za-z0-9_-])"),
    re.compile(
        r"(?<![A-Za-z0-9_.-])[MNO][A-Za-z0-9_-]{23,27}\.[A-Za-z0-9_-]{6}\.[A-Za-z0-9_-]{27,}"
    ),
    re.compile(r"\bGOCSPX-[A-Za-z0-9_-]{20,}"),
    re.compile(r"(?<![A-Za-z0-9_/.:-])1//[A-Za-z0-9_-]{30,}"),
    re.compile(r"\bya29\.[A-Za-z0-9_-]{20,}"),
    re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
    re.compile(r"(?i)(?:" + CREDENTIAL_WORDS + r")s?[\"']?\s*[:=]\s*[\"']?[A-Za-z0-9_./+=-]{12,}"),
)
# File names of the tools under scripts/ (read at run time; this list is the fallback).
# tests/security/test_only_send_path.py reads a .json file as configuration and fails when
# one names such a tool.
FALLBACK_TOOL_NAMES: tuple[str, ...] = (
    "workflow.py",
    "m4_live_gate.py",
    "m4_live_google.py",
    "m6_cron_check.py",
    "m9_window.py",
    "m10_evidence_excerpts.py",
)


class Refusal(Exception):
    """The run stops before anything is written. A message names files, lines and rules,
    never a value read from the inputs."""


@dataclass(frozen=True)
class Finding:
    """One refused output line."""

    path: str
    line: int
    rule: str

    def render(self) -> str:
        return f"{self.path} line {self.line}: {self.rule}"


def tool_names() -> tuple[str, ...]:
    scripts = ROOT / "scripts"
    found = sorted(path.name for path in scripts.glob("*.py")) if scripts.is_dir() else []
    return tuple(sorted({*found, *FALLBACK_TOOL_NAMES}))


def mixed_token(text: str) -> bool:
    return (
        any(char.isupper() for char in text)
        and any(char.islower() for char in text)
        and any(char.isdigit() for char in text)
    )


def display(path: Path) -> str:
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return f"{path.parent.name}/{path.name}"


class Guard:
    """Redacts bucket names and refuses output lines that hold a forbidden value."""

    def __init__(self, project_number: str, project_id: str = "") -> None:
        if not PROJECT_NUMBER.fullmatch(project_number):
            raise ValueError("the project number must be 6 to 20 digits")
        if project_id and not PROJECT_ID.fullmatch(project_id):
            raise ValueError("the project id must be 6 to 30 lower-case letters, digits or -")
        self._number = project_number
        self._project_id = project_id.lower()
        self._tools = tool_names()

    @staticmethod
    def redact(line: str) -> str:
        return BUCKET_NAME.sub(r"\1-<number>", line)

    def problems(self, line: str, json_file: bool = False) -> list[str]:
        """The rules a (redacted) line breaks; empty when it may be written."""
        found: list[str] = []
        lowered = line.lower()
        if not line.isascii():
            found.append("non-ASCII character")
        if self._number in line:
            found.append("project number")
        if self._project_id and self._project_id in lowered:
            found.append("project id")
        if "@" in line:
            found.append("at sign")
        if "run.app" in lowered:
            found.append("run.app address")
        if ADDRESS_100.search(line):
            found.append("100.x.y.z address")
        if "bearer" in lowered:
            found.append("Bearer")
        if "BEGIN" in line:
            found.append("BEGIN")
        if "private key" in lowered:
            found.append("PRIVATE KEY")
        neutral = UTC_STAMP.sub("stamp", line)
        if any(shape.search(line) for shape in KEY_SHAPES):
            found.append("key-shaped token")
        elif any(mixed_token(match.group(0)) for match in WORD_RUN.finditer(neutral)):
            found.append("key-shaped token")
        elif any(
            "+" in match.group(0) and mixed_token(match.group(0))
            for match in BASE64_RUN.finditer(neutral)
        ):
            found.append("key-shaped token")
        if LONG_NUMBER.search(line):
            found.append("number of 10 or more digits")
        if URL_WITH_HOST.search(line):
            found.append("URL with a host")
        if json_file and any(name in line for name in self._tools):
            found.append("tool file name in a .json file")
        return found

    def check(self, outputs: Mapping[Path, str]) -> dict[Path, str]:
        """The redacted outputs, or Refusal naming every refused line."""
        checked: dict[Path, str] = {}
        findings: list[Finding] = []
        for path, content in outputs.items():
            if path.name == "README.md":
                raise Refusal("this tool never writes a README.md")
            lines = [self.redact(line) for line in content.splitlines()]
            for number, line in enumerate(lines, 1):
                for rule in self.problems(line, path.suffix == ".json"):
                    findings.append(Finding(display(path), number, rule))
            checked[path] = "".join(line + "\n" for line in lines)
        if findings:
            shown = "; ".join(finding.render() for finding in findings[:20])
            more = f" (and {len(findings) - 20} more)" if len(findings) > 20 else ""
            raise Refusal(f"{len(findings)} output line rule(s) broken: {shown}{more}")
        return checked


# --- Reading -----------------------------------------------------------------------------


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def as_dict(value: object, what: str) -> Record:
    if not isinstance(value, dict):
        raise Refusal(f"{what}: not a JSON object")
    return value


def as_list(value: object, what: str) -> list[Any]:
    if not isinstance(value, list):
        raise Refusal(f"{what}: not a JSON list")
    return value


def dig(value: object, *keys: str) -> Any:
    """``value[keys[0]][keys[1]]...``; Refusal when a step is missing."""
    current: Any = value
    for key in keys:
        if not isinstance(current, dict) or key not in current:
            raise Refusal("stored evidence lacks the field " + ".".join(keys))
        current = current[key]
    return current


def read_jsonl(path: Path) -> list[Record]:
    records: list[Record] = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if line.strip():
            records.append(as_dict(json.loads(line), f"{path.name} line {number}"))
    return records


def parse_time(value: object) -> datetime | None:
    """A UTC time stamp written with a final Z, with or without fractions of a second."""
    if not isinstance(value, str) or not value.endswith("Z"):
        return None
    try:
        moment = datetime.fromisoformat(value[:-1])
    except ValueError:
        return None
    if moment.tzinfo is not None:
        return None
    return moment.replace(tzinfo=UTC)


def moment_of(record: Mapping[str, Any], key: str = "ts") -> datetime:
    return parse_time(record.get(key)) or EPOCH


def by_time(records: Iterable[Record], key: str = "ts") -> list[Record]:
    return sorted(records, key=lambda record: moment_of(record, key))


def seconds_between(first: datetime, second: datetime) -> float:
    return round((second - first).total_seconds(), 1)


def pick(record: Mapping[str, Any], fields: Sequence[str]) -> Record:
    return {name: record[name] for name in fields if name in record}


def relabel_jobs(value: Any) -> Any:
    """The job definitions as copied into an excerpt, with each ``deliver`` key written as
    ``deliverTarget``. An excerpt is a record of the deployed jobs, not a job definition, so
    it does not use the job file's key name (the committed-job scan of
    tests/test_security_config.py reads ``deliver`` keys as job definitions)."""
    if isinstance(value, dict):
        return {
            ("deliverTarget" if key == "deliver" else key): relabel_jobs(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [relabel_jobs(item) for item in value]
    return value


def without(record: Mapping[str, Any], *dropped: str) -> Record:
    return {name: value for name, value in record.items() if name not in dropped}


def tally(values: Iterable[object]) -> dict[str, int]:
    counted = Counter(str(value) for value in values)
    return {name: counted[name] for name in sorted(counted)}


def first_of(records: Iterable[Record]) -> Record | None:
    return next(iter(records), None)


def line_of(lines: Sequence[Record], kind: str, boot: object) -> Record | None:
    return first_of(
        line for line in lines if line.get("kind") == kind and line.get("bootId") == boot
    )


def split_bucket_path(text: object) -> Record:
    """A Cloud Storage address (the gs scheme) as its bucket and object path; other text
    unchanged."""
    if isinstance(text, str) and text.startswith("gs://"):
        bucket, _, path = text[len("gs://") :].partition("/")
        return {"bucket": bucket, "object": path}
    return {"object": text}


@dataclass(frozen=True)
class Export:
    """The export directory, checked against its summary."""

    directory: Path
    summary: Record
    summary_sha256: str
    files: Mapping[str, list[Record]]
    entries: Mapping[str, Record]
    since: datetime
    until: datetime

    def records(self, name: str) -> list[Record]:
        return self.files[name]

    def inside(self, record: Mapping[str, Any], key: str = "ts") -> bool:
        moment = parse_time(record.get(key))
        return moment is not None and self.since <= moment <= self.until

    def window(self, name: str) -> list[Record]:
        """The records of one file whose time stamp lies inside the window, in time order."""
        return by_time(record for record in self.files[name] if self.inside(record))

    def hours(self) -> list[str]:
        moment = self.since.replace(minute=0, second=0, microsecond=0)
        found: list[str] = []
        while moment <= self.until:
            found.append(moment.strftime("%Y-%m-%dT%H"))
            moment += timedelta(hours=1)
        return found


def load_export(directory: Path) -> Export:
    summary_path = directory / "export.json"
    if not summary_path.is_file():
        raise Refusal("the export directory has no export.json")
    raw = summary_path.read_bytes()
    summary = as_dict(json.loads(raw.decode("utf-8")), "export.json")
    if summary.get("complete") is not True:
        raise Refusal("export.json says the export is not complete")
    files: dict[str, list[Record]] = {}
    entries: dict[str, Record] = {}
    for item in as_list(summary.get("files"), "export.json files"):
        entry = as_dict(item, "export.json file entry")
        name, expected = entry.get("name"), entry.get("sha256")
        if not isinstance(name, str) or not EXPORT_FILE_NAME.fullmatch(name):
            raise Refusal("export.json lists a file without a usable name")
        path = directory / f"{name}.jsonl"
        if not path.is_file():
            raise Refusal(f"export file {name}.jsonl is missing")
        if not isinstance(expected, str) or sha256_of(path) != expected:
            raise Refusal(f"export file {name}.jsonl does not match its SHA-256 in export.json")
        records = read_jsonl(path)
        if entry.get("records") != len(records):
            raise Refusal(f"export file {name}.jsonl does not hold the count of export.json")
        files[name] = records
        entries[name] = entry
    missing = [name for name in REQUIRED_EXPORT_FILES if name not in files]
    if missing:
        raise Refusal("export.json does not list " + ", ".join(missing))
    bounds = as_dict(summary.get("bounds"), "export.json bounds")
    since, until = parse_time(bounds.get("since_utc")), parse_time(bounds.get("until_utc"))
    if since is None or until is None or until <= since:
        raise Refusal("export.json has no usable window bounds")
    digest = hashlib.sha256(raw).hexdigest()
    return Export(directory, summary, digest, files, entries, since, until)


@dataclass(frozen=True)
class Evidence:
    name: str
    sha256: str
    data: Record


def read_evidence(directory: Path, name: str) -> Evidence:
    path = directory / name
    if not path.is_file():
        raise Refusal(f"evidence file {name} is missing")
    raw = path.read_bytes()
    data = as_dict(json.loads(raw.decode("utf-8")), name)
    return Evidence(name, hashlib.sha256(raw).hexdigest(), data)


def summary_digest_named_by(path: Path) -> str:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    if isinstance(value, dict):
        export = value.get("export")
        if isinstance(export, dict) and isinstance(export.get("summary_sha256"), str):
            return str(export["summary_sha256"])
    return ""


@dataclass(frozen=True)
class Context:
    export: Export
    evidence: Mapping[str, Evidence]

    def data(self, key: str) -> Record:
        return self.evidence[key].data

    def rules(self) -> Record:
        return as_dict(self.data("reconciliation").get("rules"), "reconciliation rules")

    def rule(self, name: str) -> Record:
        return as_dict(self.rules().get(name), f"reconciliation rule {name}")

    def source(self, key: str) -> str:
        return EVIDENCE_PREFIX + self.evidence[key].name

    def cite(self, *keys: str) -> list[Record]:
        return [{"path": self.source(key), "sha256": self.evidence[key].sha256} for key in keys]

    def cite_export(self, *names: str) -> list[Record]:
        entries = [self.export.entries[name] for name in names]
        return [{"path": entry.get("path"), "sha256": entry.get("sha256")} for entry in entries]


def load_context(export: Export, evidence_dir: Path) -> Context:
    found = {key: read_evidence(evidence_dir, name) for key, name in EVIDENCE_FILES.items()}
    reconciliations = [
        path
        for path in sorted(evidence_dir.glob(RECONCILIATION_GLOB))
        if summary_digest_named_by(path) == export.summary_sha256
    ]
    if len(reconciliations) != 1:
        raise Refusal("no single reconciliation record names this export by its digest")
    found["reconciliation"] = read_evidence(evidence_dir, reconciliations[0].name)
    records = [
        path
        for path in sorted(evidence_dir.glob(EXPORT_RECORD_GLOB))
        if sha256_of(path) == export.summary_sha256
    ]
    if len(records) != 1:
        raise Refusal("no single export record in the evidence directory equals export.json")
    found["export_record"] = read_evidence(evidence_dir, records[0].name)
    end_source = dig(found["reconciliation"].data, "rules", "window_length", "end_source")
    end_name = Path(str(end_source)).name
    if not WINDOW_END_NAME.fullmatch(end_name):
        raise Refusal("the reconciliation names no window-end record")
    found["window_end"] = read_evidence(evidence_dir, end_name)
    window = as_dict(dig(found["window_end"].data, "window"), "window-end record")
    if (
        parse_time(window.get("start_utc")) != export.since
        or parse_time(window.get("end_utc")) != export.until
    ):
        raise Refusal("the recorded window bounds are not the bounds of the export")
    return Context(export, found)


# --- Deployment evidence -----------------------------------------------------------------


def verdict_details(rules: Record) -> list[Record]:
    """Each reconciliation rule with its verdict and the numbers it rests on."""
    details: list[Record] = []
    for name, value in rules.items():
        rule = as_dict(value, f"reconciliation rule {name}")
        kept: Record
        if name == "heartbeat_gaps":
            kept = without(rule, "log_lines", "bucket_objects")
            for part in ("log_lines", "bucket_objects"):
                kept[part] = without(as_dict(rule.get(part), f"heartbeat_gaps {part}"), "largest")
        elif name == "production_unchanged":
            kept = without(rule, "restart_switch_lines")
        elif name == "jobs":
            kept = {
                "verdict": rule.get("verdict"),
                "definitions": relabel_jobs(rule.get("definitions")),
            }
            for job in ("briefing", "recap"):
                kept[job] = without(as_dict(rule.get(job), f"jobs {job}"), "slots")
            kept["watcher"] = without(as_dict(rule.get("watcher"), "jobs watcher"), "raw_intervals")
            kept["delivery_pairing"] = rule.get("delivery_pairing")
            kept["duplicate_deliveries"] = rule.get("duplicate_deliveries")
        elif name == "incidents":
            kept = without(rule, "items")
            kept["items"] = len(as_list(rule.get("items"), "incident items"))
        elif name == "local_reachability":
            kept = without(rule, "router_local_availability_lines")
            lines = as_list(rule.get("router_local_availability_lines"), "router lines")
            kept["router_local_availability_lines"] = len(lines)
        else:
            kept = dict(rule)
        # Some rules hold their own text under "rule"; the rule's name goes under "name".
        details.append({"name": name, **kept})
    return details


def build_window(ctx: Context) -> Record:
    end = as_dict(dig(ctx.data("window_end"), "window"), "window-end record")
    summary = ctx.export.summary
    reconciliation = ctx.data("reconciliation")
    verdicts = as_dict(reconciliation.get("verdicts"), "reconciliation verdicts")
    started = parse_time(summary.get("started_utc")) or EPOCH
    files = [
        pick(entry, ("name", "records", "first_utc", "last_utc", "sha256"))
        for entry in ctx.export.entries.values()
    ]
    sanitizer = as_dict(summary.get("sanitizer"), "export.json sanitizer")
    read_only = as_dict(summary.get("read_only"), "export.json read_only")
    return {
        "what": (
            "Bounds of the 48-hour window, the start of the export and the nine verdicts of "
            "the reconciliation, copied from the stored records"
        ),
        "instance": summary.get("instance"),
        "window": {
            "start_utc": end.get("start_utc"),
            "end_utc": end.get("end_utc"),
            "elapsed_seconds": end.get("elapsed_seconds"),
            "elapsed": end.get("elapsed"),
            "required_seconds": end.get("required_seconds"),
            "length_rule": end.get("length_rule"),
            "start_recorded_in": ctx.source("freeze"),
            "end_recorded_in": ctx.source("window_end"),
            "end_read_from": end.get("end_source"),
        },
        "export": {
            "recorded_in": ctx.source("export_record"),
            "started_utc": summary.get("started_utc"),
            "finished_utc": summary.get("finished_utc"),
            "seconds_after_window_end": seconds_between(ctx.export.until, started),
            "complete": summary.get("complete"),
            "source_errors": summary.get("source_errors"),
            "kinds_present": summary.get("kinds_present"),
            "files": files,
            "sanitizer": pick(
                sanitizer, ("ascii_verified", "secret_shape_findings", "identifiers_left")
            ),
            "privacy": summary.get("privacy"),
            "cloud_writes": read_only.get("cloud_writes"),
        },
        "reconciliation": {
            "recorded_in": ctx.source("reconciliation"),
            "reconciled_utc": reconciliation.get("reconciled_utc"),
            "export_summary_sha256": dig(reconciliation, "export", "summary_sha256"),
            "export_summary_sha256_equals_export_json": True,
            "verdicts": [{"rule": name, "verdict": value} for name, value in verdicts.items()],
            "every_verdict_pass": all(value == "pass" for value in verdicts.values()),
            "window_void_conditions_seen": reconciliation.get("window_void_conditions_seen"),
            "rules": verdict_details(ctx.rules()),
        },
        "sources": ctx.cite("window_end", "export_record", "reconciliation", "freeze"),
    }


def first_per_hour(records: Iterable[Record], export: Export) -> list[Record]:
    chosen: dict[str, Record] = {}
    for record in by_time(records):
        stamp = record.get("ts")
        if isinstance(stamp, str) and export.inside(record):
            chosen.setdefault(stamp[:13], record)
    return [chosen[hour] for hour in sorted(chosen)]


def build_heartbeat_hourly(ctx: Context) -> list[Record]:
    beats = first_per_hour(ctx.export.records("logs-heartbeat"), ctx.export)
    return [pick(beat, HEARTBEAT_FIELDS) for beat in beats]


def build_heartbeat_objects_hourly(ctx: Context) -> list[Record]:
    objects = first_per_hour(ctx.export.records("bucket-heartbeat"), ctx.export)
    return [pick(item, HEARTBEAT_OBJECT_FIELDS) for item in objects]


def snapshot_lines(ctx: Context) -> list[Record]:
    return [line for line in ctx.export.window("logs-sync") if line.get("kind") == "snapshot"]


def final_snapshot_lines(ctx: Context) -> list[Record]:
    return [line for line in ctx.export.window("logs-sync") if line.get("kind") == "shutdown"]


def build_snapshot_log_hourly(ctx: Context) -> list[Record]:
    return [pick(line, SNAPSHOT_FIELDS) for line in first_per_hour(snapshot_lines(ctx), ctx.export)]


def build_final_snapshots(ctx: Context) -> list[Record]:
    return [pick(line, FINAL_SNAPSHOT_FIELDS) for line in final_snapshot_lines(ctx)]


def lifecycle_lines(ctx: Context) -> list[Record]:
    return [
        line for line in ctx.export.window("logs-lifecycle") if line.get("kind") in LIFECYCLE_KINDS
    ]


def build_restores(ctx: Context) -> list[Record]:
    return [
        pick(line, RESTORE_FIELDS) for line in lifecycle_lines(ctx) if line.get("kind") == "restore"
    ]


def gap_cause(inside: Sequence[Record]) -> str:
    kinds = {str(line.get("kind")) for line in inside}
    reasons = {str(line.get("reason")) for line in inside if line.get("kind") == "shutdown_begin"}
    if "planned_restart" in kinds:
        return "planned_restart"
    if "stop_signal" in reasons:
        return "platform_replacement"
    if "startup" in kinds:
        return "restart"
    return "none"


def gap_table(
    records: Sequence[Record], lifecycle: Sequence[Record]
) -> tuple[list[Record], Record]:
    """Gaps above GAP_LISTED_SECONDS with their cause, and the largest gap per cause."""
    listed: list[Record] = []
    largest: dict[str, float] = {}
    for before, after in zip(records, records[1:], strict=False):
        first, second = moment_of(before), moment_of(after)
        seconds = seconds_between(first, second)
        cause = gap_cause([line for line in lifecycle if first < moment_of(line) < second])
        largest[cause] = max(largest.get(cause, 0.0), seconds)
        if seconds > GAP_LISTED_SECONDS:
            listed.append(
                {
                    "from_utc": before.get("ts"),
                    "to_utc": after.get("ts"),
                    "seconds": seconds,
                    "boot_before": before.get("bootId"),
                    "boot_after": after.get("bootId"),
                    "cause": cause,
                }
            )
    return listed, {cause: largest[cause] for cause in sorted(largest)}


def span(records: Sequence[Record]) -> Record:
    if not records:
        return {"count": 0}
    return {
        "count": len(records),
        "first_utc": records[0].get("ts"),
        "last_utc": records[-1].get("ts"),
        "span_seconds": seconds_between(moment_of(records[0]), moment_of(records[-1])),
    }


def status_counts(records: Sequence[Record], field: str) -> Record:
    counted: dict[str, Counter[str]] = {}
    for record in records:
        for name, status in as_dict(record.get(field, {}), field).items():
            counted.setdefault(str(name), Counter())[str(status)] += 1
    return {
        name: {status: counts[status] for status in sorted(counts)}
        for name, counts in sorted(counted.items())
    }


def not_ok_after_boot(beats: Sequence[Record]) -> Record:
    """Heartbeats with chat unavailable or a dependency not ok: how many, over how many
    boots, and how long at most after the first heartbeat of their boot."""
    first_seen: dict[str, datetime] = {}
    for beat in beats:
        first_seen.setdefault(str(beat.get("bootId")), moment_of(beat))

    def summary(items: Sequence[Record]) -> Record:
        offsets = [
            seconds_between(first_seen[str(item.get("bootId"))], moment_of(item)) for item in items
        ]
        return {
            "heartbeats": len(items),
            "boots": len({str(item.get("bootId")) for item in items}),
            "max_seconds_after_first_heartbeat_of_its_boot": max(offsets) if offsets else None,
        }

    by_dependency: dict[str, list[Record]] = {}
    for beat in beats:
        for name, status in as_dict(beat.get("dependencies", {}), "dependencies").items():
            if status != "ok":
                by_dependency.setdefault(str(name), []).append(beat)
    return {
        "chat_unavailable": summary(
            [beat for beat in beats if beat.get("chatAvailable") is not True]
        ),
        "dependency_not_ok": {name: summary(by_dependency[name]) for name in sorted(by_dependency)},
    }


def boots_in_order(records: Iterable[Record]) -> list[str]:
    boots: list[str] = []
    for record in records:
        if str(record.get("bootId")) not in boots:
            boots.append(str(record.get("bootId")))
    return boots


def build_coverage(ctx: Context) -> Record:
    export = ctx.export
    beats = export.window("logs-heartbeat")
    objects = export.window("bucket-heartbeat")
    saved = by_time([*snapshot_lines(ctx), *final_snapshot_lines(ctx)])
    lifecycle = lifecycle_lines(ctx)
    hourly: dict[str, Counter[str]] = {
        "heartbeat_lines": Counter(str(item.get("ts"))[:13] for item in beats),
        "heartbeat_objects": Counter(str(item.get("ts"))[:13] for item in objects),
        "snapshot_lines": Counter(
            str(item.get("ts"))[:13] for item in saved if item.get("kind") == "snapshot"
        ),
        "final_snapshot_lines": Counter(
            str(item.get("ts"))[:13] for item in saved if item.get("kind") == "shutdown"
        ),
    }
    per_hour = [
        {
            "hour_utc": hour,
            **{name: counts.get(hour, 0) for name, counts in hourly.items()},
            "boots": boots_in_order(beat for beat in beats if str(beat.get("ts"))[:13] == hour),
        }
        for hour in export.hours()
    ]
    beat_gaps, beat_largest = gap_table(beats, lifecycle)
    object_gaps, object_largest = gap_table(objects, lifecycle)
    _, saved_largest = gap_table(saved, lifecycle)
    gaps_rule = ctx.rule("heartbeat_gaps")
    bounds = as_dict(export.summary.get("bounds"), "export.json bounds")
    return {
        "what": (
            "Coverage of the window by heartbeat lines, heartbeat objects in the state bucket "
            "and snapshot lines, per UTC hour, with every gap above 70 s and its cause"
        ),
        "window": pick(bounds, ("since_utc", "until_utc")),
        "heartbeat_lines": {
            **span(beats),
            "expected_at_60_s": gaps_rule.get("expected_heartbeats_at_60_s"),
            "boots_in_order": boots_in_order(beats),
            "gaps_above_70_s": beat_gaps,
            "largest_gap_seconds_by_cause": beat_largest,
            "status": tally(beat.get("status") for beat in beats),
            "chat_available": tally(beat.get("chatAvailable") for beat in beats),
            "restart_switch": tally(beat.get("restartSwitch") for beat in beats),
            "image_digests": tally(beat.get("imageDigest") for beat in beats),
            "build_ids": tally(beat.get("buildId") for beat in beats),
            "google_token_created": tally(beat.get("googleTokenCreated") for beat in beats),
            "dependency_status": status_counts(beats, "dependencies"),
            "process_status": status_counts(beats, "processes"),
            "not_ok_after_boot": not_ok_after_boot(beats),
        },
        "heartbeat_objects": {
            **span(objects),
            "gaps_above_70_s": object_gaps,
            "largest_gap_seconds_by_cause": object_largest,
        },
        "snapshot_lines": {
            **span(saved),
            "by_kind_event_outcome": tally(
                f"{line.get('kind')}/{line.get('event')}/{line.get('outcome')}" for line in saved
            ),
            "largest_gap_seconds_by_cause": saved_largest,
        },
        "gap_limits_seconds": gaps_rule.get("limits"),
        "reconciliation_heartbeat_gaps_verdict": gaps_rule.get("verdict"),
        "per_hour": per_hour,
        "sources": [
            *ctx.cite_export("logs-heartbeat", "bucket-heartbeat", "logs-sync", "logs-lifecycle"),
            *ctx.cite("reconciliation"),
        ],
    }


def value_of(record: Record | None, field: str) -> Any:
    return record.get(field) if record else None


def build_restarts(ctx: Context) -> list[Record]:
    lifecycle = lifecycle_lines(ctx)
    beats = ctx.export.window("logs-heartbeat")
    finals = {str(line.get("bootId")): line for line in final_snapshot_lines(ctx)}
    reconciled: dict[str, Record] = {}
    for item in as_list(ctx.data("reconciliation").get("restarts"), "reconciliation restarts"):
        known = as_dict(item, "reconciliation restart")
        reconciled[str(known.get("boot"))] = known
    restarts: list[Record] = []
    for begin in [line for line in lifecycle if line.get("kind") == "shutdown_begin"]:
        boot = begin.get("bootId")
        began = moment_of(begin)
        planned = line_of(lifecycle, "planned_restart", boot)
        complete = line_of(lifecycle, "shutdown_complete", boot)
        startup = first_of(
            line for line in lifecycle if line.get("kind") == "startup" and moment_of(line) > began
        )
        new_boot = value_of(startup, "bootId")
        restore = line_of(lifecycle, "restore", new_boot)
        booted = line_of(lifecycle, "boot_complete", new_boot)
        old_beats = [beat for beat in beats if beat.get("bootId") == boot]
        new_beats = [beat for beat in beats if beat.get("bootId") == new_boot]
        last_beat = old_beats[-1] if old_beats else None
        first_beat = new_beats[0] if new_beats else None
        gap = None
        if last_beat and first_beat:
            gap = seconds_between(moment_of(last_beat), moment_of(first_beat))
        final = finals.get(str(boot))
        planned_kind = begin.get("reason") == "planned_restart"
        entry: Record = {
            "kind": "planned_restart" if planned_kind else "platform_replacement",
            "boot": boot,
            "slot_utc": value_of(planned, "slotUtc"),
            "planned_restart_utc": value_of(planned, "ts"),
            "shutdown_begin_utc": begin.get("ts"),
            "reason": begin.get("reason"),
            "signal": begin.get("signal"),
            "shutdown_complete_utc": value_of(complete, "ts"),
            "shutdown_seconds": value_of(complete, "seconds"),
            "exit_status": value_of(complete, "exitStatus"),
            "final_snapshot_outcome": value_of(final, "outcome"),
            "final_snapshot_id": value_of(final, "snapshot_id") or None,
            "new_boot": new_boot,
            "startup_utc": value_of(startup, "ts"),
            "restore_utc": value_of(restore, "ts"),
            "restore_outcome": value_of(restore, "outcome"),
            "restored_snapshot_id": value_of(restore, "snapshot_id"),
            "files_restored": value_of(restore, "files_restored"),
            "skipped_files": value_of(restore, "skipped_files_count"),
            "gateway_alignment_wait_seconds": value_of(
                line_of(lifecycle, "gateway_start_aligned", new_boot), "waitSeconds"
            ),
            "boot_complete_utc": value_of(booted, "ts"),
            "stop_to_boot_complete_seconds": (
                seconds_between(began, moment_of(booted)) if booted else None
            ),
            "last_heartbeat_utc": value_of(last_beat, "ts"),
            "first_heartbeat_utc": value_of(first_beat, "ts"),
            "heartbeat_gap_seconds": gap,
        }
        other = reconciled.get(str(boot), {})
        other_gap = other.get("heartbeat_gap_seconds")
        entry["matches_reconciliation"] = bool(
            other
            and other.get("kind") == entry["kind"]
            and other.get("new_boot") == new_boot
            and other.get("restore_files") == entry["files_restored"]
            and other.get("boot_complete_utc") == entry["boot_complete_utc"]
            and isinstance(other_gap, (int, float))
            and gap is not None
            and abs(float(other_gap) - gap) < 0.15
        )
        restarts.append(entry)
    return restarts


def build_persistence(ctx: Context) -> Record:
    freeze = ctx.data("freeze")
    description = as_dict(dig(freeze, "freeze", "instance_description"), "instance description")
    excerpt: Record = {}
    account = ""
    for name, value in description.items():
        if name == "serviceAccount":
            account = str(value).split("@", 1)[0]
            excerpt["serviceAccountName"] = account
        else:
            excerpt[name] = value
    checks = ctx.data("deployed_checks")
    identities = as_dict(checks.get("identities"), "deployed checks identities")
    buckets = [
        name
        for name in as_list(dig(checks, "cloud_resources", "buckets"), "buckets")
        if isinstance(name, str) and name.startswith("csci599-a3-state-")
    ]
    test = as_dict(checks.get("planned_restart_test"), "deployed checks planned_restart_test")
    beats = ctx.export.window("logs-heartbeat")
    first_boot = beats[0].get("bootId") if beats else None
    boot_entry = first_of(
        item
        for item in as_list(checks.get("boots"), "deployed checks boots")
        if isinstance(item, dict) and item.get("bootId") == first_boot
    )
    listing = ctx.export.records("bucket-snapshots")
    objects = by_time(
        (item for item in listing if item.get("kind") == "snapshot_object"), "created_utc"
    )
    conditions = sorted(
        (pick(item, CONDITION_FIELDS) for item in ctx.export.records("instance-conditions")),
        key=lambda item: str(item.get("type")),
    )
    return {
        "what": (
            "Value-free persistence configuration of the instance from the stored records: "
            "the instance description excerpt with its one volume, the state bucket, the "
            "bucket IAM binding, the snapshot listing at export time and the restore of the "
            "boot that was running when the window started"
        ),
        "instance_description": {
            "excerpt": excerpt,
            "recorded_in": ctx.source("freeze"),
            "form": (
                "value-free description fields recorded at the freeze; environment values and "
                "secret references are not part of it; the service account is shown by name"
            ),
        },
        "state_bucket": buckets,
        "bucket_iam_binding": {
            "member": f"service account {account}",
            "role": identities.get("runtime_state_bucket_role"),
            "resource": "the state bucket csci599-a3-state-<number>",
            "recorded_in": ctx.source("deployed_checks"),
            "recorded_at_utc": checks.get("recorded_at_utc"),
            "form": "summary of a value-free IAM query; the raw query output is not stored",
        },
        "runtime_identity": {
            "project_roles": identities.get("runtime_project_roles"),
            "secret_accessor_bindings": identities.get("runtime_secret_accessor_bindings"),
            "user_managed_keys": identities.get("runtime_user_managed_keys"),
        },
        "snapshot_objects_at_export": {
            "objects": len(objects),
            "manifests": sum(1 for item in listing if item.get("kind") == "manifest"),
            "first_created_utc": objects[0].get("created_utc") if objects else None,
            "last_created_utc": objects[-1].get("created_utc") if objects else None,
            "listed_in": "snapshot-objects.jsonl",
        },
        "instance_conditions_at_export": conditions,
        "restore_of_the_boot_running_at_window_start": {
            "boot": first_boot,
            "startup_utc": value_of(boot_entry, "startupUtc"),
            "container_back_utc": test.get("container_back_utc"),
            "restore": test.get("restore"),
            "boot_complete_utc": test.get("boot_complete_utc"),
            "before_window_start": True,
            "recorded_in": ctx.source("deployed_checks"),
        },
        "sources": [
            *ctx.cite("freeze", "deployed_checks"),
            *ctx.cite_export("bucket-snapshots", "instance-conditions", "logs-heartbeat"),
        ],
    }


def job_runs(ctx: Context, job: str | None = None) -> list[Record]:
    return [
        run for run in ctx.export.window("logs-job-run") if job is None or run.get("job") == job
    ]


def build_jobs(ctx: Context) -> Record:
    runs = job_runs(ctx)
    jobs_rule = ctx.rule("jobs")
    registered = [line for line in lifecycle_lines(ctx) if line.get("kind") == "jobs_registered"]
    job_lists = {json.dumps(line.get("jobs"), sort_keys=True) for line in registered}
    counts = Counter(
        (
            str(run.get("job")),
            str(run.get("outcome")),
            str(run.get("trigger")),
            str(run.get("source")),
        )
        for run in runs
    )
    per_job: dict[str, Record] = {}
    for run in runs:
        item = per_job.setdefault(str(run.get("job")), {"runs": 0, "first_utc": run.get("ts")})
        item["runs"] += 1
        item["last_utc"] = run.get("ts")
    ledger = by_time(
        record
        for record in ctx.export.records("ledger-activity")
        if record.get("kind") == "job_run"
    )
    return {
        "what": (
            "Scheduled job runs of the window: counts by job, outcome and trigger, every "
            "delivered run, and the jobs verdicts of the reconciliation"
        ),
        "definitions": relabel_jobs(jobs_rule.get("definitions")),
        "jobs_registered_lines": {
            "in_window": len(registered),
            "identical_job_lists": len(job_lists) == 1,
            "jobs": relabel_jobs(registered[0].get("jobs")) if registered else None,
        },
        "run_counts": [
            {"job": job, "outcome": outcome, "trigger": trigger, "source": source, "runs": n}
            for (job, outcome, trigger, source), n in sorted(counts.items())
        ],
        "per_job": {name: per_job[name] for name in sorted(per_job)},
        "runs_not_by_schedule": sum(
            1 for run in runs if run.get("operatorPath") or run.get("trigger") != "schedule"
        ),
        "catch_up_runs": sum(1 for run in runs if run.get("catchUp")),
        "delivered_runs": [
            pick(run, JOB_RUN_FIELDS) for run in runs if run.get("outcome") == "delivered"
        ],
        "activity_ledger_job_runs_in_window": tally(
            f"{record.get('job')}/{record.get('outcome')}"
            for record in ledger
            if ctx.export.inside(record)
        ),
        "activity_ledger_job_runs_after_window_end": [
            pick(record, ("ts", "job", "outcome", "trigger", "source"))
            for record in ledger
            if moment_of(record) > ctx.export.until
        ],
        "reconciliation": {
            name: jobs_rule.get(name)
            for name in (
                "verdict",
                "briefing",
                "recap",
                "watcher",
                "delivery_pairing",
                "duplicate_deliveries",
            )
        },
        "sources": [
            *ctx.cite_export("logs-job-run", "logs-lifecycle", "ledger-activity"),
            *ctx.cite("reconciliation"),
        ],
    }


def incident_lines(
    item: Record, platform: Sequence[Record], requests: Sequence[Record], others: Sequence[Record]
) -> list[Record]:
    """The raw lines an incident of the reconciliation was read from, matched by time."""
    start = parse_time(item.get("start_utc"))
    end = parse_time(item.get("end_utc")) or start
    kind = item.get("kind")
    if start is None or end is None:
        return []
    if kind == "maintenance_pause":
        return [line for line in platform if moment_of(line) in (start, end)]
    if kind == "probe_non_2xx_outside_restart_gaps":
        return [pick(line, REQUEST_FIELDS) for line in requests if moment_of(line) == start]
    if kind == "platform_replacement":
        return by_time(line for line in others if start <= moment_of(line) <= end)
    return []


def build_incidents(ctx: Context, restarts: Sequence[Record]) -> Record:
    reconciliation = ctx.data("reconciliation")
    incidents = ctx.rule("incidents")
    items = [as_dict(item, "incident") for item in as_list(incidents.get("items"), "incidents")]
    platform = ctx.export.window("logs-platform")
    requests = ctx.export.window("logs-requests")
    lifecycle = lifecycle_lines(ctx)
    others = [*lifecycle, *ctx.export.window("logs-audit")]
    probes = [
        pick(line, REQUEST_FIELDS)
        for line in requests
        if line.get("userAgentFamily") == UPTIME_CLIENT
        and not (isinstance(line.get("status"), int) and 200 <= line["status"] < 300)
    ]
    gaps = [
        (moment_of(entry, "shutdown_begin_utc"), moment_of(entry, "first_heartbeat_utc"))
        for entry in restarts
    ]
    inside = [line for line in probes if any(a <= moment_of(line) <= b for a, b in gaps)]
    gaps_rule = ctx.rule("heartbeat_gaps")
    jobs_rule = ctx.rule("jobs")
    watcher = as_dict(jobs_rule.get("watcher"), "jobs watcher")
    reachability = ctx.rule("local_reachability")
    return {
        "what": (
            "Incident list of the window (T-DOC-07): the incidents of the reconciliation with "
            "their log lines, every restart, the uptime-check answers that were not 2xx, "
            "heartbeat gaps over a limit, missed job slots and laptop offline periods"
        ),
        "rule": incidents.get("rule"),
        "verdict": incidents.get("verdict"),
        "count": len(items),
        "void_items": sum(1 for item in items if item.get("void") is not False),
        "window_void_conditions_seen": reconciliation.get("window_void_conditions_seen"),
        "items": [
            {**item, "log_lines": relabel_jobs(incident_lines(item, platform, requests, others))}
            for item in items
        ],
        "restarts": {
            "by_kind": tally(entry.get("kind") for entry in restarts),
            "listed_in": "restarts.jsonl",
            "times": [
                pick(
                    entry,
                    ("kind", "shutdown_begin_utc", "boot_complete_utc", "heartbeat_gap_seconds"),
                )
                for entry in restarts
            ],
        },
        "uptime_check_non_2xx_inside_restart_gaps": inside,
        "uptime_check_non_2xx_outside_restart_gaps": [
            line for line in probes if line not in inside
        ],
        "reconciliation_probe_non_2xx_inside_restart_gaps": incidents.get(
            "probe_non_2xx_inside_restart_gaps"
        ),
        "other_non_2xx_requests": incidents.get("other_non_2xx_requests"),
        "heartbeat_gaps_over_limit": {
            "log_lines": dig(gaps_rule, "log_lines", "over_limit"),
            "bucket_objects": dig(gaps_rule, "bucket_objects", "over_limit"),
        },
        "missed_job_slots": {
            "briefing": dig(jobs_rule, "briefing", "missed"),
            "recap": dig(jobs_rule, "recap", "missed"),
            "watcher_missed_slots": watcher.get("missed_slots"),
            "watcher_expected_missed_with_catch_up": watcher.get("expected_missed_with_catch_up"),
            "watcher_open_slots_at_export_end": watcher.get("open_slots_at_export_end"),
        },
        "laptop_offline_periods": reachability.get("unavailable_periods"),
        "local_failure_transitions_without_a_line": reachability.get(
            "failure_transitions_without_a_line"
        ),
        "tailscale_recovery_lines": [
            line for line in lifecycle if line.get("kind") == "tailscale_recovery"
        ],
        "sources": [
            *ctx.cite_export("logs-platform", "logs-requests", "logs-lifecycle", "logs-audit"),
            *ctx.cite("reconciliation"),
        ],
    }


def build_restart_switch(ctx: Context) -> Record:
    switch = as_dict(dig(ctx.data("freeze"), "window", "restart_switch"), "restart switch")
    production = ctx.rule("production_unchanged")
    pause = ctx.data("switch_pause")
    kept = (
        "operation",
        "before",
        "after",
        "command",
        "write_started_utc",
        "write_finished_utc",
        "read_back",
        "supervisor_line",
        "heartbeat_after",
        "timing_note",
        "scheduled_job",
        "production_change",
    )
    return {
        "what": (
            "The restart-cadence switch: its value at the window start, its state in every "
            "heartbeat and restart_switch line of the window, and the pause after the window"
        ),
        "at_window_start": {
            "object": split_bucket_path(switch.get("object")),
            "value": switch.get("value"),
            "written_utc": switch.get("written_utc"),
            "health_after": switch.get("health_after"),
            "slots_utc": switch.get("slots_utc"),
            "recorded_in": ctx.source("freeze"),
        },
        "during_window": {
            "heartbeats_by_switch_state": production.get("restart_switch_in_heartbeats"),
            "restart_switch_lines": production.get("restart_switch_lines"),
            "planned_restart_lines": ctx.rule("heartbeat_gaps").get("planned_restart_lines"),
            "recorded_in": ctx.source("reconciliation"),
        },
        "pause_after_window": {
            "object": split_bucket_path(pause.get("object")),
            **pick(pause, kept),
            "recorded_in": ctx.source("switch_pause"),
        },
        "sources": ctx.cite("freeze", "reconciliation", "switch_pause"),
    }


# --- Feature matrix ----------------------------------------------------------------------


def m6_items(ctx: Context, names: Sequence[str]) -> list[Record]:
    items = as_list(ctx.data("m6_acceptance").get("exit_list"), "m6 exit list")
    return [
        pick(item, ("item", "status", "evidence"))
        for item in items
        if isinstance(item, dict) and item.get("item") in names
    ]


def deliveries_for(ctx: Context, executions: set[str]) -> list[Record]:
    return [
        pick(record, LEDGER_FIELDS)
        for record in by_time(ctx.export.records("ledger-deliveries"))
        if record.get("execution_id") in executions
    ]


def delivered_executions(runs: Iterable[Record]) -> set[str]:
    return {str(run.get("executionId")) for run in runs if run.get("outcome") == "delivered"}


def scheduled_feature(
    ctx: Context, title: str, job: str, checks: Sequence[str], event_markers: bool = False
) -> Record:
    jobs_rule = ctx.rule("jobs")
    definitions = as_dict(jobs_rule.get("definitions"), "jobs definitions")
    deployed = [
        item
        for item in as_list(definitions.get("deployed_jobs_registered"), "deployed jobs")
        if isinstance(item, dict) and item.get("name") == job
    ]
    schedule = deployed[0].get("schedule") if deployed else None
    registered = [line for line in lifecycle_lines(ctx) if line.get("kind") == "jobs_registered"]
    listing = sum(
        1
        for line in registered
        if any(
            isinstance(item, dict) and item.get("name") == job and item.get("schedule") == schedule
            for item in as_list(line.get("jobs", []), "registered jobs")
        )
    )
    runs = job_runs(ctx, job)
    delivered = [run for run in runs if run.get("outcome") == "delivered"]
    silent = [run for run in runs if run.get("outcome") != "delivered"]
    shown = by_time([*delivered, *([silent[0], silent[-1]] if silent else [])])
    ledger = deliveries_for(ctx, delivered_executions(runs))
    markers = sorted(
        str(item.get("name"))
        for item in ctx.export.records("bucket-markers")
        if item.get("job") == job and (event_markers or not str(item.get("slot")).startswith("ev-"))
    )
    reconciliation_key = {"a3-briefing": "briefing", "a3-recap": "recap"}.get(job, "watcher")
    return {
        "feature": title,
        "trigger": {
            "kind": "schedule (Hermes cron job of the deployed instance)",
            "job": job,
            "definition": deployed,
            "timezone": definitions.get("timezone"),
            "definitions_source": definitions.get("source"),
            "deployed_matches_definitions": definitions.get("deployed_matches_definitions"),
            "jobs_registered_lines_in_window": len(registered),
            "jobs_registered_lines_with_this_job": listing,
            "runs_by_trigger_source_and_operator_path": tally(
                f"{run.get('trigger')}/{run.get('source')}/{run.get('operatorPath') or 'none'}"
                for run in runs
            ),
            "marker_objects": markers,
        },
        "execution": {
            "runs": len(runs),
            "outcomes": tally(run.get("outcome") for run in runs),
            "first_run_utc": runs[0].get("ts") if runs else None,
            "last_run_utc": runs[-1].get("ts") if runs else None,
            "delivered_items_by_kind": tally(
                record.get("alert_kind") or record.get("kind")
                for record in ledger
                if record.get("kind") != "delivery"
            ),
            "job_run_lines": [pick(run, JOB_RUN_FIELDS) for run in shown],
            "job_run_lines_shown": "every delivered run"
            + ("; the first and the last silent run" if silent else ""),
            "deliveries_ledger": ledger,
            "reconciliation": jobs_rule.get(reconciliation_key),
        },
        "checks": m6_items(ctx, checks),
        "sources": [
            *ctx.cite_export(
                "logs-job-run", "ledger-deliveries", "bucket-markers", "logs-lifecycle"
            ),
            *ctx.cite("reconciliation", "m6_acceptance"),
        ],
    }


def turns_with(ctx: Context, tools: frozenset[str]) -> list[Record]:
    return [
        record
        for record in ctx.export.window("ledger-activity")
        if record.get("kind") == "turn"
        and tools & {str(tool) for tool in as_list(record.get("tools", []), "turn tools")}
    ]


def request_feature(
    ctx: Context, title: str, tools: frozenset[str], skills: Sequence[str], checks: Sequence[str]
) -> Record:
    turns = turns_with(ctx, tools)
    skill_rule = as_dict(ctx.rule("skills").get("skills"), "skills")
    used = [str(tool) for turn in turns for tool in as_list(turn.get("tools", []), "turn tools")]
    return {
        "feature": title,
        "trigger": {
            "kind": "user request (activity ledger turn)",
            "tools": sorted(tools),
            "turns": len(turns),
            "by_channel": tally(turn.get("channel") for turn in turns),
            "by_tool": tally(tool for tool in used if tool in tools),
            "first_utc": turns[0].get("ts") if turns else None,
            "last_utc": turns[-1].get("ts") if turns else None,
        },
        "execution": {
            "outcomes": tally(turn.get("outcome") for turn in turns),
            "turn_records": [pick(turn, TURN_FIELDS) for turn in turns],
            "reconciliation_skills": {
                name: skill_rule[name] for name in skills if name in skill_rule
            },
        },
        "checks": m6_items(ctx, checks),
        "sources": [
            *ctx.cite_export("ledger-activity"),
            *ctx.cite("reconciliation", "m6_acceptance"),
        ],
    }


def watcher_alerts(ctx: Context, alert_kinds: frozenset[str] | None = None) -> list[Record]:
    ledger = deliveries_for(ctx, delivered_executions(job_runs(ctx, "a3-watcher")))
    return [
        record
        for record in ledger
        if record.get("kind") == "alert"
        and (alert_kinds is None or record.get("alert_kind") in alert_kinds)
    ]


def build_email(ctx: Context) -> Record:
    feature = request_feature(
        ctx,
        "Email integration",
        frozenset({"email_list_unread", "email_read", "email_create_draft"}),
        ("email",),
        ("T-PRO-03",),
    )
    live = ctx.data("google_live")
    rows = as_dict(live.get("rows"), "google live rows")
    alerts = watcher_alerts(ctx)
    feature["proactive"] = {
        "watcher_alerts_by_kind_in_window": tally(item.get("alert_kind") for item in alerts),
        "mail_alerts_in_window": sum(1 for item in alerts if item.get("alert_kind") != "meeting"),
        "mail_seeds": dig(ctx.data("calendar_seeds"), "not_done"),
        "mail_seeds_recorded_in": ctx.source("calendar_seeds"),
    }
    feature["laptop_live_run"] = {
        "recorded_in": ctx.source("google_live"),
        "rows": {
            row: pick(
                as_dict(rows.get(row), f"google live row {row}"),
                ("check", "status", "file", "basis"),
            )
            for row in ("50", "123")
        },
        "limits": live.get("limits"),
    }
    feature["sources"] = [*feature["sources"], *ctx.cite("google_live", "calendar_seeds")]
    return feature


def build_calendar(ctx: Context) -> Record:
    feature = request_feature(
        ctx,
        "Calendar intelligence",
        frozenset({"calendar_conflicts", "calendar_suggest_slot", "meeting_prep"}),
        ("calendar",),
        ("T-PRO-04", "T-PRO-03"),
    )
    meetings = watcher_alerts(ctx, frozenset({"meeting"}))
    seeds = ctx.data("calendar_seeds")
    feature["proactive"] = {
        "meeting_alerts_in_window": len(meetings),
        "meeting_alert_records": meetings,
    }
    feature["seed_planting"] = {
        "result": seeds.get("result"),
        "deviations": seeds.get("deviations"),
        "recorded_in": ctx.source("calendar_seeds"),
    }
    feature["sources"] = [
        *feature["sources"],
        *ctx.cite_export("ledger-deliveries", "logs-job-run"),
        *ctx.cite("calendar_seeds"),
    ]
    return feature


def build_knowledge_base(ctx: Context) -> Record:
    feature = request_feature(
        ctx,
        "Personal knowledge base",
        frozenset({"memory", "memory_sources", "session_search"}),
        (),
        (),
    )
    checks = ctx.data("deployed_checks")
    persistence = as_dict(checks.get("persistence"), "deployed checks persistence")
    turns = [
        pick(turn, ("utc", "status", "seconds", "memory"))
        for turn in as_list(checks.get("turns"), "deployed checks turns")
        if isinstance(turn, dict) and "memory" in turn
    ]
    feature["deployed_recall_before_window"] = {
        "fact_snapshot": persistence.get("fact_snapshot"),
        "turns": turns,
        "kept": (
            "time, status, seconds and the memory note of each turn; prompts and replies "
            "are not copied"
        ),
        "recorded_in": ctx.source("deployed_checks"),
    }
    m5_rows = [
        pick(row, ("index", "clause", "status", "carried_to"))
        for row in as_list(ctx.data("m5_open_clauses").get("rows"), "m5 rows")
        if isinstance(row, dict) and row.get("item") == "T-MEM-07"
    ]
    m7_rows = [
        pick(row, ("index", "clause", "status", "evidence"))
        for row in as_list(ctx.data("m7_acceptance").get("carried_from_m5"), "m7 carried rows")
        if isinstance(row, dict) and row.get("item") == "T-MEM-07"
    ]
    feature["check_rows"] = {
        "t_mem_07_at_m5": {"rows": m5_rows, "recorded_in": ctx.source("m5_open_clauses")},
        "t_mem_07_at_m7": {"rows": m7_rows, "recorded_in": ctx.source("m7_acceptance")},
    }
    feature["sources"] = [
        *feature["sources"],
        *ctx.cite("deployed_checks", "m5_open_clauses", "m7_acceptance"),
    ]
    return feature


def rows_for_check(value: object, check: str) -> list[Record]:
    found: list[Record] = []
    if isinstance(value, dict):
        if value.get("check") == check:
            found.append(value)
        for item in value.values():
            found.extend(rows_for_check(item, check))
    elif isinstance(value, list):
        for item in value:
            found.extend(rows_for_check(item, check))
    return found


def build_rate_limit(ctx: Context) -> Record:
    live = ctx.data("router_live")
    turns = [as_dict(turn, "live turn") for turn in as_list(live.get("live_turns"), "live turns")]
    on_turn = next(
        (
            number
            for number, turn in enumerate(turns, 1)
            if turn.get("reason") == "rate_limit_simulated"
        ),
        None,
    )
    fields = ("clause", "milestone_part", "status", "evidence", "measured", "gap")
    exit_rows = rows_for_check(ctx.data("exit_reconciliation"), "T-ROUTE-08")
    later_rows = rows_for_check(ctx.data("open_clauses"), "T-ROUTE-08")
    routing = ctx.export.window("logs-routing")
    states = ctx.export.window("logs-state-change")
    decisions = [line for line in routing if line.get("kind") == "route_decision"]
    results = [line for line in routing if line.get("kind") == "route_result"]
    return {
        "what": (
            "Rate-limit simulation (T-ROUTE-08): the stored laptop live run, the stored check "
            "rows, and what the routing log of the deployed window shows"
        ),
        "laptop_live_run": {
            "recorded_in": ctx.source("router_live"),
            **pick(live, ("captured_at_utc", "scope", "live_settings")),
            "turns": turns,
            "switch_on_turn": on_turn,
            "switch_off_turn": on_turn + 1
            if on_turn is not None and on_turn < len(turns)
            else None,
            "not_tested": live.get("not_tested"),
            "kept": (
                "the record keeps the routing fields of each turn (target, reason, rule, model, "
                "cloud calls, latency); it holds no raw routing log line and no transcript"
            ),
        },
        "check_rows_2026_11_12": {
            "recorded_in": ctx.source("exit_reconciliation"),
            "rows": [pick(row, fields) for row in exit_rows],
        },
        "check_rows_2026_11_13": {
            "recorded_in": ctx.source("open_clauses"),
            "rows": [pick(row, fields) for row in later_rows],
        },
        "deployed_window": {
            "route_lines": len(routing),
            "route_decisions_by_target_reason_model": tally(
                f"{line.get('target')}/{line.get('reason')}/{line.get('model')}"
                for line in decisions
            ),
            "route_results_by_target_reason_succeeded": tally(
                f"{line.get('target')}/{line.get('reason')}/{line.get('succeeded')}"
                for line in results
            ),
            "lines_with_reason_rate_limit_simulated": sum(
                1 for line in routing if line.get("reason") == "rate_limit_simulated"
            ),
            "state_change_lines_by_event": tally(line.get("event") for line in states),
            "state_change_simulate_429_lines": sum(
                1 for line in states if line.get("event") == "simulate_429"
            ),
            "local_route_lines": [
                pick(line, ROUTE_FIELDS) for line in routing if line.get("target") == "local"
            ],
        },
        "sources": [
            *ctx.cite("router_live", "exit_reconciliation", "open_clauses"),
            *ctx.cite_export("logs-routing", "logs-state-change"),
        ],
    }


# --- Assembly and writing ----------------------------------------------------------------


def render_json(value: object) -> str:
    return json.dumps(value, indent=1, ensure_ascii=True) + "\n"


def render_jsonl(records: Iterable[Mapping[str, Any]]) -> str:
    return "".join(
        json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n"
        for record in records
    )


def build_outputs(ctx: Context, deployment_dir: Path, feature_dir: Path) -> dict[Path, str]:
    restarts = build_restarts(ctx)
    deployment: dict[str, str] = {
        "window.json": render_json(build_window(ctx)),
        "coverage.json": render_json(build_coverage(ctx)),
        "heartbeat-hourly.jsonl": render_jsonl(build_heartbeat_hourly(ctx)),
        "heartbeat-objects-hourly.jsonl": render_jsonl(build_heartbeat_objects_hourly(ctx)),
        "restarts.jsonl": render_jsonl(restarts),
        "restart-lifecycle.jsonl": render_jsonl(lifecycle_lines(ctx)),
        "restores.jsonl": render_jsonl(build_restores(ctx)),
        "snapshot-objects.jsonl": render_jsonl(ctx.export.records("bucket-snapshots")),
        "snapshot-log-hourly.jsonl": render_jsonl(build_snapshot_log_hourly(ctx)),
        "final-snapshots.jsonl": render_jsonl(build_final_snapshots(ctx)),
        "persistence.json": render_json(build_persistence(ctx)),
        "jobs.json": render_json(build_jobs(ctx)),
        "incidents.json": render_json(build_incidents(ctx, restarts)),
        "restart-switch.json": render_json(build_restart_switch(ctx)),
        "platform.jsonl": render_jsonl(ctx.export.window("logs-platform")),
        "audit.jsonl": render_jsonl(ctx.export.window("logs-audit")),
        "dependency-state.jsonl": render_jsonl(ctx.export.window("logs-dependency-state")),
    }
    features: dict[str, str] = {
        "briefing.json": render_json(
            scheduled_feature(
                ctx, "Morning briefing", "a3-briefing", ("T-PRO-01", "T-PRO-06", "T-PRO-07")
            )
        ),
        "recap.json": render_json(
            scheduled_feature(
                ctx, "End-of-day recap", "a3-recap", ("T-PRO-02", "T-PRO-06", "T-PRO-07")
            )
        ),
        "alerts.json": render_json(
            scheduled_feature(
                ctx, "Proactive alerts", "a3-watcher", ("T-PRO-03", "T-PRO-06", "T-PRO-10"), True
            )
        ),
        "email.json": render_json(build_email(ctx)),
        "calendar-intelligence.json": render_json(build_calendar(ctx)),
        "knowledge-base.json": render_json(build_knowledge_base(ctx)),
        "rate-limit-simulation.json": render_json(build_rate_limit(ctx)),
    }
    outputs = {deployment_dir / name: text for name, text in deployment.items()}
    outputs.update({feature_dir / name: text for name, text in features.items()})
    return outputs


def write_outputs(outputs: Mapping[Path, str]) -> None:
    """Each file through a temporary file in its own directory and a rename."""
    for path, content in outputs.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".m10-", suffix=".tmp")
        try:
            with os.fdopen(handle, "w", encoding="ascii", newline="\n") as stream:
                stream.write(content)
            os.chmod(temporary, 0o644)
            os.replace(temporary, path)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(temporary)
            raise


def parse_arguments(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="m10_evidence_excerpts.py",
        description="Write the excerpt files of deployment-evidence/ and feature-matrix/.",
    )
    parser.add_argument("--export", required=True, type=Path, help="the window export directory")
    parser.add_argument(
        "--project-number", required=True, help="refused in every output line (6 to 20 digits)"
    )
    parser.add_argument("--project-id", default="", help="also refused in every output line")
    parser.add_argument("--evidence-dir", type=Path, default=DEFAULT_EVIDENCE_DIR)
    parser.add_argument("--deployment-dir", type=Path, default=DEFAULT_DEPLOYMENT_DIR)
    parser.add_argument("--feature-dir", type=Path, default=DEFAULT_FEATURE_DIR)
    parser.add_argument("--dry-run", action="store_true", help="check everything, write nothing")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    try:
        arguments = parse_arguments(argv)
    except SystemExit as stop:
        return EXIT_OK if stop.code in (0, None) else EXIT_USAGE
    try:
        guard = Guard(arguments.project_number, arguments.project_id)
    except ValueError as problem:
        print(f"m10_evidence_excerpts: {problem}", file=sys.stderr)
        return EXIT_USAGE
    try:
        export = load_export(arguments.export)
        context = load_context(export, arguments.evidence_dir)
        outputs = build_outputs(context, arguments.deployment_dir, arguments.feature_dir)
        checked = guard.check(outputs)
    except Refusal as refusal:
        print(f"m10_evidence_excerpts: refused, nothing written: {refusal}", file=sys.stderr)
        return EXIT_REFUSED
    except (OSError, UnicodeError, ValueError) as problem:
        print(
            f"m10_evidence_excerpts: refused, nothing written: {type(problem).__name__}",
            file=sys.stderr,
        )
        return EXIT_REFUSED
    if not arguments.dry_run:
        write_outputs(checked)
    verb = "checked (dry run, nothing written)" if arguments.dry_run else "wrote"
    for path, content in checked.items():
        print(f"{verb} {display(path)}: {content.count(chr(10))} lines")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
