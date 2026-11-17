"""Offline tests of ``scripts/m10_evidence_excerpts.py`` (the M10 evidence excerpts).

Nothing here reads the real window export, the network or the cloud. Every input is a
TEST DOUBLE written here: a synthetic export of three hours (three boots, one planned
restart, one platform replacement) and synthetic evidence records in the shapes the tool
reads, with invented ids, a synthetic project id and number, and no real data. These
tests show what the tool computes and refuses, not what the deployed window showed.
Every value that a scanner could read as a secret, an address or an identifier is
assembled at run time, so that this file holds none.
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "m10_evidence_excerpts.py"


def _load() -> Any:
    name = "a3_m10_evidence_excerpts_under_test"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    saved = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = saved
    return module


m10: Any = _load()

Record = dict[str, Any]

NUMBER = "9" * 12
PROJECT = "demo-" + "proj-a3x"
AT = chr(64)
BUCKET = "csci599-a3-state-" + NUMBER
START = datetime(2026, 11, 15, 9, 20, 57, tzinfo=UTC)
END = START + timedelta(hours=3, minutes=4, seconds=8)
BOOT_A, BOOT_B, BOOT_C = "aaaaaaaaaaa1", "bbbbbbbbbbb2", "ccccccccccc3"
DIGEST = "sha256:" + "ab" * 32
BUILD = "0123abcd4567"
LOCAL_MODEL = "gemma4-a3:e2b-mlx"
CLOUD_MODEL = "gpt-5.6-sol"
SNAP_A = "20261115T103707Z-727efa"
SNAP_B = "20261115T111329Z-9fb3da"
BODY = "Synthetic body text that must never be copied"
PROMPT = "Synthetic prompt text that must never be copied"
STAMP = "20261115T122509Z"
# The documented pause command names the bucket by a placeholder, so it holds no host.
PAUSE_COMMAND = "printf x | gcloud storage cp - gs://<state bucket>/control/restart-cadence.json"


def z(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def zs(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def at(hour: int, minute: int, second: float = 0.0) -> datetime:
    whole = int(second)
    micro = round((second - whole) * 1_000_000)
    return datetime(2026, 11, 15, hour, minute, whole, micro, tzinfo=UTC)


def hexid(label: str, length: int) -> str:
    return hashlib.sha256(label.encode("ascii")).hexdigest()[:length]


def gap(first: datetime, second: datetime) -> float:
    return round((second - first).total_seconds(), 1)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# Heartbeat runs of the three boots: 60 s apart, with a restart gap between runs.
RUNS = (
    (BOOT_A, at(9, 21, 1.350455), at(10, 36, 30)),
    (BOOT_B, at(10, 38, 1.048771), at(11, 12, 30)),
    (BOOT_C, at(11, 14, 1.0912), END),
)
JOBS = [
    {
        "deliver": "owner_chat",
        "enabled": True,
        "name": name,
        "schedule": schedule,
        "timezone": "America/Los_Angeles",
        "toolsets": 0,
    }
    for name, schedule in (
        ("a3-briefing", "0 8 * * *"),
        ("a3-recap", "0 18 * * *"),
        ("a3-watcher", "*/5 * * * *"),
    )
]


def heartbeat_times() -> list[tuple[str, datetime]]:
    times: list[tuple[str, datetime]] = []
    for boot, first, last in RUNS:
        moment = first
        while moment <= last:
            times.append((boot, moment))
            moment += timedelta(seconds=60)
    return times


def boot_at(moment: datetime) -> str:
    owner = BOOT_A
    for boot, first, _ in RUNS:
        if moment >= first - timedelta(seconds=40):
            owner = boot
    return owner


def export_files() -> dict[str, list[Record]]:
    beats = heartbeat_times()
    dependencies = {
        "bucket": "ok",
        "cloud_fallback": "not_built",
        "cloud_model": "ok",
        "google": "ok",
        "local_model": "ok",
        "telegram": "ok",
    }
    heartbeat = [
        {
            "bootId": boot,
            "buildId": BUILD,
            "chatAvailable": True,
            "dependencies": dependencies,
            "googleTokenCreated": None,
            "imageDigest": DIGEST,
            "kind": "heartbeat",
            "processes": {"gateway": "running", "sync": "running"},
            "restartSwitch": "enabled",
            "status": "degraded",
            "ts": z(moment),
            "uptimeSeconds": 60.0,
        }
        for boot, moment in beats
    ]
    objects = [
        {
            "bootId": boot,
            "kind": "heartbeat_object",
            "name": "evidence/heartbeat/20261115/"
            + moment.strftime("%Y%m%dT%H%M%SZ")
            + "-"
            + boot
            + ".json",
            "ts": moment.replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%S.000000Z"),
        }
        for boot, moment in beats
    ]
    sync = [
        {
            "bootId": boot,
            "event": "snapshot",
            "files": 17,
            "kind": "snapshot",
            "ok": True,
            "outcome": "complete",
            "snapshot_id": (moment + timedelta(seconds=1)).strftime("%Y%m%dT%H%M%SZ") + "-0a0b0c",
            "ts": z(moment + timedelta(seconds=1)),
        }
        for boot, moment in beats
    ]
    sync += [
        {
            "bootId": BOOT_A,
            "event": "final_snapshot",
            "kind": "shutdown",
            "outcome": "complete",
            "snapshot_id": SNAP_A,
            "ts": z(at(10, 37, 8.6)),
            "waited_ms": 1083,
        },
        {
            "bootId": BOOT_B,
            "event": "final_snapshot",
            "kind": "shutdown",
            "outcome": "complete",
            "snapshot_id": SNAP_B,
            "ts": z(at(11, 13, 29.5)),
            "waited_ms": 900,
        },
    ]

    def supervisor(boot: str, kind: str, moment: datetime, **fields: Any) -> Record:
        return {
            "bootId": boot,
            "component": "a3-supervisor",
            "kind": kind,
            "ts": z(moment),
            **fields,
        }

    switch = {"intervalMinutes": 180, "offsetMinutes": 37, "state": "enabled"}
    lifecycle = [
        supervisor(BOOT_A, "planned_restart", at(10, 37, 5.072605), slotUtc="2026-11-15T10:37:00Z"),
        supervisor(
            BOOT_A, "shutdown_begin", at(10, 37, 5.072623), reason="planned_restart", signal=None
        ),
        supervisor(BOOT_A, "child_stopped", at(10, 37, 6.7), child="gateway", exitStatus=1),
        supervisor(
            BOOT_A,
            "shutdown_complete",
            at(10, 37, 11.8),
            exitStatus=0,
            reason="planned_restart",
            seconds=6.732,
        ),
        supervisor(
            BOOT_B,
            "startup",
            at(10, 37, 25.5),
            buildId=BUILD,
            imageDigest=DIGEST,
            configProblems=[],
        ),
        {
            "attempt": 1,
            "bootId": BOOT_B,
            "component": "a3-state",
            "degraded": False,
            "files_restored": 16,
            "kind": "restore",
            "outcome": "restored",
            "skipped_files_count": 0,
            "snapshot_id": SNAP_A,
            "ts": z(at(10, 37, 27.65)),
        },
        supervisor(BOOT_B, "child_started", at(10, 37, 28.7), child="sync"),
        supervisor(BOOT_B, "jobs_registered", at(10, 37, 29.9), count=3, jobs=JOBS),
        supervisor(BOOT_B, "gateway_start_aligned", at(10, 37, 29.95), waitSeconds=31.1),
        supervisor(BOOT_B, "boot_complete", at(10, 38, 1.001304), seconds=35.5),
        supervisor(
            BOOT_B,
            "restart_switch",
            at(10, 38, 1.04),
            previous="missing",
            state="enabled",
            switch=switch,
        ),
        supervisor(
            BOOT_B, "shutdown_begin", at(11, 13, 26.84982), reason="stop_signal", signal="SIGTERM"
        ),
        supervisor(
            BOOT_B,
            "shutdown_complete",
            at(11, 13, 33.45),
            exitStatus=0,
            reason="stop_signal",
            seconds=6.6,
        ),
        supervisor(
            BOOT_C,
            "startup",
            at(11, 13, 40.0),
            buildId=BUILD,
            imageDigest=DIGEST,
            configProblems=[],
        ),
        {
            "attempt": 1,
            "bootId": BOOT_C,
            "component": "a3-state",
            "degraded": False,
            "files_restored": 17,
            "kind": "restore",
            "outcome": "restored",
            "skipped_files_count": 0,
            "snapshot_id": SNAP_B,
            "ts": z(at(11, 13, 42.0)),
        },
        supervisor(BOOT_C, "jobs_registered", at(11, 13, 43.0), count=3, jobs=JOBS),
        supervisor(BOOT_C, "gateway_start_aligned", at(11, 13, 51.7), waitSeconds=9.3),
        supervisor(BOOT_C, "boot_complete", at(11, 14, 1.001603), seconds=14.9),
        supervisor(
            BOOT_C,
            "restart_switch",
            at(11, 14, 1.09),
            previous="missing",
            state="enabled",
            switch=switch,
        ),
        supervisor(
            BOOT_C,
            "tailscale_recovery",
            at(11, 14, 5.1),
            action="tailscale_up",
            reason="backend_NeedsLogin",
        ),
    ]
    executions = {name: hexid(name, 32) for name in ("briefing", "recap", "alert")}
    runs: list[Record] = []
    slot = at(9, 25)
    while slot <= END - timedelta(minutes=5):
        moment = slot + timedelta(seconds=22)
        delivered = slot == at(11, 30)
        runs.append(
            {
                "bootId": boot_at(moment),
                "catchUp": False,
                "component": "a3-proactive",
                "error": "",
                "executionId": executions["alert"] if delivered else hexid(z(moment), 32),
                "items": 1 if delivered else 0,
                "job": "a3-watcher",
                "kind": "job_run",
                "latencyMs": 2000,
                "markerDecision": "deliver" if delivered else "",
                "operatorPath": "",
                "outcome": "delivered" if delivered else "silent",
                "source": "cron",
                "takenSlot": "",
                "trigger": "schedule",
                "ts": z(moment),
            }
        )
        slot += timedelta(minutes=5)
    for job, name, moment in (
        ("a3-briefing", "briefing", at(10, 0, 14.54)),
        ("a3-recap", "recap", at(12, 0, 12.06)),
    ):
        runs.append(
            {
                "bootId": boot_at(moment),
                "catchUp": False,
                "component": "a3-proactive",
                "error": "",
                "executionId": executions[name],
                "items": 1,
                "job": job,
                "kind": "job_run",
                "latencyMs": 1100,
                "markerDecision": "deliver",
                "operatorPath": "",
                "outcome": "delivered",
                "source": "cron",
                "takenSlot": "",
                "trigger": "schedule",
                "ts": z(moment),
            }
        )
    deliveries: list[Record] = []
    for name, kind, job, moment in (
        ("briefing", "briefing", "a3-briefing", at(10, 0, 14)),
        ("alert", "alert", "a3-watcher", at(11, 30, 11)),
        ("recap", "recap", "a3-recap", at(12, 0, 12)),
    ):
        item_id = hexid(name + "-item", 16)
        item: Record = {
            "catch_up": False,
            "channel": "telegram",
            "execution_id": executions[name],
            "id": item_id,
            "job": job,
            "kind": kind,
            "marker": "deliver",
            "retry_of": "",
            "stream": "deliveries",
            "supersedes": "",
            "text": BODY,
            "trigger": "schedule",
            "trigger_time": zs(moment.replace(second=0)),
            "ts": zs(moment),
            "v": 1,
        }
        if kind == "alert":
            item.update({"alert_kind": "meeting", "shown": True})
        deliveries.append(item)
        deliveries.append(
            {
                "delivery_time": zs(moment + timedelta(seconds=3)),
                "error": "",
                "execution_id": executions[name],
                "id": hexid(name + "-delivery", 16),
                "kind": "delivery",
                "outcome": "delivered",
                "refs": [item_id],
                "stream": "deliveries",
                "ts": zs(moment + timedelta(minutes=5)),
                "v": 1,
            }
        )
    activity: list[Record] = [
        {
            "execution_id": run["executionId"],
            "id": hexid("act" + run["ts"], 16),
            "items": run["items"],
            "job": run["job"],
            "kind": "job_run",
            "operator_path": "",
            "outcome": run["outcome"],
            "source": "cron",
            "stream": "activity",
            "trigger": "schedule",
            "ts": run["ts"][:19] + "Z",
            "v": 1,
        }
        for run in runs
    ]
    activity.append(
        {
            "execution_id": hexid("after", 32),
            "id": hexid("after-id", 16),
            "items": 0,
            "job": "a3-watcher",
            "kind": "job_run",
            "operator_path": "",
            "outcome": "silent",
            "source": "cron",
            "stream": "activity",
            "trigger": "schedule",
            "ts": zs(END + timedelta(seconds=11)),
            "v": 1,
        }
    )
    for moment, channel, label, tools, outcome in (
        (at(10, 10), "web_ui", "inbox", ["email_list_unread"], "ok"),
        (
            at(10, 12),
            "telegram",
            "calendar, scheduling",
            ["calendar_list_events", "calendar_conflicts"],
            "ok",
        ),
        (at(10, 14), "web_ui", "meeting prep", ["meeting_prep"], "ok"),
        (at(11, 20), "telegram", "memory", ["memory"], "held"),
        (at(11, 21), "web_ui", "memory", ["memory_sources", "session_search"], "ok"),
        (at(11, 22), "web_ui", "web search", ["search_web"], "ok"),
    ):
        activity.append(
            {
                "channel": channel,
                "id": hexid("turn" + zs(moment), 16),
                "kind": "turn",
                "label": label,
                "outcome": outcome,
                "route": "cloud",
                "stream": "activity",
                "tools": tools,
                "ts": zs(moment),
                "v": 1,
            }
        )
    routing: list[Record] = []
    for moment, target, reason, model in (
        (at(10, 6, 8.5), "local", "simple_task", LOCAL_MODEL),
        (at(10, 10, 1.0), "cloud", "tool_task", CLOUD_MODEL),
    ):
        request = hexid("request" + z(moment), 32)
        common = {
            "bootId": BOOT_A,
            "component": "a3-router",
            "reason": reason,
            "requestId": request,
        }
        routing += [
            {
                **common,
                "kind": "route_decision",
                "model": model,
                "source": "unknown",
                "target": target,
                "ts": z(moment),
            },
            {
                **common,
                "kind": "model_call",
                "servedModel": model,
                "source": "unknown",
                "succeeded": True,
                "target": target,
                "ts": z(moment + timedelta(seconds=2)),
            },
            {
                **common,
                "kind": "route_result",
                "servedModel": model,
                "source": "unknown",
                "succeeded": True,
                "target": target,
                "ts": z(moment + timedelta(seconds=2, microseconds=10)),
            },
        ]
    states = [
        {
            "available": True,
            "bootId": boot,
            "cause": "probe",
            "component": "a3-router",
            "event": "local_availability",
            "kind": "state_change",
            "ts": z(moment),
        }
        for boot, moment in ((BOOT_B, at(10, 37, 32.48)), (BOOT_C, at(11, 13, 53.9)))
    ]
    platform = [
        {
            "kind": "platform",
            "severity": "INFO",
            "text": "Container called exit(0).",
            "ts": z(at(10, 37, 11.86)),
        },
        {
            "kind": "platform",
            "severity": "INFO",
            "text": "Cloud Run task pausing due to scheduled maintenance",
            "ts": z(at(10, 50, 0.25)),
        },
        {
            "kind": "platform",
            "severity": "INFO",
            "text": "Cloud Run task resuming after scheduled maintenance",
            "ts": z(at(10, 50, 24.93)),
        },
    ]
    uptime = m10.UPTIME_CLIENT
    requests = [
        {
            "kind": "request",
            "latencySeconds": 0.0,
            "method": "GET",
            "path": "/health",
            "status": 500,
            "ts": z(at(10, 37, 53.57)),
            "userAgentFamily": uptime,
        },
        {
            "kind": "request",
            "latencySeconds": 0.0012,
            "method": "GET",
            "path": "/favicon.ico",
            "status": 404,
            "ts": z(at(10, 40, 0.5)),
            "userAgentFamily": "Mozilla",
        },
        {
            "kind": "request",
            "latencySeconds": 0.0018,
            "method": "GET",
            "path": "/health",
            "status": 499,
            "ts": z(at(10, 50, 5.35)),
            "userAgentFamily": uptime,
        },
    ]
    audit = [
        {
            "kind": "audit",
            "log": "system_event",
            "methodName": "/Instances.ReplaceInstance",
            "principalPresent": False,
            "severity": "INFO",
            "ts": z(moment),
        }
        for moment in (at(10, 37, 35.39), at(11, 13, 55.43))
    ]
    dependency_state = [
        {
            "bootId": BOOT_B,
            "component": "a3-supervisor",
            "dependency": "telegram",
            "kind": "dependency_state",
            "previous": "starting",
            "status": "unknown",
            "ts": z(at(10, 38, 31.0)),
        }
    ]
    conditions = [
        {
            "kind": "instance_condition",
            "lastTransitionTime": z(at(11, 13, 45.0)),
            "message": "Started instance in 3.21s.",
            "status": "True",
            "type": "Running",
        },
        {
            "kind": "instance_condition",
            "lastTransitionTime": z(at(12, 0, 0.0)),
            "message": "System will retry",
            "reason": "WaitingForOperation",
            "severity": "Info",
            "status": "True",
            "type": "Retry",
        },
    ]
    snapshots: list[Record] = [
        {
            "created_utc": zs(END + timedelta(seconds=15 * index)),
            "id": (END + timedelta(seconds=15 * index)).strftime("%Y%m%dT%H%M%SZ") + "-1e11c5",
            "kind": "snapshot_object",
        }
        for index in range(3)
    ]
    snapshots.append(
        {
            "created_utc": snapshots[-1]["created_utc"],
            "files_in_manifest": 21,
            "id": snapshots[-1]["id"],
            "kind": "manifest",
            "ledger_files": [
                {
                    "path": "plugin-data/a3_assistant/ledger/activity-2026-11-15.jsonl",
                    "sha256": "cd" * 32,
                    "verified": True,
                }
            ],
        }
    )
    markers = [
        {
            "job": job,
            "kind": "marker_object",
            "name": f"state/markers/{job}/{slot_name}.{suffix}",
            "slot": slot_name,
            "suffix": suffix,
        }
        for job, slot_name in (
            ("a3-briefing", "2026-11-15T02-00"),
            ("a3-watcher", "ev-" + hexid("event", 32)),
        )
        for suffix in ("claim", "done")
    ]
    return {
        "logs-heartbeat": heartbeat,
        "logs-lifecycle": lifecycle,
        "logs-dependency-state": dependency_state,
        "logs-job-run": runs,
        "logs-routing": routing,
        "logs-state-change": states,
        "logs-sync": sync,
        "logs-platform": platform,
        "logs-requests": requests,
        "logs-audit": audit,
        "instance-conditions": conditions,
        "bucket-heartbeat": objects,
        "bucket-snapshots": snapshots,
        "bucket-markers": markers,
        "ledger-activity": activity,
        "ledger-deliveries": deliveries,
    }


def restart_records(files: dict[str, list[Record]]) -> list[Record]:
    """The reconciliation's restart list for the synthetic export."""
    beats = files["logs-heartbeat"]

    def moments(boot: str) -> list[datetime]:
        return [datetime.fromisoformat(beat["ts"]) for beat in beats if beat["bootId"] == boot]

    def last_of(boot: str) -> datetime:
        return max(moments(boot))

    def first_of(boot: str) -> datetime:
        return min(moments(boot))

    return [
        {
            "kind": "planned_restart",
            "boot": BOOT_A,
            "new_boot": BOOT_B,
            "restore_files": 16,
            "boot_complete_utc": z(at(10, 38, 1.001304)),
            "heartbeat_gap_seconds": gap(last_of(BOOT_A), first_of(BOOT_B)),
        },
        {
            "kind": "platform_replacement",
            "boot": BOOT_B,
            "new_boot": BOOT_C,
            "restore_files": 17,
            "boot_complete_utc": z(at(11, 14, 1.001603)),
            "heartbeat_gap_seconds": gap(last_of(BOOT_B), first_of(BOOT_C)),
        },
    ]


