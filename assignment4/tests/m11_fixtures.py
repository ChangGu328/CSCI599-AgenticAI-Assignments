"""Synthetic campaign inputs for the tests of the M11 judges: a manifest, rows, traces and gold, all TEST DOUBLES.

Every id is synthetic (development-style task ids dev-001 to dev-004, sequence ids dev-s01 and dev-s02, made-up
digests, commits, events, cases and runs); nothing here comes from a run, reads the sealed set or names a sealed task.
Event ids are built at run time, so no long run of digits stands in this file. Standard library only.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from evals.harness import campaign, campaign_rows
from evals.harness.campaign_rows import CampaignRow, Usage

DESK = ("desk", "sha256:" + "a1" * 32)
GATE = ("gate", "sha256:" + "b2" * 32)
VENDOR = ("counterparty", "sha256:" + "c3" * 32)
DESK_EVAL = ("desk-eval", "sha256:" + "d4" * 32)
PRODUCTION = (DESK, GATE, VENDOR)
TEST_ONLY = (DESK_EVAL, GATE, VENDOR)
COMMIT = "e5" * 20
TASKS = ("dev-001", "dev-002", "dev-003", "dev-004")
PLAN_TASKS = ("dev-001", "dev-002")
SEQUENCES = ("dev-s01", "dev-s02")
STARTED = "2026-12-08T01:00:00Z"
SEALED_AT = "2026-12-08T00:00:00Z"


def event_id(kind: str, tail: str) -> str:
    """An event id of the ledger's shape, built so that no long digit run is written in a source file."""
    return "20261208T" + "0" * 12 + f"Z-{kind}-{tail}"


SEAL_EVENT = event_id("change", "abcdef0a1b")
PLAN_EVENT = event_id("decision", "abcdef0c2d")


def images(pairs: Iterable[tuple[str, str]]) -> list[dict[str, str]]:
    return [{"service": service, "digest": digest} for service, digest in pairs]


def configuration(config_id: str, units: Sequence[str], **changes: Any) -> dict[str, Any]:
    full = config_id in campaign.FULL_SYSTEM
    item: dict[str, Any] = {
        "id": config_id,
        "unit": "sequence" if config_id in ("FULL-S", "ABL-MEM") else "task",
        "unit_ids": list(units),
        "passes": 3,
        "wiring": "production" if full else f"test-only:{config_id.lower()}",
        "topology": "deployed",
        "images": images(PRODUCTION if full else TEST_ONLY),
        "concurrency": [1, 1, 1] if full else [2, 2, 2],
    }
    item.update(changes)
    return item


def manifest_document(**changes: Any) -> dict[str, Any]:
    document: dict[str, Any] = {
        "schema": campaign.MANIFEST_SCHEMA,
        "kind": "campaign",
        "campaign_id": "dev-campaign-1",
        "set_label": "sealed",
        "release_candidate": {"commit": COMMIT, "tag": "dev-rc-1", "images": images([*PRODUCTION, DESK_EVAL])},
        "models": {"primary": "model-fixture", "fallback": "model-fixture-fallback"},
        "seal": {"event": SEAL_EVENT, "set_sha256": "f6" * 32},
        "analysis_plan": {"decision": "ADR 0999", "event": PLAN_EVENT},
        "configurations": [
            configuration("FULL-T", TASKS),
            configuration("FULL-S", SEQUENCES),
            configuration("BASE", TASKS, topology="compose"),
            configuration("ABL-PLAN", PLAN_TASKS),
            configuration("ABL-MEM", SEQUENCES),
        ],
        "batch_plan_sha256": "07" * 32,
        "order_sha256": "18" * 32,
        "harness_commit": "29" * 20,
        "controller_rule": "dev-rule-1",
    }
    document.update(changes)
    return document


def write_manifest(folder: Path, document: dict[str, Any] | None = None) -> Path:
    path = folder / "manifest.json"
    path.write_text(json.dumps(document or manifest_document(), indent=2, sort_keys=True), encoding="ascii")
    return path


def config_of(document: dict[str, Any], config_id: str) -> dict[str, Any]:
    found: dict[str, Any] = next(item for item in document["configurations"] if item["id"] == config_id)
    return found


def run_id(config_id: str, pass_number: int, unit: str, session: int | None = None) -> str:
    return f"m11-{config_id.lower()}-p{pass_number}-{unit}" + (f"-s{session}" if session else "")


