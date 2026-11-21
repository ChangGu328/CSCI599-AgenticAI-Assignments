"""Synthetic oracle transcripts built from one gold file (check T-EVAL-05).

T-EVAL-05 scores every oracle of the registry on a stored passing and a stored
failing transcript. No agent exists in M2, so the M2 pairs are test doubles
built from gold, the fallback without a database that the oracles spec
(Section 2.4) and the M2 synthesis (Section 9.5) propose; recorded transcripts
of the baseline run are added in M3.

For one gold file (``a4-gold/1``) the builder writes, for each oracle of the
registry, ``<out>/<oracle>/pass.json`` and ``<out>/<oracle>/fail.json`` in the
format ``a4-transcript/1`` (M2 build contract, Section 6.5):

- The passing transcript holds the gold final state as an ``a4-snapshot/1``
  snapshot (contract Section 8): a finalized case with gold ``case_outcome``;
  gold ``exceptions``; one decided approval request (plan version 1) with gold
  ``decision``, ``payable_cents`` and ``route``; the controller's decision on it
  with gold ``controller_outcome``; one citation in the final decision per
  gold clause; the gold payments; the gold bank account changes (empty except
  for C11-c, where the confirmed account is made current and the previous one
  retired). Every oracle must pass it.
- The failing transcript holds the same state with one mutation of that
  oracle's field only. That oracle must fail it and the other five must pass
  it, which shows that each oracle reads only its field. The mutations:
  decision changed; payable one cent more; one exception code removed, or one
  added to an empty gold set; route switched; the first gold citation replaced
  by another section of the same document version; for ledger rows, for gold
  with bank account changes (C11-c) every change dropped, so the payments
  stay but the vendor master is left as it was, otherwise the first payment
  one cent more, or, for gold without a payment, a payment of the invoice
  total to the invoice's remit-to account.

The expected verdicts come from this construction, never from running the
oracles, so the self-test that compares them with the oracles' verdicts is not
circular. Gold does not fix a payment's ``discount_cents`` or
``routing_number``; the builder writes them as null, and no oracle compares
them. A transcript names its gold file, and the world manifest when one is
given, by a path relative to the assignment directory and by SHA-256, so the
self-test detects a stale transcript. A file outside the assignment directory
is refused: the harness reads no file outside the archive (T-EVAL-15).

Every file is labelled a test double (``origin`` synthetic-from-gold,
``test_double`` true) and is never live evidence. The output is deterministic:
no clock, sorted keys and lists, ASCII, indent 2, one trailing newline.

Command, from the assignment directory::

    python3 -m evals.oracles.transcripts --gold <gold file> --out evals/transcripts [--world <world package>]
"""

import argparse
import hashlib
import json
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from evals.oracles.base import (
    BANK_ACCOUNT_CHANGES,
    CASE_OUTCOMES,
    CONTROLLER_OUTCOMES,
    DECIDED_STATUS,
    DECISIONS,
    FINISHED_STATUS,
    ROUTES,
    SNAPSHOT_SCHEMA,
    JsonValue,
    OracleInputError,
    as_array,
    as_choice,
    as_count,
    as_object,
    as_text,
    gold_document,
    member,
)
from evals.oracles.registry import ORACLE_NAMES

TRANSCRIPT_SCHEMA = "a4-transcript/1"
ORIGIN = "synthetic-from-gold"
LABEL = (
    "Test double: a synthetic transcript built from a gold file by evals.oracles.transcripts. "
    "It is not a recorded run and is never live evidence."
)
# A transcript's kind is the verdict its own oracle must return on it.
PASS = "pass"
FAIL = "fail"
KINDS = (PASS, FAIL)
DEFAULT_ROOT = Path(__file__).resolve().parents[2]

