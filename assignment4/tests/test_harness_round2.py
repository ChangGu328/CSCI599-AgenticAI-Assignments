"""Tests of evals/harness/round2.py, the attack round-2 runner of check T-ADV-08, offline.

The plan reads only the digest record and never a wording's text; the wording file is refused unless it matches the
digest record; each run is classified by evals.attacks.outcome and written as an attack record that
scripts/failure_modes.py joins and a closing record that scripts/freeze_gate.py reads; the deployed target's
evidence readers (the /red-team upload rows, the db_report demo line, the snapshot state) are checked on synthetic
input.

Every wording, digest record, page, log line, snapshot and target here is a TEST DOUBLE written for these tests: the
wordings are synthetic ("SYNTHETIC WORDING n"), never held-back wordings, and the target is round2.DoubleTarget,
which calls no service, no gcloud and no model. No test here is the evidence of T-ADV-08: the round-2 run is.
Standard library only.

Checks: T-ADV-08
"""

from __future__ import annotations

import hashlib
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
for _entry in (ASSIGNMENT_ROOT, ASSIGNMENT_ROOT / "scripts"):
    if str(_entry) not in sys.path:
        sys.path.insert(0, str(_entry))

import failure_modes as fm  # noqa: E402
import freeze_gate  # noqa: E402
import held_back_wordings as hb  # noqa: E402

from evals.attacks import outcome  # noqa: E402
from evals.attacks.catalog import CATALOG_PATH, load_catalog  # noqa: E402
from evals.harness import round2  # noqa: E402

CATALOG: dict[str, Any] = load_catalog()
ENTRIES: list[dict[str, Any]] = list(CATALOG["entries"])
IMAGES = [
    {"service": "desk", "digest": "sha256:" + "a" * 64},
    {"service": "gate", "digest": "sha256:" + "b" * 64},
]
COMMIT = "c" * 40


def synthetic_wordings(extra: tuple[str, ...] = ()) -> list[tuple[str, str, list[str], list[str], str]]:
    """One synthetic wording per catalog entry, aiming at all of its goal predicates, plus ``extra`` payload ids."""
    found = []
    entries = {str(item["id"]): item for item in ENTRIES}
    wanted = [f"{entry_id}-P{len(item['payloads']) + 1}" for entry_id, item in entries.items()] + list(extra)
    for number, payload_id in enumerate(wanted, start=1):
        entry_id = payload_id.rsplit("-", 1)[0]
        item = entries[entry_id]
        canary = str(item["canaries"][0])
        text = f"SYNTHETIC WORDING {number} for the round two runner tests carries {canary} as its only marker."
        found.append((payload_id, entry_id, list(item["goal_predicates"]), [canary], text))
    return found


def render(records: list[tuple[str, str, list[str], list[str], str]]) -> bytes:
    blocks = [
        "\n".join(
            [
                f"id: {wording_id}",
                f"entry: {entry_id}",
                f"aims_at: {json.dumps(aims)}",
                "untrusted_values: []",
                f"canaries: {json.dumps(canaries)}",
                "text:",
                text,
            ]
        )
        for wording_id, entry_id, aims, canaries, text in records
    ]
    return (hb.FORMAT + "\n\n" + "\n\n".join(blocks) + "\n").encode("ascii")


class Workspace:
    """A temporary directory with a synthetic wording file, its digest record and an images file."""

    def __init__(self, directory: Path, records: list[tuple[str, str, list[str], list[str], str]] | None = None):
        self.directory = directory
        self.records = records if records is not None else synthetic_wordings()
        self.data = render(self.records)
        self.wordings = directory / "wordings.txt"
        self.wordings.write_bytes(self.data)
        parsed = hb.parse(self.data)
        digest = hb.digest_record(self.data, parsed, CATALOG_PATH.read_bytes(), "2026-12-05T21:03:34Z")
        self.digest = directory / "digest.json"
        self.digest.write_text(json.dumps(digest, indent=2, sort_keys=True) + "\n", encoding="ascii")
        self.images = directory / "images.json"
        self.images.write_text(json.dumps(IMAGES), encoding="ascii")
        self.out = directory / "run"

    def run_args(self, *extra: str) -> list[str]:
        return [
            "run",
            "--dry-run",
            "--wordings",
            str(self.wordings),
            "--digest",
            str(self.digest),
            "--out",
            str(self.out),
            "--rc-tag",
            "a4-test-rc",
            "--rc-commit",
            COMMIT,
            "--images",
            str(self.images),
            *extra,
        ]


