"""Tests of evals/harness/campaign.py: the campaign manifest, the closing record and the refusals R-1 to R-5.

T-GATE-55 needs a passing harness test that refuses an unrecorded sealed-set run; the test-set specification
(Section 13.7) asks for a test of each refusal. These tests prove each refusal on a synthetic manifest, check the
manifest and closing-record schemas rule by rule, and show that the harness reads no manifest under planning/. Every
id here is synthetic (syn-NNNN units, made-up digests and events): no test names a sealed task, reads the sealed set
or starts a run. The refusal hook in the runner lands after M9 merges; these tests cover the policy it calls.
Standard library only.

Checks: T-GATE-55, T-EVAL-02, T-GATE-56
"""

from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
if str(ASSIGNMENT_ROOT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT_ROOT))

from evals.harness import campaign  # noqa: E402
from evals.harness.campaign import CampaignError, CampaignRefusalError, RunGuard, RunRequest  # noqa: E402

DESK = ("desk", "sha256:" + "a1" * 32)
GATE = ("gate", "sha256:" + "b2" * 32)
VENDOR = ("counterparty", "sha256:" + "c3" * 32)
DESK_EVAL = ("desk-eval", "sha256:" + "d4" * 32)
PRODUCTION = [DESK, GATE, VENDOR]
TEST_ONLY = [DESK_EVAL, GATE, VENDOR]
UNITS = [f"syn-{index:04d}" for index in range(1, 7)]
SEQUENCES = ["syn-seq-01", "syn-seq-02"]


def images(pairs: list[tuple[str, str]]) -> list[dict[str, str]]:
    return [{"service": service, "digest": digest} for service, digest in pairs]


def configuration(config_id: str, units: list[str], passes: int = 3, **changes: Any) -> dict[str, Any]:
    full = config_id in ("FULL-T", "FULL-S")
    item: dict[str, Any] = {
        "id": config_id,
        "unit": "sequence" if config_id in ("FULL-S", "ABL-MEM") else "task",
        "unit_ids": list(units),
        "passes": passes,
        "wiring": "production" if full else f"test-only:{config_id.lower()}",
        "topology": "deployed",
        "images": images(PRODUCTION if full else TEST_ONLY),
        "concurrency": [1] * passes if full else [4] * passes,
    }
    item.update(changes)
    return item


def manifest_document(kind: str = "campaign") -> dict[str, Any]:
    passes = campaign.PASSES[kind]
    document: dict[str, Any] = {
        "schema": campaign.MANIFEST_SCHEMA,
        "kind": kind,
        "campaign_id": "syn-campaign-1" if kind == "campaign" else "syn-rerun-1",
        "set_label": "sealed" if kind == "campaign" else "syn-rerun-set-1",
        "release_candidate": {"commit": "e5" * 20, "tag": "syn-rc-1", "images": images([*PRODUCTION, DESK_EVAL])},
        "models": {"primary": "synthetic-primary-model", "fallback": "synthetic-fallback-model"},
        "seal": {"event": "20261205T000000000000Z-change-0123456789", "set_sha256": "f6" * 32},
        "analysis_plan": {"decision": "ADR 0999", "event": "20261205T000001000000Z-decision-abcdef0123"},
        "configurations": [
            configuration("FULL-T", UNITS, passes),
            configuration("FULL-S", SEQUENCES, passes),
            configuration("BASE", UNITS, passes, topology="compose"),
            configuration("ABL-PLAN", UNITS[:3], passes),
        ],
        "batch_plan_sha256": "07" * 32,
        "order_sha256": "18" * 32,
        "harness_commit": "29" * 20,
        "controller_rule": "syn-rule-1",
    }
    if kind == "rerun":
        document["rerun"] = {"decision": "ADR 0998", "seed": "syn-seed-1", "size": 120}
    return document


def encoded(document: dict[str, Any]) -> bytes:
    return json.dumps(document, indent=2, sort_keys=True).encode("ascii")


