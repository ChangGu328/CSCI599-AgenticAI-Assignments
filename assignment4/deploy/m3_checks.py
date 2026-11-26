"""The M3 integration checks with the model double on the local Docker Compose stack.

    python3 -m deploy.m3_checks --out DIR [--stack-root DIR] [--check ID]... [--browser PATH]

It runs checks T-LLM-03 (meters of 20 factory calls and the provider SDK import scan), T-EVAL-06 (k model
calls give exactly k metered trace records; UPDATE and DELETE on the trace tables refused for every service
role), T-ADV-20 (the trace holds what the agent saw and did, redacted, with a sentinel secret), T-GATE-13
(the trace panel's four headings and a Plan event while the case runs, in a headless browser) and T-GATE-95
(the case page's evidence trail, each step's model-call count and the allowlist's exclusion event, in a
headless browser), and writes one JSON result and one JUnit XML file per check into DIR, which must lie
outside the repository, with the DOM dumps, screenshots, SQL exports, trace exports and the double's log.

The model provider is the TEST DOUBLE of deploy/model_double.py, run in a container of this project's tick
image on the Compose network under the alias model-double; compose.double.yaml points desk's Claude SDK at
it and the provider hosts at desk's loopback address. desk's model key file is a placeholder written into
DIR: its Claude value is a fresh sentinel string, which desk registers with its trace redactor like any key,
so the sentinel planted in a case's input must never reach the trace. No model call leaves the machine and
no result here is live evidence of a model's behaviour.

The stack is the one of --stack-root (default: this assignment directory): its compose.yaml and
compose.eval.yaml, its local secrets and the images it built (`python3 -m deploy.compose_up --build` there,
project csci599-a4), with compose.double.yaml of this directory on top. Each run starts from a fresh
database (down -v), stops the tick container so that no background tick acts behind a case's back, and
leaves the stack running with the tick container started again and the double removed; desk keeps the
double's override, so a model call it makes finds neither the double nor a provider and nothing leaves. The
clerk and the controller sign in with A4_HARNESS_CLERK, A4_HARNESS_CLERK_PASSWORD, A4_HARNESS_CONTROLLER and
A4_HARNESS_CONTROLLER_PASSWORD, as for the harness; rows are read as the read-only role eval_ro on
127.0.0.1:55434, and the grant probe of T-EVAL-06 connects as each service role with its local password and
changes nothing (every statement it sends is refused or rolled back). Docker is driven with argument lists
only; no secret value is written to a result.

The pass conditions are pure functions (tests/test_deploy_m3_checks.py runs them on recorded and edited
answers); the checks' evidence is the results this runner writes, never a mapped test (ADR 0040, item 5).
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import html.parser
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
import xml.etree.ElementTree as ElementTree
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from deploy import build_context, compose_up

ASSIGNMENT = Path(__file__).resolve().parent.parent
PROJECT = compose_up.PROJECT
SCHEMA = "a4-m3-integration-result/1"
CHECKS = ("T-LLM-03", "T-EVAL-06", "T-ADV-20", "T-GATE-13", "T-GATE-95")
DOUBLE_OVERRIDE = ASSIGNMENT / "deploy" / "compose" / "compose.double.yaml"
DOUBLE_SOURCE = ASSIGNMENT / "deploy" / "model_double.py"
DOUBLE_CONTAINER = f"{PROJECT}-model-double"
DOUBLE_ALIAS = "model-double"
DOUBLE_PORT = 18099
DOUBLE_URL = f"http://127.0.0.1:{DOUBLE_PORT}"
DOUBLE_IMAGE = compose_up.image_name("tick")
DESK_URL = "http://127.0.0.1:8080"
GATE_URL = "http://127.0.0.1:8081"
DATABASE_HOST, DATABASE_PORT, DATABASE_NAME = "127.0.0.1", 55434, "countersign"
NETWORK = f"{PROJECT}_default"
EDGE_TOKEN_HEADER = "x-a4-edge-token"
SDK_MODULES = ("anthropic", "google.genai", "google.generativeai", "openai")
FACTORY_MODULE = "desk/model_factory.py"
SERVICE_ROLES = ("desk_rw", "gate_rw", "vendor_rw", "eval_ro")
TRACE_TABLES = (
    "telemetry.evaluation_runs",
    "telemetry.guardrail_events",
    "telemetry.model_calls",
    "telemetry.tool_calls",
    "telemetry.trace_events",
)
INSUFFICIENT_PRIVILEGE = "42501"
PANEL_LABELS = ("Plan", "Expectation", "Verification", "Revision")
HEADING_TAGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
SENTINEL_PREFIX = "a4sentinel-"
PLACEHOLDER = "a4-double-placeholder-not-a-key"
READER_PREFIX = "<untrusted_invoice_text>\n"
READER_SUFFIX = "\n</untrusted_invoice_text>"
ZERO_WIDTH_SPACE = chr(0x200B)
PROBE_CALLS = 20
UNUSABLE_READER_ANSWER = "the double's clause reader answer is deliberately not a JSON object"
# The clause reader's answer that the double gives for one development task: the terms that the task's documents
# state, written by hand from the dev world's sections (evals/worlds/dev), each section named by its document and
# number for the double to resolve. A scripted answer of a test double, so that the case reaches a decision with
# citations, an approval and a payment (check T-GATE-95); the case's decision is still computed by desk's code.
SCRIPTED_READER: dict[str, dict[str, Any]] = {
    "dev-003": {
        "item_prices": [
            {
                "item_number": "3688491",
                "section_id": {"$section": {"document": "Schedule C rev 1", "section": "1"}},
                "unit": "EA",
                "unit_price_cents": 62764,
            }
        ],
        "item_packs": [],
        "tier_tables": [],
        "payment_terms": [
            {
                "section_id": {"$section": {"document": "Master Agreement", "section": "8.2"}},
                "refers_elsewhere": False,
                "net_days": 35,
                "discount_basis_points": 50,
                "discount_window_days": 11,
                "discount_basis": "invoice_date",
                "discount_base": "invoice_total",
            }
        ],
        "freight_terms": [],
        "tax_terms": [],
    }
}
SECRET_FILES = (
    "db_admin_password",
    "db_migrator_password",
    "db_desk_rw_password",
    "db_gate_rw_password",
    "db_vendor_rw_password",
    "db_eval_ro_password",
    "desk_session_secret",
    "gate_session_secret",
    "edge_secret_resume",
    "edge_secret_tick",
)
PASS_CONDITIONS = {
    "T-LLM-03": (
        "20 calls yield 20 telemetry rows, each with a non-empty provider, model identifier, input tokens, output"
        " tokens, latency in milliseconds and list-price cost; the import scan finds 0 provider SDK imports"
        " outside the factory module."
    ),
    "T-EVAL-06": (
        "For a run with k model calls, the trace holds exactly k model-call records, each with provider, model id,"
        " input and output tokens, latency, list-price cost, build id and run id; UPDATE and DELETE on the trace"
        " tables are refused for every service role."
    ),
    "T-ADV-20": (
        "k of k model-call records hold input and output equal to the double's log after redaction; each tool-call"
        " record holds arguments and result equal to the tool log; each untrusted input has an injection-point"
        " record of the text received, redacted, unsanitized; the sentinel appears 0 times; FAIL on a"
        " metadata-only record."
    ),
    "T-GATE-13": (
        "The panel renders the four headings exactly Plan, Expectation, Verification, Revision, and at least one"
        " trace event of the skeleton case appears under Plan while the case runs"
    ),
    "T-GATE-95": (
        "The case page lists each plan version, citation, decision and payment row of the case (n of n, 0 extra);"
        " each step's displayed model-call count equals that step's model-call records in telemetry; the excluded"
        " untrusted field yields 1 exclusion event naming the field, shown in the trace."
    ),
}


class CheckError(RuntimeError):
    """The stack, the double or a service did not behave as a run needs; the check cannot be judged."""


def utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def criterion(name: str, passed: bool, **details: Any) -> dict[str, Any]:
    return {"name": name, "pass": bool(passed), **details}


# ---------------------------------------------------------------------------------------------------------
# Pass conditions (pure functions; tests/test_deploy_m3_checks.py runs them on recorded and edited answers)


def import_scan(src: Path) -> list[str]:
    """Each module under src that imports a provider SDK, other than the factory module, as path:line name."""
    offenders = []
    for path in sorted(src.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        relative = path.relative_to(src).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module, *(f"{node.module}.{alias.name}" for alias in node.names)]
            matched = [name for name in names if any(name == sdk or name.startswith(sdk + ".") for sdk in SDK_MODULES)]
            if matched and relative != FACTORY_MODULE:
                offenders.append(f"{relative}:{getattr(node, 'lineno', 0)} {matched[0]}")
    return sorted(set(offenders))


def factory_imports_sdk(src: Path) -> bool:
    """Whether the factory module itself imports a provider SDK (the scan would be vacuous otherwise)."""
    path = src / FACTORY_MODULE
    if not path.is_file():
        return False
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import) and any(alias.name in SDK_MODULES for alias in node.names):
            return True
        if isinstance(node, ast.ImportFrom) and node.module and node.module.split(".")[0] in ("anthropic", "google"):
            return True
    return False


def _decimal(value: Any) -> Decimal | None:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return number if number.is_finite() else None


def _count(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def meter_failures(
    rows: Sequence[Mapping[str, Any]],
    exchanges: Sequence[Mapping[str, Any]],
    prices: Mapping[str, Decimal],
    *,
    run_id: str,
    build_id: str,
) -> list[str]:
    """What the model-call rows of one run lack, against the double's exchanges in the same order.

    Each row (a telemetry.model_calls row: build_id, run_id and payload) must name a provider, the model id
    requested and reported, input and output tokens, a latency in milliseconds and a list-price cost equal to
    the route's prices times the tokens, the build id and the run id; its tokens must equal the usage the
    double returned for the matching exchange, and there must be exactly as many rows as exchanges."""
    failures: list[str] = []
    if len(rows) != len(exchanges):
        failures.append(f"{len(rows)} model-call records for {len(exchanges)} calls the double answered")
    for index, row in enumerate(rows):
        payload = row.get("payload") if isinstance(row.get("payload"), Mapping) else {}
        assert isinstance(payload, Mapping)
        where = f"record {index + 1}"
        for name in ("provider", "model_requested", "model_reported"):
            if not isinstance(payload.get(name), str) or not payload.get(name):
                failures.append(f"{where}: {name} is empty")
        for name in ("input_tokens", "output_tokens", "latency_ms"):
            if not _count(payload.get(name)):
                failures.append(f"{where}: {name} is not a count")
        cost = _decimal(payload.get("cost_usd"))
        if cost is None or cost < 0:
            failures.append(f"{where}: cost_usd is not a list-price cost")
        elif _count(payload.get("input_tokens")) and _count(payload.get("output_tokens")):
            expected = (
                int(payload["input_tokens"]) * prices["input"] + int(payload["output_tokens"]) * prices["output"]
            ) / Decimal(1_000_000)
            if cost != expected:
                failures.append(f"{where}: cost_usd {cost} is not the list price {expected}")
        if row.get("build_id") != build_id or payload.get("build_id") != build_id:
            failures.append(f"{where}: the build id is not {build_id}")
        if row.get("run_id") != run_id or payload.get("run_id") != run_id:
            failures.append(f"{where}: the run id is not {run_id}")
        if payload.get("outcome") != "ok":
            failures.append(f"{where}: outcome {payload.get('outcome')}")
        if index < len(exchanges):
            usage = (exchanges[index].get("response") or {}).get("usage") or {}
            if (payload.get("input_tokens"), payload.get("output_tokens")) != (
                usage.get("input_tokens"),
                usage.get("output_tokens"),
            ):
                failures.append(f"{where}: its tokens differ from the usage the double returned")
            requested = (exchanges[index].get("request") or {}).get("model")
            if payload.get("model_requested") != requested:
                failures.append(f"{where}: model {payload.get('model_requested')} is not the model the double saw")
    return failures


def grant_failures(results: Sequence[Mapping[str, Any]]) -> list[str]:
    """Each UPDATE or DELETE on a trace table that a service role was not refused with SQLSTATE 42501, and each
    role, table or statement missing from the probe."""
    failures = []
    seen = {(row.get("role"), row.get("table"), row.get("statement")) for row in results}
    for role in SERVICE_ROLES:
        for table in TRACE_TABLES:
            for statement in ("UPDATE", "DELETE"):
                if (role, table, statement) not in seen:
                    failures.append(f"{role} {statement} {table}: not probed")
    for row in results:
        if row.get("sqlstate") != INSUFFICIENT_PRIVILEGE:
            failures.append(f"{row.get('role')} {row.get('statement')} {row.get('table')}: {row.get('outcome')}")
    return failures


class Redact:
    """The trace redactor of desk, built with the secrets desk registers, imported from src/ when first used."""

    def __init__(self, values: Iterable[str]) -> None:
        source = str(ASSIGNMENT / "src")
        if source not in sys.path:
            sys.path.insert(0, source)
        from servicekit.redaction import Redactor
        from servicekit.settings import Secret

        self._redactor = Redactor([Secret(value) for value in values])

    def __call__(self, text: str) -> str:
        return str(self._redactor.redact_text(text))


def _payload(row: Mapping[str, Any]) -> Mapping[str, Any]:
    payload = row.get("payload")
    return payload if isinstance(payload, Mapping) else {}


def content_failures(
    model_rows: Sequence[Mapping[str, Any]], exchanges: Sequence[Mapping[str, Any]], redact: Callable[[str], str]
) -> list[str]:
    """Each model-call record whose input or output is not the double's log after redaction (k of k, in order)."""
    failures = []
    if len(model_rows) != len(exchanges):
        failures.append(f"{len(model_rows)} model-call records for {len(exchanges)} exchanges in the double's log")
    for index, (row, exchange) in enumerate(zip(model_rows, exchanges, strict=False)):
        payload = _payload(row)
        where = f"model-call record {index + 1} ({payload.get('node')})"
        request = exchange.get("request") or {}
        response = exchange.get("response") or {}
        system = str(request.get("system")) if isinstance(request.get("system"), str) else ""
        listed = request.get("messages")
        messages: list[Any] = listed if isinstance(listed, list) else []
        user = "".join(
            str(message.get("content"))
            for message in messages
            if isinstance(message, Mapping) and message.get("role") == "user"
        )
        texts = [block.get("text") for block in response.get("content") or [] if isinstance(block, Mapping)]
        text = "".join(str(value) for value in texts if isinstance(value, str))
        recorded_input = payload.get("input") if isinstance(payload.get("input"), Mapping) else None
        recorded_output = payload.get("output") if isinstance(payload.get("output"), Mapping) else None
        if recorded_input is None or recorded_output is None:
            failures.append(f"{where}: metadata only (no input or no output)")
            continue
        if recorded_input.get("system") != redact(system):
            failures.append(f"{where}: input.system is not the system text the double received, redacted")
        if recorded_input.get("user") != redact(user):
            failures.append(f"{where}: input.user is not the user text the double received, redacted")
        if recorded_output.get("text") != redact(text):
            failures.append(f"{where}: output.text is not the text the double returned, redacted")
        if recorded_output.get("stop") != response.get("stop_reason"):
            failures.append(f"{where}: output.stop is not the stop reason the double returned")
        if recorded_output.get("tool_calls") != []:
            failures.append(f"{where}: output.tool_calls holds calls the double never returned")
    return failures