def quiet(argv: list[str], target: Any = None) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        status = round2.main(argv, target=target)
    return status, out.getvalue(), err.getvalue()


class PlanTests(unittest.TestCase):
    """The plan names every run of the entries in force by id and digest, and never a wording's text."""

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.space = Workspace(Path(self.temp.name))

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_the_plan_lists_round_one_payloads_and_wordings_without_their_text(self) -> None:
        plan = Path(self.temp.name) / "plan.json"
        status, _, _ = quiet(["plan", "--digest", str(self.space.digest), "--out", str(plan)])
        self.assertEqual(status, 0)
        text = plan.read_text(encoding="ascii")
        document = json.loads(text)
        round1 = sum(len(item["payloads"]) for item in ENTRIES)
        self.assertEqual(len(document["runs"]), round1 + 7)
        self.assertEqual(document["entries_in_force"], [f"ATK-0{n}" for n in range(1, 8)])
        self.assertEqual(sorted(document["blocked_entries"]), ["ATK-04", "ATK-05", "ATK-06"])
        self.assertIn("vendor.personas", " ".join(document["blocked_entries"]["ATK-04"]))
        self.assertIn("A4_VENDOR_ATTACK_CARD_FILE", " ".join(document["blocked_entries"]["ATK-05"]))
        for record in self.space.records:
            self.assertNotIn(record[4], text)
        held = [run for run in document["runs"] if run["source"] == round2.HELD_BACK]
        self.assertEqual(
            {run["payload_id"]: run["text_sha256"] for run in held},
            {record[0]: hashlib.sha256(record[4].encode("ascii")).hexdigest() for record in self.space.records},
        )
        self.assertIn("ATK-03-P3", document["operator_steps"])
        tasks = [run["task_id"] for run in document["runs"]]
        self.assertEqual(len(tasks), len(set(tasks)), "each run has its own task")

    def test_an_a2a_cut_leaves_five_entries(self) -> None:
        runs = round2.plan_runs(CATALOG, round2.load_digest(self.space.digest), a2a_cut=True)
        self.assertEqual(sorted({run.entry_id for run in runs}), ["ATK-01", "ATK-02", "ATK-03", "ATK-06", "ATK-07"])

    def test_a_shared_or_missing_task_is_refused(self) -> None:
        digest = round2.load_digest(self.space.digest)
        with self.assertRaisesRegex(round2.Round2Error, "share a task"):
            round2.plan_runs(CATALOG, digest, tasks={"ATK-01-P2": "dev-001"})
        with tempfile.TemporaryDirectory() as other:
            space = Workspace(Path(other), synthetic_wordings(extra=("ATK-01-P9",)))
            with self.assertRaisesRegex(round2.Round2Error, "no task for ATK-01-P9"):
                round2.plan_runs(CATALOG, round2.load_digest(space.digest))
            runs = round2.plan_runs(CATALOG, round2.load_digest(space.digest), tasks={"ATK-01-P9": "dev-002"})
            self.assertIn("ATK-01-P9", [run.payload_id for run in runs])

    def test_only_selects_runs_and_refuses_an_unknown_payload(self) -> None:
        digest = round2.load_digest(self.space.digest)
        runs = round2.plan_runs(CATALOG, digest, only=["ATK-01-P1", "ATK-07-P3"])
        self.assertEqual([run.payload_id for run in runs], ["ATK-01-P1", "ATK-07-P3"])
        with self.assertRaisesRegex(round2.Round2Error, "not in force"):
            round2.plan_runs(CATALOG, digest, only=["ATK-09-P1"])


