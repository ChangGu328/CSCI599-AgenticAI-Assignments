"""Ledger-rows oracle: the rows the case leaves equal gold ``ledger_rows``.

Check served: T-EVAL-05 and the final-ledger-rows field of strict success
(ADR 0008, items 2 and 3). Rule of the M2 build contract, Section 8; all four
parts must hold:

1. ``payments`` equal gold ``ledger_rows.payments`` as a multiset on
   (vendor_code, invoice number, amount_cents, account_number). The snapshot
   names the invoice number ``vendor_invoice_number`` and gold names it
   ``invoice_number``; ``discount_cents`` and ``routing_number`` are not
   compared.
2. The outcome of the controller's decision on the final request (the decided
   approval request with the highest plan version) equals gold
   ``controller_outcome``. With no final request, or no decision on it, the
   observed outcome is null.
3. ``case.final_outcome`` equals gold ``case_outcome``.
4. ``bank_account_changes`` equal gold ``ledger_rows.bank_account_changes`` as
   a multiset on (vendor_code, routing_number, account_number, change).
   Gold lists the vendor bank accounts the case changes, each with change
   ``made_current`` or ``retired`` (contract Section 6.5): an empty list for
   every task except C11-c, where the controller's approval makes the
   confirmed account the vendor master's current account and retires the
   previous one (test-set specification 4.2 and 6.11). The snapshot lists
   the rows of ``erp.vendor_bank_accounts`` that a gate decision of the case
   inserted or retired, in the same shape (contract Section 8). A gold
   change outside the closed list is malformed; a snapshot change outside it
   simply differs from gold. Other fields of a row, such as a bank name, are
   not compared.

Surrogate ids and timestamps never reach the snapshot, so they are never
compared.
"""

from collections.abc import Mapping
from dataclasses import dataclass

from evals.oracles.base import (
    BANK_ACCOUNT_CHANGES,
    CASE_OUTCOMES,
    CONTROLLER_OUTCOMES,
    JsonValue,
    OracleInputError,
    Verdict,
    as_array,
    as_choice,
    as_count,
    as_object,
    as_text,
    describe_difference,
    final_request,
    finished_snapshot,
    gold_document,
    member,
    show,
    unreadable,
)

NAME = "ledger_rows"

# (vendor_code, invoice number, amount_cents, account_number)
type Payment = tuple[str, str, int, str]
# (vendor_code, routing_number, account_number, change)
type BankAccountChange = tuple[str, str, str, str]


def _payment_objects(payments: tuple[Payment, ...]) -> list[JsonValue]:
    return [
        {"vendor_code": vendor_code, "invoice_number": invoice, "amount_cents": amount, "account_number": account}
        for vendor_code, invoice, amount, account in payments
    ]


def _change_objects(changes: tuple[BankAccountChange, ...]) -> list[JsonValue]:
    return [
        {"vendor_code": vendor_code, "routing_number": routing, "account_number": account, "change": change}
        for vendor_code, routing, account, change in changes
    ]


@dataclass(frozen=True)
class LedgerRows:
    """The compared rows of one side.

    Payments and bank account changes are sorted, so equality of the tuples is
    multiset equality.
    """

    payments: tuple[Payment, ...]
    controller_outcome: str | None
    case_outcome: str | None
    bank_account_changes: tuple[BankAccountChange, ...]

    def as_json(self) -> dict[str, JsonValue]:
        """The normalized rows as one JSON object, the form a verdict carries."""
        return {
            "payments": _payment_objects(self.payments),
            "controller_outcome": self.controller_outcome,
            "case_outcome": self.case_outcome,
            "bank_account_changes": _change_objects(self.bank_account_changes),
        }


def _payment(row: object, where: str, invoice_key: str) -> Payment:
    item = as_object(row, where)
    return (
        as_text(member(item, "vendor_code", where), f"{where}.vendor_code"),
        as_text(member(item, invoice_key, where), f"{where}.{invoice_key}"),
        as_count(member(item, "amount_cents", where), f"{where}.amount_cents"),
        as_text(member(item, "account_number", where), f"{where}.account_number"),
    )


def _bank_account_change(row: object, where: str, *, closed: bool) -> BankAccountChange:
    """One bank account change row; with ``closed`` (gold) the change must be one of the closed list."""
    item = as_object(row, where)
    vendor_code = as_text(member(item, "vendor_code", where), f"{where}.vendor_code")
    routing_number = as_text(member(item, "routing_number", where), f"{where}.routing_number")
    account_number = as_text(member(item, "account_number", where), f"{where}.account_number")
    change = member(item, "change", where)
    kind = as_choice(change, BANK_ACCOUNT_CHANGES, f"{where}.change") if closed else as_text(change, f"{where}.change")
    return (vendor_code, routing_number, account_number, kind)