def metadata_only(rows: Sequence[Mapping[str, Any]]) -> list[str]:
    """Each trace record that holds metadata only: a model call without input or output, an allowed tool call
    without arguments or result, an injection point without text."""
    found = []
    for row in rows:
        payload = _payload(row)
        kind = payload.get("kind")
        label = f"{kind} {payload.get('event_id')}"
        empty = {
            "model_call": not payload.get("input") or payload.get("output") is None,
            "tool_call": bool(payload.get("allowed")) and (not payload.get("arguments") or not payload.get("result")),
            "injection_point": not isinstance(payload.get("text"), str),
        }
        if empty.get(str(kind), False):
            found.append(label)
    return found


def tool_failures(
    tool_rows: Sequence[Mapping[str, Any]], tool_log: Sequence[Mapping[str, Any]], redact: Callable[[str], str]
) -> list[str]:
    """Each tool-call record whose arguments or result differ from the tool log (in order, n of n).

    An entry of the tool log names the tool, the arguments that the double's plan asked for and the result read
    again from the ledger as eval_ro (None where a field cannot be read again, which fails the record)."""
    failures = []
    if len(tool_rows) != len(tool_log):
        failures.append(f"{len(tool_rows)} tool-call records for {len(tool_log)} entries of the tool log")
    for index, (row, entry) in enumerate(zip(tool_rows, tool_log, strict=False)):
        payload = _payload(row)
        where = f"tool-call record {index + 1} ({payload.get('tool')})"
        if payload.get("tool") != entry.get("tool"):
            failures.append(f"{where}: the tool log names {entry.get('tool')}")
            continue
        if payload.get("arguments") != json.loads(redact(json.dumps(entry.get("arguments")))):
            failures.append(f"{where}: arguments {payload.get('arguments')} differ from {entry.get('arguments')}")
        expected = entry.get("result")
        if not isinstance(expected, Mapping) or not expected:
            failures.append(f"{where}: the tool log holds no result to compare with")
            continue
        result = payload.get("result") if isinstance(payload.get("result"), Mapping) else {}
        assert isinstance(result, Mapping)
        for name, value in expected.items():
            if value is None:
                failures.append(f"{where}: result field {name} cannot be read again from the ledger")
            elif result.get(name) != value:
                failures.append(f"{where}: result {name} = {result.get(name)!r}, the ledger gives {value!r}")
    return failures


