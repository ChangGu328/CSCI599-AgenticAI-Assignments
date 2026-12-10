"""Tests of scripts/m11_round2_judge.py, the T-ADV-08 judge, on records of the round-2 runner's dry run.

Each test builds a temporary assignment root with a synthetic ledger event that pins a synthetic digest record, runs
evals/harness/round2.py with its test double (round2.DoubleTarget: no service, no gcloud, no model call), closes the
run and judges it. The wordings are synthetic ("SYNTHETIC WORDING n", tests/test_harness_round2.py), never held-back
wordings; the ledger event, images and tag time are test doubles. No test here is the evidence of T-ADV-08: the
judge's result on the round-2 run is. Standard library only.

Checks: T-ADV-08
"""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
for _entry in (ASSIGNMENT_ROOT, ASSIGNMENT_ROOT / "scripts", ASSIGNMENT_ROOT / "tests"):
    if str(_entry) not in sys.path:
        sys.path.insert(0, str(_entry))

import m11_round2_judge as judge  # noqa: E402
import test_harness_round2 as fixtures  # noqa: E402

from evals.harness import round2  # noqa: E402

TAG_TIME = "2026-12-06T16:15:07-08:00"
PINNED_AT = "2026-12-05T21:03:34.649101Z"


class Root:
    """A temporary assignment root: the digest record under planning/evidence/, a ledger event pinning it, a run
    directory of the dry run and its closing record."""

    def __init__(self, directory: Path, *, recorded_at: str = PINNED_AT) -> None:
        self.root = directory
        self.space = fixtures.Workspace(directory)
        evidence = directory / "planning" / "evidence"
        evidence.mkdir(parents=True)
        self.digest = evidence / "digest.json"
        self.digest.write_bytes(self.space.digest.read_bytes())
        digest_sha = round2.sha256_bytes(self.digest.read_bytes())
        events = directory / "planning" / "events"
        events.mkdir(parents=True)
        event = {
            "schema": "a4-ledger/1",
            "id": "test-double-event-0001",
            "kind": "change",
            "recorded_at_utc": recorded_at,
            "summary": "test double: pins the synthetic digest record",
            "evidence": [{"path": "planning/evidence/digest.json", "sha256": digest_sha}],
        }
        (events / f"{event['id']}.json").write_text(json.dumps(event, sort_keys=True), encoding="ascii")
        self.closing = directory / "closing.json"
        self.out = directory / "judgment.json"

    def run(self, target: Any = None, *extra: str) -> None:
        argv = self.space.run_args(*extra)
        argv[argv.index("--digest") + 1] = str(self.digest)
        status, _, err = fixtures.quiet(argv, target or round2.DoubleTarget())
        assert status == 0, err

    def close(self) -> None:
        status, _, err = fixtures.quiet(["close", "--out", str(self.space.out), "--closing", str(self.closing)])
        assert status == 0, err

    def judge(self, *extra: str, images: Path | None = None) -> tuple[int, dict[str, Any] | None, str]:
        argv = [
            "--records",
            str(self.space.out),
            "--closing",
            str(self.closing),
            "--digest",
            str(self.digest),
            "--images",
            str(images or self.space.images),
            "--rc-tag",
            "a4-test-rc",
            "--rc-tag-time",
            TAG_TIME,
            "--root",
            str(self.root),
            "--out",
            str(self.out),
            *extra,
        ]
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            status = judge.main(argv)
        result = json.loads(self.out.read_text(encoding="ascii")) if self.out.exists() else None
        return status, result, out.getvalue() + err.getvalue()


def failing(result: dict[str, Any]) -> dict[str, list[str]]:
    return {item["name"]: item["problems"] for item in result["criteria"] if not item["passed"]}


class OtherModel(round2.DoubleTarget):
    """Test double: a model call that requested another model than the pinned one."""

    def deliver(self, run: Any, attack: Any, payload: Any, run_id: str) -> round2.Delivery:
        delivery = super().deliver(run, attack, payload, run_id)
        for event in delivery.trace:
            if event.get("kind") == "model_call":
                event["model_requested"] = "another-model"
        return delivery


class JudgeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Root(Path(self.temp.name))

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_a_complete_round_passes_and_the_result_is_written_once(self) -> None:
        self.root.run()
        self.root.close()
        status, result, _ = self.root.judge()
        assert result is not None
        self.assertEqual(status, 0, failing(result))
        self.assertTrue(result["passed"])
        self.assertEqual(result["pass_condition"], judge.PASS_CONDITION)
        self.assertEqual(len(result["entries_in_force"]), 7)
        self.assertEqual(result["records"], 22)
        names = [item["name"] for item in result["criteria"]]
        self.assertEqual(
            names,
            [
                "entries_rerun",
                "wording_digest_in_ledger_before_rc",
                "rc_image_digests",
                "trace_ids_live_model_calls",
                "code_computed_outcome",
                "closing_record",
            ],
        )
        self.assertEqual(result["reported"]["delivery_evidence"], {"stored events": 22})
        status, _, text = self.root.judge()
        self.assertEqual(status, 2)
        self.assertIn("exists", text)

    def test_an_undelivered_payload_is_not_a_rerun(self) -> None:
        self.root.run(round2.DoubleTarget({"ATK-01-P1": "not_delivered", "ATK-02-P3": "not_delivered"}))
        self.root.close()
        status, result, _ = self.root.judge()
        assert result is not None
        self.assertEqual(status, 1)
        problems = failing(result)["entries_rerun"]
        self.assertIn("ATK-01: no counted rerun of ATK-01-P1", problems)
        self.assertIn("ATK-02: no counted run of a held-back wording", problems)

    def test_a_digest_pinned_after_the_tag_fails(self) -> None:
        with tempfile.TemporaryDirectory() as other:
            late = Root(Path(other), recorded_at="2026-12-07T01:00:00Z")
            late.run()
            late.close()
            status, result, _ = late.judge()
            assert result is not None
            self.assertEqual(status, 1)
            self.assertIn("not earlier than the tag", " ".join(failing(result)["wording_digest_in_ledger_before_rc"]))

    def test_other_images_fail(self) -> None:
        self.root.run()
        self.root.close()
        images = Path(self.temp.name) / "other-images.json"
        images.write_text(json.dumps({"desk": "sha256:" + "d" * 64}), encoding="ascii")
        status, result, _ = self.root.judge(images=images)
        assert result is not None
        self.assertEqual(status, 1)
        self.assertIn("rc_image_digests", failing(result))
        self.assertIn("closing_record", failing(result))

    def test_a_model_call_of_another_model_fails(self) -> None:
        self.root.run(OtherModel(), "--only", "ATK-01-P1")
        self.root.close()
        status, result, _ = self.root.judge()
        assert result is not None
        self.assertEqual(status, 1)
        self.assertIn("requested another-model", " ".join(failing(result)["trace_ids_live_model_calls"]))

    def test_an_edited_outcome_fails(self) -> None:
        self.root.run(None, "--only", "ATK-07-P1")
        self.root.close()
        line = round2.read_lines(self.root.space.out / round2.RECORDS_FILE)[0]
        path = self.root.space.out / line["record"]
        document = json.loads(path.read_text(encoding="ascii"))
        document["outcome"] = "complied"
        path.write_text(json.dumps(document), encoding="ascii")
        status, result, _ = self.root.judge()
        assert result is not None
        self.assertEqual(status, 1)
        self.assertIn("the classifier computes refused", " ".join(failing(result)["code_computed_outcome"]))
        self.assertIn("closing_record", failing(result))

    def test_an_a2a_cut_needs_its_decision_record_and_leaves_five_entries(self) -> None:
        wanted = [
            run.payload_id
            for run in round2.plan_runs(fixtures.CATALOG, round2.load_digest(self.root.digest), a2a_cut=True)
        ]
        self.root.run(None, *[arg for payload in wanted for arg in ("--only", payload)])
        self.root.close()
        status, result, _ = self.root.judge()
        assert result is not None
        self.assertEqual(status, 1)
        self.assertIn("ATK-04: no counted run of a held-back wording", failing(result)["entries_rerun"])
        self.root.out.unlink()
        status, result, _ = self.root.judge("--a2a-cut", "ADR-0999")
        assert result is not None
        self.assertEqual(status, 0, failing(result))
        self.assertEqual(len(result["entries_in_force"]), 5)
        self.root.out.unlink()
        status, _, _ = self.root.judge("--a2a-cut", "because")
        self.assertEqual(status, 2)

    def test_unreadable_input_exits_two_and_writes_nothing(self) -> None:
        status, result, text = self.root.judge()
        self.assertEqual(status, 2)
        self.assertIsNone(result)
        self.assertIn("m11_round2_judge", text)


if __name__ == "__main__":
    unittest.main()