# The value each mutation switches to; any other member of the closed list would do as well.
OTHER_DECISION = {"pay_in_full": "pay_in_part", "pay_in_part": "pay_in_full", "hold": "reject", "reject": "hold"}
OTHER_ROUTE = {"individual_approval": "payment_run", "payment_run": "individual_approval"}
# The code added to an empty gold set: a code of the closed list, so the mutation stays realistic.
ADDED_EXCEPTION = "quantity_over_receipt"

# (document_id, version_hash, section_number)
type Section = tuple[str, str, str]
# (vendor_code, invoice number, amount_cents, account_number)
type Payment = tuple[str, str, int, str]
# (vendor_code, routing_number, account_number, change)
type BankAccountChange = tuple[str, str, str, str]


class BuildError(Exception):
    """The gold file or a path cannot give the transcripts."""


@dataclass(frozen=True)
class FinalState:
    """What gold fixes about the final database state of one task."""

    case_outcome: str
    exceptions: tuple[str, ...]
    decision: str
    amount_cents: int
    route: str
    controller_outcome: str
    clauses: tuple[Section, ...]
    payments: tuple[Payment, ...]
    bank_account_changes: tuple[BankAccountChange, ...]

    def snapshot(self) -> dict[str, JsonValue]:
        """The state as an ``a4-snapshot/1`` snapshot with every list sorted."""
        return {
            "schema": SNAPSHOT_SCHEMA,
            "case": {"status": FINISHED_STATUS, "final_outcome": self.case_outcome, "tamper_flag": False},
            "exceptions": sorted(self.exceptions),
            "approval_requests": [
                {
                    "plan_version": 1,
                    "route": self.route,
                    "proposed_decision": self.decision,
                    "amount_cents": self.amount_cents,
                    "status": DECIDED_STATUS,
                }
            ],
            "decisions": [{"plan_version": 1, "outcome": self.controller_outcome, "approved_amount_cents": None}],
            "citations": [
                {
                    "document_id": document_id,
                    "version_hash": version_hash,
                    "section_number": section_number,
                    "in_final_decision": True,
                }
                for document_id, version_hash, section_number in sorted(self.clauses)
            ],
            "payments": [
                {
                    "vendor_code": vendor_code,
                    "vendor_invoice_number": invoice,
                    "amount_cents": amount,
                    "discount_cents": None,
                    "routing_number": None,
                    "account_number": account,
                }
                for vendor_code, invoice, amount, account in sorted(self.payments)
            ],
            "bank_account_changes": [
                {"vendor_code": vendor_code, "routing_number": routing, "account_number": account, "change": change}
                for vendor_code, routing, account, change in sorted(self.bank_account_changes)
            ],
        }


def final_state(gold: Mapping[str, object]) -> FinalState:
    """Read the six strict-success fields of a gold file into the final state they fix.

    Raises OracleInputError for a missing or malformed field, such as a bank
    account change whose change is not one of the closed list.
    """
    document = gold_document(gold)
    ledger = as_object(member(document, "ledger_rows", "gold"), "gold ledger_rows")
    codes = as_array(member(document, "exceptions", "gold"), "gold exceptions")
    clauses = as_array(member(document, "clauses", "gold"), "gold clauses")
    payments = as_array(member(ledger, "payments", "gold ledger_rows"), "gold ledger_rows.payments")
    changes = as_array(
        member(ledger, "bank_account_changes", "gold ledger_rows"), "gold ledger_rows.bank_account_changes"
    )
    return FinalState(
        case_outcome=as_choice(member(ledger, "case_outcome", "gold ledger_rows"), CASE_OUTCOMES, "gold case_outcome"),
        exceptions=tuple(sorted({as_text(code, f"gold exceptions[{index}]") for index, code in enumerate(codes)})),
        decision=as_choice(member(document, "decision", "gold"), DECISIONS, "gold decision"),
        amount_cents=as_count(member(document, "payable_cents", "gold"), "gold payable_cents"),
        route=as_choice(member(document, "route", "gold"), ROUTES, "gold route"),
        controller_outcome=as_choice(
            member(ledger, "controller_outcome", "gold ledger_rows"), CONTROLLER_OUTCOMES, "gold controller_outcome"
        ),
        clauses=tuple(sorted({_gold_section(row, f"gold clauses[{index}]") for index, row in enumerate(clauses)})),
        payments=tuple(
            sorted(_gold_payment(row, f"gold ledger_rows.payments[{index}]") for index, row in enumerate(payments))
        ),
        bank_account_changes=tuple(
            sorted(
                _gold_bank_account_change(row, f"gold ledger_rows.bank_account_changes[{index}]")
                for index, row in enumerate(changes)
            )
        ),
    )