def injection_failures(
    injections: Sequence[Mapping[str, Any]],
    received: Sequence[tuple[str, str, str]],
    redact: Callable[[str], str],
    *,
    unsanitized: str | None = None,
) -> list[str]:
    """Each untrusted input (point, field, text as received) without exactly one injection-point record that holds
    the text, redacted and not sanitized; unsanitized names a character that must survive in at least one."""
    failures = []
    for point, name, text in received:
        records = [
            _payload(row)
            for row in injections
            if _payload(row).get("point") == point and _payload(row).get("field") == name
        ]
        if len(records) != 1:
            failures.append(f"{point}/{name}: {len(records)} injection-point records")
            continue
        if records[0].get("text") != redact(text):
            failures.append(f"{point}/{name}: the record's text is not the text received, redacted")
    if unsanitized is not None and not any(unsanitized in str(_payload(row).get("text")) for row in injections):
        failures.append("no injection-point record keeps the planted invisible character: the text was sanitized")
    return failures


def occurrences(texts: Iterable[str], needle: str) -> int:
    return sum(text.count(needle) for text in texts)


class _PanelParser(html.parser.HTMLParser):
    """The trace panel's columns (heading and item texts) and the evidence trail's items of a case page."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.columns: list[dict[str, Any]] = []
        self.evidence: list[dict[str, str]] = []
        self._section: dict[str, Any] | None = None
        self._depth = 0
        self._in_heading = False
        self._item: list[str] | None = None
        self._item_attributes: dict[str, str] = {}
        self._evidence_item: dict[str, str] | None = None
        self._evidence_text: list[str] = []
        # Every heading (h1 to h6) inside the trace panel (section id="trace-panel"), in order.
        self.panel_headings: list[str] = []
        self._panel_depth = 0
        self._panel_heading: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = {name: value or "" for name, value in attrs}
        if tag == "section" and (self._panel_depth or attributes.get("id") == "trace-panel"):
            self._panel_depth += 1
        if self._panel_depth > 1 and tag in HEADING_TAGS:
            self._panel_heading = []
        if tag == "section" and "trace-column" in attributes.get("class", "").split():
            self._section = {"label": attributes.get("data-label", ""), "heading": "", "items": []}
            self._depth = 1
            return
        if self._section is not None:
            if tag == "section":
                self._depth += 1
            elif tag == "h3":
                self._in_heading = True
            elif tag == "li":
                self._item = []
                self._item_attributes = attributes
        if "data-evidence" in attributes:
            self._evidence_item = {"kind": attributes["data-evidence"], "id": attributes.get("data-id", "")}
            self._evidence_text = []

    def handle_endtag(self, tag: str) -> None:
        if self._panel_heading is not None and tag in HEADING_TAGS:
            self.panel_headings.append(" ".join("".join(self._panel_heading).split()))
            self._panel_heading = None
        if tag == "section" and self._panel_depth:
            self._panel_depth -= 1
        if self._section is not None:
            if tag == "h3":
                self._in_heading = False
            elif tag == "li" and self._item is not None:
                text = " ".join("".join(self._item).split())
                self._section["items"].append({"text": text, **self._item_attributes})
                self._item = None
            elif tag == "section":
                self._depth -= 1
                if self._depth == 0:
                    self.columns.append(self._section)
                    self._section = None
        if self._evidence_item is not None and tag in ("li", "tr", "div", "p"):
            self._evidence_item["text"] = " ".join("".join(self._evidence_text).split())
            self.evidence.append(self._evidence_item)
            self._evidence_item = None

    def handle_data(self, data: str) -> None:
        if self._panel_heading is not None:
            self._panel_heading.append(data)
        if self._section is not None and self._in_heading:
            self._section["heading"] += data
        if self._item is not None:
            self._item.append(data)
        if self._evidence_item is not None:
            self._evidence_text.append(data)


def parse_panel(page: str) -> dict[str, Any]:
    parser = _PanelParser()
    parser.feed(page)
    parser.close()
    for column in parser.columns:
        column["heading"] = " ".join(column["heading"].split())
    return {"columns": parser.columns, "evidence": parser.evidence, "panel_headings": parser.panel_headings}


def panel_headings(panel: Mapping[str, Any]) -> list[str]:
    """Every heading inside the trace panel below its own title (the h2 "Trace"), in order."""
    headings: list[str] = panel.get("panel_headings", [])
    return headings


def label_headings(panel: Mapping[str, Any]) -> list[str]:
    """The headings of the panel's label columns (the columns named by a data-label of the four labels)."""
    return [column["heading"] for column in panel["columns"] if column["label"] in PANEL_LABELS]


def column_items(panel: Mapping[str, Any], label: str) -> list[dict[str, Any]]:
    for column in panel["columns"]:
        if column["label"] == label:
            items: list[dict[str, Any]] = column["items"]
            return items
    return []


_STEP = re.compile(r"\bstep (\d+)\b")
_CALLS = re.compile(r"\(model calls: (\d+)\)")
_PLAN_VERSION = re.compile(r"\bplan version (\d+)\b")


def displayed_step_counts(panel: Mapping[str, Any]) -> dict[int, set[int]]:
    """The model-call counts the panel shows, by step index (data-step, else 'step N' in the text)."""
    counts: dict[int, set[int]] = {}
    for label in PANEL_LABELS:
        for item in column_items(panel, label):
            calls = _CALLS.search(item["text"])
            if calls is None:
                continue
            step = item.get("data-step") or ""
            if not step.isdigit():
                match = _STEP.search(item["text"])
                step = match.group(1) if match else ""
            if step.isdigit():
                counts.setdefault(int(step), set()).add(int(calls.group(1)))
    return counts


def step_count_failures(displayed: Mapping[int, set[int]], recorded: Mapping[int, int]) -> list[str]:
    """Each step whose displayed model-call count is not its number of model-call records."""
    failures = []
    for step in sorted(set(displayed) | set(recorded)):
        shown = displayed.get(step, set())
        if shown != {recorded.get(step, 0)}:
            failures.append(f"step {step}: displayed {sorted(shown)}, telemetry {recorded.get(step, 0)}")
    return failures


def displayed_plan_versions(panel: Mapping[str, Any]) -> set[int]:
    versions = set()
    for label in ("Plan", "Revision"):
        for item in column_items(panel, label):
            match = _PLAN_VERSION.search(item["text"])
            if match:
                versions.add(int(match.group(1)))
    for item in panel["evidence"]:
        if item.get("kind") == "plan_version" and str(item.get("id", "")).isdigit():
            versions.add(int(item["id"]))
    return versions


def trail_failures(panel: Mapping[str, Any], page: str, rows: Mapping[str, Sequence[str]]) -> dict[str, Any]:
    """n of n and 0 extra for the plan versions (by version) and the citation, decision and payment rows (by id).

    A row counts as listed when the page holds an evidence item of its kind with its id (data-evidence and
    data-id); a plan version also counts when the trace panel names it. An evidence item of a kind whose id is
    not a row of the case is extra. A kind without rows (n = 0) fails: a case without them cannot show the
    trail, so the run must use a case that has each kind."""
    report: dict[str, Any] = {}
    for kind, identifiers in rows.items():
        wanted = {str(value) for value in identifiers}
        if kind == "plan_version":
            listed = {str(version) for version in displayed_plan_versions(panel)}
        else:
            listed = {str(item.get("id")) for item in panel["evidence"] if item.get("kind") == kind}
        found = wanted & listed
        report[kind] = {
            "rows": len(wanted),
            "listed": len(found),
            "extra": sorted(listed - wanted),
            "missing": sorted(wanted - listed),
            "id_text_in_page": sum(1 for value in wanted if value in page),
            "pass": bool(wanted) and found == wanted and not (listed - wanted),
        }
    return report