def evidence_records(summary_sha256: str, files: dict[str, list[Record]]) -> dict[str, Record]:
    end_name = f"m9-window-end-{STAMP}.json"
    gaps = {
        "heartbeats": len(files["logs-heartbeat"]),
        "largest": [{"seconds": 120.0}],
        "over_limit": [],
    }
    jobs_definitions = {
        "source": "src/a3_state/registration.py",
        "timezone": "America/Los_Angeles",
        "deployed_jobs_registered": [
            {"name": job["name"], "schedule": job["schedule"], "timezone": job["timezone"]}
            for job in JOBS
        ],
        "deployed_matches_definitions": True,
    }
    reconciliation = {
        "reconciled_utc": zs(END + timedelta(seconds=66)),
        "export": {"summary_sha256": summary_sha256},
        "verdicts": {
            name: "pass"
            for name in (
                "window_length",
                "heartbeat_gaps",
                "production_unchanged",
                "jobs",
                "incidents",
                "local_reachability",
                "skills",
                "normal_use",
                "export",
            )
        },
        "window_void_conditions_seen": [],
        "rules": {
            "window_length": {"verdict": "pass", "end_source": "planning/evidence/" + end_name},
            "heartbeat_gaps": {
                "verdict": "pass",
                "limits": {"planned_restart_slot_seconds": 177.0, "normal_seconds": 180.0},
                "expected_heartbeats_at_60_s": 184,
                "planned_restart_lines": 1,
                "log_lines": gaps,
                "bucket_objects": gaps,
            },
            "production_unchanged": {
                "verdict": "pass",
                "restart_switch_in_heartbeats": {"enabled": len(files["logs-heartbeat"])},
                "restart_switch_lines": [
                    {"ts": z(at(10, 38, 1.04)), "state": "enabled", "previous": "missing"}
                ],
            },
            "jobs": {
                "verdict": "pass",
                "definitions": jobs_definitions,
                "briefing": {
                    "verdict": "pass",
                    "expected": 1,
                    "delivered": 1,
                    "missed": 0,
                    "slots": [{"slot_utc": "x"}],
                },
                "recap": {
                    "verdict": "pass",
                    "expected": 1,
                    "delivered": 1,
                    "missed": 0,
                    "slots": [],
                },
                "watcher": {
                    "verdict": "pass",
                    "missed_slots": [],
                    "expected_missed_with_catch_up": [],
                    "open_slots_at_export_end": [],
                    "raw_intervals": {"count": 1},
                },
                "delivery_pairing": {"verdict": "pass"},
                "duplicate_deliveries": {"verdict": "pass"},
            },
            "incidents": {
                "verdict": "pass",
                "rule": "incidents are listed with UTC times",
                "count": 3,
                "items": [
                    {
                        "kind": "maintenance_pause",
                        "start_utc": z(at(10, 50, 0.25)),
                        "end_utc": z(at(10, 50, 24.93)),
                        "void": False,
                        "id": 1,
                        "timezone": "UTC",
                    },
                    {
                        "kind": "probe_non_2xx_outside_restart_gaps",
                        "start_utc": z(at(10, 50, 5.35)),
                        "status": 499,
                        "void": False,
                        "id": 2,
                        "timezone": "UTC",
                    },
                    {
                        "kind": "platform_replacement",
                        "start_utc": z(at(11, 13, 26.84982)),
                        "end_utc": z(at(11, 14, 1.001603)),
                        "void": False,
                        "id": 3,
                        "timezone": "UTC",
                    },
                ],
                "probe_non_2xx_inside_restart_gaps": 1,
                "other_non_2xx_requests": {"/favicon.ico 404": 1},
            },
            "local_reachability": {
                "verdict": "pass",
                "unavailable_periods": [],
                "failure_transitions_without_a_line": [],
                "router_local_availability_lines": [{"ts": "x"}],
            },
            "skills": {
                "verdict": "pass",
                "rule": "each skill used",
                "skills": {
                    "email": {"tool_uses_lower_bound": 1},
                    "calendar": {"tool_uses_lower_bound": 2},
                },
            },
            "normal_use": {"verdict": "pass", "rule": "turns per day", "days": []},
            "export": {"verdict": "pass", "started_within_60_minutes_after_end": True},
        },
        "restarts": restart_records(files),
    }
    object_path = "gs://" + BUCKET + "/control/restart-cadence.json"
    return {
        end_name: {
            "window": {
                "start_utc": zs(START),
                "end_utc": zs(END),
                "elapsed_seconds": 11048,
                "elapsed": "3 h 4 min 8 s",
                "required_seconds": 10800,
                "length_rule": "synthetic rule: met",
                "end_source": "date -u",
            }
        },
        f"m9-window-reconciliation-{STAMP}.json": reconciliation,
        "m7-freeze-and-window-start-20261115.json": {
            "window": {
                "start_utc": zs(START),
                "restart_switch": {
                    "object": object_path,
                    "value": {"enabled": True, "interval_minutes": 180, "offset_minutes": 37},
                    "written_utc": zs(START - timedelta(seconds=12)),
                    "health_after": {"state": "enabled"},
                    "slots_utc": "10:37",
                },
            },
            "freeze": {
                "instance_description": {
                    "kind": "Instance",
                    "name": "csci599-a3",
                    "serviceAccount": "csci599-a3-runtime" + AT + PROJECT + ".iam.example",
                    "volumes": [
                        {
                            "name": "a3-evidence",
                            "type": "cloud-storage",
                            "readOnly": True,
                            "mountPath": "/mnt/a3-evidence",
                        }
                    ],
                    "envNames": ["A3_STATE_BUCKET"],
                    "captured_utc": "2026-11-15T09:22Z",
                }
            },
        },
        "m7-deployed-checks-20261115.json": {
            "recorded_at_utc": "2026-11-15T09:45:00Z",
            "identities": {
                "runtime_project_roles": ["roles/logging.logWriter"],
                "runtime_state_bucket_role": "roles/storage.objectUser",
                "runtime_secret_accessor_bindings": "9 of 9",
                "runtime_user_managed_keys": 0,
            },
            "cloud_resources": {
                "buckets": [BUCKET + " (synthetic label)", "csci599-a3-build-" + NUMBER]
            },
            "planned_restart_test": {
                "container_back_utc": "2026-11-15T09:19:25Z",
                "restore": {
                    "outcome": "restored",
                    "snapshot_id": "20261115T091905Z-033657",
                    "files_restored": 16,
                    "skipped": 0,
                },
                "boot_complete_utc": "2026-11-15T09:20:01Z",
            },
            "boots": [{"bootId": BOOT_A, "startupUtc": "2026-11-15T09:19:25Z"}],
            "persistence": {"fact_snapshot": "20261115T082854Z-0f1501 (synthetic note)"},
            "turns": [
                {
                    "utc": "2026-11-15T08:28:35Z",
                    "prompt": PROMPT,
                    "status": 200,
                    "seconds": 8.2,
                    "memory": "synthetic memory note",
                },
                {"utc": "2026-11-15T08:30:00Z", "prompt": PROMPT, "status": 200, "seconds": 2.0},
            ],
        },
        "m7-acceptance-20261115.json": {
            "carried_from_m5": [
                {
                    "index": 121,
                    "item": "T-MEM-07",
                    "clause": "startup log",
                    "status": "pass_deployed",
                    "evidence": "synthetic",
                }
            ]
        },
        "m5-open-clauses-20261113.json": {
            "rows": [
                {
                    "index": 116,
                    "item": "T-MEM-07",
                    "clause": "deployed fact",
                    "status": "not_run",
                    "carried_to": "M8",
                    "evidence": BODY,
                }
            ]
        },
        "m9-restart-switch-pause-20261117.json": {
            "object": object_path,
            "before": {"enabled": True},
            "after": {"enabled": False},
            "command": PAUSE_COMMAND,
            "write_started_utc": zs(END + timedelta(hours=1)),
            "supervisor_line": {"boot_id": BOOT_C, "text": "kind=restart_switch;state=paused"},
            "timing_note": "synthetic note",
        },
        "m2-router-live-test-20261111.json": {
            "captured_at_utc": "2026-11-11T13:38:41Z",
            "scope": "synthetic laptop run",
            "live_settings": {"local_model": LOCAL_MODEL},
            "live_turns": [
                {"prompt_kind": "arithmetic", "target": "local", "reason": "simple_task"},
                {
                    "prompt_kind": "comparison while the flag exists",
                    "target": "local",
                    "reason": "rate_limit_simulated",
                    "cloud_calls": 0,
                },
                {"prompt_kind": "search, flag removed", "target": "cloud", "reason": "tool_task"},
            ],
            "not_tested": ["a real 429"],
            "credential_check": "searched the logs for " + "bear" + "er shapes",
        },
        "m1-m3-exit-check-reconciliation-20261112.json": {
            "chunks": [
                {
                    "rows": [
                        {"check": "T-ROUTE-08", "clause": "Switch on", "status": "met"},
                        {"check": "T-ROUTE-07", "clause": "other", "status": "met"},
                    ]
                }
            ]
        },
        "m1-m3-open-clauses-v2-20261113.json": {
            "rows": [
                {
                    "check": "T-ROUTE-08",
                    "clause": "README gives the exact commands",
                    "status": "met",
                }
            ]
        },
        "m4-google-live-run-adr-0035-rows-20261114.json": {
            "rows": {
                "50": {
                    "check": "T-SEC-12",
                    "status": "pass",
                    "file": "draft.json",
                    "basis": "1 draft",
                },
                "123": {
                    "check": "T-SEC-18",
                    "status": "pass",
                    "file": "draft.json",
                    "basis": "still a draft",
                },
            },
            "limits": ["Run on the laptop."],
        },
        "m6-acceptance-20261115.json": {
            "exit_list": [
                {"item": name, "status": "pass_offline", "evidence": "synthetic tests"}
                for name in (
                    "T-PRO-01",
                    "T-PRO-02",
                    "T-PRO-03",
                    "T-PRO-04",
                    "T-PRO-06",
                    "T-PRO-07",
                    "T-PRO-10",
                )
            ]
        },
        "m9-window-calendar-seeds-20261116.json": {
            "result": "synthetic seeds exist",
            "deviations": ["synthetic deviation"],
            "not_done": "mail seeds need a second sender",
        },
    }


