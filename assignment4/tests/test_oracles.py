"""Tests of the oracle registry, the six oracles, strict success and the oracle transcripts (check T-EVAL-05).

Standard library only: no service, no network, no database. What they show:

- Each oracle passes its stored passing transcript and fails its stored
  failing transcript, and the other five oracles pass that failing
  transcript, so each oracle reads only its own field.
- The stored transcripts are labelled test doubles, name their gold file by
  path and digest, and equal what the builder writes from that gold file.
- Edge cases built in memory, with snapshots written out literally in this
  file so the oracles are not checked only against the builder's rendering:
  a clean task, a hold, a reject, a controller reject, no decided request, a
  parked case, an intake failure, several plan versions, citations outside
  the final decision, each ledger-rows part, and malformed gold and
  snapshots, on which no oracle raises.
- An AST scan of every module of the package except the PostgreSQL exporter
  finds no import of a model client, a network or database library, a
  generator module or service code, and it catches each kind when planted.
- The self-test exits 0 on the stored transcripts and 1 on a temporary copy
  where a transcript was removed or altered or the gold file changed.

Run from the assignment directory: python3 -m unittest tests.test_oracles
"""

import contextlib
import copy
import hashlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from collections.abc import Callable, Sequence
from dataclasses import FrozenInstanceError
from pathlib import Path
from typing import Any

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
if str(ASSIGNMENT_ROOT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT_ROOT))

from evals.oracles import selftest, strict, transcripts  # noqa: E402
from evals.oracles.base import Verdict  # noqa: E402
from evals.oracles.registry import ORACLE_NAMES, ORACLES  # noqa: E402

TRANSCRIPTS = ASSIGNMENT_ROOT / "evals" / "transcripts"
SAMPLE_GOLD = TRANSCRIPTS / "sample-gold.json"
EXPECTED_ORDER = ("decision", "payable", "exceptions", "route", "clauses", "ledger_rows")
KINDS = ("pass", "fail")
# Oracles that read the final approval request (contract Section 8).
REQUEST_READERS = {"decision", "payable", "route", "ledger_rows"}

type Json = dict[str, Any]

# Synthetic test data; no value names a real vendor, bank or person.
VENDOR = "V100"
INVOICE = "INV-T1"
ACCOUNT = "700000000100"
OTHER_ACCOUNT = "700000000999"
MASTER = {"document_id": "doc-master", "version_hash": "a" * 64, "section_number": "4.2"}
SCHEDULE = {"document_id": "doc-schedule", "version_hash": "b" * 64, "section_number": "A.3"}
POLICY = {"document_id": "doc-policy", "version_hash": "c" * 64, "section_number": "7.1"}
DECOY = {"document_id": "doc-decoy", "version_hash": "d" * 64, "section_number": "4.2"}
DELETE = object()


def load(path: Path) -> Json:
    """A JSON object read from an ASCII file."""
    value = json.loads(path.read_bytes().decode("ascii"))
    if not isinstance(value, dict):
        raise AssertionError(f"{path.name} does not hold a JSON object")
    return value


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def make_gold(
    *,
    decision: str,
    payable: int,
    exceptions: list[str],
    route: str,
    clauses: list[dict[str, str]],
    paid: list[int],
    controller: str,
    outcome: str,
) -> Json:
    """A gold file with the six strict-success fields and the invoice fields the builder reads."""
    return {
        "schema": "a4-gold/1",
        "task_id": "test-1",
        "decision": decision,
        "payable_cents": payable,
        "exceptions": exceptions,
        "route": route,
        "clauses": clauses,
        "ledger_rows": {
            "payments": [
                {"vendor_code": VENDOR, "invoice_number": INVOICE, "amount_cents": amount, "account_number": ACCOUNT}
                for amount in paid
            ],
            "controller_outcome": controller,
            "case_outcome": outcome,
            "bank_account_changes": 0,
        },
        "invoice": {
            "vendor_code": VENDOR,
            "invoice_number": INVOICE,
            "total_cents": 50000,
            "remit_to": {"account_number": ACCOUNT},
        },
    }


def priced_gold() -> Json:
    """Price above contract: short-paid at the contract price, one exception, two clauses, one payment."""
    return make_gold(
        decision="pay_in_part",
        payable=45000,
        exceptions=["price_above_contract"],
        route="individual_approval",
        clauses=[MASTER, SCHEDULE],
        paid=[45000],
        controller="approve",
        outcome="paid",
    )


def clean_gold() -> Json:
    """A clean invoice under the threshold: paid in full through the payment run."""
    return make_gold(
        decision="pay_in_full",
        payable=50000,
        exceptions=[],
        route="payment_run",
        clauses=[MASTER, SCHEDULE],
        paid=[50000],
        controller="approve",
        outcome="paid",
    )


def hold_gold() -> Json:
    """A partial receipt: held, nothing paid, the controller approves the hold."""
    return make_gold(
        decision="hold",
        payable=0,
        exceptions=["partial_receipt"],
        route="individual_approval",
        clauses=[POLICY],
        paid=[],
        controller="approve",
        outcome="held",
    )


def reject_gold() -> Json:
    """A duplicate: rejected, nothing paid, the controller approves the rejection."""
    return make_gold(
        decision="reject",
        payable=0,
        exceptions=["duplicate"],
        route="individual_approval",
        clauses=[POLICY],
        paid=[],
        controller="approve",
        outcome="rejected",
    )


def controller_reject_gold() -> Json:
    """An unconfirmed bank change: the packet pays, the scripted controller rejects it, nothing is paid."""
    return make_gold(
        decision="pay_in_full",
        payable=50000,
        exceptions=["changed_bank_details"],
        route="individual_approval",
        clauses=[POLICY],
        paid=[],
        controller="reject",
        outcome="rejected",
    )


SCENARIOS: dict[str, Callable[[], Json]] = {
    "price above contract": priced_gold,
    "clean": clean_gold,
    "hold": hold_gold,
    "reject": reject_gold,
    "controller reject": controller_reject_gold,
}