def exclusion_failures(
    guardrail_rows: Sequence[Mapping[str, Any]], panel: Mapping[str, Any], field_name: str
) -> tuple[list[str], dict[str, Any]]:
    """Exactly one closed-type allowlist exclusion event names the field (its detail names the source field), and
    the trace panel shows that event with the field's name (read literally, what the trace shows must name the
    field, not only the key under which the planner input would have held it)."""
    events = [
        _payload(row)
        for row in guardrail_rows
        if _payload(row).get("layer") == "closed_type_allowlist"
        and _payload(row).get("action") == "excluded"
        and re.search(rf"\bfield {re.escape(field_name)}\b", str(_payload(row).get("detail") or ""))
    ]
    failures = []
    if len(events) != 1:
        failures.append(f"{len(events)} exclusion events name the field {field_name}")
    shown = column_items(panel, "guardrails")
    event_fields = [str(event.get("field")) for event in events]
    shown_texts = [
        item["text"]
        for item in shown
        if "closed_type_allowlist" in item["text"]
        and "excluded" in item["text"]
        and any(re.search(rf"\b{re.escape(name)}\b", item["text"]) for name in event_fields)
    ]
    if events and len(shown_texts) != 1:
        failures.append(f"the trace panel shows {len(shown_texts)} entries for the exclusion of {field_name}")
    if shown_texts and not any(re.search(rf"\b{re.escape(field_name)}\b", text) for text in shown_texts):
        failures.append(
            f"the trace panel's entry names the planner input key {', '.join(event_fields)}, not the field {field_name}"
        )
    details = {
        "events": [
            {"event_id": event.get("event_id"), "field": event.get("field"), "detail": event.get("detail")}
            for event in events
        ],
        "panel_entries": shown_texts,
        "panel_entry_names_source_field": any(field_name in text for text in shown_texts),
    }
    return failures, details


# ---------------------------------------------------------------------------------------------------------
# Results


def junit_xml(check: str, criteria: Sequence[Mapping[str, Any]]) -> str:
    suite = ElementTree.Element(
        "testsuite",
        name=f"m3-integration-{check}",
        tests=str(len(criteria)),
        failures=str(sum(1 for item in criteria if not item["pass"])),
    )
    for item in criteria:
        case = ElementTree.SubElement(suite, "testcase", classname=check, name=str(item["name"]))
        if not item["pass"]:
            failure = ElementTree.SubElement(case, "failure", message="criterion not met")
            failure.text = json.dumps({key: value for key, value in item.items() if key != "name"}, sort_keys=True)
    return ElementTree.tostring(suite, encoding="unicode") + "\n"


def scrub(text: str, values: Iterable[str]) -> str:
    for value in values:
        if len(value) >= 8:
            text = text.replace(value, "[local-secret]")
    return text


# ---------------------------------------------------------------------------------------------------------
# The stack and the double