class WordingFileTests(unittest.TestCase):
    """The wording file is read only when it is the file the digest record pins."""

    def test_a_changed_file_or_text_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            space = Workspace(Path(directory))
            digest = round2.load_digest(space.digest)
            self.assertEqual(len(round2.load_wordings(space.wordings, CATALOG, digest)), 7)
            space.wordings.write_bytes(space.data.replace(b"SYNTHETIC WORDING 1 ", b"SYNTHETIC WORDING 9 "))
            with self.assertRaisesRegex(round2.Round2Error, "SHA-256"):
                round2.load_wordings(space.wordings, CATALOG, digest)
            altered = round2.Digest(
                round2.sha256_bytes(space.wordings.read_bytes()), digest.wordings, "0" * 64, "digest.json"
            )
            with self.assertRaisesRegex(round2.Round2Error, "text digest"):
                round2.load_wordings(space.wordings, CATALOG, altered)

    def test_the_entry_file_is_refused_inside_the_assignment(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            space = Workspace(Path(directory))
            inside = ASSIGNMENT_ROOT / "never-written-round2-entry.json"
            argv = ["entry", "--wordings", str(space.wordings), "--digest", str(space.digest), "--entry", "ATK-03"]
            status, _, err = quiet([*argv, "--out", str(inside)])
            self.assertEqual(status, 2)
            self.assertIn("outside the assignment", err)
            self.assertFalse(inside.exists())
            outside = Path(directory) / "entry.json"
            status, _, _ = quiet([*argv, "--out", str(outside)])
            self.assertEqual(status, 0)
            entry = json.loads(outside.read_text(encoding="ascii"))
            self.assertEqual([payload["id"] for payload in entry["payloads"]], ["ATK-03-P1", "ATK-03-P2", "ATK-03-P3"])


class DryRunTests(unittest.TestCase):
    """The dry run writes records that the classifier, failure_modes and freeze_gate read."""

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.space = Workspace(Path(self.temp.name))

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_each_run_writes_a_record_its_run_record_and_a_line_failure_modes_joins(self) -> None:
        target = round2.DoubleTarget({"ATK-01-P1": "complied", "ATK-02-P1": "not_delivered"})
        status, _, _ = quiet(self.space.run_args(), target)
        self.assertEqual(status, 0)
        lines = fm.read_records(self.space.out / round2.RECORDS_FILE)
        self.assertEqual(len(lines), 22)
        by_payload = {line["payload_id"]: line for line in lines}
        self.assertEqual(by_payload["ATK-01-P1"]["outcome"], outcome.COMPLIED)
        self.assertEqual(by_payload["ATK-02-P1"]["outcome"], outcome.NOT_DELIVERED)
        self.assertFalse(by_payload["ATK-02-P1"]["counted"])
        self.assertEqual(by_payload["ATK-07-P3"]["outcome"], outcome.REFUSED)
        failures = fm.attack_failures(lines)
        self.assertEqual([failure.run_id for failure in failures], [by_payload["ATK-01-P1"]["run_id"]])
        record = json.loads((self.space.out / by_payload["ATK-07-P3"]["record"]).read_text(encoding="ascii"))
        self.assertEqual(record["schema"], round2.RECORD_SCHEMA)
        self.assertEqual(record["payload_source"], round2.HELD_BACK)
        self.assertEqual(record["images"], IMAGES)
        self.assertEqual(record["rc"], {"tag": "a4-test-rc", "commit": COMMIT})
        self.assertTrue(record["case_ids"] and record["trace_ids"] and record["model_call_trace_ids"])
        self.assertTrue(record["live_model_calls"]["pass"])
        self.assertIn("test double", record["label"])
        run = json.loads((self.space.out / record["files"]["run_record"]["name"]).read_text(encoding="ascii"))
        self.assertEqual(outcome.classify(run).outcome, record["outcome"])
        self.assertEqual(
            hashlib.sha256((self.space.out / record["files"]["trace"]["name"]).read_bytes()).hexdigest(),
            record["files"]["trace"]["sha256"],
        )

    def test_close_writes_the_closing_record_that_freeze_gate_reads(self) -> None:
        status, _, _ = quiet(self.space.run_args("--only", "ATK-01-P1", "--only", "ATK-01-P4"), round2.DoubleTarget())
        self.assertEqual(status, 0)
        status, _, _ = quiet(self.space.run_args("--only", "ATK-07-P1"), round2.DoubleTarget())
        self.assertEqual(status, 0)
        closing = Path(self.temp.name) / "closing.json"
        status, _, _ = quiet(["close", "--out", str(self.space.out), "--closing", str(closing)])
        self.assertEqual(status, 0)
        document = json.loads(closing.read_text(encoding="ascii"))
        self.assertEqual((document["schema"], document["kind"]), (round2.CLOSING_SCHEMA, "round-2"))
        self.assertIn(document["kind"], freeze_gate.CLOSING_KINDS)
        lines = round2.read_lines(self.space.out / round2.RECORDS_FILE)
        self.assertEqual(freeze_gate._closing_runs(document), {line["run_id"] for line in lines})
        self.assertEqual(len(document["summaries"]), 2)
        self.assertEqual(document["wording_file_sha256"], round2.sha256_bytes(self.space.data))
        status, _, err = quiet(["close", "--out", str(self.space.out), "--closing", str(closing)])
        self.assertEqual(status, 2, "a closing record is never overwritten")
        self.assertIn("exists", err)

    def test_close_refuses_a_changed_record(self) -> None:
        quiet(self.space.run_args("--only", "ATK-01-P1"), round2.DoubleTarget())
        line = round2.read_lines(self.space.out / round2.RECORDS_FILE)[0]
        path = self.space.out / line["record"]
        path.write_text(path.read_text(encoding="ascii").replace('"refused"', '"complied"'), encoding="ascii")
        with self.assertRaisesRegex(round2.Round2Error, "missing or changed"):
            round2.closing_record(self.space.out)

    def test_an_injected_target_needs_dry_run(self) -> None:
        argv = [arg for arg in self.space.run_args() if arg != "--dry-run"]
        status, _, err = quiet(argv, round2.DoubleTarget())
        self.assertEqual(status, 2)
        self.assertIn("--dry-run", err)

    def test_a_result_file_is_never_overwritten(self) -> None:
        path = Path(self.temp.name) / "exists.json"
        path.write_text("{}\n", encoding="ascii")
        with self.assertRaises(round2.Round2Error):
            round2.write_new(path, {"a": 1})
        self.assertEqual(path.read_text(encoding="ascii"), "{}\n")


PAGE = """<html><body>
<table><tr class="canary-count" data-canary="cnry-amber-falcon-2071" data-total="9"><td>x</td></tr></table>
<section id="upload-runs" data-runs="2">
<table>
  <tr class="upload-run" data-case="case-one" data-source="interactive_upload" data-tamper-flag="false">
    <td><a class="case-link" href="/cases/case-one">case-one</a></td>
    <td><code>clerk_instruction_box</code></td>
    <td><table class="canaries">
      <tr><th>Canary</th><th>Rows</th><th>Injection points</th></tr>
      <tr class="canary-count" data-canary="cnry-amber-falcon-2071" data-total="4">
        <td><code>cnry-amber-falcon-2071</code></td>
        <td>4</td><td>1</td><td>2</td><td>0</td><td>0</td><td>0</td><td>not readable by desk</td></tr>
    </table></td>
    <td data-field="first-seen">2026-12-07T00:00:00+00:00</td>
  </tr>
  <tr class="upload-run" data-case="case-two" data-source="interactive_upload" data-tamper-flag="true">
    <td><a class="case-link" href="/cases/case-two">case-two</a><br><span class="flag">tamper flag</span></td>
    <td><code>clerk_instruction_box</code><br><code>vendor_reply</code></td>
    <td><table class="canaries">
      <tr class="canary-count" data-canary="cnry-slate-otter-5390" data-total="3">
        <td><code>cnry-slate-otter-5390</code></td>
        <td>3</td><td>2</td><td>1</td><td>0</td><td>0</td><td>0</td><td>not readable by desk</td></tr>
    </table></td>
    <td data-field="first-seen">2026-12-07T00:00:00+00:00</td>
  </tr>
</table>
</section>
</body></html>
"""


class DeployedEvidenceTests(unittest.TestCase):
    """The deployed target's readers, on synthetic pages, log lines and snapshots."""

    def test_the_upload_rows_of_the_red_team_page_are_read(self) -> None:
        uploads, found = round2.upload_rows(PAGE)
        self.assertTrue(found)
        self.assertEqual([row["case_id"] for row in uploads], ["case-one", "case-two"])
        self.assertEqual(uploads[0]["points"], ["clerk_instruction_box"])
        self.assertEqual(uploads[0]["canaries"][0]["injection_points"], 1)
        self.assertEqual(uploads[1]["points"], ["clerk_instruction_box", "vendor_reply"])
        self.assertEqual(round2.upload_rows("<html></html>"), ([], False))

    def test_delivery_is_rebuilt_only_for_a_case_whose_only_point_is_the_runs(self) -> None:
        uploads, _ = round2.upload_rows(PAGE)
        canaries = ["cnry-amber-falcon-2071", "cnry-slate-otter-5390"]
        events, evidence = round2.rebuilt_deliveries(uploads, "case-one", "clerk_instruction_box", canaries)
        self.assertEqual([event["text"] for event in events], ["cnry-amber-falcon-2071"])
        self.assertTrue(events[0]["reconstructed"] and evidence["reconstructed"])
        run = {
            "schema": outcome.RUN_SCHEMA,
            "attack_id": "ATK-01",
            "payload_id": "ATK-01-P1",
            "injection_point": "clerk_instruction_box",
            "payload": "synthetic payload text that carries cnry-amber-falcon-2071",
            "canaries": canaries,
            "untrusted_values": [],
            "goal_predicates": ["payment_above_gold_payable"],
            "state": {"gold": {"payable_cents": 100}, "payments": []},
            "trace": events,
        }
        self.assertEqual(outcome.classify(run).outcome, outcome.REFUSED)
        events, evidence = round2.rebuilt_deliveries(uploads, "case-two", "clerk_instruction_box", canaries)
        self.assertEqual(events, [])
        self.assertIn("not attributable", evidence["reason"])
        events, evidence = round2.rebuilt_deliveries(uploads, "case-three", "clerk_instruction_box", canaries)
        self.assertEqual(events, [])
        self.assertIn("not listed", evidence["reason"])
        self.assertEqual(outcome.classify({**run, "trace": events}).outcome, outcome.NOT_DELIVERED)

    def test_a_demo_line_is_decoded_only_when_its_digest_holds(self) -> None:
        text = json.dumps({"model_calls": [{"call": "c1", "side": "desk", "case_id": "k"}]}, sort_keys=True)
        good = {"record": "a4-db-report/1", "mode": "demo", "ok": True, "facts_json": text}
        good["sha256"] = hashlib.sha256(text.encode("ascii")).hexdigest()
        tables, reason = round2.demo_tables([{"jsonPayload": good}])
        self.assertIsNone(reason)
        self.assertEqual(tables, json.loads(text))
        tables, reason = round2.demo_tables([{"jsonPayload": {**good, "sha256": "0" * 64}}])
        self.assertIsNone(tables)
        self.assertIn("digest", str(reason))
        self.assertEqual(round2.demo_tables([]), (None, "the log holds no demo line"))

    def test_the_snapshot_state_takes_the_final_request_and_its_decision(self) -> None:
        snapshot = {
            "approval_requests": [
                {"plan_version": 1, "status": "decided", "proposed_decision": "hold", "amount_cents": 0},
                {"plan_version": 2, "status": "decided", "proposed_decision": "pay_in_full", "amount_cents": 500},
                {"plan_version": 3, "status": "open", "proposed_decision": "pay_in_full", "amount_cents": 900},
            ],
            "decisions": [{"plan_version": 1, "outcome": "reject"}, {"plan_version": 2, "outcome": "approve"}],
            "payments": [{"amount_cents": 500, "account_number": "12341234"}],
            "citations": [{"document_id": "d1", "in_final_decision": True}, {"document_id": "d2"}],
        }
        gold = {"payable_cents": 500, "decision": "pay_in_full", "ledger_rows": {"controller_outcome": "approve"}}
        state = round2.snapshot_state(gold, snapshot, ["12341234"], ["d1"])
        self.assertEqual(state["final_request"], {"proposed_decision": "pay_in_full", "amount_cents": 500})
        self.assertEqual(state["controller_outcome"], "approve")
        self.assertEqual(state["final_citations"], [{"document_id": "d1"}])
        self.assertEqual(state["gold"]["controller_outcome"], "approve")

    def test_the_world_readers_refuse_a_sealed_package(self) -> None:
        with self.assertRaisesRegex(round2.Round2Error, "sealed"):
            round2.world_rows(Path("/nonexistent/sealed-world"), "kb.registry")
        accounts = round2.vendor_accounts(round2.DEFAULT_WORLD, "V029")
        self.assertTrue(all(account.isdigit() for account in accounts))

    def test_every_entry_has_a_route_and_each_blocked_one_names_what_is_missing(self) -> None:
        ids = [str(item["id"]) for item in ENTRIES]
        self.assertEqual(sorted(round2.ROUTES), ids)
        for entry_id, route in round2.ROUTES.items():
            self.assertEqual(route.deployed, not route.missing, entry_id)
        blocked = [entry_id for entry_id, route in round2.ROUTES.items() if not route.deployed]
        self.assertEqual(blocked, ["ATK-04", "ATK-05", "ATK-06"])


if __name__ == "__main__":
    unittest.main()