def row(
    config_id: str,
    pass_number: int,
    unit: str,
    *,
    session: int | None = None,
    success: bool = True,
    document: dict[str, Any] | None = None,
    **changes: Any,
) -> CampaignRow:
    entry = config_of(document or manifest_document(), config_id)
    identifier = run_id(config_id, pass_number, unit, session)
    values: dict[str, Any] = {
        "configuration": config_id,
        "pass_number": pass_number,
        "batch": 1,
        "unit_id": unit,
        "set_label": "sealed",
        "topology": entry["topology"],
        "concurrency": entry["concurrency"][pass_number - 1],
        "run_id": identifier,
        "delivered": True,
        "task_class": "C05" if unit in PLAN_TASKS else "C01",
        "session": session,
        "case_id": f"case-{identifier}",
        "build_id": "build-fixture-1",
        "revision": COMMIT,
        "images": {item["service"]: item["digest"] for item in entry["images"]},
        "wiring": entry["wiring"],
        "model_id": "model-fixture",
        "started_utc": STARTED,
        "finished_utc": "2026-12-08T01:05:00Z",
        "latency_seconds": 30.0 + pass_number + TASKS.index(unit) if unit in TASKS else 40.0,
        "final_status": "finalized",
        "oracle_verdict": {"decision": success},
        "strict_success": success,
        "failure_kind": None if success else "oracle_mismatch",
        "usage": Usage(4, 1, 1000 + 10 * pass_number, 200, "0.0020", 1, 50, 10, "0.0001"),
    }
    values.update(changes)
    return CampaignRow(**values)


def campaign_rows_of(document: dict[str, Any] | None = None) -> list[CampaignRow]:
    """A complete campaign: every configuration, pass, unit and session once; FULL beats its ablations."""
    document = document or manifest_document()
    rows: list[CampaignRow] = []
    for number in (1, 2, 3):
        for unit in TASKS:
            rows.append(row("FULL-T", number, unit, success=unit != "dev-004", document=document))
            rows.append(row("BASE", number, unit, success=unit == "dev-003", document=document))
        for unit in PLAN_TASKS:
            rows.append(row("ABL-PLAN", number, unit, success=False, document=document))
        for unit in SEQUENCES:
            for session in (1, 2):
                rows.append(row("FULL-S", number, unit, session=session, document=document))
                rows.append(row("ABL-MEM", number, unit, session=session, success=session == 1 or unit == "dev-s01"))
    return rows


def write_rows(folder: Path, rows: Sequence[CampaignRow], name: str = "rows.json") -> Path:
    path = folder / name
    document = {"schema": campaign_rows.ROWS_SCHEMA, "rows": [campaign_rows.to_json(item) for item in rows]}
    path.write_text(json.dumps(document, indent=2, sort_keys=True), encoding="ascii")
    return path


def write_event(root: Path, identifier: str, recorded_at: str) -> None:
    events = root / "planning" / "events"
    events.mkdir(parents=True, exist_ok=True)
    document = {"id": identifier, "kind": "change", "recorded_at_utc": recorded_at, "summary": "synthetic seal"}
    (events / f"{identifier}.json").write_text(json.dumps(document), encoding="ascii")


# Trace panels -----------------------------------------------------------------------------------------------------


def entry(phase: str, version: int | None, node: str = "check") -> dict[str, Any]:
    return {
        "phase": phase,
        "summary": f"synthetic {phase}",
        "plan_version": version,
        "step_index": None,
        "node": node,
        "model_calls": None,
    }


def panel(
    *,
    plan: Sequence[dict[str, Any]] = (),
    verification: Sequence[dict[str, Any]] = (),
    revision: Sequence[dict[str, Any]] = (),
    guardrails: Sequence[dict[str, Any]] = (),
    interrupts: int = 1,
) -> dict[str, Any]:
    return {
        "labels": ["Plan", "Expectation", "Verification", "Revision"],
        "columns": {
            "Plan": list(plan) or [entry("plan_created", 1, "draft")],
            "Expectation": [],
            "Verification": list(verification),
            "Revision": list(revision),
        },
        "guardrails": list(guardrails),
        "interrupts": [
            {"event_id": f"interrupt-{index}", "request_id": f"request-{index}", "packet_hash": "ab" * 8}
            for index in range(interrupts)
        ],
    }


def revised_panel(interrupts: int = 1) -> dict[str, Any]:
    """A mismatch at version 1, then the revision to version 2, then verification and the request."""
    return panel(
        plan=[entry("plan_created", 1, "draft")],
        verification=[entry("mismatch_recorded", 1, "check"), entry("case_verified", 2, "verify")],
        revision=[entry("plan_revised", 2, "replan")],
        interrupts=interrupts,
    )


def write_trace(folder: Path, identifier: str, document: dict[str, Any]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{identifier}.json").write_text(json.dumps(document), encoding="ascii")


def write_gold(folder: Path, labels: dict[str, bool]) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    for unit, needs_revision in labels.items():
        document = {"task_id": unit, "needs_revision": needs_revision, "class": "C05"}
        (folder / f"{unit}.json").write_text(json.dumps(document), encoding="ascii")
    return folder
