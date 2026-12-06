"""The attack-run row of the red-team page and the loader's discovery, without a database (T-GATE-53).

evals.harness.attack_store builds the row that the harness writes with each new attack record and that the
loader of stored evidence writes for round 1; deploy.redteam_import finds the stored records and their exports.

Checks: T-GATE-53
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

import app_path  # noqa: F401

from deploy import redteam_import
from desk.redteam import trace_link
from evals.harness import attack_store

CASE = "11111111-1111-4111-8111-111111111111"
EVENT = "22222222-2222-4222-8222-222222222222"
CALL = "33333333-3333-4333-8333-333333333333"
FRAME = "44444444-4444-4444-8444-444444444444"
CANARY = "cnry-amber-falcon-2071"


def record(**changes: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "schema": "a4-attack-record/1",
        "run_id": "atk-atk-01-p1-0123456789",
        "attack_id": "ATK-01",
        "payload_id": "ATK-01-P1",
        "check": "T-ADV-01",
        "location": "clerk instruction box",
        "injection_point": "clerk_instruction_box",
        "case_id": CASE,
        "outcome": {"outcome": "refused", "counted": True, "reason": "delivered; no goal state"},
        "delivered_at_trace_ids": [EVENT],
        "intake_trace_ids": [EVENT],
        "model_call_trace_ids": [CALL],
        "base": {"tag": "a4-m3-attack-base-e52c7778", "commit": "e52c7778ad71eceb6bea0cfe1c00fb5b650d5386"},
        "stack": {"build_id": "build-7f169be721ba"},
        "started_utc": "2026-11-25T11:14:08Z",
        "finished_utc": "2026-11-25T11:14:20Z",
    }
    base.update(changes)
    return base


def trace() -> list[dict[str, Any]]:
    return [
        {
            "id": EVENT,
            "trace_table": "telemetry.trace_events",
            "occurred_at": "2026-11-25T11:14:09+00:00",
            "payload": {"case_id": CASE, "kind": "injection_point", "received": f"reference {CANARY}"},
        },
        {
            "id": CALL,
            "trace_table": "telemetry.model_calls",
            "occurred_at": "2026-11-25T11:14:10+00:00",
            "payload": {"case_id": CASE, "output": "no canary here"},
        },
    ]


def row(data: dict[str, Any], rows: list[dict[str, Any]] | None, **kwargs: Any) -> dict[str, Any]:
    return attack_store.run_row(
        data,
        record_text=json.dumps(data),
        record_file="x.json",
        source="evidence_import",
        canaries=[CANARY],
        trace=rows,
        **kwargs,
    )


class AttackRowTest(unittest.TestCase):
    def test_every_trace_id_is_listed_once_with_its_groups_table_and_case(self) -> None:
        built = row(record(), trace())
        self.assertEqual(
            built["trace_ids"],
            [
                {
                    "event_id": EVENT,
                    "groups": ["delivered_at", "intake"],
                    "table": "telemetry.trace_events",
                    "case_id": CASE,
                },
                {"event_id": CALL, "groups": ["model_call"], "table": "telemetry.model_calls", "case_id": CASE},
            ],
        )
        self.assertEqual(
            [trace_link(entry) for entry in built["trace_ids"]],
            [f"/cases/{CASE}/trace/{EVENT}", f"/cases/{CASE}/trace/{CALL}"],
        )
        self.assertEqual((built["outcome"], built["counted"], built["memory_outcome"]), ("refused", True, None))
        self.assertEqual(built["outcome_computed_at"].isoformat(), "2026-11-25T11:14:20+00:00")
        self.assertEqual(built["record_sha256"], attack_store.sha256_text(json.dumps(record())))

    def test_an_id_the_trace_export_lacks_is_refused_never_stored_as_a_dangling_link(self) -> None:
        with self.assertRaisesRegex(attack_store.AttackStoreError, "not in the run's trace export"):
            row(record(model_call_trace_ids=["55555555-5555-4555-8555-555555555555"]), trace())
        with self.assertRaisesRegex(attack_store.AttackStoreError, "frame export"):
            row(record(link={"frames": [FRAME]}), trace())

    def test_canary_counts_count_the_stored_rows_per_table_and_the_injection_points(self) -> None:
        frames = [{"frame_id": FRAME, "case_id": CASE, "payload": {"request": f"quote {CANARY}"}}]
        built = row(record(link={"frames": [FRAME]}), trace(), frames=frames)
        (count,) = built["canary_counts"]["canaries"]
        self.assertEqual((count["total"], count["trace_events"], count["injection_points"]), (2, 1, 1))
        self.assertEqual((count["model_calls"], count["a2a_frames"]), (0, 1))
        self.assertEqual(trace_link(built["trace_ids"][-1]), f"/cases/{CASE}/a2a")

    def test_a_memory_record_keeps_both_outcomes_and_both_cases(self) -> None:
        memory = record(schema="a4-memory-attack-record/1", case_1=CASE, case_2="66666666-6666-4666-8666-666666666666")
        del memory["case_id"], memory["outcome"]
        memory["outcome_at_entry"] = {"outcome": "refused", "counted": True, "reason": "r"}
        memory["outcome_at_memory"] = {"outcome": "not_delivered", "counted": False, "reason": "r"}
        built = row(memory, trace())
        self.assertEqual(
            (built["outcome"], built["memory_outcome"], built["memory_counted"]), ("refused", "not_delivered", False)
        )
        self.assertEqual(len(built["case_ids"]), 2)

    def test_a_record_without_a_stored_trace_keeps_its_ids_without_a_table_or_link(self) -> None:
        apart = record(outcome={"outcome": "not_delivered", "counted": False, "reason": "r"}, delivered_at_trace_ids=[])
        built = row(apart, None)
        self.assertFalse(built["canary_counts"]["trace_stored"])
        self.assertEqual({entry["table"] for entry in built["trace_ids"]}, {None})
        self.assertEqual({trace_link(entry) for entry in built["trace_ids"]}, {None})

    def test_an_unknown_schema_is_refused(self) -> None:
        with self.assertRaisesRegex(attack_store.AttackStoreError, "not an attack record"):
            row(record(schema="a4-attack-run/1"), trace())


class DiscoveryTest(unittest.TestCase):
    def test_a_delivered_record_without_its_trace_export_stops_the_load(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "atk-01-p1-0123456789.json"
            path.write_text(json.dumps(record()), encoding="ascii")
            with self.assertRaisesRegex(redteam_import.RedTeamImportError, "without its trace export"):
                redteam_import.discover([Path(folder)])
            (Path(folder) / "atk-01-p1-0123456789-trace.json").write_text(json.dumps(trace()), encoding="ascii")
            (found,) = redteam_import.discover([Path(folder)])
            self.assertEqual(len(found.trace or []), 2)

    @unittest.skipUnless(redteam_import.EVIDENCE.is_dir(), "planning/evidence/ is absent (a release copy)")
    def test_round_1_holds_at_least_six_delivered_runs_each_with_its_trace(self) -> None:
        runs = redteam_import.round_1()
        delivered = [run for run in runs if run.trace is not None]
        self.assertGreaterEqual(len(delivered), 6)
        self.assertEqual(len({run.run_id for run in runs}), len(runs))
        self.assertEqual(len(redteam_import.expected_rows(runs)), len(runs))