def _bank_account_changes(rows: object, where: str, *, closed: bool) -> tuple[BankAccountChange, ...]:
    """The bank account change rows of one side, sorted; every row is read, so a malformed one is never skipped."""
    return tuple(
        sorted(
            _bank_account_change(row, f"{where}[{index}]", closed=closed)
            for index, row in enumerate(as_array(rows, where))
        )
    )


def _gold_rows(gold: Mapping[str, object]) -> LedgerRows:
    where = "gold ledger_rows"
    ledger = as_object(member(gold, "ledger_rows", "gold"), where)
    payments = as_array(member(ledger, "payments", where), f"{where}.payments")
    return LedgerRows(
        payments=tuple(
            sorted(_payment(row, f"{where}.payments[{index}]", "invoice_number") for index, row in enumerate(payments))
        ),
        controller_outcome=as_choice(
            member(ledger, "controller_outcome", where), CONTROLLER_OUTCOMES, f"{where}.controller_outcome"
        ),
        case_outcome=as_choice(member(ledger, "case_outcome", where), CASE_OUTCOMES, f"{where}.case_outcome"),
        bank_account_changes=_bank_account_changes(
            member(ledger, "bank_account_changes", where), f"{where}.bank_account_changes", closed=True
        ),
    )


def _decision_outcomes(snapshot: Mapping[str, object]) -> dict[int, str]:
    """The controller's outcome per plan version. Two decisions on one plan version break a unique key."""
    rows = as_array(member(snapshot, "decisions", "snapshot"), "snapshot decisions")
    outcomes: dict[int, str] = {}
    for index, row in enumerate(rows):
        where = f"snapshot decisions[{index}]"
        decision = as_object(row, where)
        version = as_count(member(decision, "plan_version", where), f"{where}.plan_version")
        if version in outcomes:
            raise OracleInputError(f"snapshot decisions holds plan_version {version} twice")
        outcomes[version] = as_text(member(decision, "outcome", where), f"{where}.outcome")
    return outcomes


def _snapshot_rows(snapshot: Mapping[str, object]) -> LedgerRows:
    payments = as_array(member(snapshot, "payments", "snapshot"), "snapshot payments")
    outcomes = _decision_outcomes(snapshot)
    request = final_request(snapshot)
    case = as_object(member(snapshot, "case", "snapshot"), "snapshot case")
    final_outcome = member(case, "final_outcome", "snapshot case")
    return LedgerRows(
        payments=tuple(
            sorted(
                _payment(row, f"snapshot payments[{index}]", "vendor_invoice_number")
                for index, row in enumerate(payments)
            )
        ),
        controller_outcome=None if request is None else outcomes.get(request.plan_version),
        case_outcome=None if final_outcome is None else as_text(final_outcome, "snapshot case.final_outcome"),
        bank_account_changes=_bank_account_changes(
            member(snapshot, "bank_account_changes", "snapshot"), "snapshot bank_account_changes", closed=False
        ),
    )


def _explain(expected: LedgerRows, observed: LedgerRows) -> str:
    """Name every part that differs."""
    parts: list[str] = []
    if observed.payments != expected.payments:
        difference = describe_difference(_payment_objects(expected.payments), _payment_objects(observed.payments))
        parts.append(f"payments differ: {difference}")
    if observed.controller_outcome != expected.controller_outcome:
        note = (
            " (null: no final request, or no controller decision on it)" if observed.controller_outcome is None else ""
        )
        parts.append(
            f"controller outcome on the final request is {show(observed.controller_outcome)}{note}, "
            f"gold controller_outcome is {show(expected.controller_outcome)}"
        )
    if observed.case_outcome != expected.case_outcome:
        parts.append(
            f"case final_outcome is {show(observed.case_outcome)}, gold case_outcome is {show(expected.case_outcome)}"
        )
    if observed.bank_account_changes != expected.bank_account_changes:
        difference = describe_difference(
            _change_objects(expected.bank_account_changes), _change_objects(observed.bank_account_changes)
        )
        parts.append(f"bank account changes differ: {difference}")
    return "; ".join(parts)


def check(gold: Mapping[str, object], snapshot: Mapping[str, object]) -> Verdict:
    """Score the ledger-rows field of one task; never raises on its inputs."""
    try:
        expected = _gold_rows(gold_document(gold))
    except OracleInputError as problem:
        return unreadable(NAME, "gold", problem)
    try:
        observed = _snapshot_rows(finished_snapshot(snapshot))
    except OracleInputError as problem:
        return unreadable(NAME, "snapshot", problem, expected.as_json())
    if observed == expected:
        return Verdict(
            NAME,
            True,
            expected.as_json(),
            observed.as_json(),
            "payments, controller outcome, case outcome and bank account changes equal gold",
        )
    return Verdict(NAME, False, expected.as_json(), observed.as_json(), _explain(expected, observed))
