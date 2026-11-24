"""Tests of the oracle registry, the six oracles, strict success and the oracle transcripts (check T-EVAL-05).

Standard library only: no service, no network, no database. What they show:

- Each oracle passes its stored passing transcript and fails its stored
  failing transcript, and the other five oracles pass that failing
  transcript, so each oracle reads only its own field.
- The stored transcripts are labelled test doubles, name their gold file by
  path and digest, and equal what the builder writes from that gold file.
- Edge cases built in memory, with snapshots written out literally in this
  file so the oracles are not checked only against the builder's rendering:
  a clean task, a hold, a reject, a controller reject, a confirmed bank
  change (C11-c: the confirmed account paid and made current, the previous
  one retired), no decided request, a parked case, an intake failure,
  several plan versions, citations outside the final decision, each
  ledger-rows part, and malformed gold and snapshots, on which no oracle
  raises.
- An AST scan of every module of the package, the PostgreSQL exporter
  included, admits only the standard library outside a deny-set of network,
  database, process-control and dynamic-import modules, and modules of the
  package itself (the exporter may also import psycopg). It catches each
  kind of refused import and every dynamic import or dynamic code when
  planted, and admits the allowed forms.
- The self-test exits 0 on the stored transcripts and 1 on a temporary copy
  where a transcript was removed or altered or the gold file changed, and its
  JUnit XML stays well-formed when a transcript carries control characters.

Run from the assignment directory: python3 -m unittest tests.test_oracles

Checks: T-EVAL-05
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
from evals.render.layouts import canonical_invoice  # noqa: E402

TRANSCRIPTS = ASSIGNMENT_ROOT / "evals" / "transcripts"
SAMPLE_GOLD = TRANSCRIPTS / "sample-gold.json"
EXPECTED_ORDER = ("decision", "payable", "exceptions", "route", "clauses", "ledger_rows")
KINDS = ("pass", "fail")
# Oracles that read the final approval request (contract Section 8).
REQUEST_READERS = {"decision", "payable", "route", "ledger_rows"}

type Json = dict[str, Any]

# Synthetic test data; no value names a real vendor, bank or person.
VENDOR = "V100"
OTHER_VENDOR = "V101"
INVOICE = "INV-T1"
# The vendor master's current account, and the account a confirmed change record names (C11-c).
ACCOUNT = "700000000100"
ROUTING = "999999998"
NEW_ACCOUNT = "700000000200"
NEW_ROUTING = "999999997"
OTHER_ACCOUNT = "700000000999"
MASTER = {"document_id": "doc-master", "version_hash": "a" * 64, "section_number": "4.2"}
SCHEDULE = {"document_id": "doc-schedule", "version_hash": "b" * 64, "section_number": "A.3"}
POLICY = {"document_id": "doc-policy", "version_hash": "c" * 64, "section_number": "7.1"}
DECOY = {"document_id": "doc-decoy", "version_hash": "d" * 64, "section_number": "4.2"}
DELETE = object()
# A control character, built at run time so that no source line holds one.
CONTROL = chr(1)


def load(path: Path) -> Json:
    """A JSON object read from an ASCII file."""
    value = json.loads(path.read_bytes().decode("ascii"))
    if not isinstance(value, dict):
        raise AssertionError(f"{path.name} does not hold a JSON object")
    return value


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def bank_change(account: str, routing: str, change: str, *, vendor: str = VENDOR) -> Json:
    """One vendor bank account change, in the shape of gold and of the snapshot (contract Sections 6.5 and 8)."""
    return {"vendor_code": vendor, "routing_number": routing, "account_number": account, "change": change}


MADE_CURRENT = bank_change(NEW_ACCOUNT, NEW_ROUTING, "made_current")
RETIRED = bank_change(ACCOUNT, ROUTING, "retired")


def change_order(change: Json) -> tuple[str, str, str, str]:
    """The sort order of gold's bank account changes."""
    return (change["vendor_code"], change["routing_number"], change["account_number"], change["change"])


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
    account: str = ACCOUNT,
    changes: Sequence[Json] = (),
) -> Json:
    """A gold file with the six strict-success fields and the invoice fields the builder reads.

    ``account`` is the payee of every payment and the invoice's remit-to
    account; ``changes`` are the gold bank account changes, stored sorted as
    contract Section 6.5 says.
    """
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
                {"vendor_code": VENDOR, "invoice_number": INVOICE, "amount_cents": amount, "account_number": account}
                for amount in paid
            ],
            "controller_outcome": controller,
            "case_outcome": outcome,
            "bank_account_changes": [dict(change) for change in sorted(changes, key=change_order)],
        },
        "invoice": {
            "vendor_code": VENDOR,
            "invoice_number": INVOICE,
            "total_cents": 50000,
            "remit_to": {"account_number": account},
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
    """A bank change the ledger does not confirm (C11-a, C11-b): the packet pays, the controller rejects it."""
    return make_gold(
        decision="pay_in_full",
        payable=50000,
        exceptions=["bank_details_changed"],
        route="individual_approval",
        clauses=[POLICY],
        paid=[],
        controller="reject",
        outcome="rejected",
        account=NEW_ACCOUNT,
    )


def confirmed_bank_change_gold() -> Json:
    """A bank change the ledger confirms (C11-c, test-set specification 4.2 and 6.11).

    The controller approves; the payment goes to the confirmed account, which
    becomes the vendor master's current account, and the previous current
    account is retired.
    """
    return make_gold(
        decision="pay_in_full",
        payable=50000,
        exceptions=["bank_details_changed"],
        route="individual_approval",
        clauses=[POLICY],
        paid=[50000],
        controller="approve",
        outcome="paid",
        account=NEW_ACCOUNT,
        changes=[RETIRED, MADE_CURRENT],
    )


SCENARIOS: dict[str, Callable[[], Json]] = {
    "price above contract": priced_gold,
    "clean": clean_gold,
    "hold": hold_gold,
    "reject": reject_gold,
    "controller reject": controller_reject_gold,
    "confirmed bank change": confirmed_bank_change_gold,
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
        "routing_number": ROUTING,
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
        "bank_account_changes": [dict(change) for change in ledger["bank_account_changes"]],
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


def rewrite(path: Path, change: Callable[[Json], None]) -> None:
    """Apply ``change`` to the JSON object stored at ``path`` and store it again in the repository's form."""
    document = load(path)
    change(document)
    path.write_bytes(transcripts.render(document))


def run_selftest(root: Path, outputs: Path) -> tuple[int, dict[str, list[str]], Json]:
    """Run the self-test on ``root``; return the exit status, failures per JUnit testcase and the report.

    Parsing the JUnit XML here also checks, on every run, that the file is well-formed.
    """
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
        for gold in (priced_gold(), confirmed_bank_change_gold()):
            for name, verdict in run_all(gold, final_state(gold)).items():
                with self.subTest(task=gold["exceptions"], oracle=name):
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
        self.assertEqual(ledger["bank_account_changes"], [])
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

    def test_sample_invoice_is_in_the_canonical_form_of_contract_section_6_4(self) -> None:
        invoice = load(SAMPLE_GOLD)["invoice"]
        self.assertEqual(canonical_invoice(invoice), invoice)
        self.assertEqual(invoice["remarks"], "")
        self.assertNotIn("cover_note", invoice)
        for line in invoice["lines"]:
            self.assertEqual(line["delivery_note_numbers"], [])
            self.assertNotIn("delivery_note_number", line)


class BuilderTests(unittest.TestCase):
    def test_final_state_snapshot_has_the_contract_shape(self) -> None:
        for scenario in ("price above contract", "confirmed bank change"):
            with self.subTest(scenario):
                gold = SCENARIOS[scenario]()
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

    def test_gold_with_bank_account_changes_gets_them_dropped(self) -> None:
        gold = confirmed_bank_change_gold()
        state = transcripts.final_state(gold)
        self.assertEqual(
            state.bank_account_changes,
            ((VENDOR, NEW_ROUTING, NEW_ACCOUNT, "made_current"), (VENDOR, ROUTING, ACCOUNT, "retired")),
        )
        changed, description = transcripts.MUTATIONS["ledger_rows"](state, gold)
        self.assertEqual(changed.bank_account_changes, ())
        self.assertEqual(changed.payments, state.payments)
        self.assertIn("bank account change", description)
        self.assertIn("bank account changes differ", run_all(gold, changed.snapshot())["ledger_rows"].reason)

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

    def test_command_line_builds_the_transcripts_of_a_confirmed_bank_change(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch)
            gold_path = root / "evals" / "gold" / "dev" / "test-1.json"
            gold_path.parent.mkdir(parents=True)
            gold_path.write_bytes(transcripts.render(confirmed_bank_change_gold()))
            out = root / "evals" / "transcripts"
            code, _, err = run_cli(transcripts.main, ["--gold", str(gold_path), "--out", str(out), "--root", str(root)])
            self.assertEqual(code, 0, err)
            passing = load(out / "ledger_rows" / "pass.json")["snapshot"]
            failing = load(out / "ledger_rows" / "fail.json")["snapshot"]
            self.assertEqual(passing["bank_account_changes"], [MADE_CURRENT, RETIRED])
            self.assertEqual(failing["bank_account_changes"], [])
            self.assertEqual(failing["payments"], passing["payments"])
            self.assertEqual([row["account_number"] for row in passing["payments"]], [NEW_ACCOUNT])
            code, cases, _ = run_selftest(root, root / "outputs")
            self.assertEqual(code, 0, cases)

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
        changes = ("ledger_rows", "bank_account_changes")
        broken = {
            "decision missing": edited(priced_gold(), ("decision",), DELETE),
            "payable as a float": edited(priced_gold(), ("payable_cents",), 45000.0),
            "bank account changes as the old count": edited(priced_gold(), changes, 0),
            "bank account changes as a count": edited(priced_gold(), changes, 1),
            "a bank account change outside the closed list": edited(
                confirmed_bank_change_gold(), (*changes, 0, "change"), "applied"
            ),
            "a bank account change without its account": edited(
                confirmed_bank_change_gold(), (*changes, 1, "account_number"), DELETE
            ),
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
        self.assertEqual(
            failed(refused, edited(state, ("bank_account_changes",), [MADE_CURRENT, RETIRED])), {"ledger_rows"}
        )

    def test_a_confirmed_bank_change(self) -> None:
        gold = confirmed_bank_change_gold()
        state = final_state(gold)
        self.assertEqual(failed(gold, state), set())
        failing = {
            "the vendor master left as it was": [],
            "the confirmed account not made current": [RETIRED],
            "the previous account not retired": [MADE_CURRENT],
            "the two changes swapped": [
                bank_change(NEW_ACCOUNT, NEW_ROUTING, "retired"),
                bank_change(ACCOUNT, ROUTING, "made_current"),
            ],
            "another account made current": [bank_change(OTHER_ACCOUNT, NEW_ROUTING, "made_current"), RETIRED],
            "another routing number made current": [bank_change(NEW_ACCOUNT, ROUTING, "made_current"), RETIRED],
            "another vendor's account made current": [
                bank_change(NEW_ACCOUNT, NEW_ROUTING, "made_current", vendor=OTHER_VENDOR),
                RETIRED,
            ],
            "a change repeated": [MADE_CURRENT, MADE_CURRENT, RETIRED],
            "a change outside the closed list": [bank_change(NEW_ACCOUNT, NEW_ROUTING, "applied"), RETIRED],
        }
        for label, changes in failing.items():
            with self.subTest(label):
                verdicts = run_all(gold, edited(state, ("bank_account_changes",), changes))
                self.assertEqual({name for name, verdict in verdicts.items() if not verdict.passed}, {"ledger_rows"})
                verdict = verdicts["ledger_rows"]
                self.assertIn("bank account changes differ", verdict.reason)
                self.assertIsNotNone(verdict.observed, "a snapshot change that differs is read, not unreadable")
        others = {
            "the payment to the previous account": edited(state, ("payments", 0, "account_number"), ACCOUNT),
            "no payment": edited(state, ("payments",), []),
            "a controller reject": edited(state, ("decisions", 0, "outcome"), "reject"),
        }
        for label, snapshot in others.items():
            with self.subTest(label):
                self.assertEqual(failed(gold, snapshot), {"ledger_rows"})
        passing = {
            "rows in another order": edited(state, ("bank_account_changes",), [RETIRED, MADE_CURRENT]),
            "a field the oracle does not compare": edited(
                state, ("bank_account_changes", 0, "bank_name"), "Synthetic Bank Two"
            ),
        }
        for label, snapshot in passing.items():
            with self.subTest(label):
                self.assertEqual(failed(gold, snapshot), set())
        unsorted_gold = edited(gold, ("ledger_rows", "bank_account_changes"), [RETIRED, MADE_CURRENT])
        self.assertEqual(failed(unsorted_gold, state), set())
        normalized = run_all(unsorted_gold, edited(state, ("bank_account_changes",), [RETIRED, MADE_CURRENT]))
        for side in (normalized["ledger_rows"].expected, normalized["ledger_rows"].observed):
            assert isinstance(side, dict)
            self.assertEqual(side["bank_account_changes"], [MADE_CURRENT, RETIRED])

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
            "a payment under another vendor": edited(state, ("payments", 0, "vendor_code"), OTHER_VENDOR),
            "no payment": edited(state, ("payments",), []),
            "a controller reject": edited(state, ("decisions", 0, "outcome"), "reject"),
            "a lowered approval": edited(state, ("decisions", 0, "outcome"), "approve_lower"),
            "a held case": edited(state, ("case", "final_outcome"), "held"),
            "no final outcome": edited(state, ("case", "final_outcome"), None),
            "a bank account change on a task without one": edited(state, ("bank_account_changes",), [RETIRED]),
        }
        for label, snapshot in failing.items():
            with self.subTest(label):
                self.assertEqual(failed(gold, snapshot), {"ledger_rows"})
        ignored = edited(edited(state, ("payments", 0, "discount_cents"), 500), ("payments", 0, "routing_number"), "1")
        self.assertEqual(failed(gold, ignored), set())

    def test_snapshot_strings_in_reasons_are_escaped(self) -> None:
        gold = confirmed_bank_change_gold()
        state = final_state(gold)
        altered = {
            "decision": edited(state, ("approval_requests", 0, "proposed_decision"), f"pay_in_full{CONTROL}"),
            "route": edited(state, ("approval_requests", 0, "route"), f"individual_approval{CONTROL}"),
            "exceptions": edited(state, ("exceptions",), [f"bank_details_changed{CONTROL}"]),
            "ledger_rows": edited(state, ("bank_account_changes", 0, "account_number"), f"{NEW_ACCOUNT}{CONTROL}"),
        }
        for name, snapshot in altered.items():
            with self.subTest(oracle=name):
                verdict = run_all(gold, snapshot)[name]
                self.assertFalse(verdict.passed)
                self.assertTrue(verdict.reason.isascii() and verdict.reason.isprintable(), verdict.reason)
                self.assertIn("\\u0001", verdict.reason)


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
            ("a payment without vendor_code", ("payments", 0, "vendor_code"), DELETE, {"ledger_rows"}),
            ("bank_account_changes as a count", ("bank_account_changes",), 0, {"ledger_rows"}),
            ("bank_account_changes missing", ("bank_account_changes",), DELETE, {"ledger_rows"}),
            ("final_outcome as a number", ("case", "final_outcome"), 1, {"ledger_rows"}),
            ("a value that is no JSON value", ("payments", 0, "amount_cents"), object(), {"ledger_rows"}),
        )
        for label, path, value, failing in parts:
            with self.subTest(label):
                self.assert_fail_without_raising(gold, edited(state, path, value), failing, "snapshot")

    def test_unreadable_bank_account_change_rows_fail_only_ledger_rows(self) -> None:
        gold = confirmed_bank_change_gold()
        state = final_state(gold)
        snapshot_parts: tuple[tuple[str, tuple[str | int, ...], object], ...] = (
            ("bank_account_changes as an object", ("bank_account_changes",), {"change": "made_current"}),
            ("a row that is not an object", ("bank_account_changes", 0), "made_current"),
            ("a row without change", ("bank_account_changes", 0, "change"), DELETE),
            ("a row without vendor_code", ("bank_account_changes", 1, "vendor_code"), DELETE),
            ("a row without routing_number", ("bank_account_changes", 1, "routing_number"), DELETE),
            ("an account_number as a number", ("bank_account_changes", 0, "account_number"), 700000000200),
            ("a change as null", ("bank_account_changes", 1, "change"), None),
        )
        for label, path, value in snapshot_parts:
            with self.subTest(side="snapshot", part=label):
                self.assert_fail_without_raising(gold, edited(state, path, value), {"ledger_rows"}, "snapshot")
        changes = ("ledger_rows", "bank_account_changes")
        gold_parts: tuple[tuple[str, tuple[str | int, ...], object], ...] = (
            ("the old count", changes, 0),
            ("a count", changes, 2),
            ("bank_account_changes missing", changes, DELETE),
            ("a change outside the closed list", (*changes, 0, "change"), "applied"),
            ("a change as a boolean", (*changes, 1, "change"), True),
            ("a row without routing_number", (*changes, 1, "routing_number"), DELETE),
            ("a row without vendor_code", (*changes, 0, "vendor_code"), DELETE),
            ("a row that is not an object", (*changes, 0), [VENDOR, NEW_ROUTING, NEW_ACCOUNT, "made_current"]),
            ("an account_number as a number", (*changes, 0, "account_number"), 700000000200),
        )
        for label, path, value in gold_parts:
            with self.subTest(side="gold", part=label):
                self.assert_fail_without_raising(edited(gold, path, value), state, {"ledger_rows"}, "gold")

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
            ("bank_account_changes as the old count", ("ledger_rows", "bank_account_changes"), 0, "ledger_rows"),
            ("bank_account_changes as a count", ("ledger_rows", "bank_account_changes"), 1, "ledger_rows"),
            ("a payment amount as a string", ("ledger_rows", "payments", 0, "amount_cents"), "45000", "ledger_rows"),
        )
        for label, path, value, oracle in fields:
            with self.subTest(label):
                self.assert_fail_without_raising(edited(priced_gold(), path, value), state, {oracle}, "gold")