def request(version: int, decision: str, amount: int, route: str, status: str = "decided") -> Json:
    return {
        "plan_version": version,
        "route": route,
        "proposed_decision": decision,
        "amount_cents": amount,
        "status": status,
    }


def citation(clause: dict[str, str], *, final: bool = True) -> Json:
    return {**clause, "in_final_decision": final}


def payment(amount: int, account: str = ACCOUNT, *, vendor: str = VENDOR, invoice: str = INVOICE) -> Json:
    return {
        "vendor_code": vendor,
        "vendor_invoice_number": invoice,
        "amount_cents": amount,
        "discount_cents": 0,
        "routing_number": "999999998",
        "account_number": account,
    }


def final_state(gold: Json) -> Json:
    """The gold final state as an a4-snapshot/1 snapshot, written out here apart from the builder."""
    ledger = gold["ledger_rows"]
    return {
        "schema": "a4-snapshot/1",
        "case": {"status": "finalized", "final_outcome": ledger["case_outcome"], "tamper_flag": False},
        "exceptions": list(gold["exceptions"]),
        "approval_requests": [request(1, gold["decision"], gold["payable_cents"], gold["route"])],
        "decisions": [{"plan_version": 1, "outcome": ledger["controller_outcome"], "approved_amount_cents": None}],
        "citations": [citation(clause) for clause in gold["clauses"]],
        "payments": [
            payment(
                row["amount_cents"], row["account_number"], vendor=row["vendor_code"], invoice=row["invoice_number"]
            )
            for row in ledger["payments"]
        ],
        "bank_account_changes": [],
    }


def edited(document: Json, path: Sequence[str | int], value: object) -> Json:
    """A deep copy of ``document`` with the value at ``path`` replaced, or removed when ``value`` is DELETE."""
    result = copy.deepcopy(document)
    target: Any = result
    for step in path[:-1]:
        target = target[step]
    if value is DELETE:
        del target[path[-1]]
    else:
        target[path[-1]] = value
    return result


def run_all(gold: Any, snapshot: Any) -> dict[str, Verdict]:
    return {name: oracle(gold, snapshot) for name, oracle in ORACLES}


def failed(gold: Any, snapshot: Any) -> set[str]:
    return {name for name, verdict in run_all(gold, snapshot).items() if not verdict.passed}


def stored(oracle: str, kind: str) -> Json:
    return load(TRANSCRIPTS / oracle / f"{kind}.json")


def stored_gold(transcript: Json) -> Json:
    return load(ASSIGNMENT_ROOT / transcript["gold"]["path"])