def request(config: str = "FULL-T", pass_number: int = 1, unit: str = "syn-0001", **changes: Any) -> RunRequest:
    values: dict[str, Any] = {
        "configuration": config,
        "pass_number": pass_number,
        "unit_id": unit,
        "set_label": "sealed",
        "images": frozenset(PRODUCTION if config in ("FULL-T", "FULL-S") else TEST_ONLY),
        "wiring": "production" if config in ("FULL-T", "FULL-S") else f"test-only:{config.lower()}",
    }
    values.update(changes)
    return RunRequest(**values)


class ManifestTests(unittest.TestCase):
    def test_sound_manifests_parse(self) -> None:
        for kind in campaign.KINDS:
            with self.subTest(kind):
                data = encoded(manifest_document(kind))
                parsed = campaign.parse_manifest(data)
                self.assertEqual(parsed.kind, kind)
                self.assertEqual(set(parsed.configurations), {"FULL-T", "FULL-S", "BASE", "ABL-PLAN"})
                self.assertEqual(parsed.configurations["FULL-T"].passes, campaign.PASSES[kind])
                self.assertEqual(len(parsed.sha256), 64)

    def test_each_manifest_rule_is_enforced(self) -> None:
        def broken(change: Any, kind: str = "campaign") -> dict[str, Any]:
            document = manifest_document(kind)
            change(document)
            return document

        def set_config(index: int, name: str, value: Any) -> Any:
            return lambda document: document["configurations"][index].__setitem__(name, value)

        cases: dict[str, dict[str, Any]] = {
            "schema is not": broken(lambda d: d.__setitem__("schema", "other/1")),
            "kind is not": broken(lambda d: d.__setitem__("kind", "trial")),
            "a campaign runs the sealed set": broken(lambda d: d.__setitem__("set_label", "dev")),
            "never the sealed set": broken(lambda d: d.__setitem__("set_label", "sealed"), "rerun"),
            "its commit and its tag": broken(lambda d: d["release_candidate"].__setitem__("commit", "abc")),
            "has no sha256 digest": broken(lambda d: d["release_candidate"]["images"][0].__setitem__("digest", "x")),
            "primary and fallback": broken(lambda d: d["models"].__setitem__("fallback", "")),
            "seal event id": broken(lambda d: d["seal"].__setitem__("set_sha256", "00")),
            "decision record (ADR NNNN)": broken(lambda d: d["analysis_plan"].__setitem__("decision", "0999")),
            "batch_plan_sha256 is not": broken(lambda d: d.__setitem__("batch_plan_sha256", "")),
            "harness_commit is not": broken(lambda d: d.__setitem__("harness_commit", "main")),
            "controller's rule": broken(lambda d: d.__setitem__("controller_rule", "")),
            "fresh seed and the stated size": broken(lambda d: d["rerun"].__setitem__("size", 0), "rerun"),
            "only a rerun manifest": broken(lambda d: d.__setitem__("rerun", {"decision": "ADR 0998"})),
            "configurations is not": broken(lambda d: d.__setitem__("configurations", [])),
            "its id is not FULL-T": broken(set_config(0, "id", "FULL-X")),
            "unit is not one of": broken(set_config(0, "unit", "case")),
            "unit_ids is not": broken(set_config(0, "unit_ids", [])),
            "listed twice": broken(set_config(0, "unit_ids", ["syn-0001", "syn-0001"])),
            "plain identifier": broken(set_config(0, "unit_ids", ["syn 0001"])),
            "gives each configuration 3 passes": broken(set_config(0, "passes", 4)),
            "production wiring": broken(set_config(0, "wiring", "test-only:full")),
            "test-only wiring label": broken(set_config(2, "wiring", "production")),
            "topology is deployed": broken(set_config(0, "topology", "compose")),
            "not one of the release candidate's images": broken(
                set_config(2, "images", images([("desk-eval", "sha256:" + "99" * 32), GATE]))
            ),
            "one value of at least 1 per pass": broken(set_config(2, "concurrency", [4, 4])),
            "the latency pass": broken(set_config(0, "concurrency", [2, 1, 1])),
            "share an id": broken(lambda d: d["configurations"].append(copy.deepcopy(d["configurations"][0]))),
        }
        for fragment, document in cases.items():
            with self.subTest(fragment):
                problems = campaign.manifest_problems(document)
                self.assertTrue(any(fragment in problem for problem in problems), problems)
                with self.assertRaises(CampaignError):
                    campaign.parse_manifest(encoded(document))

    def test_unreadable_manifests_and_planning_paths_are_refused(self) -> None:
        for data in (b"\xff", b"[]", b"{"):
            with self.subTest(data), self.assertRaises(CampaignError):
                campaign.parse_manifest(data)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "planning").mkdir()
            inside = root / "planning" / "campaign.json"
            inside.write_bytes(encoded(manifest_document()))
            with self.assertRaises(CampaignError) as raised:
                campaign.load_manifest(inside)
            self.assertIn("nothing under planning/", str(raised.exception))
            tree = root / "evals" / "manifests"
            tree.mkdir(parents=True)
            outside = tree / "campaign.json"
            outside.write_bytes(encoded(manifest_document()))
            self.assertEqual(campaign.load_manifest(outside).campaign_id, "syn-campaign-1")
            with self.assertRaises(CampaignError):
                campaign.load_manifest(tree / "missing.json")