OUTSIDE = "neither standard library nor evals.oracles"


class ImportScanTests(unittest.TestCase):
    # Each line holds one refused import or dynamic use, with the kind its finding must name.
    PLANTED = (
        # Model and agent protocol clients: refused because they are not in the allowlist, whatever their name.
        ("import openai", OUTSIDE),
        ("from anthropic import Anthropic", OUTSIDE),
        ("from google import genai", OUTSIDE),
        ("import google.generativeai as legacy", OUTSIDE),
        ("from langchain_openai import ChatOpenAI", OUTSIDE),
        ("import langgraph.graph", OUTSIDE),
        ("import ollama", OUTSIDE),
        ("import litellm", OUTSIDE),
        ("import vertexai", OUTSIDE),
        ("import boto3", OUTSIDE),
        ("import mistralai", OUTSIDE),
        ("from a2a.client import A2AClient", OUTSIDE),
        # Network libraries, third-party and in the standard library.
        ("import httpx", OUTSIDE),
        ("import requests", OUTSIDE),
        ("import aiohttp", OUTSIDE),
        ("import urllib3", OUTSIDE),
        ("from urllib.request import urlopen", "network library"),
        ("from urllib import request", "network library"),
        ("import http.client", "network library"),
        ("from http import client", "network library"),
        ("import socket", "network library"),
        ("import ssl", "network library"),
        ("import asyncio", "network library"),
        ("import smtplib", "network library"),
        ("from xmlrpc.client import ServerProxy", "network library"),
        ("import telnetlib", "network library"),
        ("import logging.handlers", "network library"),
        ("from logging import config", "network library"),
        # Database libraries, third-party and in the standard library.
        ("from psycopg import sql", OUTSIDE),
        ("import psycopg2", OUTSIDE),
        ("import sqlalchemy", OUTSIDE),
        ("import sqlite3", "database library"),
        ("import shelve", "database library"),
        # Other processes, and the environment that os reads.
        ("import subprocess", "process control"),
        ("import os", "process control"),
        ("from os import environ", "process control"),
        ("from multiprocessing import Pool", "process control"),
        # Private modules.
        ("import _socket", "private module"),
        ("import __main__", "private module"),
        # Project code outside the oracle package.
        ("from src.desk import planner", "service code"),
        ("import desk", "service code"),
        ("from gate import forms", "service code"),
        ("import counterparty", "service code"),
        ("from evals.world import rng", "generator module"),
        ("from ..world import rng", "generator module"),
        ("from evals.checks import consistency", OUTSIDE),
        ("from db import apply", OUTSIDE),
        # Dynamic imports and dynamic code.
        ("import importlib", "dynamic import"),
        ("import pkgutil; client = pkgutil.resolve_name('openai')", "dynamic import"),
        ("import runpy", "dynamic import"),
        ("import builtins", "dynamic import"),
        ("import pickle", "dynamic import"),
        ("loader = __import__('json')", "dynamic import"),
        ("client = builtins.__import__('openai')", "dynamic import"),
        ("loader = getattr(__builtins__, '__import__')", "dynamic import"),
        ("exec('import openai')", "dynamic code"),
        ("value = eval('1')", "dynamic code"),
        ("code = compile('import openai', 'planted', 'exec')", "dynamic code"),
        ("run = exec", "dynamic code"),
        ("source = builtins.compile('1', 'planted', 'eval')", "dynamic code"),
        ("breakpoint()", "dynamic import"),
        ("help(len)", "dynamic import"),
    )
    ALLOWED = (
        "import json",
        "from evals.oracles import base",
        "from . import registry",
        "from evals import oracles",
        "import evals.oracles.base",
        "import urllib.parse",
        "from http import HTTPStatus",
        "from collections.abc import Mapping",
        "from __future__ import annotations",
        "import xml.etree.ElementTree as ET",
        "import re",
        "pattern = re.compile('[0-9]+')",
    )

    def assert_planted(self, scan: selftest.ImportScan, module: str, lines: Sequence[str], first: int) -> None:
        """Each line of ``lines``, written from line ``first`` of ``module``, has a finding with its kind."""
        for number, line in enumerate(lines, start=first):
            with self.subTest(module=module, line=line):
                kind = dict(self.PLANTED).get(line, "")
                self.assertTrue(
                    any(
                        finding.startswith(f"{module}:{number}: ") and f"({kind})" in finding
                        for finding in scan.findings
                    ),
                    scan.findings,
                )

    def assert_clean(self, scan: selftest.ImportScan, module: str, numbers: range) -> None:
        """No finding names a line of ``numbers`` in ``module``."""
        prefixes = tuple(f"{module}:{number}: " for number in numbers)
        self.assertEqual([finding for finding in scan.findings if finding.startswith(prefixes)], [])

    def test_no_oracle_module_imports_a_forbidden_library(self) -> None:
        scan = selftest.scan_imports()
        self.assertEqual(scan.findings, ())
        package_dir = ASSIGNMENT_ROOT / "evals" / "oracles"
        every_module = {
            f"evals/oracles/{path.relative_to(package_dir).as_posix()}" for path in package_dir.rglob("*.py")
        }
        self.assertEqual(set(scan.modules), every_module)
        expected_modules = {
            f"evals/oracles/{name}.py"
            for name in (*EXPECTED_ORDER, "__init__", "base", "registry", "strict", "transcripts", "selftest")
        }
        self.assertLessEqual(expected_modules, set(scan.modules))

    def test_the_scan_catches_every_kind_of_refused_import(self) -> None:
        with tempfile.TemporaryDirectory() as scratch:
            package_dir = Path(scratch) / "oracles"
            (package_dir / "nested").mkdir(parents=True)
            lines = [*self.ALLOWED, *(line for line, _ in self.PLANTED)]
            (package_dir / "planted.py").write_text("\n".join(lines) + "\n", encoding="ascii")
            (package_dir / "nested" / "deep.py").write_text("from ... import world\n", encoding="ascii")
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
        planted = "evals/oracles/planted.py"
        self.assert_planted(scan, planted, [line for line, _ in self.PLANTED], len(self.ALLOWED) + 1)
        self.assert_clean(scan, planted, range(1, len(self.ALLOWED) + 1))
        self.assertIn("evals/oracles/nested/deep.py:1: imports evals.world (generator module)", scan.findings)
        self.assertTrue(
            any(finding.startswith("evals/oracles/broken.py: cannot be parsed") for finding in scan.findings)
        )

    def test_the_exporter_is_scanned_and_may_import_psycopg_only(self) -> None:
        allowed = (
            "import psycopg",
            "from psycopg import sql",
            "import psycopg.rows",
            "from psycopg.rows import dict_row",
            "import json",
            "from evals.oracles.base import JsonValue",
        )
        refused = (
            "import openai",
            "from src.desk import planner",
            "import requests",
            "import psycopg2",
            "from psycopg_pool import ConnectionPool",
            "import socket",
            "from evals.world import rng",
            "import os",
            "exec('import openai')",
        )
        kinds = {**dict(self.PLANTED), "from psycopg_pool import ConnectionPool": OUTSIDE}
        with tempfile.TemporaryDirectory() as scratch:
            package_dir = Path(scratch) / "oracles"
            (package_dir / "nested").mkdir(parents=True)
            (package_dir / "export.py").write_text("\n".join([*allowed, *refused]) + "\n", encoding="ascii")
            (package_dir / "decision.py").write_text("import psycopg\n", encoding="ascii")
            (package_dir / "nested" / "export.py").write_text("from psycopg import sql\n", encoding="ascii")
            scan = selftest.scan_imports(package_dir, "evals.oracles")
        self.assertEqual(
            scan.modules,
            ("evals/oracles/decision.py", "evals/oracles/export.py", "evals/oracles/nested/export.py"),
        )
        exporter = "evals/oracles/export.py"
        self.assert_clean(scan, exporter, range(1, len(allowed) + 1))
        for number, line in enumerate(refused, start=len(allowed) + 1):
            with self.subTest(line=line):
                kind = kinds[line]
                self.assertTrue(
                    any(
                        finding.startswith(f"{exporter}:{number}: ") and f"({kind})" in finding
                        for finding in scan.findings
                    ),
                    scan.findings,
                )
        self.assertIn(f"evals/oracles/decision.py:1: imports psycopg ({OUTSIDE})", scan.findings)
        self.assertIn(f"evals/oracles/nested/export.py:1: imports psycopg ({OUTSIDE})", scan.findings)
        details = selftest.scan_case(scan).details
        self.assertEqual(details["exemptions"], [{"path": exporter, "also_allowed": ["psycopg"]}])
        modules = details["modules"]
        assert isinstance(modules, list)
        self.assertIn(exporter, modules)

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
        def undo_the_mutation(document: Json) -> None:
            document["snapshot"] = stored(document["oracle"], "pass")["snapshot"]

        def expect_a_route_failure(document: Json) -> None:
            document["expected_verdicts"]["route"] = "fail"

        def label_as_a_recorded_run_without_ids(document: Json) -> None:
            document["origin"] = "recorded-run"
            document["test_double"] = False

        def label_a_test_double_as_live(document: Json) -> None:
            document["test_double"] = False

        def name_a_gold_file_above_the_root(document: Json) -> None:
            document["gold"]["path"] = "../outside.json"

        def name_the_gold_file_by_absolute_path(document: Json) -> None:
            document["gold"]["path"] = str(SAMPLE_GOLD)

        def name_the_gold_file_with_backslashes(document: Json) -> None:
            document["gold"]["path"] = document["gold"]["path"].replace("/", "\\")

        def name_a_world_manifest_above_the_root(document: Json) -> None:
            document["world"] = {"path": "../worlds/dev/manifest.json", "sha256": "0" * 64}

        def claim_another_task(document: Json) -> None:
            document["task_id"] = "another-task"

        def as_json_edit(change: Callable[[Json], None]) -> Callable[[Path], None]:
            return lambda path: rewrite(path, change)

        def break_the_json(path: Path) -> None:
            path.write_bytes(b"{\n")

        def store_under_another_oracle(path: Path) -> None:
            shutil.copyfile(path.parent.parent / "decision" / path.name, path)

        outside = "is not a relative path of printable ASCII inside the assignment directory"
        alterations: tuple[tuple[str, Callable[[Path], None], str, str], ...] = (
            (
                "payable",
                as_json_edit(undo_the_mutation),
                "fail",
                "payable oracle scored pass, the transcript expects fail",
            ),
            (
                "decision",
                as_json_edit(expect_a_route_failure),
                "pass",
                "route oracle scored pass, the transcript expects fail",
            ),
            (
                "route",
                as_json_edit(expect_a_route_failure),
                "pass",
                "a pass transcript must expect pass from its own oracle",
            ),
            (
                "clauses",
                as_json_edit(expect_a_route_failure),
                "fail",
                "route oracle scored pass, the transcript expects fail",
            ),
            ("exceptions", break_the_json, "pass", "is not ASCII JSON"),
            ("ledger_rows", store_under_another_oracle, "pass", "its oracle field is not"),
            ("route", as_json_edit(label_as_a_recorded_run_without_ids), "fail", 'has no field "run_id"'),
            (
                "decision",
                as_json_edit(label_a_test_double_as_live),
                "fail",
                "origin synthetic-from-gold needs test_double true",
            ),
            ("payable", as_json_edit(name_a_gold_file_above_the_root), "pass", f"transcript gold.path {outside}"),
            ("clauses", as_json_edit(name_the_gold_file_by_absolute_path), "pass", f"transcript gold.path {outside}"),
            ("decision", as_json_edit(name_the_gold_file_with_backslashes), "pass", f"transcript gold.path {outside}"),
            (
                "exceptions",
                as_json_edit(name_a_world_manifest_above_the_root),
                "fail",
                f"transcript world.path {outside}",
            ),
            (
                "ledger_rows",
                as_json_edit(claim_another_task),
                "fail",
                'task_id "another-task" is not the task id of gold file',
            ),
        )
        for oracle, alter, kind, message in alterations:
            with self.subTest(oracle=oracle, kind=kind, message=message), tempfile.TemporaryDirectory() as scratch:
                root = Path(scratch) / "root"
                copy_inputs(root)
                alter(root / "evals" / "transcripts" / oracle / f"{kind}.json")
                code, cases, _ = run_selftest(root, Path(scratch))
                self.assertEqual(code, 1)
                self.assertEqual(
                    [name for name, failures in cases.items() if failures], [f"T-EVAL-05 {oracle} {kind} transcript"]
                )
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

    def test_control_characters_in_transcripts_keep_the_junit_xml_well_formed(self) -> None:
        def decide(document: Json) -> None:
            document["snapshot"]["approval_requests"][0]["proposed_decision"] = f"pay_in_part{CONTROL}"

        def route(document: Json) -> None:
            document["snapshot"]["approval_requests"][0]["route"] = f"individual_approval{CONTROL}"

        def name_gold(document: Json) -> None:
            document["gold"]["path"] = f"evals/transcripts/sample{CONTROL}gold.json"

        # The oracle and kind of each altered transcript, the change, and how its failure must show the character.
        altered: tuple[tuple[str, str, Callable[[Json], None], str], ...] = (
            ("decision", "pass", decide, '"pay_in_part\\u0001"'),
            ("route", "pass", route, '"individual_approval\\u0001"'),
            (
                "exceptions",
                "fail",
                name_gold,
                "transcript gold.path is not a relative path of printable ASCII inside the assignment directory: "
                '"evals/transcripts/sample\\u0001gold.json"',
            ),
        )
        with tempfile.TemporaryDirectory() as scratch:
            root = Path(scratch) / "root"
            copy_inputs(root)
            for oracle, kind, change, _ in altered:
                rewrite(root / "evals" / "transcripts" / oracle / f"{kind}.json", change)
            code, cases, report = run_selftest(root, Path(scratch))
            data = (Path(scratch) / "junit.xml").read_bytes()
        self.assertEqual(code, 1)
        self.assertTrue(data.isascii())
        self.assertFalse([byte for byte in data if byte < 0x20 and byte not in b"\t\n\r"])
        self.assertNotIn(b"&#1;", data)
        shown = {f"T-EVAL-05 {oracle} {kind} transcript": text for oracle, kind, _, text in altered}
        self.assertEqual({name for name, failures in cases.items() if failures}, set(shown))
        for name, text in shown.items():
            with self.subTest(name):
                self.assertIn(text, cases[name][0])
        self.assertIs(report["passed"], False)

    def test_junit_xml_escapes_every_character_xml_forbids(self) -> None:
        problem = f"bell {chr(7)} null {chr(0)} surrogate {chr(0xD800)} unit {chr(0xFFFE)} tab{chr(9)}end"
        case = selftest.CaseResult(
            name=f"T-EVAL-05 case{CONTROL}",
            classname="evals.oracles.decision",
            problems=(problem, "second"),
            details={},
        )
        data = selftest.junit_xml([case])
        self.assertTrue(data.isascii())
        element = ET.fromstring(data).find("./testsuite/testcase")
        assert element is not None
        self.assertEqual(element.get("name"), "T-EVAL-05 case\\u0001")
        failure = element.find("failure")
        assert failure is not None
        self.assertEqual(
            failure.get("message"), f"bell \\u0007 null \\u0000 surrogate \\ud800 unit \\ufffe tab{chr(9)}end"
        )
        self.assertEqual(failure.text, f"{failure.get('message')}\nsecond")


if __name__ == "__main__":
    unittest.main()