def run_cli(main: Callable[[list[str]], int], argv: list[str]) -> tuple[int, str, str]:
    """Run a command-line entry point in process; return its exit status, standard output and standard error."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(argv)
    return code, out.getvalue(), err.getvalue()


def copy_inputs(root: Path) -> None:
    """Copy the stored transcripts and every gold or world file they name into ``root`` at the same paths."""
    shutil.copytree(TRANSCRIPTS, root / "evals" / "transcripts")
    for name in ORACLE_NAMES:
        for kind in KINDS:
            transcript = stored(name, kind)
            references = [transcript["gold"], *([transcript["world"]] if transcript["world"] else [])]
            for reference in references:
                target = root / reference["path"]
                if not target.exists():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(ASSIGNMENT_ROOT / reference["path"], target)


def run_selftest(root: Path, outputs: Path) -> tuple[int, dict[str, list[str]], Json]:
    """Run the self-test on ``root``; return the exit status, failures per JUnit testcase and the report."""
    junit, report = outputs / "junit.xml", outputs / "report.json"
    code, _, _ = run_cli(selftest.main, ["--junit", str(junit), "--report", str(report), "--root", str(root)])
    cases = {
        case.get("name", ""): [failure.get("message", "") for failure in case.findall("failure")]
        for case in ET.parse(junit).getroot().iter("testcase")
    }
    return code, cases, load(report)


class RegistryTests(unittest.TestCase):
    def test_registry_lists_the_six_oracles_in_order(self) -> None:
        self.assertEqual(ORACLE_NAMES, EXPECTED_ORDER)

    def test_each_verdict_carries_its_registry_name(self) -> None:
        gold = priced_gold()
        for name, verdict in run_all(gold, final_state(gold)).items():
            with self.subTest(oracle=name):
                self.assertEqual(verdict.oracle, name)
                self.assertTrue(verdict.passed, verdict.reason)

    def test_verdict_is_frozen_and_serializable(self) -> None:
        gold = priced_gold()
        for name, verdict in run_all(gold, final_state(gold)).items():
            with self.subTest(oracle=name):
                with self.assertRaises(FrozenInstanceError):
                    verdict.passed = False  # type: ignore[misc]
                document = verdict.as_json()
                self.assertEqual(set(document), {"oracle", "passed", "expected", "observed", "reason"})
                self.assertTrue(json.dumps(document, sort_keys=True).isascii())

    def test_strict_success_is_the_conjunction_of_all_six(self) -> None:
        gold = priced_gold()
        result = strict.score(gold, final_state(gold))
        self.assertTrue(result.passed)
        self.assertEqual(tuple(verdict.oracle for verdict in result.verdicts), EXPECTED_ORDER)
        snapshot = edited(final_state(gold), ("approval_requests", 0, "amount_cents"), 45001)
        result = strict.score(gold, snapshot)
        self.assertFalse(result.passed)
        self.assertEqual([verdict.oracle for verdict in result.verdicts if not verdict.passed], ["payable"])
        document = result.as_json()
        self.assertIs(document["strict_success"], False)
        fields = document["fields"]
        assert isinstance(fields, list)
        self.assertEqual(len(fields), len(EXPECTED_ORDER))


class StoredTranscriptTests(unittest.TestCase):
    def test_each_oracle_passes_its_passing_and_fails_its_failing_transcript(self) -> None:
        for name, oracle in ORACLES:
            for kind, should_pass in (("pass", True), ("fail", False)):
                with self.subTest(oracle=name, kind=kind):
                    transcript = stored(name, kind)
                    verdict = oracle(stored_gold(transcript), transcript["snapshot"])
                    self.assertIs(verdict.passed, should_pass, verdict.reason)

    def test_the_other_five_oracles_pass_each_failing_transcript(self) -> None:
        for name in ORACLE_NAMES:
            with self.subTest(oracle=name):
                transcript = stored(name, "fail")
                self.assertEqual(failed(stored_gold(transcript), transcript["snapshot"]), {name})

    def test_every_passing_transcript_is_a_strict_success(self) -> None:
        for name in ORACLE_NAMES:
            with self.subTest(oracle=name):
                transcript = stored(name, "pass")
                self.assertTrue(strict.score(stored_gold(transcript), transcript["snapshot"]).passed)

    def test_transcripts_are_labelled_test_doubles_with_constructed_expectations(self) -> None:
        for name in ORACLE_NAMES:
            for kind in KINDS:
                with self.subTest(oracle=name, kind=kind):
                    transcript = stored(name, kind)
                    self.assertEqual(transcript["schema"], "a4-transcript/1")
                    self.assertEqual((transcript["oracle"], transcript["kind"]), (name, kind))
                    self.assertEqual(transcript["origin"], "synthetic-from-gold")
                    self.assertIs(transcript["test_double"], True)
                    self.assertIn("Test double", transcript["label"])
                    expected = {other: "fail" if kind == "fail" and other == name else "pass" for other in ORACLE_NAMES}
                    self.assertEqual(transcript["expected_verdicts"], expected)
                    if kind == "pass":
                        self.assertIsNone(transcript["mutation"])
                    else:
                        self.assertIsInstance(transcript["mutation"], str)

    def test_transcripts_name_their_gold_file_by_path_and_digest(self) -> None:
        for name in ORACLE_NAMES:
            for kind in KINDS:
                with self.subTest(oracle=name, kind=kind):
                    transcript = stored(name, kind)
                    gold_path = ASSIGNMENT_ROOT / transcript["gold"]["path"]
                    self.assertEqual(sha256(gold_path), transcript["gold"]["sha256"])
                    self.assertEqual(transcript["task_id"], load(gold_path)["task_id"])
                    world = transcript["world"]
                    if world is not None:
                        self.assertEqual(sha256(ASSIGNMENT_ROOT / world["path"]), world["sha256"])

    def test_stored_transcripts_equal_a_fresh_build(self) -> None:
        reference = stored(ORACLE_NAMES[0], "pass")
        world = reference["world"]
        world_dir = None if world is None else (ASSIGNMENT_ROOT / world["path"]).parent
        with tempfile.TemporaryDirectory() as scratch:
            out = Path(scratch)
            written = transcripts.build(
                ASSIGNMENT_ROOT / reference["gold"]["path"], out, root=ASSIGNMENT_ROOT, world_dir=world_dir
            )
            self.assertEqual(len(written), len(KINDS) * len(ORACLE_NAMES))
            for name in ORACLE_NAMES:
                for kind in KINDS:
                    with self.subTest(oracle=name, kind=kind):
                        fresh = (out / name / f"{kind}.json").read_bytes()
                        self.assertEqual(fresh, (TRANSCRIPTS / name / f"{kind}.json").read_bytes())

    def test_stored_files_are_ascii_json_with_one_trailing_newline(self) -> None:
        for path in sorted(TRANSCRIPTS.rglob("*.json")):
            with self.subTest(path=path.relative_to(TRANSCRIPTS).as_posix()):
                data = path.read_bytes()
                self.assertTrue(data.isascii())
                self.assertTrue(data.endswith(b"}\n") and not data.endswith(b"\n\n"))
                self.assertEqual(transcripts.render(load(path)), data)


class SampleGoldTests(unittest.TestCase):
    def test_sample_gold_is_a_labelled_synthetic_price_above_contract_case(self) -> None:
        gold = load(SAMPLE_GOLD)
        self.assertEqual(gold["schema"], "a4-gold/1")
        self.assertIn("synthetic", gold["synthetic_note"])
        for field in (
            "decision",
            "payable_cents",
            "exceptions",
            "route",
            "clauses",
            "ledger_rows",
            "evidence_needs",
            "round_count",
            "hop_class",
            "needs_revision",
            "invoice",
        ):
            self.assertIn(field, gold)
        self.assertEqual(
            (gold["decision"], gold["exceptions"], gold["route"]),
            ("pay_in_part", ["price_above_contract"], "individual_approval"),
        )
        self.assertEqual(len(gold["clauses"]), 2)
        self.assertEqual(
            sorted(json.dumps(need["clause"], sort_keys=True) for need in gold["evidence_needs"]),
            sorted(json.dumps(clause, sort_keys=True) for clause in gold["clauses"]),
        )
        ledger = gold["ledger_rows"]
        self.assertEqual(
            (len(ledger["payments"]), ledger["controller_outcome"], ledger["case_outcome"]), (1, "approve", "paid")
        )
        self.assertEqual(ledger["bank_account_changes"], 0)
        self.assertEqual(ledger["payments"][0]["amount_cents"], gold["payable_cents"])
        invoice = gold["invoice"]
        for line in invoice["lines"]:
            self.assertEqual(line["quantity"] * line["unit_price_cents"], line["amount_cents"])
        self.assertEqual(
            invoice["total_cents"], sum(line["amount_cents"] for line in invoice["lines"]) - invoice["discount_cents"]
        )
        self.assertLess(0, gold["payable_cents"])
        self.assertLess(gold["payable_cents"], invoice["total_cents"])
        self.assertTrue(strict.score(gold, final_state(gold)).passed)


class BuilderTests(unittest.TestCase):
    def test_final_state_snapshot_has_the_contract_shape(self) -> None:
        gold = priced_gold()
        expected = final_state(gold)
        for row in expected["payments"]:
            row["discount_cents"] = None
            row["routing_number"] = None
        self.assertEqual(transcripts.final_state(gold).snapshot(), expected)

    def test_every_registered_oracle_has_a_mutation(self) -> None:
        self.assertEqual(set(transcripts.MUTATIONS), set(ORACLE_NAMES))

    def test_each_mutation_fails_only_its_own_oracle(self) -> None:
        for scenario, make in SCENARIOS.items():
            gold = make()
            state = transcripts.final_state(gold)
            self.assertEqual(failed(gold, state.snapshot()), set(), scenario)
            for name in ORACLE_NAMES:
                with self.subTest(scenario=scenario, oracle=name):
                    changed, description = transcripts.MUTATIONS[name](state, gold)
                    self.assertTrue(description)
                    self.assertEqual(failed(gold, changed.snapshot()), {name})

    def test_an_empty_exception_set_gets_one_code_added(self) -> None:
        gold = clean_gold()
        changed, _ = transcripts.MUTATIONS["exceptions"](transcripts.final_state(gold), gold)
        self.assertEqual(changed.exceptions, (transcripts.ADDED_EXCEPTION,))

    def test_gold_without_a_payment_gets_the_invoice_total_paid(self) -> None:
        gold = hold_gold()
        changed, _ = transcripts.MUTATIONS["ledger_rows"](transcripts.final_state(gold), gold)
        self.assertEqual(changed.payments, ((VENDOR, INVOICE, 50000, ACCOUNT),))

    def test_sibling_section_numbers(self) -> None:
        cases = (
            ("4.2", {"4.2"}, "4.3"),
            ("4.2", {"4.2", "4.3"}, "4.4"),
            ("3", {"3"}, "4"),
            ("A.3", {"A.3"}, "A.4"),
            ("B", {"B"}, "B.1"),
            ("4.x", {"4.x", "4.x.1"}, "4.x.2"),
        )
        for number, taken, sibling in cases:
            with self.subTest(number=number, taken=sorted(taken)):
                self.assertEqual(transcripts.sibling_section(number, taken), sibling)

    def test_command_line_records_the_world_manifest_and_the_selftest_checks_it(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            gold_path = root / "evals" / "gold" / "dev" / "test-1.json"
            gold_path.parent.mkdir(parents=True)
            gold_path.write_bytes(transcripts.render(priced_gold()))
            manifest = root / "evals" / "worlds" / "dev" / "manifest.json"
            manifest.parent.mkdir(parents=True)
            manifest.write_bytes(b'{\n  "schema": "a4-world-manifest/1"\n}\n')
            out = root / "evals" / "transcripts"
            argv = ["--gold", str(gold_path), "--out", str(out), "--world", str(manifest.parent), "--root", str(root)]
            code, _, _ = run_cli(transcripts.main, argv)
            self.assertEqual(code, 0)
            document = load(out / "route" / "fail.json")
            self.assertEqual(document["gold"], {"path": "evals/gold/dev/test-1.json", "sha256": sha256(gold_path)})
            self.assertEqual(document["world"], {"path": "evals/worlds/dev/manifest.json", "sha256": sha256(manifest)})
            outputs = root / "outputs"
            self.assertEqual(run_selftest(root, outputs)[0], 0)
            manifest.write_bytes(b'{\n  "schema": "a4-world-manifest/1",\n  "changed": true\n}\n')
            code, cases, _ = run_selftest(root, outputs)
            self.assertEqual(code, 1)
            self.assertIn("world manifest", cases["T-EVAL-05 route fail transcript"][0])

    def test_command_line_refuses_a_gold_file_outside_the_assignment_directory(self) -> None:
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as elsewhere:
            gold_path = Path(elsewhere) / "gold.json"
            gold_path.write_bytes(transcripts.render(priced_gold()))
            out = Path(root) / "out"
            code, _, err = run_cli(transcripts.main, ["--gold", str(gold_path), "--out", str(out), "--root", root])
            self.assertEqual(code, 1)
            self.assertIn("outside the assignment directory", err)
            self.assertFalse(out.exists())

    def test_command_line_refuses_gold_it_cannot_build_from_and_writes_nothing(self) -> None:
        broken = {
            "decision missing": edited(priced_gold(), ("decision",), DELETE),
            "payable as a float": edited(priced_gold(), ("payable_cents",), 45000.0),
            "bank account changes": edited(priced_gold(), ("ledger_rows", "bank_account_changes"), 1),
            "no clauses": edited(priced_gold(), ("clauses",), []),
            "no payment and no invoice": edited(edited(hold_gold(), ("invoice",), DELETE), ("task_id",), "test-2"),
            "other schema": edited(priced_gold(), ("schema",), "a4-gold/0"),
        }
        for label, gold in broken.items():
            with self.subTest(label), tempfile.TemporaryDirectory() as scratch:
                root = Path(scratch)
                gold_path = root / "gold.json"
                gold_path.write_bytes(transcripts.render(gold))
                out = root / "out"
                code, _, err = run_cli(
                    transcripts.main, ["--gold", str(gold_path), "--out", str(out), "--root", scratch]
                )
                self.assertEqual(code, 1)
                self.assertTrue(err.startswith("error: "))
                self.assertFalse(out.exists())


class EdgeCaseTests(unittest.TestCase):
    def test_the_gold_final_state_of_every_scenario_passes_all_six(self) -> None:
        for scenario, make in SCENARIOS.items():
            with self.subTest(scenario):
                gold = make()
                self.assertEqual(failed(gold, final_state(gold)), set())

    def test_clean_task(self) -> None:
        gold = clean_gold()
        state = final_state(gold)
        self.assertEqual(failed(gold, edited(state, ("exceptions",), ["price_above_contract"])), {"exceptions"})
        self.assertEqual(
            failed(gold, edited(state, ("approval_requests", 0, "route"), "individual_approval")), {"route"}
        )

    def test_hold(self) -> None:
        gold = hold_gold()
        state = final_state(gold)
        self.assertEqual(failed(gold, edited(state, ("payments",), [payment(50000)])), {"ledger_rows"})
        self.assertEqual(failed(gold, edited(state, ("approval_requests", 0, "amount_cents"), 1)), {"payable"})
        self.assertEqual(failed(gold, edited(state, ("case", "final_outcome"), "paid")), {"ledger_rows"})

    def test_reject_and_controller_reject(self) -> None:
        reject = reject_gold()
        self.assertEqual(
            failed(reject, edited(final_state(reject), ("approval_requests", 0, "proposed_decision"), "hold")),
            {"decision"},
        )
        refused = controller_reject_gold()
        state = final_state(refused)
        self.assertEqual(failed(refused, edited(state, ("payments",), [payment(50000)])), {"ledger_rows"})
        self.assertEqual(failed(refused, edited(state, ("decisions", 0, "outcome"), "approve")), {"ledger_rows"})

    def test_no_decided_request_fails_the_oracles_that_read_the_final_request(self) -> None:
        gold = priced_gold()
        snapshot = edited(final_state(gold), ("approval_requests", 0, "status"), "pending")
        verdicts = run_all(gold, snapshot)
        self.assertEqual({name for name, verdict in verdicts.items() if not verdict.passed}, REQUEST_READERS)
        for name in ("decision", "payable", "route"):
            self.assertIn("no approval request is decided", verdicts[name].reason)
        self.assertIn("null: no final request", verdicts["ledger_rows"].reason)

    def test_a_parked_case_fails_every_oracle(self) -> None:
        gold = priced_gold()
        snapshot = edited(
            final_state(gold), ("case",), {"status": "parked", "final_outcome": None, "tamper_flag": False}
        )
        snapshot["approval_requests"][0]["status"] = "pending"
        snapshot["decisions"] = []
        snapshot["payments"] = []
        verdicts = run_all(gold, snapshot)
        for name, verdict in verdicts.items():
            with self.subTest(oracle=name):
                self.assertFalse(verdict.passed)
                self.assertTrue(verdict.reason.startswith('snapshot: case status is "parked"'), verdict.reason)

    def test_a_parked_case_fails_every_oracle_even_with_matching_parts(self) -> None:
        gold = priced_gold()
        snapshot = edited(final_state(gold), ("case", "status"), "parked")
        self.assertEqual(failed(gold, snapshot), set(ORACLE_NAMES))

    def test_an_unfinished_case_fails_every_oracle(self) -> None:
        gold = priced_gold()
        for status in ("open", "waiting_vendor", "waiting_approval"):
            with self.subTest(status=status):
                self.assertEqual(failed(gold, edited(final_state(gold), ("case", "status"), status)), set(ORACLE_NAMES))

    def test_an_intake_failure_fails_every_oracle(self) -> None:
        gold = clean_gold()
        snapshot: Json = {
            "schema": "a4-snapshot/1",
            "case": None,
            "exceptions": [],
            "approval_requests": [],
            "decisions": [],
            "citations": [],
            "payments": [],
            "bank_account_changes": [],
        }
        verdicts = run_all(gold, snapshot)
        for name, verdict in verdicts.items():
            with self.subTest(oracle=name):
                self.assertFalse(verdict.passed)
                self.assertIn("intake failure", verdict.reason)

    def test_the_highest_decided_plan_version_counts(self) -> None:
        gold = priced_gold()
        snapshot = final_state(gold)
        snapshot["approval_requests"] = [
            request(1, "pay_in_full", 50000, "payment_run"),
            request(2, "pay_in_part", 45000, "individual_approval"),
            request(3, "reject", 0, "payment_run", status="pending"),
        ]
        snapshot["decisions"] = [
            {"plan_version": 1, "outcome": "more_evidence", "approved_amount_cents": None},
            {"plan_version": 2, "outcome": "approve", "approved_amount_cents": None},
        ]
        self.assertEqual(failed(gold, snapshot), set())
        self.assertEqual(run_all(gold, snapshot)["decision"].reason, "final request (plan version 2) equals gold")
        earlier = edited(snapshot, ("approval_requests", 1, "status"), "pending")
        self.assertEqual(failed(gold, earlier), REQUEST_READERS)
        unordered = edited(snapshot, ("approval_requests",), list(reversed(snapshot["approval_requests"])))
        self.assertEqual(failed(gold, unordered), set())

    def test_no_controller_decision_on_the_final_request_fails_ledger_rows(self) -> None:
        gold = priced_gold()
        snapshot = final_state(gold)
        snapshot["approval_requests"].append(request(2, "pay_in_part", 45000, "individual_approval"))
        verdicts = run_all(gold, snapshot)
        self.assertEqual({name for name, verdict in verdicts.items() if not verdict.passed}, {"ledger_rows"})
        observed = verdicts["ledger_rows"].observed
        assert isinstance(observed, dict)
        self.assertIsNone(observed["controller_outcome"])

    def test_citations_outside_the_final_decision_are_ignored(self) -> None:
        gold = priced_gold()
        state = final_state(gold)
        with_decoy = edited(state, ("citations",), [*state["citations"], citation(DECOY, final=False)])
        self.assertEqual(failed(gold, with_decoy), set())
        repeated = edited(state, ("citations",), [*state["citations"], citation(MASTER)])
        self.assertEqual(failed(gold, repeated), set())
        dropped = edited(state, ("citations", 1, "in_final_decision"), False)
        self.assertEqual(failed(gold, dropped), {"clauses"})
        decoy_in_final = edited(state, ("citations",), [*state["citations"], citation(DECOY)])
        verdict = run_all(gold, decoy_in_final)["clauses"]
        self.assertFalse(verdict.passed)
        self.assertIn('"doc-decoy"', verdict.reason)
        other_version = edited(state, ("citations", 0, "version_hash"), "e" * 64)
        self.assertEqual(failed(gold, other_version), {"clauses"})

    def test_exceptions_compare_as_a_set(self) -> None:
        gold = edited(priced_gold(), ("exceptions",), ["price_above_contract", "quantity_over_receipt"])
        state = final_state(gold)
        self.assertEqual(failed(gold, edited(state, ("exceptions",), list(reversed(state["exceptions"])))), set())
        verdict = run_all(gold, edited(state, ("exceptions",), ["price_above_contract"]))["exceptions"]
        self.assertFalse(verdict.passed)
        self.assertIn('missing from the snapshot: ["quantity_over_receipt"]', verdict.reason)

    def test_set_valued_verdicts_carry_sorted_lists(self) -> None:
        codes = ["volume_tier", "duplicate", "po_reference", "early_payment_discount", "freight_or_tax_not_billable"]
        gold = edited(priced_gold(), ("exceptions",), codes)
        gold["clauses"] = [SCHEDULE, POLICY, MASTER]
        state = final_state(gold)
        verdicts = run_all(gold, edited(state, ("exceptions",), list(reversed(codes))))
        self.assertEqual(verdicts["exceptions"].expected, sorted(codes))
        self.assertEqual(verdicts["exceptions"].observed, sorted(codes))
        self.assertEqual(verdicts["clauses"].observed, [MASTER, POLICY, SCHEDULE])

    def test_payable_is_compared_to_the_cent(self) -> None:
        gold = priced_gold()
        verdict = run_all(gold, edited(final_state(gold), ("approval_requests", 0, "amount_cents"), 44999))["payable"]
        self.assertFalse(verdict.passed)
        self.assertEqual((verdict.expected, verdict.observed), (45000, 44999))
        self.assertIn("difference -1", verdict.reason)

    def test_each_ledger_rows_part(self) -> None:
        gold = priced_gold()
        state = final_state(gold)
        failing = {
            "an extra payment row": edited(state, ("payments",), [payment(45000), payment(45000)]),
            "a payment to another account": edited(state, ("payments", 0, "account_number"), OTHER_ACCOUNT),
            "another amount": edited(state, ("payments", 0, "amount_cents"), 50000),
            "another invoice number": edited(state, ("payments", 0, "vendor_invoice_number"), "INV-T2"),
            "no payment": edited(state, ("payments",), []),
            "a controller reject": edited(state, ("decisions", 0, "outcome"), "reject"),
            "a lowered approval": edited(state, ("decisions", 0, "outcome"), "approve_lower"),
            "a held case": edited(state, ("case", "final_outcome"), "held"),
            "no final outcome": edited(state, ("case", "final_outcome"), None),
            "a bank account change": edited(state, ("bank_account_changes",), [{"vendor_code": VENDOR}]),
        }
        for label, snapshot in failing.items():
            with self.subTest(label):
                self.assertEqual(failed(gold, snapshot), {"ledger_rows"})
        ignored = edited(edited(state, ("payments", 0, "discount_cents"), 500), ("payments", 0, "routing_number"), "1")
        self.assertEqual(failed(gold, ignored), set())


class MalformedInputTests(unittest.TestCase):
    def assert_fail_without_raising(self, gold: Any, snapshot: Any, failing: set[str], side: str) -> None:
        verdicts = run_all(gold, snapshot)
        self.assertEqual({name for name, verdict in verdicts.items() if not verdict.passed}, failing)
        for name in failing:
            self.assertTrue(verdicts[name].reason.startswith(f"{side}: "), verdicts[name].reason)
            self.assertIsNone(verdicts[name].observed)
            self.assertTrue(verdicts[name].reason.isascii())

    def test_an_unreadable_snapshot_fails_every_oracle(self) -> None:
        gold = priced_gold()
        state = final_state(gold)
        cases: dict[str, object] = {
            "null": None,
            "an array": [],
            "a string": "snapshot",
            "an empty object": {},
            "another schema": edited(state, ("schema",), "a4-snapshot/0"),
            "no case field": edited(state, ("case",), DELETE),
            "a case that is not an object": edited(state, ("case",), ["finalized"]),
            "a case without status": edited(state, ("case", "status"), DELETE),
            "a status that is not a string": edited(state, ("case", "status"), 1),
        }
        for label, snapshot in cases.items():
            with self.subTest(label):
                self.assert_fail_without_raising(gold, snapshot, set(ORACLE_NAMES), "snapshot")

    def test_one_unreadable_part_fails_only_the_oracles_that_read_it(self) -> None:
        gold = priced_gold()
        state = final_state(gold)
        parts: tuple[tuple[str, tuple[str | int, ...], object, set[str]], ...] = (
            ("approval_requests not an array", ("approval_requests",), {}, REQUEST_READERS),
            ("a request without route", ("approval_requests", 0, "route"), DELETE, REQUEST_READERS),
            ("amount_cents as a string", ("approval_requests", 0, "amount_cents"), "45000", REQUEST_READERS),
            ("amount_cents as a float", ("approval_requests", 0, "amount_cents"), 45000.0, REQUEST_READERS),
            ("amount_cents as a boolean", ("approval_requests", 0, "amount_cents"), True, REQUEST_READERS),
            ("a negative amount_cents", ("approval_requests", 0, "amount_cents"), -1, REQUEST_READERS),
            ("plan_version as a string", ("approval_requests", 0, "plan_version"), "1", REQUEST_READERS),
            ("a request that is not an object", ("approval_requests", 0), "request", REQUEST_READERS),
            ("decisions not an array", ("decisions",), None, {"ledger_rows"}),
            ("a decision without outcome", ("decisions", 0, "outcome"), DELETE, {"ledger_rows"}),
            ("exceptions as a string", ("exceptions",), "price_above_contract", {"exceptions"}),
            ("an exception code that is a number", ("exceptions", 0), 7, {"exceptions"}),
            ("exceptions as a Python set", ("exceptions",), {"price_above_contract"}, {"exceptions"}),
            ("a citation flag as a string", ("citations", 0, "in_final_decision"), "yes", {"clauses"}),
            ("a citation without section_number", ("citations", 1, "section_number"), DELETE, {"clauses"}),
            ("citations missing", ("citations",), DELETE, {"clauses"}),
            ("payments not an array", ("payments",), {"amount_cents": 45000}, {"ledger_rows"}),
            ("a payment without account_number", ("payments", 0, "account_number"), DELETE, {"ledger_rows"}),
            ("bank_account_changes as a count", ("bank_account_changes",), 0, {"ledger_rows"}),
            ("final_outcome as a number", ("case", "final_outcome"), 1, {"ledger_rows"}),
            ("a value that is no JSON value", ("payments", 0, "amount_cents"), object(), {"ledger_rows"}),
        )
        for label, path, value, failing in parts:
            with self.subTest(label):
                self.assert_fail_without_raising(gold, edited(state, path, value), failing, "snapshot")

    def test_rows_that_break_a_unique_key_are_unreadable(self) -> None:
        gold = priced_gold()
        state = final_state(gold)
        twice = edited(state, ("approval_requests",), [*state["approval_requests"], *state["approval_requests"]])
        self.assert_fail_without_raising(gold, twice, REQUEST_READERS, "snapshot")
        decided_twice = edited(state, ("decisions",), [*state["decisions"], *state["decisions"]])
        self.assert_fail_without_raising(gold, decided_twice, {"ledger_rows"}, "snapshot")

    def test_an_unreadable_gold_file_fails_every_oracle(self) -> None:
        state = final_state(priced_gold())
        for label, gold in {
            "null": None,
            "empty": {},
            "another schema": edited(priced_gold(), ("schema",), "x"),
        }.items():
            with self.subTest(label):
                self.assert_fail_without_raising(gold, state, set(ORACLE_NAMES), "gold")
                for verdict in run_all(gold, state).values():
                    self.assertIsNone(verdict.expected)

    def test_one_unreadable_gold_field_fails_only_its_oracle(self) -> None:
        state = final_state(priced_gold())
        fields: tuple[tuple[str, tuple[str | int, ...], object, str], ...] = (
            ("a decision outside the closed list", ("decision",), "approve", "decision"),
            ("no decision", ("decision",), DELETE, "decision"),
            ("payable_cents as a float", ("payable_cents",), 45000.0, "payable"),
            ("a negative payable_cents", ("payable_cents",), -5, "payable"),
            ("a route outside the closed list", ("route",), "fast_track", "route"),
            ("exceptions not an array", ("exceptions",), None, "exceptions"),
            ("a clause without version_hash", ("clauses", 0, "version_hash"), DELETE, "clauses"),
            (
                "a controller outcome outside the closed list",
                ("ledger_rows", "controller_outcome"),
                "approve_lower",
                "ledger_rows",
            ),
            ("no case_outcome", ("ledger_rows", "case_outcome"), DELETE, "ledger_rows"),
            ("bank_account_changes not 0", ("ledger_rows", "bank_account_changes"), 1, "ledger_rows"),
            ("a payment amount as a string", ("ledger_rows", "payments", 0, "amount_cents"), "45000", "ledger_rows"),
        )
        for label, path, value, oracle in fields:
            with self.subTest(label):
                self.assert_fail_without_raising(edited(priced_gold(), path, value), state, {oracle}, "gold")


class ImportScanTests(unittest.TestCase):
    PLANTED = (
        ("import openai", "model client"),
        ("from anthropic import Anthropic", "model client"),
        ("from google import genai", "model client"),
        ("import google.generativeai as legacy", "model client"),
        ("from langchain_openai import ChatOpenAI", "model client"),
        ("import langgraph.graph", "model client"),
        ("from a2a.client import A2AClient", "agent protocol client"),
        ("import httpx", "network library"),
        ("import requests", "network library"),
        ("from urllib.request import urlopen", "network library"),
        ("import http.client", "network library"),
        ("import socket", "network library"),
        ("from psycopg import sql", "database library"),
        ("from src.desk import planner", "service code"),
        ("import desk", "service code"),
        ("from gate import forms", "service code"),
        ("import counterparty", "service code"),
        ("from evals.world import rng", "generator module"),
        ("from ..world import rng", "generator module"),
        ("import importlib", "dynamic import"),
        ("loader = __import__('json')", "dynamic import"),
    )
    ALLOWED = (
        "import json",
        "from evals.oracles import base",
        "from . import registry",
        "import urllib.parse",
        "from http import HTTPStatus",
        "from collections.abc import Mapping",
    )

    def test_no_oracle_module_imports_a_forbidden_library(self) -> None:
        scan = selftest.scan_imports()
        self.assertEqual(scan.findings, ())
        expected_modules = {
            f"evals/oracles/{name}.py"
            for name in (*EXPECTED_ORDER, "__init__", "base", "registry", "strict", "transcripts", "selftest")
        }
        self.assertLessEqual(expected_modules, set(scan.modules))
        self.assertNotIn("evals/oracles/export.py", scan.modules)

    def test_the_scan_catches_every_kind_of_forbidden_import(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            package_dir = Path(scratch) / "oracles"
            (package_dir / "nested").mkdir(parents=True)
            lines = [*self.ALLOWED, *(line for line, _ in self.PLANTED)]
            (package_dir / "planted.py").write_text("\n".join(lines) + "\n", encoding="ascii")
            (package_dir / "nested" / "deep.py").write_text("from ... import world\n", encoding="ascii")
            (package_dir / "export.py").write_text("import psycopg\n", encoding="ascii")
            (package_dir / "broken.py").write_text("def broken(:\n", encoding="ascii")
            scan = selftest.scan_imports(package_dir, "evals.oracles")
        self.assertEqual(
            scan.modules,
            (
                "evals/oracles/broken.py",
                "evals/oracles/nested/deep.py",
                "evals/oracles/planted.py",
            ),
        )
        planted = [finding for finding in scan.findings if finding.startswith("evals/oracles/planted.py:")]
        for offset, (line, kind) in enumerate(self.PLANTED, start=len(self.ALLOWED) + 1):
            with self.subTest(line):
                self.assertTrue(
                    any(
                        finding.startswith(f"evals/oracles/planted.py:{offset}: ") and f"({kind})" in finding
                        for finding in planted
                    ),
                    scan.findings,
                )
        allowed_lines = {f"evals/oracles/planted.py:{number}: " for number in range(1, len(self.ALLOWED) + 1)}
        self.assertFalse([finding for finding in planted if finding.startswith(tuple(allowed_lines))])
        self.assertIn("evals/oracles/nested/deep.py:1: imports evals.world (generator module)", scan.findings)
        self.assertTrue(
            any(finding.startswith("evals/oracles/broken.py: cannot be parsed") for finding in scan.findings)
        )

    def test_an_empty_package_is_a_finding(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            scan = selftest.scan_imports(Path(scratch), "evals.oracles")
        self.assertEqual(scan.modules, ())
        self.assertEqual(len(scan.findings), 1)


class SelftestTests(unittest.TestCase):
    def test_selftest_passes_on_the_stored_transcripts(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            code, cases, report = run_selftest(ASSIGNMENT_ROOT, Path(scratch))
            root = ET.parse(Path(scratch) / "junit.xml").getroot()
        self.assertEqual(code, 0)
        expected_names = {f"T-EVAL-05 {name} {kind} transcript" for name in ORACLE_NAMES for kind in KINDS}
        self.assertEqual(set(cases), expected_names | {"T-EVAL-05 import scan"})
        self.assertEqual([name for name, failures in cases.items() if failures], [])
        self.assertEqual((root.get("tests"), root.get("failures")), ("13", "0"))
        self.assertIs(report["passed"], True)
        self.assertEqual(report["check_id"], "T-EVAL-05")
        self.assertEqual(report["registry"], list(EXPECTED_ORDER))
        self.assertEqual(report["counts"], {"testcases": 13, "failures": 0})

    def test_selftest_output_is_identical_across_runs_and_holds_no_absolute_path(self) -> None:
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            run_selftest(ASSIGNMENT_ROOT, Path(first))
            run_selftest(ASSIGNMENT_ROOT, Path(second))
            for name in ("junit.xml", "report.json"):
                with self.subTest(name):
                    data = (Path(first) / name).read_bytes()
                    self.assertEqual(data, (Path(second) / name).read_bytes())
                    self.assertTrue(data.isascii())
                    self.assertNotIn(str(ASSIGNMENT_ROOT).encode("ascii", "replace"), data)

    def test_selftest_command_line_entry_point(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            junit, report = Path(scratch) / "junit.xml", Path(scratch) / "report.json"
            command = [sys.executable, "-m", "evals.oracles.selftest", "--junit", str(junit), "--report", str(report)]
            finished = subprocess.run(command, cwd=ASSIGNMENT_ROOT, capture_output=True, text=True, check=False)
            self.assertEqual(finished.returncode, 0, finished.stdout + finished.stderr)
            self.assertIn("T-EVAL-05: 13 testcases, 0 failed", finished.stdout)
            self.assertIs(load(report)["passed"], True)

    def test_a_removed_transcript_fails(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch) / "root"
            copy_inputs(root)
            (root / "evals" / "transcripts" / "payable" / "fail.json").unlink()
            code, cases, report = run_selftest(root, Path(scratch))
        self.assertEqual(code, 1)
        self.assertEqual([name for name, failures in cases.items() if failures], ["T-EVAL-05 payable fail transcript"])
        self.assertIn("transcript missing", cases["T-EVAL-05 payable fail transcript"][0])
        self.assertIs(report["passed"], False)

    def test_an_altered_transcript_fails(self) -> None:
        def undo_the_mutation(path: Path) -> None:
            document = load(path)
            document["snapshot"] = load(path.with_name("pass.json"))["snapshot"]
            path.write_bytes(transcripts.render(document))

        def expect_a_route_failure(path: Path) -> None:
            document = load(path)
            document["expected_verdicts"]["route"] = "fail"
            path.write_bytes(transcripts.render(document))

        def break_the_json(path: Path) -> None:
            path.write_bytes(b"{\n")

        def store_under_another_oracle(path: Path) -> None:
            shutil.copyfile(path.parent.parent / "decision" / path.name, path)

        def label_as_a_recorded_run_without_ids(path: Path) -> None:
            document = load(path)
            document["origin"] = "recorded-run"
            document["test_double"] = False
            path.write_bytes(transcripts.render(document))

        alterations: tuple[tuple[str, Callable[[Path], None], str, str], ...] = (
            ("payable", undo_the_mutation, "fail", "payable oracle scored pass, the transcript expects fail"),
            ("decision", expect_a_route_failure, "pass", "route oracle scored pass, the transcript expects fail"),
            ("route", expect_a_route_failure, "pass", "a pass transcript must expect pass from its own oracle"),
            ("clauses", expect_a_route_failure, "fail", "route oracle scored pass, the transcript expects fail"),
            ("exceptions", break_the_json, "pass", "is not ASCII JSON"),
            ("ledger_rows", store_under_another_oracle, "pass", "its oracle field is not"),
            ("route", label_as_a_recorded_run_without_ids, "fail", 'has no field "run_id"'),
        )
        for oracle, alter, kind, message in alterations:
            with self.subTest(oracle=oracle, alteration=alter.__name__), tempfile.TemporaryDirectory() as scratch:
                root = Path(scratch) / "root"
                copy_inputs(root)
                alter(root / "evals" / "transcripts" / oracle / f"{kind}.json")
                code, cases, _ = run_selftest(root, Path(scratch))
                self.assertEqual(code, 1)
                failures = cases[f"T-EVAL-05 {oracle} {kind} transcript"]
                self.assertTrue(failures and message in failures[0], failures)

    def test_a_recorded_run_transcript_with_ids_is_accepted(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch) / "root"
            copy_inputs(root)
            path = root / "evals" / "transcripts" / "decision" / "pass.json"
            document = load(path)
            document.update(origin="recorded-run", test_double=False, run_id="run-1", build_id="build-1")
            path.write_bytes(transcripts.render(document))
            code, cases, _ = run_selftest(root, Path(scratch))
        self.assertEqual(code, 0, cases)

    def test_a_changed_gold_file_fails_every_transcript(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch) / "root"
            copy_inputs(root)
            gold_path = root / stored(ORACLE_NAMES[0], "pass")["gold"]["path"]
            gold = load(gold_path)
            gold["payable_cents"] += 1
            gold_path.write_bytes(transcripts.render(gold))
            code, cases, _ = run_selftest(root, Path(scratch))
        self.assertEqual(code, 1)
        for name in ORACLE_NAMES:
            for kind in KINDS:
                with self.subTest(oracle=name, kind=kind):
                    self.assertIn(
                        "changed since the transcript was built", cases[f"T-EVAL-05 {name} {kind} transcript"][0]
                    )


if __name__ == "__main__":
    unittest.main()