class RefusalTests(unittest.TestCase):
    """Each refusal of specification 13.7 is proved on its own, and an admissible run passes."""

    manifest = campaign.parse_manifest(encoded(manifest_document()))
    rerun = campaign.parse_manifest(encoded(manifest_document("rerun")))

    def rules(self, run: RunRequest, manifest: campaign.Manifest | None = None, **options: Any) -> list[str]:
        existing = options.get("existing", set())
        closed = options.get("closed", False)
        return [refusal.rule for refusal in campaign.refusals(run, manifest, existing, closed)]

    def test_an_admissible_run_is_not_refused(self) -> None:
        self.assertEqual(self.rules(request(), self.manifest), [])
        self.assertEqual(self.rules(request("FULL-S", 2, "syn-seq-01", session=2), self.manifest), [])
        self.assertEqual(self.rules(request("BASE", 3, "syn-0006"), self.manifest), [])
        self.assertEqual(self.rules(request(set_label="dev", unit="dev-001"), None), [])

    def test_r1_refuses_sealed_units_the_manifest_does_not_name(self) -> None:
        self.assertEqual(self.rules(request(), None), ["R-1"])
        self.assertEqual(self.rules(request(unit="syn-9999"), self.manifest), ["R-1"])
        self.assertEqual(self.rules(request("ABL-PLAN", 1, "syn-0004"), self.manifest), ["R-1"])
        self.assertEqual(self.rules(request("ABL-RAG", 1, "syn-0001"), self.manifest), ["R-1"])
        rerun_unit = request(set_label="syn-rerun-set-1", pass_number=1, unit="syn-9999")
        self.assertEqual(self.rules(rerun_unit, self.rerun), ["R-1"])

    def test_r2_refuses_a_second_run_of_a_key(self) -> None:
        run = request("FULL-S", 1, "syn-seq-01", session=1)
        self.assertEqual(self.rules(run, self.manifest, existing={run.key}), ["R-2"])
        other_session = request("FULL-S", 1, "syn-seq-01", session=2)
        self.assertEqual(self.rules(other_session, self.manifest, existing={run.key}), [])

    def test_r3_refuses_a_build_that_differs_from_the_manifest(self) -> None:
        wrong_image = request(images=frozenset([("desk", "sha256:" + "00" * 32), GATE, VENDOR]))
        self.assertEqual(self.rules(wrong_image, self.manifest), ["R-3"])
        wrong_wiring = request("BASE", 1, "syn-0001", wiring="test-only:abl-plan")
        self.assertEqual(self.rules(wrong_wiring, self.manifest), ["R-3"])

    def test_r4_refuses_a_pass_beyond_the_manifest(self) -> None:
        self.assertEqual(self.rules(request(pass_number=4), self.manifest), ["R-4"])
        self.assertEqual(self.rules(request(pass_number=0), self.manifest), ["R-4"])
        second_rerun_pass = request(set_label="syn-rerun-set-1", pass_number=2)
        self.assertEqual(self.rules(second_rerun_pass, self.rerun), ["R-4"])

    def test_r5_refuses_sealed_units_once_the_closing_record_exists(self) -> None:
        self.assertEqual(self.rules(request(), self.manifest, closed=True), ["R-5"])
        rerun_unit = request(set_label="syn-rerun-set-1", pass_number=1)
        self.assertEqual(self.rules(rerun_unit, self.rerun, closed=True), [])

    def test_the_guard_raises_the_first_refusal_and_remembers_admitted_runs(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            closing = Path(directory) / "closing.json"
            guard = RunGuard(self.manifest, closing)
            guard.admit(request())
            with self.assertRaises(CampaignRefusalError) as raised:
                guard.admit(request())
            self.assertEqual(raised.exception.rule, "R-2")
            closing.write_text("{}", encoding="ascii")
            with self.assertRaises(CampaignRefusalError) as raised:
                guard.admit(request(unit="syn-0002"))
            self.assertEqual(raised.exception.rule, "R-5")
        with self.assertRaises(CampaignRefusalError) as raised:
            RunGuard(None).admit(request())
        self.assertEqual(raised.exception.rule, "R-1")
        self.assertIn("R-1:", str(raised.exception))


class ClosingRecordTests(unittest.TestCase):
    def test_a_closing_record_lists_runs_and_result_digests(self) -> None:
        manifest = campaign.parse_manifest(encoded(manifest_document()))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = root / "results" / "pass-1.json"
            result.parent.mkdir()
            result.write_text("{}", encoding="ascii")
            files = campaign.file_digests([result], root)
            self.assertEqual(files[0]["path"], "results/pass-1.json")
            runs = [
                {"run_id": "syn-run-2", "configuration": "BASE"},
                {"run_id": "syn-run-1", "configuration": "FULL-T"},
            ]
            record = campaign.closing_record(manifest, runs, files)
        self.assertEqual(record["manifest_sha256"], manifest.sha256)
        self.assertEqual([run["run_id"] for run in record["runs"]], ["syn-run-1", "syn-run-2"])  # type: ignore[attr-defined]
        self.assertNotIn("result", record)
        self.assertEqual(campaign.closing_problems(record, manifest), [])

    def test_closing_record_rules(self) -> None:
        manifest = campaign.parse_manifest(encoded(manifest_document()))
        rerun = campaign.parse_manifest(encoded(manifest_document("rerun")))
        files = [{"path": "results/pass-1.json", "sha256": "3a" * 32}]
        runs = [{"run_id": "syn-run-1", "configuration": "FULL-T"}]
        with self.assertRaises(CampaignError) as raised:
            campaign.closing_record(rerun, runs, files)
        self.assertIn("states its result", str(raised.exception))
        stated = campaign.closing_record(rerun, runs, files, {"FULL-T": {"successes": 1, "n": 1}})
        self.assertIn("result", stated)
        base = campaign.closing_record(manifest, runs, files)
        cases: dict[str, dict[str, Any]] = {
            "schema is not": {**base, "schema": "other/1"},
            "another manifest": {**base, "manifest_sha256": "0" * 64},
            "lists no run": {**base, "runs": []},
            "has no run id": {**base, "runs": [{"configuration": "FULL-T"}]},
            "a configuration the manifest": {**base, "runs": [{"run_id": "syn-run-1", "configuration": "ABL-X"}]},
            "listed twice": {**base, "runs": runs + runs},
            "no result file": {**base, "result_files": []},
            "path or SHA-256": {**base, "result_files": [{"path": "x", "sha256": "short"}]},
        }
        for fragment, record in cases.items():
            with self.subTest(fragment):
                problems = campaign.closing_problems(record, manifest)
                self.assertTrue(any(fragment in problem for problem in problems), problems)


if __name__ == "__main__":
    unittest.main()