class Fixture:
    """A synthetic export and evidence directory under a temporary root."""

    def __init__(
        self, base: Path, mutate: Callable[[dict[str, list[Record]]], None] | None = None
    ) -> None:
        self.base = base
        self.export_dir = base / ".artifacts" / "m9" / f"export-{STAMP}"
        self.evidence_dir = base / "planning" / "evidence"
        self.deployment_dir = base / "deployment-evidence"
        self.feature_dir = base / "feature-matrix"
        self.export_dir.mkdir(parents=True)
        self.evidence_dir.mkdir(parents=True)
        files = export_files()
        if mutate is not None:
            mutate(files)
        entries = []
        for name, records in files.items():
            data = "".join(json.dumps(record, sort_keys=True) + "\n" for record in records).encode(
                "ascii"
            )
            (self.export_dir / f"{name}.jsonl").write_bytes(data)
            stamps = sorted(str(record["ts"]) for record in records if "ts" in record)
            entries.append(
                {
                    "name": name,
                    "path": f".artifacts/m9/export-{STAMP}/{name}.jsonl",
                    "records": len(records),
                    "first_utc": stamps[0][:19] + "Z" if stamps else None,
                    "last_utc": stamps[-1][:19] + "Z" if stamps else None,
                    "sha256": sha(data),
                }
            )
        summary = {
            "bounds": {"since_utc": zs(START), "until_utc": zs(END)},
            "started_utc": zs(END + timedelta(seconds=4)),
            "finished_utc": zs(END + timedelta(seconds=66)),
            "complete": True,
            "source_errors": [],
            "instance": {"name": "csci599-a3", "region": "us-west2"},
            "kinds_present": {"present": 6, "of": 6},
            "files": entries,
            "sanitizer": {
                "ascii_verified": True,
                "secret_shape_findings": 0,
                "identifiers_left": 0,
            },
            "privacy": {"message_text_kept": False},
            "read_only": {"cloud_writes": 0},
        }
        raw = json.dumps(summary, indent=1).encode("ascii")
        (self.export_dir / "export.json").write_bytes(raw)
        (self.evidence_dir / f"m9-window-export-{STAMP}.json").write_bytes(raw)
        for name, record in evidence_records(sha(raw), files).items():
            (self.evidence_dir / name).write_text(json.dumps(record, indent=1), encoding="ascii")

    def arguments(self, *extra: str) -> list[str]:
        return [
            "--export",
            str(self.export_dir),
            "--project-number",
            NUMBER,
            "--project-id",
            PROJECT,
            "--evidence-dir",
            str(self.evidence_dir),
            "--deployment-dir",
            str(self.deployment_dir),
            "--feature-dir",
            str(self.feature_dir),
            *extra,
        ]

    def run(self, *extra: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = m10.main(self.arguments(*extra))
        return int(code), out.getvalue(), err.getvalue()

    def outputs(self) -> dict[str, str]:
        found: dict[str, str] = {}
        for directory in (self.deployment_dir, self.feature_dir):
            if directory.is_dir():
                for path in sorted(directory.iterdir()):
                    found[f"{directory.name}/{path.name}"] = path.read_text(encoding="ascii")
        return found


DEPLOYMENT_FILES = {
    "window.json",
    "coverage.json",
    "heartbeat-hourly.jsonl",
    "heartbeat-objects-hourly.jsonl",
    "restarts.jsonl",
    "restart-lifecycle.jsonl",
    "restores.jsonl",
    "snapshot-objects.jsonl",
    "snapshot-log-hourly.jsonl",
    "final-snapshots.jsonl",
    "persistence.json",
    "jobs.json",
    "incidents.json",
    "restart-switch.json",
    "platform.jsonl",
    "audit.jsonl",
    "dependency-state.jsonl",
}
FEATURE_FILES = {
    "briefing.json",
    "recap.json",
    "alerts.json",
    "email.json",
    "calendar-intelligence.json",
    "knowledge-base.json",
    "rate-limit-simulation.json",
}


class RelabelTests(unittest.TestCase):
    def test_job_records_use_deliver_target_not_the_job_file_key(self) -> None:
        jobs = [{"deliver": "owner_chat", "name": "a3-briefing", "nested": {"deliver": "x"}}]
        relabeled = m10.relabel_jobs({"jobs": jobs, "markerDecision": "deliver"})
        self.assertEqual(relabeled["jobs"][0]["deliverTarget"], "owner_chat")
        self.assertNotIn("deliver", relabeled["jobs"][0])
        self.assertEqual(relabeled["jobs"][0]["nested"], {"deliverTarget": "x"})
        # Values are kept; only the key name changes.
        self.assertEqual(relabeled["markerDecision"], "deliver")


class GuardTests(unittest.TestCase):
    def setUp(self) -> None:
        self.guard = m10.Guard(NUMBER, PROJECT)

    def test_each_forbidden_value_is_refused_with_its_rule(self) -> None:
        samples = {
            "project number": f'{{"text": "suffix {NUMBER}"}}',
            "project id": f'{{"project": "{PROJECT.upper()}"}}',
            "at sign": "owner" + AT + "example.org",
            "run.app address": "synthetic-host." + "run" + ".app",
            "100.x.y.z address": "peer " + ".".join(("100", "101", "102", "103")),
            "Bearer": "Authorization: " + "Bear" + "er xyz",
            "BEGIN": "-----" + "BEG" + "IN -----",
            "PRIVATE KEY": "a " + "PRIVATE" + " KEY " + "block",
            "number of 10 or more digits": "id " + "1234567890",
            "URL with a host": "see " + "https" + "://example.org/path",
            "non-ASCII character": "caf" + chr(233),
        }
        for rule, line in samples.items():
            with self.subTest(rule=rule):
                self.assertIn(rule, self.guard.problems(line))

    def test_key_shaped_tokens_are_refused(self) -> None:
        samples = (
            "nv" + "api-" + "Q7" * 10,
            "ts" + "key-" + "x" * 20,
            "sk" + "-" + "A1b2" * 5,
            "tv" + "ly-" + "z" * 20,
            "123456789" + ":" + "A" * 35,
            "GOC" + "SPX-" + "a" * 24,
            "1" + "//" + "b" * 32,
            "ya" + "29." + "c" * 24,
            "AK" + "IA" + "B" * 16,
            "ey" + "J" + "a" * 10 + "." + "b" * 10 + "." + "c" * 10,
            "pass" + "word=" + "x" * 16,
            "Ab3" * 12,
            "A1b+" * 11,
        )
        for line in samples:
            with self.subTest(length=len(line)):
                self.assertIn("key-shaped token", self.guard.problems(f'{{"v": "{line}"}}'))

    def test_ordinary_lines_pass(self) -> None:
        lines = (
            '{"bootId":"c33ecb670cae","imageDigest":"'
            + DIGEST
            + '","ts":"2026-11-15T09:21:01.350455Z"}',
            '"path": "planning/evidence/m9-window-reconciliation-20261117T092611Z.json"',
            '{"name":"state/markers/a3-watcher/ev-' + hexid("marker", 32) + '.claim"}',
            '"command": "' + PAUSE_COMMAND + '"',
            '{"googleTokenCreated":null,"secrets":"ok","kind":"shutdown_begin"}',
            '"snapshot_id": "20261115T093707Z-727efa", "executionId": "' + hexid("e", 32) + '"',
            '"client": "' + m10.UPTIME_CLIENT + '", "latencySeconds": 0.000981',
            '"elapsed_seconds": 173048, "span_seconds": 173023.9',
        )
        for line in lines:
            with self.subTest(line=line[:30]):
                self.assertEqual(self.guard.problems(line, json_file=True), [])

    def test_the_bucket_name_is_redacted_before_the_checks(self) -> None:
        line = '{"object": "gs-path ' + BUCKET + '/control/x.json"}'
        redacted = m10.Guard.redact(line)
        self.assertNotIn(NUMBER, redacted)
        self.assertIn("csci599-a3-state-<number>/control/x.json", redacted)
        self.assertEqual(self.guard.problems(redacted), [])
        self.assertIn("csci599-a3-build-<number>", m10.Guard.redact("csci599-a3-build-" + NUMBER))

    def test_a_tool_file_name_is_refused_only_in_a_json_file(self) -> None:
        line = '"tool": "scripts/m9_window.py export"'
        self.assertIn("tool file name in a .json file", self.guard.problems(line, json_file=True))
        self.assertEqual(self.guard.problems(line, json_file=False), [])

    def test_check_refuses_a_readme_and_names_lines_without_values(self) -> None:
        with self.assertRaises(m10.Refusal):
            self.guard.check({Path("deployment-evidence") / "README.md": "text\n"})
        with self.assertRaises(m10.Refusal) as caught:
            self.guard.check({Path("x") / "a.jsonl": "ok\nnumber " + NUMBER + "\n"})
        message = str(caught.exception)
        self.assertIn("a.jsonl line 2: project number", message)
        self.assertNotIn(NUMBER, message)

    def test_a_bad_project_number_or_id_is_a_usage_error(self) -> None:
        for arguments in (
            ["--export", "x", "--project-number", "12ab"],
            ["--export", "x", "--project-number", NUMBER, "--project-id", "Bad_Id"],
            ["--export", "x"],
        ):
            with self.subTest(arguments=arguments):
                with (
                    contextlib.redirect_stderr(io.StringIO()),
                    contextlib.redirect_stdout(io.StringIO()),
                ):
                    self.assertEqual(m10.main(arguments), m10.EXIT_USAGE)


class ExcerptTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)

    def fixture(self, mutate: Callable[[dict[str, list[Record]]], None] | None = None) -> Fixture:
        return Fixture(self.base, mutate)

    def test_every_file_is_written_and_a_readme_is_left_alone(self) -> None:
        fixture = self.fixture()
        fixture.deployment_dir.mkdir()
        readme = fixture.deployment_dir / "README.md"
        readme.write_text("hand-written\n", encoding="ascii")
        code, out, err = fixture.run()
        self.assertEqual(code, m10.EXIT_OK, err)
        self.assertEqual(readme.read_text(encoding="ascii"), "hand-written\n")
        names = {path.name for path in fixture.deployment_dir.iterdir()} - {"README.md"}
        self.assertEqual(names, DEPLOYMENT_FILES)
        self.assertEqual({path.name for path in fixture.feature_dir.iterdir()}, FEATURE_FILES)
        self.assertIn("wrote deployment-evidence/window.json", out)

    def test_the_output_is_deterministic(self) -> None:
        fixture = self.fixture()
        self.assertEqual(fixture.run()[0], m10.EXIT_OK)
        first = fixture.outputs()
        self.assertEqual(fixture.run()[0], m10.EXIT_OK)
        self.assertEqual(fixture.outputs(), first)

    def test_no_output_holds_a_forbidden_or_copied_value(self) -> None:
        fixture = self.fixture()
        self.assertEqual(fixture.run()[0], m10.EXIT_OK)
        outputs = fixture.outputs()
        self.assertTrue(outputs)
        for name, text in outputs.items():
            with self.subTest(file=name):
                self.assertTrue(text.isascii())
                for value in (NUMBER, PROJECT, AT, BODY, PROMPT, "bear" + "er"):
                    self.assertNotIn(value, text)
                if name.endswith(".json"):
                    json.loads(text)
                else:
                    for line in text.splitlines():
                        json.loads(line)

    def test_the_hourly_excerpt_has_one_heartbeat_per_hour_with_its_identity(self) -> None:
        fixture = self.fixture()
        self.assertEqual(fixture.run()[0], m10.EXIT_OK)
        lines = [
            json.loads(line)
            for line in fixture.outputs()["deployment-evidence/heartbeat-hourly.jsonl"].splitlines()
        ]
        self.assertEqual(
            [line["ts"][:13] for line in lines],
            [f"2026-11-15T{hour:02d}" for hour in (9, 10, 11, 12)],
        )
        for line in lines:
            self.assertEqual(line["imageDigest"], DIGEST)
            self.assertEqual(line["buildId"], BUILD)
            self.assertIn("dependencies", line)
        self.assertEqual([line["bootId"] for line in lines], [BOOT_A, BOOT_A, BOOT_B, BOOT_C])

    def test_restarts_are_computed_and_match_the_reconciliation(self) -> None:
        files = export_files()
        expected = {item["boot"]: item for item in restart_records(files)}
        fixture = self.fixture()
        self.assertEqual(fixture.run()[0], m10.EXIT_OK)
        restarts = [
            json.loads(line)
            for line in fixture.outputs()["deployment-evidence/restarts.jsonl"].splitlines()
        ]
        self.assertEqual(
            [item["kind"] for item in restarts], ["planned_restart", "platform_replacement"]
        )
        for item in restarts:
            self.assertTrue(item["matches_reconciliation"])
            self.assertEqual(
                item["heartbeat_gap_seconds"], expected[item["boot"]]["heartbeat_gap_seconds"]
            )
            self.assertEqual(item["restore_outcome"], "restored")
            self.assertEqual(item["exit_status"], 0)
        self.assertEqual(restarts[0]["slot_utc"], "2026-11-15T10:37:00Z")
        self.assertEqual(restarts[0]["final_snapshot_id"], SNAP_A)
        self.assertEqual(restarts[0]["restored_snapshot_id"], SNAP_A)
        self.assertEqual(restarts[1]["signal"], "SIGTERM")
        lifecycle = fixture.outputs()["deployment-evidence/restart-lifecycle.jsonl"]
        self.assertNotIn("child_started", lifecycle)
        self.assertNotIn("child_stopped", lifecycle)
        coverage = json.loads(fixture.outputs()["deployment-evidence/coverage.json"])
        causes = [item["cause"] for item in coverage["heartbeat_lines"]["gaps_above_70_s"]]
        self.assertEqual(causes, ["planned_restart", "platform_replacement"])

    def test_incidents_carry_their_lines_and_probes_are_split_by_restart_gaps(self) -> None:
        fixture = self.fixture()
        self.assertEqual(fixture.run()[0], m10.EXIT_OK)
        incidents = json.loads(fixture.outputs()["deployment-evidence/incidents.json"])
        self.assertEqual(incidents["count"], 3)
        self.assertEqual(incidents["void_items"], 0)
        kinds = {item["kind"]: item["log_lines"] for item in incidents["items"]}
        self.assertEqual(len(kinds["maintenance_pause"]), 2)
        self.assertEqual(
            [line["status"] for line in kinds["probe_non_2xx_outside_restart_gaps"]], [499]
        )
        replacement = [line["kind"] for line in kinds["platform_replacement"]]
        self.assertEqual(replacement[0], "shutdown_begin")
        self.assertIn("audit", replacement)
        self.assertEqual(replacement[-1], "boot_complete")
        self.assertEqual(
            [line["status"] for line in incidents["uptime_check_non_2xx_inside_restart_gaps"]],
            [500],
        )
        self.assertEqual(
            [line["status"] for line in incidents["uptime_check_non_2xx_outside_restart_gaps"]],
            [499],
        )
        self.assertEqual(
            incidents["restarts"]["by_kind"], {"planned_restart": 1, "platform_replacement": 1}
        )

    def test_features_hold_trigger_and_execution_metadata_only(self) -> None:
        fixture = self.fixture()
        self.assertEqual(fixture.run()[0], m10.EXIT_OK)
        outputs = fixture.outputs()
        briefing = json.loads(outputs["feature-matrix/briefing.json"])
        self.assertEqual(briefing["trigger"]["definition"][0]["schedule"], "0 8 * * *")
        self.assertEqual(briefing["trigger"]["jobs_registered_lines_with_this_job"], 2)
        self.assertEqual(briefing["execution"]["outcomes"], {"delivered": 1})
        self.assertEqual(
            [item["kind"] for item in briefing["execution"]["deliveries_ledger"]],
            ["briefing", "delivery"],
        )
        self.assertNotIn("text", briefing["execution"]["deliveries_ledger"][0])
        alerts = json.loads(outputs["feature-matrix/alerts.json"])
        self.assertEqual(alerts["execution"]["delivered_items_by_kind"], {"meeting": 1})
        self.assertEqual(alerts["execution"]["outcomes"]["delivered"], 1)
        email = json.loads(outputs["feature-matrix/email.json"])
        self.assertEqual(email["trigger"]["by_tool"], {"email_list_unread": 1})
        self.assertEqual(email["proactive"]["mail_alerts_in_window"], 0)
        knowledge = json.loads(outputs["feature-matrix/knowledge-base.json"])
        self.assertEqual(knowledge["execution"]["outcomes"], {"held": 1, "ok": 1})
        self.assertEqual(len(knowledge["deployed_recall_before_window"]["turns"]), 1)
        rate = json.loads(outputs["feature-matrix/rate-limit-simulation.json"])
        self.assertEqual(rate["laptop_live_run"]["switch_on_turn"], 2)
        self.assertEqual(rate["laptop_live_run"]["switch_off_turn"], 3)
        self.assertNotIn("credential_check", rate["laptop_live_run"])
        self.assertEqual(rate["deployed_window"]["lines_with_reason_rate_limit_simulated"], 0)
        self.assertEqual(len(rate["deployed_window"]["local_route_lines"]), 3)
        self.assertEqual(
            [row["clause"] for row in rate["check_rows_2026_11_12"]["rows"]], ["Switch on"]
        )

    def test_persistence_names_the_account_and_never_its_address(self) -> None:
        fixture = self.fixture()
        self.assertEqual(fixture.run()[0], m10.EXIT_OK)
        persistence = json.loads(fixture.outputs()["deployment-evidence/persistence.json"])
        excerpt = persistence["instance_description"]["excerpt"]
        self.assertEqual(excerpt["serviceAccountName"], "csci599-a3-runtime")
        self.assertNotIn("serviceAccount", excerpt)
        self.assertEqual(excerpt["volumes"][0]["mountPath"], "/mnt/a3-evidence")
        self.assertEqual(persistence["bucket_iam_binding"]["role"], "roles/storage.objectUser")
        self.assertEqual(
            persistence["state_bucket"], ["csci599-a3-state-<number> (synthetic label)"]
        )
        switch = json.loads(fixture.outputs()["deployment-evidence/restart-switch.json"])
        self.assertEqual(
            switch["pause_after_window"]["object"],
            {"bucket": "csci599-a3-state-<number>", "object": "control/restart-cadence.json"},
        )

    def test_a_dry_run_writes_nothing(self) -> None:
        fixture = self.fixture()
        code, out, _ = fixture.run("--dry-run")
        self.assertEqual(code, m10.EXIT_OK)
        self.assertIn("dry run", out)
        self.assertFalse(fixture.deployment_dir.exists())
        self.assertFalse(fixture.feature_dir.exists())

    def test_a_changed_export_file_is_refused_and_nothing_is_written(self) -> None:
        fixture = self.fixture()
        path = fixture.export_dir / "logs-platform.jsonl"
        path.write_text(path.read_text(encoding="ascii") + "\n", encoding="ascii")
        code, _, err = fixture.run()
        self.assertEqual(code, m10.EXIT_REFUSED)
        self.assertIn("logs-platform.jsonl does not match its SHA-256", err)
        self.assertEqual(fixture.outputs(), {})

    def test_a_forbidden_value_in_a_copied_line_refuses_the_whole_run(self) -> None:
        def mutate(files: dict[str, list[Record]]) -> None:
            files["logs-platform"][0]["text"] = "Container called exit(0) for " + NUMBER

        fixture = self.fixture(mutate)
        code, _, err = fixture.run()
        self.assertEqual(code, m10.EXIT_REFUSED)
        self.assertIn("deployment-evidence/platform.jsonl line 1: project number", err)
        self.assertNotIn(NUMBER, err)
        self.assertEqual(fixture.outputs(), {})

    def test_an_export_without_its_reconciliation_is_refused(self) -> None:
        fixture = self.fixture()
        (fixture.evidence_dir / f"m9-window-reconciliation-{STAMP}.json").unlink()
        code, _, err = fixture.run()
        self.assertEqual(code, m10.EXIT_REFUSED)
        self.assertIn("no single reconciliation record", err)
        self.assertEqual(fixture.outputs(), {})


if __name__ == "__main__":
    unittest.main()