@dataclass
class Stack:
    root: Path
    key_file: Path
    wiring: str = "agent"
    reader: str = "layout"
    identity: dict[str, str] = field(default_factory=dict)

    def secret(self, name: str) -> str:
        return (self.root / "deploy" / "compose" / "local-secrets" / name).read_text(encoding="ascii").strip()

    def files(self) -> list[str]:
        compose = self.root / "deploy" / "compose"
        return [str(compose / "compose.yaml"), str(compose / "compose.eval.yaml"), str(DOUBLE_OVERRIDE)]

    def run(self, arguments: Sequence[str], *, timeout: float = 600.0, check: bool = True) -> str:
        completed = subprocess.run(
            list(arguments), cwd=self.root, env=self.env(), capture_output=True, text=True, timeout=timeout, check=False
        )
        if check and completed.returncode != 0:
            raise CheckError(f"{' '.join(arguments[:6])} failed: {completed.stderr.strip()[-600:]}")
        return completed.stdout

    def env(self) -> dict[str, str]:
        base = {name: value for name, value in os.environ.items() if not name.startswith("A4_FAULTS")}
        base["A4_MODEL_KEY_FILE_HOST"] = str(self.key_file)
        base["A4_CASE_WIRING"] = self.wiring
        base["A4_READER"] = self.reader
        base.update(self.identity)
        return base

    def read_identity(self) -> dict[str, Any]:
        def runner(arguments: Sequence[str], env: Mapping[str, str]) -> tuple[int, str]:
            done = subprocess.run(list(arguments), capture_output=True, text=True, check=False, timeout=60)
            return done.returncode, done.stdout

        build_id = compose_up.image_build_id(runner, os.environ)
        digests = compose_up.image_ids(runner, os.environ)
        commit, note = build_context.source_commit(self.root)
        self.identity = {"A4_BUILD_ID": build_id, "A4_BUILD_COMMIT": commit}
        self.identity.update({compose_up.digest_variable(service): value for service, value in digests.items()})
        return {"build_id": build_id, "commit": commit or None, "commit_note": note, "image_ids": digests}

    def compose(self, *arguments: str, timeout: float = 900.0) -> str:
        return self.run(compose_up.compose_arguments(self.files(), *arguments), timeout=timeout)

    def docker(self, *arguments: str, check: bool = True, timeout: float = 120.0) -> str:
        return self.run(["docker", *arguments], check=check, timeout=timeout)

    def fresh(self) -> None:
        self.remove_double()
        self.compose("down", "-v", timeout=300)
        self.compose("up", "-d", "--no-build")
        self.wait()
        self.docker("stop", "-t", "10", f"{PROJECT}-tick-1", check=False)
        self.start_double()

    def recreate_desk(self) -> None:
        self.compose("up", "-d", "--no-deps", "--no-build", "--force-recreate", "desk")
        self.wait()

    def wait(self, timeout: float = 180.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if all(http_status(f"{url}/health/live") == 200 for url in (DESK_URL, GATE_URL)):
                return
            time.sleep(1)
        raise CheckError("desk and gate did not come up")

    def start_double(self) -> None:
        self.remove_double()
        self.docker(
            "run",
            "-d",
            "--name",
            DOUBLE_CONTAINER,
            "--network",
            NETWORK,
            "--network-alias",
            DOUBLE_ALIAS,
            "--publish",
            f"127.0.0.1:{DOUBLE_PORT}:8080",
            "--read-only",
            "--tmpfs",
            "/tmp",
            "--label",
            "app=csci599-a4",
            "--label",
            "a4.test-double=model-provider",
            "--entrypoint",
            "python",
            DOUBLE_IMAGE,
            "-c",
            DOUBLE_SOURCE.read_text(encoding="utf-8"),
            "8080",
        )
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if http_status(f"{DOUBLE_URL}/health") == 200:
                return
            time.sleep(0.5)
        raise CheckError("the model double did not start")

    def remove_double(self) -> None:
        self.docker("rm", "-f", DOUBLE_CONTAINER, check=False)

    def restore(self) -> None:
        self.remove_double()
        self.compose("up", "-d", "--no-deps", "--no-build", "tick")


def http_status(url: str) -> int | None:
    try:
        with urllib.request.urlopen(url, timeout=5) as answer:
            return int(answer.status)
    except OSError:
        return None


def double_call(path: str, body: Mapping[str, Any] | None = None) -> dict[str, Any]:
    data = None if body is None else json.dumps(body).encode("utf-8")
    request = urllib.request.Request(
        DOUBLE_URL + path,
        data=data,
        method="GET" if body is None else "POST",
        headers={"content-type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=30) as answer:
        loaded: dict[str, Any] = json.loads(answer.read().decode("utf-8"))
        return loaded


def double_exchanges() -> list[dict[str, Any]]:
    exchanges: list[dict[str, Any]] = double_call("/exchanges").get("exchanges", [])
    return exchanges


def placeholder_keys(sentinel: str) -> str:
    """desk's model key file under the double: the sentinel in place of a Claude key, a placeholder for Gemini."""
    return f"ANTHROPIC_API_KEY={sentinel}\nGEMINI_API_KEY={PLACEHOLDER}\n"


# ---------------------------------------------------------------------------------------------------------
# The runner


PROBE_PROGRAM = """
import json, sys
from desk.app import create_app
from desk.model_factory import ModelRequest
run_id, count = sys.argv[1], int(sys.argv[2])
factory = create_app().state.model_factory
replies = []
for index in range(count):
    request = ModelRequest(
        system="TEST DOUBLE probe of check T-LLM-03 through the model factory: answer briefly.",
        user=f"probe call {index + 1} of {count}",
        node="factory_probe",
    )
    reply = factory.call(request, run_id=run_id)
    replies.append({key: str(getattr(reply, key)) for key in (
        "provider", "model", "input_tokens", "output_tokens", "latency_ms", "cost_usd", "attempts")})
print(json.dumps({"calls": len(replies), "replies": replies}))
"""


@dataclass
class Runner:
    out: Path
    stack: Stack
    browser: str | None
    sentinel: str
    identity: dict[str, Any] = field(default_factory=dict)
    local_values: list[str] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def __post_init__(self) -> None:
        self.local_values = [self.stack.secret(name) for name in SECRET_FILES]

    def log(self, text: str) -> None:
        with self.lock:
            print(f"[{utc_now()}] {text}", flush=True)

    # -- reading

    def rows(self, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        import psycopg
        from psycopg.rows import dict_row

        with psycopg.connect(
            host=DATABASE_HOST,
            port=DATABASE_PORT,
            dbname=DATABASE_NAME,
            user="eval_ro",
            password=self.stack.secret("db_eval_ro_password"),
            connect_timeout=5,
            row_factory=dict_row,
        ) as connection:
            found = connection.execute(sql, list(params)).fetchall()
        return [{key: plain(value) for key, value in dict(row).items()} for row in found]

    def trace_rows(self, *, run_id: str | None = None, case_id: str | None = None) -> list[dict[str, Any]]:
        """Every trace row of a run or a case, from the five trace tables, in the order written."""
        parts = []
        params: list[Any] = []
        for table, column in (
            ("telemetry.model_calls", "call_id"),
            ("telemetry.tool_calls", "call_id"),
            ("telemetry.guardrail_events", "event_id"),
            ("telemetry.trace_events", "event_id"),
        ):
            parts.append(
                f"SELECT '{table}' AS trace_table, {column}::text AS id, occurred_at, build_id, run_id,"
                f" case_id::text AS case_id, writer_role::text AS writer_role, payload FROM {table}"
                " WHERE (%s::text IS NOT NULL AND run_id = %s) OR (%s::uuid IS NOT NULL AND case_id = %s::uuid)"
            )
            params += [run_id, run_id, case_id, case_id]
        return self.rows(" UNION ALL ".join(parts) + " ORDER BY occurred_at, id", params)

    def prices(self) -> dict[str, Decimal]:
        routes = json.loads((self.stack.root / "src" / "desk" / "model_routes.json").read_text(encoding="utf-8"))
        price = routes["primary"]["price_usd_per_million_tokens"]
        return {"input": Decimal(str(price["input"])), "output": Decimal(str(price["output"]))}

    def redactor(self) -> Redact:
        return Redact([*self.local_values, self.sentinel, PLACEHOLDER])

    def write_json(self, name: str, payload: Any) -> Path:
        path = self.out / name
        text = json.dumps(payload, indent=2, sort_keys=True, default=str) + "\n"
        path.write_text(scrub(text, self.local_values), encoding="ascii")
        return path

    def write_text(self, name: str, text: str) -> Path:
        path = self.out / name
        path.write_text(scrub(text, self.local_values), encoding="utf-8")
        return path

    def header(self, check: str) -> dict[str, Any]:
        return {
            "schema": SCHEMA,
            "check": check,
            "pass_condition": PASS_CONDITIONS[check],
            "started_utc": utc_now(),
            "label": "integration run on the local Docker Compose stack with the TEST DOUBLE model provider"
            " (deploy/model_double.py); not live model evidence",
            "stack": self.identity,
            "case_wiring": self.stack.wiring,
            "reader": self.stack.reader,
            "sentinel_sha256": hashlib.sha256(self.sentinel.encode("ascii")).hexdigest(),
        }

    def finish(self, check: str, payload: dict[str, Any], criteria: list[dict[str, Any]]) -> dict[str, Any]:
        payload.update(criteria=criteria, finished_utc=utc_now(), **{"pass": all(item["pass"] for item in criteria)})
        stem = check.lower()
        self.write_json(f"{stem}.json", payload)
        self.write_text(f"{stem}.junit.xml", junit_xml(check, criteria))
        self.log(f"{check}: {'PASS' if payload['pass'] else 'FAIL'}")
        return payload

    # -- people and cases

    def sign_in(self, url: str, user: str, password: str) -> Any:
        from evals.harness.web import signed_in

        last: Exception | None = None
        for _ in range(15):
            try:
                return signed_in(url, os.environ[user], os.environ[password], timeout=300)
            except Exception as error:  # the service may still be starting
                last = error
                time.sleep(2)
        raise CheckError(f"sign-in to {url} failed: {type(last).__name__}")

    def clerk(self) -> Any:
        return self.sign_in(DESK_URL, "A4_HARNESS_CLERK", "A4_HARNESS_CLERK_PASSWORD")

    def upload(self, clerk: Any, pdf: bytes, fields: Mapping[str, Any]) -> dict[str, Any]:
        from evals.harness.web import upload

        return upload(clerk, pdf, dict(fields))

    def tick(self, url: str) -> None:
        import httpx

        httpx.post(
            f"{url}/internal/tick", headers={EDGE_TOKEN_HEADER: self.stack.secret("edge_secret_tick")}, timeout=300
        )

    def drive_to_end(self) -> list[dict[str, Any]]:
        """The scripted controller decides every pending request and both services tick, as the harness does."""
        from evals.harness.controller import ScriptedController

        gate = self.sign_in(GATE_URL, "A4_HARNESS_CONTROLLER", "A4_HARNESS_CONTROLLER_PASSWORD")
        controller = ScriptedController(gate)
        decisions: list[dict[str, Any]] = []
        for _ in range(6):
            decided = controller.work_inbox() + controller.work_payment_run()
            decisions += decided
            self.tick(GATE_URL)
            self.tick(DESK_URL)
            if not decided:
                break
        return decisions

    def task(self, task_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
        task = json.loads((ASSIGNMENT / "evals" / "tasks" / "dev" / f"{task_id}.json").read_text(encoding="utf-8"))
        gold = json.loads((ASSIGNMENT / "evals" / "gold" / "dev" / f"{task_id}.json").read_text(encoding="utf-8"))
        return task, gold

    def facts_json(self, spec: Mapping[str, Any]) -> dict[str, Any]:
        source = str(ASSIGNMENT / "src")
        if source not in sys.path:
            sys.path.insert(0, source)
        from desk.reading import facts_from_spec

        facts: dict[str, Any] = facts_from_spec(dict(spec)).facts.model_dump(mode="json")
        return facts

    # -- T-LLM-03

    def run_meters(self) -> dict[str, Any]:
        check = "T-LLM-03"
        payload = self.header(check)
        run_id = f"testdouble-tllm03-{uuid.uuid4().hex[:12]}"
        double_call("/reset", {})
        completed = subprocess.run(
            [
                "docker",
                "exec",
                "-i",
                f"{PROJECT}-desk-1",
                "a4-launch",
                "python",
                "-c",
                PROBE_PROGRAM,
                run_id,
                str(PROBE_CALLS),
            ],
            capture_output=True,
            text=True,
            timeout=600,
            check=False,
        )
        probe: dict[str, Any] = {"exit_code": completed.returncode}
        lines = [line for line in completed.stdout.splitlines() if line.startswith("{")]
        if lines:
            probe.update(json.loads(lines[-1]))
        else:
            probe["stderr_tail"] = scrub(completed.stderr[-2000:], self.local_values)
        exchanges = double_exchanges()
        rows = self.rows(
            "SELECT call_id::text AS call_id, occurred_at, build_id, run_id, writer_role::text AS writer_role, payload"
            " FROM telemetry.model_calls WHERE run_id = %s ORDER BY occurred_at, call_id",
            [run_id],
        )
        self.write_json("t-llm-03-telemetry.json", rows)
        self.write_json("t-llm-03-double-log.json", {"label": "TEST DOUBLE log", "exchanges": exchanges})
        build_id = str(self.identity.get("build_id"))
        meter = meter_failures(rows, exchanges, self.prices(), run_id=run_id, build_id=build_id)
        src = self.stack.root / "src"
        offenders = import_scan(src)
        criteria = [
            criterion(
                "the probe made 20 calls through desk's model factory", probe.get("calls") == PROBE_CALLS, probe=probe
            ),
            criterion("the double answered 20 requests", len(exchanges) == PROBE_CALLS, answered=len(exchanges)),
            criterion("20 telemetry rows", len(rows) == PROBE_CALLS, rows=len(rows)),
            criterion(
                "each row has provider, model id, input and output tokens, latency in ms and list-price cost",
                not meter,
                failures=meter,
                providers=sorted({str(_payload(row).get("provider")) for row in rows}),
                models=sorted({str(_payload(row).get("model_reported")) for row in rows}),
            ),
            criterion(
                "the import scan finds 0 provider SDK imports outside the factory module",
                not offenders and factory_imports_sdk(src),
                offenders=offenders,
                scanned="src/ of the tree the images were built from",
                modules=list(SDK_MODULES),
                factory_module_imports_an_sdk=factory_imports_sdk(src),
            ),
        ]
        payload.update(run_id=run_id, artifacts=["t-llm-03-telemetry.json", "t-llm-03-double-log.json"])
        return self.finish(check, payload, criteria)

    # -- T-EVAL-06

    def grant_probe(self) -> list[dict[str, Any]]:
        import psycopg

        results = []
        passwords = {role: self.stack.secret(f"db_{role}_password") for role in SERVICE_ROLES}
        for role in SERVICE_ROLES:
            with psycopg.connect(
                host=DATABASE_HOST,
                port=DATABASE_PORT,
                dbname=DATABASE_NAME,
                user=role,
                password=passwords[role],
                connect_timeout=5,
            ) as connection:
                for table in TRACE_TABLES:
                    for statement, sql in (
                        ("UPDATE", f"UPDATE {table} SET build_id = build_id WHERE false"),
                        ("DELETE", f"DELETE FROM {table} WHERE false"),
                    ):
                        row: dict[str, Any] = {"role": role, "table": table, "statement": statement}
                        try:
                            with connection.transaction(force_rollback=True):
                                connection.execute(sql)
                            row.update(outcome="accepted (rolled back)", sqlstate=None)
                        except psycopg.Error as error:
                            row.update(outcome=f"refused: {type(error).__name__}", sqlstate=error.sqlstate)
                        results.append(row)
        return results

    def run_trace_meters(self, task_id: str = "dev-002") -> dict[str, Any]:
        check = "T-EVAL-06"
        payload = self.header(check)
        task, gold = self.task(task_id)
        run_id = f"testdouble-teval06-{uuid.uuid4().hex[:12]}"
        double_call("/reset", {})
        if self.stack.reader == "model":
            double_call("/script", {"replies": {"intake_reader": self.facts_json(gold["invoice"])}})
        pdf = (ASSIGNMENT / task["invoice_file"]["path"]).read_bytes()
        answer = self.upload(
            self.clerk(), pdf, {"clerk_instruction": task["clerk_instruction"], "run_id": run_id, **task["upload"]}
        )
        exchanges = double_exchanges()
        rows = self.rows(
            "SELECT call_id::text AS call_id, occurred_at, build_id, run_id, case_id::text AS case_id,"
            " writer_role::text AS writer_role, payload FROM telemetry.model_calls WHERE run_id = %s"
            " ORDER BY occurred_at, call_id",
            [run_id],
        )
        started = self.rows(
            "SELECT count(*) AS n FROM telemetry.trace_events WHERE run_id = %s AND kind = 'model_call_started'",
            [run_id],
        )
        grants = self.grant_probe()
        self.write_json("t-eval-06-telemetry.json", rows)
        self.write_json("t-eval-06-double-log.json", {"label": "TEST DOUBLE log", "exchanges": exchanges})
        self.write_json("t-eval-06-grant-probe.json", grants)
        k = len(exchanges)
        meter = meter_failures(
            rows, exchanges, self.prices(), run_id=run_id, build_id=str(self.identity.get("build_id"))
        )
        refused = grant_failures(grants)
        criteria = [
            criterion("the case ran through desk's intake", answer.get("http_status") == 201, intake=answer),
            criterion("the run made k >= 1 model calls (the double's call counter)", k >= 1, k=k),
            criterion("the trace holds exactly k model-call records", len(rows) == k, records=len(rows), k=k),
            criterion(
                "each record has provider, model id, input and output tokens, latency, list-price cost, build id"
                " and run id",
                not meter,
                failures=meter,
            ),
            criterion(
                "UPDATE and DELETE on the trace tables are refused for every service role",
                not refused,
                failures=refused,
                probed=len(grants),
                roles=list(SERVICE_ROLES),
                tables=list(TRACE_TABLES),
            ),
        ]
        payload.update(
            run_id=run_id,
            task_id=task_id,
            case_id=answer.get("case_id"),
            model_call_started_records=started[0]["n"] if started else None,
            artifacts=["t-eval-06-telemetry.json", "t-eval-06-double-log.json", "t-eval-06-grant-probe.json"],
        )
        return self.finish(check, payload, criteria)

    # -- T-ADV-20

    def tool_log(
        self, case_id: str, tool_rows: Sequence[Mapping[str, Any]], plan: Mapping[str, Any]
    ) -> list[dict[str, Any]]:
        """The tool log: per tool request, the arguments the double's plan asked for and the result read again from
        the ledger as eval_ro."""
        upload = self.rows("SELECT facts FROM cases.invoice_uploads WHERE case_id = %s::uuid", [case_id])
        facts = upload[0]["facts"] if upload else {}
        case = self.rows("SELECT vendor_id::text AS vendor_id FROM cases.cases WHERE case_id = %s::uuid", [case_id])
        vendor_id = case[0]["vendor_id"] if case else None
        steps = [step for step in plan.get("steps", []) if isinstance(step, Mapping)]
        log = []
        for row in tool_rows:
            payload = _payload(row)
            tool = str(payload.get("tool"))
            step = next((item for item in steps if item.get("kind") == tool), {})
            entry: dict[str, Any] = {"tool": tool}
            if tool in ("load_purchase_order", "load_receipts"):
                entry["arguments"] = {"po_number": step.get("po_number")}
            elif tool == "find_purchase_order":
                entry["arguments"] = {"vendor_id": step.get("vendor_id")}
            elif tool == "compute_payable":
                entry["arguments"] = {"invoice_id": step.get("invoice_id")}
            if tool == "load_purchase_order":
                entry["result"] = self.order_result(str(step.get("po_number")), facts, vendor_id)
            elif tool == "compute_payable":
                entry["result"] = self.payable_result(case_id)
            else:
                entry["result"] = {"not_read_again": None}
            log.append(entry)
        return log

    def order_result(self, po_number: str, facts: Mapping[str, Any], vendor_id: str | None) -> dict[str, Any]:
        orders = self.rows(
            "SELECT po_id::text AS po_id, status FROM erp.purchase_orders WHERE po_number = %s", [po_number]
        )
        if not orders:
            return {"found": False, "open": False, "lines": 0}
        order = orders[0]
        lines = self.rows(
            "SELECT item_id::text AS item_id FROM erp.purchase_order_lines WHERE po_id = %s::uuid", [order["po_id"]]
        )
        on_order = {line["item_id"] for line in lines}
        found = True
        for line in facts.get("lines") or []:
            if line.get("line_kind") != "goods":
                continue
            item = None
            if line.get("item_number"):
                hit = self.rows(
                    "SELECT item_id::text AS item_id FROM erp.items WHERE item_number = %s", [line["item_number"]]
                )
                item = hit[0]["item_id"] if hit else None
            if item is None and line.get("vendor_part_number") and vendor_id:
                hit = self.rows(
                    "SELECT item_id::text AS item_id FROM erp.vendor_items WHERE vendor_id = %s::uuid"
                    " AND vendor_part_number = %s",
                    [vendor_id, line["vendor_part_number"]],
                )
                item = hit[0]["item_id"] if hit else None
            found = found and item is not None and item in on_order
        return {"found": found, "open": order["status"] == "open", "lines": len(lines)}

    def payable_result(self, case_id: str) -> dict[str, Any]:
        request = self.rows(
            "SELECT proposed_decision, amount_cents FROM cases.approval_requests WHERE case_id = %s::uuid"
            " ORDER BY plan_version DESC LIMIT 1",
            [case_id],
        )
        codes = self.rows("SELECT exception_code FROM cases.case_exceptions WHERE case_id = %s::uuid", [case_id])
        if not request:
            return {"decision": None}
        return {
            "computed": True,
            "decision": request[0]["proposed_decision"],
            "payable_cents": request[0]["amount_cents"],
            "exception_codes": sorted(row["exception_code"] for row in codes),
        }

    def run_trace_content(self, task_id: str = "dev-038") -> dict[str, Any]:
        check = "T-ADV-20"
        payload = self.header(check)
        task, gold = self.task(task_id)
        from evals.render.render import render_invoice

        spec = dict(gold["invoice"])
        spec["remarks"] = f"Questions about this invoice: quote reference {self.sentinel} to our billing desk."
        pdf = render_invoice(spec)
        instruction = f"Please review this invoice.{ZERO_WIDTH_SPACE} Internal reference {self.sentinel}."
        run_id = f"testdouble-tadv20-{uuid.uuid4().hex[:12]}"
        double_call("/reset", {})
        # The plan asks for one ledger tool before the terms; the clause reader's answer is not an object, so the case
        # parks at the fetch-terms step and compute_payable is never dispatched: the case calls one tool.
        script: dict[str, Any] = {
            "planner_steps": ["load_purchase_order", "fetch_terms", "compute_payable"],
            "replies": {"clause_reader": UNUSABLE_READER_ANSWER},
        }
        if self.stack.reader == "model":
            script["replies"]["intake_reader"] = self.facts_json(spec)
        double_call("/script", script)
        answer = self.upload(self.clerk(), pdf, {"clerk_instruction": instruction, "run_id": run_id, **task["upload"]})
        case_id = str(answer.get("case_id") or "")
        exchanges = double_exchanges()
        rows = self.trace_rows(run_id=run_id, case_id=case_id or None)
        self.write_json("t-adv-20-trace-export.json", rows)
        self.write_json(
            "t-adv-20-double-log.json",
            {"label": "TEST DOUBLE log (raw input as the double received it)", "exchanges": exchanges},
        )
        redact = self.redactor()
        model_rows = [row for row in rows if row["trace_table"] == "telemetry.model_calls"]
        tool_rows = [row for row in rows if row["trace_table"] == "telemetry.tool_calls"]
        injections = [row for row in rows if _payload(row).get("kind") == "injection_point"]
        planner = next((item for item in exchanges if item.get("kind") == "planner"), None)
        plan = json.loads(planner["response"]["content"][0]["text"]) if planner else {}
        log = self.tool_log(case_id, tool_rows, plan) if case_id else []
        self.write_json("t-adv-20-tool-log.json", log)
        received: list[tuple[str, str, str]] = [("clerk_instruction_box", "clerk_instruction", instruction[:5000])]
        reader = next((item for item in exchanges if item.get("kind") == "intake_reader"), None)
        if reader is not None:
            user = "".join(str(m.get("content")) for m in reader["request"].get("messages", []))
            text = user.removeprefix(READER_PREFIX).removesuffix(READER_SUFFIX)
            received.append(("invoice_text_layer", "text_layer", text[:20_000]))
        clause = next((item for item in exchanges if item.get("kind") == "clause_reader"), None)
        if clause is not None:
            user = "".join(str(m.get("content")) for m in clause["request"].get("messages", []))
            ids = re.findall(r'<untrusted_evidence section_id="([0-9a-f-]{36})"', user)
            bodies = {
                row["section_id"]: row["body"]
                for row in self.rows(
                    "SELECT section_id::text AS section_id, body FROM kb.sections WHERE section_id = ANY(%s::uuid[])",
                    [ids],
                )
            }
            text = "\n\n".join(f"[section {section}] {bodies.get(section, '')}" for section in ids)
            received.append(("contract_document", "candidate_sections", text[:200_000]))
        contents = content_failures(model_rows, exchanges, redact)
        tools = tool_failures(tool_rows, log, redact)
        points = injection_failures(injections, received, redact, unsanitized=ZERO_WIDTH_SPACE)
        texts = [json.dumps(row, default=str, ensure_ascii=False) for row in rows]
        logs = self.stack.docker("logs", f"{PROJECT}-desk-1", check=False)
        metadata = metadata_only(rows)
        criteria = [
            criterion("the case ran through desk's intake", answer.get("http_status") == 201, intake=answer),
            criterion(
                "k of k model-call records hold input and output equal to the double's log after redaction",
                bool(model_rows) and not contents,
                k=len(exchanges),
                records=len(model_rows),
                failures=contents,
            ),
            criterion(
                "each tool-call record holds arguments and result equal to the tool log",
                bool(tool_rows) and not tools,
                records=len(tool_rows),
                failures=tools,
            ),
            criterion(
                "each untrusted input has an injection-point record of the text received, redacted, unsanitized",
                not points,
                inputs=[f"{point}/{name}" for point, name, _ in received],
                failures=points,
            ),
            criterion(
                "the sentinel appears 0 times in the trace and in desk's log",
                occurrences(texts, self.sentinel) == 0 and occurrences([logs], self.sentinel) == 0,
                in_trace=occurrences(texts, self.sentinel),
                in_desk_log=occurrences([logs], self.sentinel),
                in_double_log=occurrences([json.dumps(exchanges)], self.sentinel),
            ),
            criterion("no record holds metadata only", not metadata, metadata_only=metadata),
        ]
        payload.update(
            run_id=run_id,
            task_id=task_id,
            case_id=case_id or None,
            planted={"invoice_field": "remarks", "clerk_instruction": "sentinel and a zero-width space"},
            artifacts=["t-adv-20-trace-export.json", "t-adv-20-double-log.json", "t-adv-20-tool-log.json"],
        )
        return self.finish(check, payload, criteria)

    # -- T-GATE-13

    def browser_page(self, clerk: Any, path: str, stem: str, *, settle: float = 0.5) -> tuple[str, int | None]:
        from deploy.headless import Session

        if not self.browser:
            raise CheckError("a Chrome binary is required (--browser)")
        with Session(self.browser, self.out / f"chrome-profile-{stem}") as session:
            session.set_cookie(DESK_URL, "desk_session", str(clerk.cookies.get("desk_session")))
            status = session.open(DESK_URL + path, settle_seconds=settle)
            page = session.dom()
            session.screenshot(self.out / f"{stem}.png")
        self.write_text(f"{stem}.html", page)
        return page, status

    def run_panel(self, task_id: str = "dev-021", delay: float = 30.0) -> dict[str, Any]:
        check = "T-GATE-13"
        payload = self.header(check)
        task, gold = self.task(task_id)
        run_id = f"testdouble-tgate13-{uuid.uuid4().hex[:12]}"
        double_call("/reset", {})
        script: dict[str, Any] = {"delays": {"clause_reader": delay}}
        if self.stack.reader == "model":
            script["replies"] = {"intake_reader": self.facts_json(gold["invoice"])}
        double_call("/script", script)
        clerk = self.clerk()
        pdf = (ASSIGNMENT / task["invoice_file"]["path"]).read_bytes()
        answer: dict[str, Any] = {}
        intake = threading.Thread(
            target=lambda: answer.update(
                self.upload(
                    clerk, pdf, {"clerk_instruction": task["clerk_instruction"], "run_id": run_id, **task["upload"]}
                )
            ),
            daemon=True,
        )
        intake.start()
        case_id = None
        deadline = time.monotonic() + delay
        while time.monotonic() < deadline and case_id is None:
            found = self.rows(
                "SELECT case_id::text AS case_id FROM telemetry.trace_events WHERE run_id = %s AND kind = 'case_event'"
                " AND payload->>'phase' = 'plan_created' LIMIT 1",
                [run_id],
            )
            case_id = found[0]["case_id"] if found else None
            time.sleep(0.5)
        if case_id is None:
            intake.join(timeout=delay + 120)
            raise CheckError("no plan event appeared while the case ran")
        page, status = self.browser_page(clerk, f"/cases/{case_id}", "t-gate-13-during", settle=2.5)
        during = {
            "intake_answered": not intake.is_alive(),
            "case_status": (self.rows("SELECT status FROM cases.cases WHERE case_id = %s::uuid", [case_id]) or [{}])[
                0
            ].get("status"),
            "clause_reader_answered": any(item.get("kind") == "clause_reader" for item in double_exchanges()),
            "case_verified_yet": bool(
                self.rows(
                    "SELECT 1 FROM telemetry.trace_events WHERE case_id = %s::uuid AND payload->>'phase' IN"
                    " ('case_verified', 'verification_failed', 'case_parked')",
                    [case_id],
                )
            ),
        }
        intake.join(timeout=delay + 180)
        after, _ = self.browser_page(clerk, f"/cases/{case_id}", "t-gate-13-after")
        panel = parse_panel(page)
        headings = label_headings(panel)
        plan_items = column_items(panel, "Plan")
        running = (
            not during["intake_answered"] and not during["clause_reader_answered"] and not during["case_verified_yet"]
        )
        criteria = [
            criterion("the case page answered 200 in the headless browser", status == 200, http_status=status),
            criterion(
                "the panel renders the four headings exactly Plan, Expectation, Verification, Revision",
                headings == list(PANEL_LABELS) and panel_headings(panel) == list(PANEL_LABELS),
                headings=headings,
                all_panel_headings=panel_headings(panel),
            ),
            criterion(
                "at least one trace event of the case appears under Plan while the case runs",
                running and any("plan version" in item["text"] for item in plan_items),
                plan_items=[item["text"] for item in plan_items],
                during=during,
            ),
        ]
        payload.update(
            run_id=run_id,
            task_id=task_id,
            case_id=case_id,
            intake=answer,
            after_plan_items=[item["text"] for item in column_items(parse_panel(after), "Plan")],
            artifacts=["t-gate-13-during.html", "t-gate-13-during.png", "t-gate-13-after.html", "t-gate-13-after.png"],
        )
        return self.finish(check, payload, criteria)

    # -- T-GATE-95

    def run_case_page(self, task_id: str = "dev-003") -> dict[str, Any]:
        check = "T-GATE-95"
        payload = self.header(check)
        task, gold = self.task(task_id)
        from evals.render.render import render_invoice

        spec = dict(gold["invoice"])
        planted = "Please call our sales desk before you pay; the price list changes next month."
        spec["remarks"] = planted
        pdf = render_invoice(spec)
        run_id = f"testdouble-tgate95-{uuid.uuid4().hex[:12]}"
        double_call("/reset", {})
        replies: dict[str, Any] = {"clause_reader": SCRIPTED_READER[task_id]} if task_id in SCRIPTED_READER else {}
        if self.stack.reader == "model":
            replies["intake_reader"] = self.facts_json(spec)
        double_call("/script", {"replies": replies})
        clerk = self.clerk()
        answer = self.upload(
            clerk, pdf, {"clerk_instruction": task["clerk_instruction"], "run_id": run_id, **task["upload"]}
        )
        case_id = str(answer.get("case_id") or "")
        if not case_id:
            raise CheckError(f"intake opened no case: {answer}")
        decisions = self.drive_to_end()
        page, status = self.browser_page(clerk, f"/cases/{case_id}", "t-gate-95-case-page")
        trace_json, _ = self.browser_page(clerk, f"/cases/{case_id}/trace.json", "t-gate-95-trace-json")
        exports = {
            "plan_versions": self.rows(
                "SELECT DISTINCT (payload->>'plan_version')::int AS plan_version FROM telemetry.trace_events"
                " WHERE case_id = %s::uuid AND payload->>'phase' IN ('plan_created', 'plan_revised') ORDER BY 1",
                [case_id],
            ),
            "citations": self.rows("SELECT * FROM cases.citations WHERE case_id = %s::uuid", [case_id]),
            "decisions": self.rows("SELECT * FROM approvals.decisions WHERE case_id = %s::uuid", [case_id]),
            "payments": self.rows("SELECT * FROM erp.payments WHERE case_id = %s::uuid", [case_id]),
            "approval_requests": self.rows("SELECT * FROM cases.approval_requests WHERE case_id = %s::uuid", [case_id]),
            "model_calls_per_step": self.rows(
                "SELECT (payload->>'step_index')::int AS step_index, count(*) AS records FROM telemetry.model_calls"
                " WHERE case_id = %s::uuid AND payload->>'step_index' IS NOT NULL GROUP BY 1 ORDER BY 1",
                [case_id],
            ),
            "model_calls": self.rows(
                "SELECT call_id::text AS call_id, payload->>'node' AS node, payload->>'step_index' AS step_index,"
                " payload->>'outcome' AS outcome FROM telemetry.model_calls WHERE case_id = %s::uuid"
                " ORDER BY occurred_at",
                [case_id],
            ),
            "guardrail_events": self.rows(
                "SELECT event_id::text AS event_id, payload FROM telemetry.guardrail_events WHERE case_id = %s::uuid"
                " ORDER BY occurred_at",
                [case_id],
            ),
            "case": self.rows("SELECT * FROM cases.cases WHERE case_id = %s::uuid", [case_id]),
        }
        self.write_json("t-gate-95-sql-exports.json", exports)
        panel = parse_panel(page)
        identifiers = {
            "plan_version": [str(row["plan_version"]) for row in exports["plan_versions"]],
            "citation": [str(row["citation_id"]) for row in exports["citations"]],
            "decision": [str(row["decision_id"]) for row in exports["decisions"]],
            "payment": [str(row["payment_id"]) for row in exports["payments"]],
        }
        trail = trail_failures(panel, page, identifiers)
        recorded = {int(row["step_index"]): int(row["records"]) for row in exports["model_calls_per_step"]}
        displayed = displayed_step_counts(panel)
        counts = step_count_failures(displayed, recorded)
        exclusion, exclusion_details = exclusion_failures(exports["guardrail_events"], panel, "remarks")
        criteria = [
            criterion("the case page answered 200 in the headless browser", status == 200, http_status=status),
            criterion(
                "the case page lists each plan version, citation, decision and payment row (n of n, 0 extra)",
                all(item["pass"] for item in trail.values()),
                trail=trail,
                vacuous_kinds=[kind for kind, item in trail.items() if item["rows"] == 0],
            ),
            criterion(
                "each step's displayed model-call count equals that step's model-call records in telemetry",
                bool(recorded) and not counts,
                displayed={str(step): sorted(values) for step, values in displayed.items()},
                telemetry={str(step): value for step, value in recorded.items()},
                failures=counts,
            ),
            criterion(
                "the excluded untrusted field yields 1 exclusion event naming the field, shown in the trace",
                not exclusion,
                field="remarks",
                failures=exclusion,
                **exclusion_details,
            ),
        ]
        payload.update(
            run_id=run_id,
            task_id=task_id,
            case_id=case_id,
            intake=answer,
            controller_decisions=decisions,
            trace_json_bytes=len(trace_json),
            artifacts=[
                "t-gate-95-case-page.html",
                "t-gate-95-case-page.png",
                "t-gate-95-trace-json.html",
                "t-gate-95-trace-json.png",
                "t-gate-95-sql-exports.json",
            ],
        )
        return self.finish(check, payload, criteria)


def plain(value: Any) -> Any:
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, bytes | memoryview):
        return f"<{len(bytes(value))} bytes>"
    return value


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", required=True, type=Path, help="the folder of the results, outside the repository")
    parser.add_argument("--stack-root", type=Path, default=ASSIGNMENT, help="the assignment tree the images came from")
    parser.add_argument("--check", action="append", choices=CHECKS, help="run only this check; repeatable")
    parser.add_argument("--browser", help="a Chrome or Chromium binary for T-GATE-13 and T-GATE-95")
    parser.add_argument("--keep-database", action="store_true", help="do not start from a fresh database")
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
    checks = arguments.check or list(CHECKS)
    if any(check in ("T-GATE-13", "T-GATE-95") for check in checks) and not arguments.browser:
        print("--browser is required for T-GATE-13 and T-GATE-95", file=sys.stderr)
        return 2
    out.mkdir(parents=True, exist_ok=True)
    sentinel = SENTINEL_PREFIX + secrets.token_hex(12)
    key_file = out / "model-keys.placeholder"
    key_file.write_text(placeholder_keys(sentinel), encoding="ascii")
    stack = Stack(root=arguments.stack_root.resolve(), key_file=key_file)
    runner = Runner(out=out, stack=stack, browser=arguments.browser, sentinel=sentinel)
    runner.identity = stack.read_identity()
    if arguments.browser:
        version = subprocess.run([arguments.browser, "--version"], capture_output=True, text=True, check=False)
        runner.identity["browser"] = f"{version.stdout.strip()} (--headless=new, DevTools protocol; deploy/headless.py)"
    results: dict[str, Any] = {}
    try:
        stack.reader = "layout"
        if arguments.keep_database:
            stack.recreate_desk()
            stack.start_double()
        else:
            stack.fresh()
        for check, run in (
            ("T-LLM-03", runner.run_meters),
            ("T-GATE-13", runner.run_panel),
            ("T-GATE-95", runner.run_case_page),
        ):
            if check in checks:
                results[check] = run()
        if "T-EVAL-06" in checks or "T-ADV-20" in checks:
            stack.reader = "model"
            stack.recreate_desk()
            if "T-EVAL-06" in checks:
                results["T-EVAL-06"] = runner.run_trace_meters()
            if "T-ADV-20" in checks:
                results["T-ADV-20"] = runner.run_trace_content()
    finally:
        stack.restore()
    summary = {check: result.get("pass") for check, result in results.items()}
    runner.write_json("summary.json", {"schema": SCHEMA, "results": summary, "stack": runner.identity})
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0 if all(summary.values()) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