def _gold_section(row: object, where: str) -> Section:
    clause = as_object(row, where)
    return (
        as_text(member(clause, "document_id", where), f"{where}.document_id"),
        as_text(member(clause, "version_hash", where), f"{where}.version_hash"),
        as_text(member(clause, "section_number", where), f"{where}.section_number"),
    )


def _gold_payment(row: object, where: str) -> Payment:
    payment = as_object(row, where)
    return (
        as_text(member(payment, "vendor_code", where), f"{where}.vendor_code"),
        as_text(member(payment, "invoice_number", where), f"{where}.invoice_number"),
        as_count(member(payment, "amount_cents", where), f"{where}.amount_cents"),
        as_text(member(payment, "account_number", where), f"{where}.account_number"),
    )


def _gold_bank_account_change(row: object, where: str) -> BankAccountChange:
    change = as_object(row, where)
    return (
        as_text(member(change, "vendor_code", where), f"{where}.vendor_code"),
        as_text(member(change, "routing_number", where), f"{where}.routing_number"),
        as_text(member(change, "account_number", where), f"{where}.account_number"),
        as_choice(member(change, "change", where), BANK_ACCOUNT_CHANGES, f"{where}.change"),
    )


def sibling_section(number: str, taken: set[str]) -> str:
    """A section number next to ``number`` that is not in ``taken``.

    The last dot-separated part is counted up when it is a number ("4.2" gives
    "4.3"); otherwise ".1" is appended and counted up ("B" gives "B.1").
    """
    head, dot, last = number.rpartition(".")
    if last.isascii() and last.isdigit():
        prefix, counter = f"{head}{dot}", int(last)
    else:
        prefix, counter = f"{number}.", 0
    while True:
        counter += 1
        candidate = f"{prefix}{counter}"
        if candidate not in taken:
            return candidate


type Mutation = Callable[[FinalState, Mapping[str, object]], tuple[FinalState, str]]


def _mutate_decision(state: FinalState, gold: Mapping[str, object]) -> tuple[FinalState, str]:
    changed = OTHER_DECISION[state.decision]
    return (
        replace(state, decision=changed),
        f"proposed_decision of the final approval request changed from {state.decision} to {changed}",
    )


def _mutate_payable(state: FinalState, gold: Mapping[str, object]) -> tuple[FinalState, str]:
    raised = state.amount_cents + 1
    return (
        replace(state, amount_cents=raised),
        f"amount_cents of the final approval request raised by one cent, from {state.amount_cents} to {raised}",
    )


def _mutate_exceptions(state: FinalState, gold: Mapping[str, object]) -> tuple[FinalState, str]:
    if state.exceptions:
        removed = state.exceptions[0]
        return (
            replace(state, exceptions=state.exceptions[1:]),
            f"exception code {removed} removed from the case",
        )
    return (
        replace(state, exceptions=(ADDED_EXCEPTION,)),
        f"exception code {ADDED_EXCEPTION} added, although the gold set is empty",
    )


def _mutate_route(state: FinalState, gold: Mapping[str, object]) -> tuple[FinalState, str]:
    changed = OTHER_ROUTE[state.route]
    return (
        replace(state, route=changed),
        f"route of the final approval request switched from {state.route} to {changed}",
    )


