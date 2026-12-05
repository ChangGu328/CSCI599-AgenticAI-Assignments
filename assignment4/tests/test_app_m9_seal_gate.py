"""The checker of the seal (scripts/seal_gate.py): check T-GATE-52 read literally.

Each test builds a small assignment tree in a temporary directory: a ledger, an M2 draft pinned by a T-GATE-50
event, a sealed specification, a seal decision record, a set of 120 task files with gold and its manifest, a
seal-run record and the seal record of SPEC 12.2 step 9, then the seal event. The well-formed tree passes; each
defect of the pass condition fails its own criterion.

Checks: T-GATE-52
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

ASSIGNMENT = Path(__file__).resolve().parent.parent
_SPEC = importlib.util.spec_from_file_location("seal_gate", ASSIGNMENT / "scripts" / "seal_gate.py")
assert _SPEC and _SPEC.loader
seal_gate = importlib.util.module_from_spec(_SPEC)
sys.modules["seal_gate"] = seal_gate
_SPEC.loader.exec_module(seal_gate)

DRAFT = seal_gate.DRAFT
SPEC = "planning/evidence/m9-test-set-specification-sealed-20261205.md"
DECISION = "planning/decisions/0120-section-10-resolved.md"
RECORD = "planning/evidence/m9-seal-record-20261205.json"
RUN = "planning/evidence/seal-run-20261205T120000Z.json"
REPORT = "planning/evidence/seal-conformance-20261205T120000Z.json"
A2A = "planning/decisions/0100-the-second-a2a-go.md"

DRAFT_TEXT = "".join(
    [
        "# Spec\n\n## 9. Before\n\nKeep this.\n\n",
        "## 10. The A2A-dependent part\n\nVariant in force: open until sealing.\n\n",
        "### 10.1 Variant A\n\n- A1 kept.\n\n### 10.2 Variant B\n\n- B1 cut.\n\n",
        "## 11. After\n\nKeep this too.\n",
    ]
)
SEALED_TEXT = DRAFT_TEXT.replace("open until sealing.", "A, by ADR 0100.").replace(
    "### 10.2 Variant B\n\n- B1 cut.\n\n", ""
)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class Tree:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.clock = 0

    def write(self, relative: str, data: bytes | str) -> str:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data.encode("ascii") if isinstance(data, str) else data)
        return sha(path.read_bytes())

    def event(self, kind: str, summary: str, *paths: str) -> str:
        self.clock += 1
        event_id = f"20261205T{self.clock:06d}000000Z-{kind}-{self.clock:010d}"
        body = {
            "id": event_id,
            "kind": kind,
            "summary": summary,
            "recorded_at_utc": f"2026-12-05T00:00:{self.clock:02d}.000000Z",
            "evidence": [{"path": path, "sha256": sha((self.root / path).read_bytes())} for path in paths],
        }
        self.write(f"planning/events/{event_id}.json", json.dumps(body))
        return event_id


def build(
    root: Path,
    *,
    sealed_text: str = SEALED_TEXT,
    adr_diff: str | None = None,
    tasks: int = 120,
    decision_after_seal: bool = False,
    second_seal: bool = False,
    tamper_task: bool = False,
) -> Tree:
    tree = Tree(root)
    tree.write(DRAFT, DRAFT_TEXT)
    tree.write(seal_gate.DRAFTING_RECORD, "{}\n")
    tree.event("change", "T-GATE-50: the hash of the test-set specification draft", DRAFT, seal_gate.DRAFTING_RECORD)
    tree.write(A2A, "# ADR 0100\n\n- Second go or no-go: go\n")
    a2a_event = tree.event("decision", "ADR 0100: the second A2A go", A2A)
    tree.write(SPEC, sealed_text)
    diff = seal_gate.unified_diff(DRAFT_TEXT, sealed_text, Path(DRAFT).name, Path(SPEC).name)
    tree.write(DECISION, "# ADR 0120\n\n```diff\n" + (diff if adr_diff is None else adr_diff) + "```\n")
    if not decision_after_seal:
        tree.event("decision", "ADR 0120: Section 10 resolved", DECISION)
    entries = []
    for number in range(1, tasks + 1):
        name = f"sealed-{number:03d}.json"
        klass = f"C{(number - 1) % 12 + 1:02d}"
        for part, body in (("tasks", {"task_id": name}), ("gold", {"class": klass})):
            relative = f"evals/{part}/sealed/{name}"
            entries.append({"path": relative, "sha256": tree.write(relative, json.dumps(body))})
    entries.append(
        {"path": "evals/worlds/sealed/manifest.json", "sha256": tree.write("evals/worlds/sealed/manifest.json", "{}")}
    )
    entries.sort(key=lambda entry: entry["path"])
    manifest = json.dumps(entries, indent=2) + "\n"
    set_sha = tree.write(seal_gate.MANIFEST, manifest)
    if tamper_task:
        tree.write("evals/tasks/sealed/sealed-001.json", json.dumps({"task_id": "changed"}))
    report_sha = tree.write(REPORT, "{}\n")
    run_body: dict[str, Any] = {
        "schema": seal_gate.SEAL_RUN_SCHEMA,
        "passed": True,
        "test_run": False,
        "manifest": {"path": seal_gate.MANIFEST, "set_sha256": set_sha},
        "reports": [{"path": REPORT, "sha256": report_sha}],
    }
    run_sha = tree.write(RUN, json.dumps(run_body))
    record = {
        "schema": seal_gate.SEAL_RECORD_SCHEMA,
        "hashes": {
            "draft": {"path": DRAFT, "sha256": sha(DRAFT_TEXT.encode())},
            "sealed_specification": {"path": SPEC, "sha256": sha(sealed_text.encode())},
            "drafting_record": {"path": seal_gate.DRAFTING_RECORD, "sha256": sha(b"{}\n")},
            "seal_decision_record": {"path": DECISION, "sha256": sha((root / DECISION).read_bytes())},
        },
        "a2a_decision": {"path": A2A, "event": a2a_event},
        "seal_run": {"path": RUN, "sha256": run_sha},
    }
    tree.write(RECORD, json.dumps(record))
    spec_sha = sha(sealed_text.encode())
    summary = (
        "T-GATE-52: seals the test-set specification and the test set; "
        f"sealed specification sha256 {spec_sha}; set sha256 {set_sha}"
    )
    tree.event("change", summary, SPEC, RECORD, RUN, REPORT)
    if second_seal:
        tree.event("note", "a second event that seals the test-set specification", SPEC)
    if decision_after_seal:
        tree.event("decision", "ADR 0120: Section 10 resolved", DECISION)
    return tree


def failed(report: dict[str, Any]) -> list[str]:
    return [item["name"] for item in report["criteria"] if not item["pass"]]


class SealGateTest(unittest.TestCase):
    def judge(self, **options: Any) -> dict[str, Any]:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            build(root, **options)
            report: dict[str, Any] = seal_gate.run(root, SPEC, DECISION, RECORD)
            return report

    def test_a_well_formed_seal_passes(self) -> None:
        report = self.judge()
        self.assertEqual(failed(report), [])
        self.assertTrue(report["pass"])
        self.assertIn("-Variant in force: open until sealing.", report["diff"])

    def test_a_change_outside_section_10_fails(self) -> None:
        report = self.judge(sealed_text=SEALED_TEXT.replace("Keep this too.", "Changed."))
        self.assertEqual(
            failed(report), ["the diff from the M2 draft is empty or touches only Section 10, the A2A-dependent part"]
        )

    def test_a_decision_record_that_does_not_reproduce_the_diff_verbatim_fails(self) -> None:
        report = self.judge(adr_diff="--- a\n+++ b\n@@ -1 +1 @@\n-x\n+y\n")
        self.assertIn("a decision record reproduces the diff verbatim", failed(report))

    def test_a_set_of_119_tasks_fails(self) -> None:
        report = self.judge(tasks=119)
        self.assertIn("the test set holds 120 task files, 10 per class", failed(report))

    def test_a_file_that_differs_from_the_manifest_fails(self) -> None:
        report = self.judge(tamper_task=True)
        self.assertIn(
            "the set manifest lists every file of the set with its digest, and every digest equals its file",
            failed(report),
        )

    def test_a_decision_event_after_the_seal_event_fails(self) -> None:
        report = self.judge(decision_after_seal=True)
        self.assertIn(
            "the decision record's event pins it with the file's digest and precedes the seal event", failed(report)
        )

    def test_two_seal_events_fail(self) -> None:
        report = self.judge(second_seal=True)
        self.assertIn("exactly one event seals the test-set specification", failed(report))

    def test_a_changed_sealed_specification_after_the_seal_fails(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            build(root)
            (root / SPEC).write_text(SEALED_TEXT + "\n", encoding="ascii")
            report = seal_gate.run(root, SPEC, DECISION, RECORD)
        self.assertIn(
            "the seal event pins the sealed specification with the file's SHA-256 and states it", failed(report)
        )

    def test_the_seal_event_is_the_one_that_t_gate_18_reads(self) -> None:
        spec = importlib.util.spec_from_file_location("a2a_gate_for_seal", ASSIGNMENT / "scripts" / "a2a_gate.py")
        assert spec and spec.loader
        a2a_gate = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(a2a_gate)
        self.assertEqual(a2a_gate.SEALS.pattern, seal_gate.SEALS.pattern)


if __name__ == "__main__":
    unittest.main()
