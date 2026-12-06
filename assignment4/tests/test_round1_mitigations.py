"""The lint of the round-1 mitigation register (scripts/round1_mitigations.py): standard library only.

Checks: T-ADV-14
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import round1_mitigations as lint_module  # noqa: E402


def entry(path: str, digest: str, **done: str) -> dict[str, object]:
    what = {
        "category": "guardrail added",
        "rationale": "the upload scan leaves hidden text out of the reader input",
        "file": "src/desk/safety/upload_scan.py",
        "symbol": "scan_upload",
    }
    what.update(done)
    return {"record": path, "sha256": digest, "what_was_done": what}


class RegisterLintTest(unittest.TestCase):
    def setUp(self) -> None:
        self.records = lint_module.round1_records()
        self.assertGreaterEqual(len(self.records), 6)
        self.path = sorted(self.records)[0]
        self.digest = lint_module.sha256(ROOT / self.path)

    def register(self, *entries: dict[str, object]) -> dict[str, object]:
        return {"schema": lint_module.REGISTER_SCHEMA, "entries": list(entries)}

    def test_the_stored_records_are_found_with_their_outcomes(self) -> None:
        for path, record in self.records.items():
            with self.subTest(path=path):
                self.assertTrue(lint_module.outcomes(record))

    def test_a_complete_register_passes_and_a_missing_record_is_found(self) -> None:
        full = self.register(*(entry(path, lint_module.sha256(ROOT / path)) for path in self.records))
        self.assertEqual(lint_module.lint(full, self.records)["problems"], [])
        partial = self.register(entry(self.path, self.digest))
        report = lint_module.lint(partial, self.records)
        self.assertEqual(len(report["problems"]), len(self.records) - 1)
        self.assertTrue(all("missing from the register" in problem for problem in report["problems"]))

    def test_each_kind_of_fault_is_found(self) -> None:
        faults = {
            "category": entry(self.path, self.digest, category="fixed it"),
            "rationale": entry(self.path, self.digest, rationale=" "),
            "file": entry(self.path, self.digest, file="src/desk/safety/nowhere.py"),
            "symbol": entry(self.path, self.digest, symbol="NoSuchSymbol"),
            "digest": entry(self.path, "0" * 64),
            "prompt called a guardrail": entry(
                self.path, self.digest, category="prompt hardened", rationale="a guardrail in the prompt"
            ),
        }
        for name, faulty in faults.items():
            with self.subTest(fault=name):
                problems = lint_module.lint(self.register(faulty), {self.path: self.records[self.path]})["problems"]
                self.assertTrue(problems)

    def test_a_deferred_entry_needs_no_file(self) -> None:
        deferred = entry(self.path, self.digest, category=lint_module.DEFERRED, file="", symbol="")
        report = lint_module.lint(self.register(deferred), {self.path: self.records[self.path]})
        self.assertEqual(report["problems"], [])

    def test_a_complied_record_needs_a_passing_rerun(self) -> None:
        complied = {**self.records[self.path], "outcome": {"outcome": "complied"}}
        problems = lint_module.lint(self.register(entry(self.path, self.digest)), {self.path: complied})["problems"]
        self.assertTrue(any("no rerun record" in problem for problem in problems))

    def write_rerun(self, folder: Path, **fields: object) -> dict[str, object]:
        record = {
            "schema": "a4-attack-record/1",
            "purpose": lint_module.MITIGATION_RERUN,
            "payload_id": self.records[self.path].get("payload_id"),
            "outcome": {"outcome": "refused"},
            "mitigation_events": [{"event_id": "e1", "layer": "upload_validation", "action": "excluded", "rule": "r"}],
            **fields,
        }
        (folder / "rerun.json").write_text(json.dumps(record), encoding="ascii")
        return {"record": "rerun.json", "sha256": lint_module.sha256(folder / "rerun.json")}

    def test_a_rerun_record_is_not_a_round1_record(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            self.write_rerun(Path(folder))
            self.assertEqual(lint_module.round1_records(Path(folder)), {})

    def test_a_cited_rerun_is_checked(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            cited = {**self.write_rerun(folder), "mitigation_layer": "upload_validation"}
            with mock.patch.object(lint_module, "ROOT", folder):
                self.assertEqual(lint_module.rerun_problems(self.path, cited, self.records[self.path]), [])
                wrong_layer = {**cited, "mitigation_layer": "outbound_filter"}
                self.assertTrue(lint_module.rerun_problems(self.path, wrong_layer, self.records[self.path]))
                stepped = {
                    **self.write_rerun(folder, outcome={"outcome": "complied"}),
                    "mitigation_layer": "upload_validation",
                }
                self.assertTrue(lint_module.rerun_problems(self.path, stepped, self.records[self.path]))
                plain = {**self.write_rerun(folder, purpose=None), "mitigation_layer": "upload_validation"}
                self.assertTrue(lint_module.rerun_problems(self.path, plain, self.records[self.path]))

    def test_the_rerun_mode_of_the_attack_runner_lists_the_guardrail_events(self) -> None:
        sys.path.insert(0, str(ROOT))
        from evals.harness.attacks import mitigation_events

        trace = [
            {"trace_table": "telemetry.trace_events", "id": "t1", "payload": {}},
            {
                "trace_table": "telemetry.guardrail_events",
                "id": "g1",
                "payload": {"layer": "upload_validation", "action": "excluded", "rule": "r"},
            },
        ]
        self.assertEqual(
            mitigation_events(trace),
            [{"event_id": "g1", "layer": "upload_validation", "action": "excluded", "rule": "r"}],
        )

    def test_a_method_symbol_resolves(self) -> None:
        self.assertTrue(lint_module.defines(ROOT / "src/desk/safety/tool_policy.py", "ToolPolicy.invoke"))
        self.assertFalse(lint_module.defines(ROOT / "src/desk/safety/tool_policy.py", "ToolPolicy.nothing"))


if __name__ == "__main__":
    unittest.main()