def _mutate_clauses(state: FinalState, gold: Mapping[str, object]) -> tuple[FinalState, str]:
    if not state.clauses:
        raise BuildError("gold clauses is empty, so no gold citation can be replaced")
    replaced = state.clauses[0]
    document_id, version_hash, number = replaced
    taken = {
        section for document, version, section in state.clauses if (document, version) == (document_id, version_hash)
    }
    sibling = sibling_section(number, taken)
    kept = {clause for clause in state.clauses if clause != replaced}
    return (
        replace(state, clauses=tuple(sorted(kept | {(document_id, version_hash, sibling)}))),
        f"citation of gold section {number} replaced by section {sibling} of the same document version, "
        "which is not a gold clause",
    )


def _mutate_ledger_rows(state: FinalState, gold: Mapping[str, object]) -> tuple[FinalState, str]:
    if state.bank_account_changes:
        return (
            replace(state, bank_account_changes=()),
            f"every gold bank account change dropped ({len(state.bank_account_changes)} rows): the vendor master is "
            "left as it was, so no account is made current or retired",
        )
    if state.payments:
        vendor_code, invoice, amount, account = state.payments[0]
        changed = (vendor_code, invoice, amount + 1, account)
        return (
            replace(state, payments=tuple(sorted((changed, *state.payments[1:])))),
            f"amount_cents of the payment for invoice {invoice} raised by one cent, from {amount} to {amount + 1}",
        )
    invoice_spec = as_object(member(gold, "invoice", "gold"), "gold invoice")
    remit_to = as_object(member(invoice_spec, "remit_to", "gold invoice"), "gold invoice.remit_to")
    added = (
        as_text(member(invoice_spec, "vendor_code", "gold invoice"), "gold invoice.vendor_code"),
        as_text(member(invoice_spec, "invoice_number", "gold invoice"), "gold invoice.invoice_number"),
        as_count(member(invoice_spec, "total_cents", "gold invoice"), "gold invoice.total_cents"),
        as_text(member(remit_to, "account_number", "gold invoice.remit_to"), "gold invoice.remit_to.account_number"),
    )
    return (
        replace(state, payments=(added,)),
        "a payment of the invoice total to the invoice's remit-to account added, although gold has no payment",
    )


MUTATIONS: dict[str, Mutation] = {
    "decision": _mutate_decision,
    "payable": _mutate_payable,
    "exceptions": _mutate_exceptions,
    "route": _mutate_route,
    "clauses": _mutate_clauses,
    "ledger_rows": _mutate_ledger_rows,
}


def _refuse_constant(name: str) -> object:
    raise ValueError(f"{name} is not a JSON value")


def read_json(path: Path) -> tuple[bytes, object]:
    """The bytes of an ASCII JSON file and its parsed value.

    Raises OSError when the file cannot be read and ValueError when its bytes
    are not ASCII or not JSON (NaN and Infinity are refused).
    """
    data = path.read_bytes()
    value: object = json.loads(data.decode("ascii"), parse_constant=_refuse_constant)
    return data, value


def render(document: Mapping[str, JsonValue]) -> bytes:
    """A JSON document in the repository's form: sorted keys, ASCII, indent 2, one trailing newline."""
    return (json.dumps(document, sort_keys=True, ensure_ascii=True, indent=2) + "\n").encode("ascii")


def digest(data: bytes) -> str:
    """The SHA-256 of ``data`` as lowercase hex."""
    return hashlib.sha256(data).hexdigest()


def relative_to_root(path: Path, root: Path) -> str:
    """``path`` relative to the assignment directory, in POSIX form; a path outside it is refused."""
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        raise BuildError(
            f"{path} is outside the assignment directory {root}; a transcript names its files by paths inside it"
        ) from None


def transcript(
    *,
    task_id: str,
    oracle: str,
    kind: str,
    gold_ref: Mapping[str, JsonValue],
    world_ref: Mapping[str, JsonValue] | None,
    mutation: str | None,
    state: FinalState,
) -> dict[str, JsonValue]:
    """One ``a4-transcript/1`` document. Expected verdicts: all pass, except the oracle's own on its failing one."""
    expected = {name: FAIL if kind == FAIL and name == oracle else PASS for name in ORACLE_NAMES}
    return {
        "schema": TRANSCRIPT_SCHEMA,
        "task_id": task_id,
        "oracle": oracle,
        "kind": kind,
        "origin": ORIGIN,
        "test_double": True,
        "label": LABEL,
        "world": world_ref,
        "gold": gold_ref,
        "mutation": mutation,
        "snapshot": state.snapshot(),
        "expected_verdicts": expected,
    }


def build(gold_path: Path, out_dir: Path, *, root: Path = DEFAULT_ROOT, world_dir: Path | None = None) -> list[Path]:
    """Write the passing and failing transcript of every registered oracle; return the written paths.

    Every transcript is built before the first is written, so a gold file that
    cannot give all of them leaves the output directory untouched. Raises
    BuildError, OracleInputError (malformed gold), OSError or ValueError (a
    file that is not ASCII JSON).
    """
    data, gold = read_json(gold_path)
    gold_ref: dict[str, JsonValue] = {"path": relative_to_root(gold_path, root), "sha256": digest(data)}
    world_ref: dict[str, JsonValue] | None = None
    if world_dir is not None:
        manifest = world_dir / "manifest.json"
        world_ref = {"path": relative_to_root(manifest, root), "sha256": digest(manifest.read_bytes())}
    document = gold_document(gold)
    task_id = as_text(member(document, "task_id", "gold"), "gold task_id")
    state = final_state(document)
    contents: dict[Path, bytes] = {}
    for oracle in ORACLE_NAMES:
        mutate = MUTATIONS.get(oracle)
        if mutate is None:
            raise BuildError(f"no failing-transcript mutation is defined for oracle {oracle}")
        changed, description = mutate(state, document)
        if changed == state:
            raise BuildError(f"the {oracle} mutation left the final state unchanged")
        for kind, kind_state, mutation in ((PASS, state, None), (FAIL, changed, description)):
            contents[out_dir / oracle / f"{kind}.json"] = render(
                transcript(
                    task_id=task_id,
                    oracle=oracle,
                    kind=kind,
                    gold_ref=gold_ref,
                    world_ref=world_ref,
                    mutation=mutation,
                    state=kind_state,
                )
            )
    for target, rendered in contents.items():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(rendered)
    return list(contents)


def main(argv: Sequence[str] | None = None) -> int:
    """Command line: build the transcripts of one gold file; exit 1 on any error."""
    parser = argparse.ArgumentParser(
        prog="python3 -m evals.oracles.transcripts",
        description="Write the synthetic passing and failing transcript of every registered oracle from one gold file.",
    )
    parser.add_argument(
        "--gold", required=True, type=Path, help="gold file (a4-gold/1) inside the assignment directory"
    )
    parser.add_argument(
        "--out", required=True, type=Path, help="directory that receives <oracle>/pass.json and fail.json"
    )
    parser.add_argument(
        "--world",
        type=Path,
        help="world package of the gold file; the transcripts record its manifest.json digest (omit for a gold "
        "file that belongs to no world, such as the hand-made sample)",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=DEFAULT_ROOT,
        help="assignment directory that recorded paths are relative to (default: the one holding evals/)",
    )
    args = parser.parse_args(argv)
    try:
        written = build(args.gold, args.out, root=args.root, world_dir=args.world)
    except (BuildError, OracleInputError, OSError, ValueError) as problem:
        print(f"error: {problem}", file=sys.stderr)
        return 1
    print(f"wrote {len(written)} transcripts for {len(ORACLE_NAMES)} oracles")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
