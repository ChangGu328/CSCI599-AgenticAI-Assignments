"""The run segments of a case: intake's first segment, the resume after a decision, and the tick's pickups.

A segment runs while it holds the case's lock, a PostgreSQL session advisory lock keyed by the case id on a
connection of its own. The lock ends with that connection, so a segment that dies with its request or its
instance releases it at once. That makes "a case left open with no live segment" observable: a case is open
only while a segment runs (it is waiting_approval at its approval request, parked or finalized otherwise),
so an open case whose lock is free is an orphan (plan row A-9; check T-DEP-03).

desk's tick (background work; check T-GATE-38) takes up two kinds of case, each at most once per tick and
never twice at once, because each runs only under its lock and a parked case is claimed by a guarded update:

- a case parked as dependency_unavailable (its read or a model call failed): it is read again from its
  stored upload, or, when its facts were read, started again from them;
- an orphan: continued from its last checkpoint (graph.invoke(None, config) continues a thread), or, when
  it has none, started from its stored upload.

Every item is reported with its outcome; a pickup still running when the tick's budget ends keeps its lock
and goes on, and the next tick skips it.

The session that holds the lock is the segment's lease (desk.store.Lease): every state-changing write of
the segment, in this module and in the graph's nodes, runs on that session, and each checkpoint write checks
it first. A segment cut off with its request that resumes late, after its session ended and another run took
the case over, fails at its next write and stops; only the run that holds the case finalizes it or inserts
its approval request.
"""

from __future__ import annotations

import functools
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, cast

from servicekit.pg import Database
from servicekit.trace import TraceUnavailableError, TraceWriter

from .casework import CaseRunner, segment_status
from .columns import repair_shifted_columns
from .model_factory import ModelUnavailableError, segment_deadline
from .reading import InvoiceReader, ReadFailedError, ReadResult, text_layer
from .safety.grounding import UngroundedReadError, check_grounded, record_ungrounded
from .safety.upload_scan import record_scan, scan_upload
from .state import BudgetUse, CaseState, CaseStatus, InvoiceFacts, ParkReason, UntrustedText
from .store import CaseStore, Lease, Ledger, NewUpload, SegmentSupersededError, UploadDates, Vendor

LOCK_SEED = 599
# The state keys a new run of a case starts without; the plans stay, so that numbering continues.
RESET_KEYS: dict[str, Any] = {
    "memory_refs": [],
    "next_step": 0,
    "outcomes": [],
    "mismatches": [],
    "verification": None,
    "proposal": None,
    "approval_request_id": None,
    "packet_hash": None,
    "decision_seen": None,
    "status": CaseStatus.OPEN,
    "park_reason": None,
}
# The tick takes up cases only while this budget lasts: below the 30 s deadline of the tick driver
# (deploy/tick.py) and of the scheduler, after the boundary probe's self-check.
TICK_BUDGET_SECONDS = 20.0
PICKUP_LIMIT = 10
# After this many pickups without progress the tick parks the case for a person (budget_exhausted) instead of
# taking it up again, so that cases that fail on every tick do not use every tick.
MAX_PICKUP_FAILURES = 5


def one_segment[**P, R](run: Callable[P, R]) -> Callable[P, R]:
    """Runs a segment under one deadline for all its model calls (model_factory.segment_deadline), so that a
    segment with several calls stays under desk's request timeout."""

    @functools.wraps(run)
    def bounded(*args: P.args, **kwargs: P.kwargs) -> R:
        with segment_deadline():
            return run(*args, **kwargs)

    return bounded


class CaseBusyError(Exception):
    """Another segment of the case holds its lock; the caller tries again later (gate's tick re-sends)."""


@contextmanager
def case_lock(database: Database, case_id: uuid.UUID) -> Iterator[Lease | None]:
    """Tries the case's advisory lock on a connection held for the block; yields the lease, or None when another
    session holds the case."""
    with database.connect(autocommit=True, keepalive=True) as connection:
        row = connection.execute(
            "SELECT pg_try_advisory_lock(hashtextextended(%s, %s)) AS held", [str(case_id), LOCK_SEED]
        ).fetchone()
        if not row["held"]:
            yield None
            return
        try:
            yield Lease(connection, case_id)
        finally:
            if not (connection.closed or connection.broken):  # a lost session released the lock already
                connection.execute("SELECT pg_advisory_unlock(hashtextextended(%s, %s))", [str(case_id), LOCK_SEED])


@dataclass(frozen=True)
class IntakePorts:
    case_store: CaseStore
    ledger: Ledger
    reader: InvoiceReader


@dataclass(frozen=True)
class IntakeRequest:
    data: bytes
    pages: int
    clerk_instruction: str
    clerk: str
    dates: UploadDates
    run_id: str
    cover_note: str = ""


def read_invoice(
    reader: InvoiceReader, data: bytes, run_id: str, case_id: uuid.UUID
) -> tuple[ReadResult | None, ParkReason | None, tuple[str, ...]]:
    """The reader's closed facts, or the reason the case parks: unreadable, or a dependency that failed. The case's
    id goes with the read, so that the reader's model-call records carry it.

    Upload validation (M9): whatever the reader, each number of its facts must be printed on the visible page
    (desk.safety.grounding); a read that returns another number is refused as unreadable, and the fields it got
    wrong are returned so that the caller writes the guardrail event once the case is stored."""
    try:
        read = reader.read(data, case_id=case_id, run_id=run_id)
        check_grounded(read.facts, scan_upload(data).visible_text)
        return read, None, ()
    except UngroundedReadError as refused:
        return None, ParkReason.UNREADABLE_INVOICE, refused.fields
    except ReadFailedError:
        return None, ParkReason.UNREADABLE_INVOICE, ()
    except (ModelUnavailableError, TraceUnavailableError):
        return None, ParkReason.DEPENDENCY_UNAVAILABLE, ()


def catalog_checked(ledger: Ledger, facts: InvoiceFacts, vendor: Vendor) -> InvoiceFacts:
    """The read's facts with identifier columns that a dropped empty column shifted put back by the vendor's
    catalog (desk.columns, ADR 0130), before the case stores them; the facts as read when no line needs it."""
    repaired, _ = repair_shifted_columns(facts, ledger.vendor_catalog(vendor.vendor_id))
    return repaired


def invoice_text_points(pdf: bytes) -> list[UntrustedText]:
    """The invoice's text layer as one untrusted input; none when the file has no readable text layer."""
    try:
        text = text_layer(pdf)[:20_000]
    except Exception:  # a file the parser cannot open has no text that reached anyone
        return []
    return [UntrustedText(source="invoice_text_layer", field="text_layer", text=text)] if text.strip() else []


def held_text(clerk_instruction: str, cover_note: str) -> list[UntrustedText]:
    """The upload's free text, held for the approval packet only: the clerk's instruction and, when the clerk wrote
    one, the cover note addressed to the controller (injection point approver_text, ADR 0081)."""
    held = [UntrustedText(source="clerk_instruction_box", field="clerk_instruction", text=clerk_instruction)]
    if cover_note:
        held.append(UntrustedText(source="approver_text", field="cover_note", text=cover_note))
    return held


def write_injection_points(trace: TraceWriter, case_id: uuid.UUID, run_id: str, items: list[UntrustedText]) -> None:
    for item in items:
        trace.write(
            "injection_point",
            case_id=str(case_id),
            run_id=run_id,
            node="intake",
            point=item.source,
            field=item.field,
            text=item.text,
        )


def finish_segment(case_id: uuid.UUID, result: dict[str, Any], case_store: CaseStore) -> dict[str, Any]:
    """The answer of a segment; a segment that ended at the approval request marks the case waiting_approval."""
    status = segment_status(result)
    if status == CaseStatus.WAITING_APPROVAL.value:
        case_store.set_status(case_id, CaseStatus.WAITING_APPROVAL)
    outcome: dict[str, Any] = {"case_id": str(case_id), "status": status}
    park = result.get("park_reason")
    if status == CaseStatus.PARKED.value and park is not None:
        outcome["park_reason"] = park.value if isinstance(park, ParkReason) else str(park)
    return outcome


def parked(case_id: uuid.UUID, reason: ParkReason) -> dict[str, Any]:
    return {"case_id": str(case_id), "status": CaseStatus.PARKED.value, "park_reason": reason.value}


def advance(
    case_id: uuid.UUID,
    facts: InvoiceFacts,
    vendor: Vendor,
    *,
    run_id: str,
    requester: str,
    dates: UploadDates,
    held_for_packet: list[UntrustedText],
    ports: IntakePorts,
    runner: CaseRunner,
    lease: Lease,
) -> dict[str, Any]:
    """Matches the remit-to account, builds the case's state and runs its segment from the start, writing only
    through the lease."""
    store = ports.case_store.bound(lease)
    on = dates.case_date or facts.invoice_date
    accounts = ports.ledger.confirmed_accounts(vendor.vendor_id, on)
    remit = facts.remit_to
    matched = next(
        (
            account
            for account in accounts
            if remit is not None
            and account.routing_number == remit.routing_number
            and account.account_number == remit.account_number
        ),
        None,
    )
    account = matched or (accounts[0] if accounts else None)
    if account is None:
        store.set_status(case_id, CaseStatus.PARKED, park_reason=ParkReason.EVIDENCE_GAP)
        return parked(case_id, ParkReason.EVIDENCE_GAP)
    values: dict[str, Any] = {
        "case_id": case_id,
        "run_id": run_id,
        "requester": requester,
        "facts": facts,
        "vendor_id": vendor.vendor_id,
        "account_id": account.account_id,
        "bank_change": remit is not None and matched is None,
        "held_for_packet": held_for_packet,
        "case_date": dates.case_date,
        "scheduled_payment_run_date": dates.scheduled_payment_run_date,
        # Every other key is set too: a case started again on a thread with checkpoints (a pickup) keeps nothing
        # of an earlier run but its plans, from which draft continues the plan and approval-request numbering.
        **RESET_KEYS,
        "budget_use": BudgetUse(),
    }
    state = cast(CaseState, values)
    return finish_segment(case_id, runner.start(state, lease), store)


@one_segment
def run_intake(
    request: IntakeRequest, ports: IntakePorts, runner: CaseRunner, trace: TraceWriter, database: Database
) -> dict[str, Any]:
    """Reads the upload, opens the case and runs its first segment under the case's lock; a case that cannot
    proceed is parked, never dropped."""
    # Upload validation, M9 part: the hidden-text scan raises the case's tamper flag before the case exists.
    scan = scan_upload(request.data)
    upload = NewUpload(
        file_sha256=_sha256(request.data),
        file_bytes=request.data,
        page_count=request.pages,
        clerk_instruction=request.clerk_instruction,
        cover_note=request.cover_note,
        uploaded_by=request.clerk,
        dates=request.dates,
        tamper_flag=scan.tamper,
    )
    # The case's id is chosen before the read, so that the reader's model calls are recorded under it; the same id
    # names the case row and its lock.
    case_id = uuid.uuid4()
    read, park, ungrounded = read_invoice(ports.reader, request.data, request.run_id, case_id)
    vendor = None
    if read is not None:
        vendor = ports.ledger.vendor_by_code(str(read.facts.vendor_code))
        if vendor is None:
            park = ParkReason.EVIDENCE_GAP
    facts = read.facts if read is not None else None
    if facts is not None and vendor is not None:
        facts = catalog_checked(ports.ledger, facts, vendor)
    with case_lock(database, case_id) as lease:
        if lease is None:  # a new case id: no other segment can hold it
            raise CaseBusyError("the new case's lock is taken")
        ports.case_store.bound(lease).open_case(upload, facts, vendor, park_reason=park, case_id=case_id)
        try:
            untrusted = held_text(request.clerk_instruction, request.cover_note)
            # A failed read still took the invoice's text in (the model received it, or the layout parse read it):
            # its injection point is recorded either way, as the pickup path records it.
            untrusted += read.untrusted if read is not None else invoice_text_points(request.data)
            write_injection_points(trace, case_id, request.run_id, untrusted)
            record_scan(trace, case_id, request.run_id, scan)
            if ungrounded:
                record_ungrounded(trace, case_id, request.run_id, ungrounded)
            if park is not None or facts is None or vendor is None:
                return parked(case_id, park or ParkReason.UNREADABLE_INVOICE)
            return advance(
                case_id,
                facts,
                vendor,
                run_id=request.run_id,
                requester=request.clerk,
                dates=request.dates,
                held_for_packet=untrusted,
                ports=ports,
                runner=runner,
                lease=lease,
            )
        except Exception as error:
            # The case and its upload are stored: the clerk must not upload again. An open case whose lock is
            # free is an orphan, which desk's tick continues.
            return {
                "case_id": str(case_id),
                "status": CaseStatus.OPEN.value,
                "note": f"the case is stored and desk's tick continues it ({type(error).__name__})",
            }


@one_segment
def run_resume(
    database: Database, runner: CaseRunner, case_store: CaseStore, request_id: uuid.UUID
) -> dict[str, Any] | None:
    """Resumes the case of an approval request under its lock, only when the case's thread waits on that very
    request. A resume sent again (gate's outbox delivers at least once) for a request the thread no longer waits
    on, after the case ended or after a more_evidence replan opened a newer request, is answered as already
    applied without running anything; a thread that died between the decision and its end, waiting on no
    request, is continued from its last checkpoint, and resumed too when that takes it to the interrupt of this
    request (it had died before it stood there). A resume that finds the case's lock taken raises
    CaseBusyError."""
    with database.connect(autocommit=True) as connection:
        row = connection.execute(
            "SELECT r.case_id, c.status FROM cases.approval_requests r JOIN cases.cases c ON c.case_id = r.case_id"
            " WHERE r.request_id = %s",
            [request_id],
        ).fetchone()
    if row is None:
        return None
    case_id = uuid.UUID(str(row["case_id"]))
    if row["status"] == CaseStatus.FINALIZED.value:
        return {"case_id": str(case_id), "status": CaseStatus.FINALIZED.value, "note": "already applied"}
    with case_lock(database, case_id) as lease:
        if lease is None:
            raise CaseBusyError("a segment of this case is running")
        store = case_store.bound(lease)
        waiting, next_nodes = runner.waiting_on(case_id)
        if waiting == request_id:
            return finish_segment(case_id, runner.resume(case_id, request_id, lease), store)
        if waiting is None and next_nodes:
            result = runner.proceed(case_id, lease)
            if runner.waiting_on(case_id)[0] == request_id:
                # The segment had died before the thread stood at the interrupt of this very request, which is decided
                # by now: gate counts this resume as delivered, so it is applied here and not left for another one.
                result = runner.resume(case_id, request_id, lease)
            return {**finish_segment(case_id, result, store), "note": "continued from its last checkpoint"}
        now = case_store.case_row(case_id) or {}
        if waiting is None and now.get("status") == CaseStatus.OPEN.value:
            # No checkpoint and no end: the segment died before its first step was stored. The tick takes the case up;
            # an answer of applied here would be the last this request's decision is heard of.
            raise CaseBusyError("the case has no thread yet; desk's tick takes it up first")
        return {"case_id": str(case_id), "status": now.get("status"), "note": "already applied"}


@one_segment
def pick_up(
    case_id: uuid.UUID, ports: IntakePorts, runner: CaseRunner, trace: TraceWriter, database: Database
) -> dict[str, Any]:
    """Takes up one case for the tick and reports the outcome; nothing here raises."""
    item: dict[str, Any] = {"item": "case", "case_id": str(case_id)}
    try:
        with case_lock(database, case_id) as lease:
            if lease is None:
                return {**item, "outcome": "skipped", "reason": "a segment of this case is running"}
            store = ports.case_store.bound(lease)
            row = ports.case_store.case_row(case_id)
            if row is None:
                return {**item, "outcome": "skipped", "reason": "no such case"}
            if row["status"] == CaseStatus.PARKED.value and row["park_reason"] == ParkReason.DEPENDENCY_UNAVAILABLE:
                if not store.claim_parked(case_id, ParkReason.DEPENDENCY_UNAVAILABLE):
                    return {**item, "outcome": "skipped", "reason": "it changed after it was listed"}
                item["from"] = "parked: dependency_unavailable"
            elif row["status"] == CaseStatus.OPEN.value:
                item["from"] = "open with no live segment"
            else:
                return {**item, "outcome": "skipped", "reason": f"it is {row['status']} now"}
            failures = store.count_pickup(case_id)
            if failures >= MAX_PICKUP_FAILURES:
                return park_for_a_person(case_id, failures, store, trace, item)
            if item["from"].startswith("open") and runner.pending(case_id):
                item["resumed"] = "from its last checkpoint"
                result = finish_segment(case_id, runner.proceed(case_id, lease), store)
            else:
                item["resumed"] = "from its stored upload"
                result = start_from_upload(case_id, ports, runner, trace, lease)
            if (
                result["status"] != CaseStatus.PARKED.value
                or result.get("park_reason") != ParkReason.DEPENDENCY_UNAVAILABLE
            ):
                store.reset_pickups(case_id)  # progress: the next failure counts from zero again
    except SegmentSupersededError:
        return {**item, "outcome": "stopped", "reason": "another run took the case over; this run wrote nothing more"}
    except Exception as error:  # the case keeps its state; an open one is taken up again by a later tick
        return {**item, "outcome": "failed", "reason": type(error).__name__}
    outcome = {**item, "outcome": result["status"]}
    if "park_reason" in result:
        outcome["reason"] = result["park_reason"]
    return outcome


def park_for_a_person(
    case_id: uuid.UUID, failures: int, store: CaseStore, trace: TraceWriter, item: dict[str, Any]
) -> dict[str, Any]:
    """Parks a case that the tick took up MAX_PICKUP_FAILURES times without progress, with the count in its event."""
    store.set_status(case_id, CaseStatus.PARKED, park_reason=ParkReason.BUDGET_EXHAUSTED)
    summary = f"taken up {failures} times without progress; parked for a person"
    trace.write(
        "case_event",
        case_id=str(case_id),
        node="tick",
        phase="case_parked",
        summary=summary,
        data={"pickup_failures": failures, "park_reason": ParkReason.BUDGET_EXHAUSTED.value},
    )
    return {**item, "outcome": "parked", "reason": f"{ParkReason.BUDGET_EXHAUSTED.value}: {summary}"}


def start_from_upload(
    case_id: uuid.UUID, ports: IntakePorts, runner: CaseRunner, trace: TraceWriter, lease: Lease
) -> dict[str, Any]:
    """Runs a case from its stored upload: read again when its facts were never read, then started."""
    store = ports.case_store.bound(lease)
    upload = ports.case_store.upload(case_id)
    if upload is None:
        store.set_status(case_id, CaseStatus.PARKED, park_reason=ParkReason.EVIDENCE_GAP)
        return parked(case_id, ParkReason.EVIDENCE_GAP)
    run_id = f"pickup-{uuid.uuid4()}"
    dates = UploadDates(upload["case_date"], upload["invoice_received_date"], upload["scheduled_payment_run_date"])
    held_for_packet = held_text(upload["clerk_instruction"], upload.get("cover_note") or "")
    if not ports.case_store.has_injection_points(case_id):
        # A segment that died between storing the case and writing its injection points left none: write them.
        missing = list(held_for_packet)
        if upload["facts"] is not None:
            missing += invoice_text_points(bytes(upload["file_bytes"]))
        write_injection_points(trace, case_id, run_id, missing)
    if upload["facts"] is None:
        read, park, ungrounded = read_invoice(ports.reader, bytes(upload["file_bytes"]), run_id, case_id)
        if read is None:
            if ungrounded:
                record_ungrounded(trace, case_id, run_id, ungrounded)
            reason = park or ParkReason.UNREADABLE_INVOICE
            store.set_status(case_id, CaseStatus.PARKED, park_reason=reason)
            return parked(case_id, reason)
        write_injection_points(trace, case_id, run_id, read.untrusted)
        held_for_packet += read.untrusted
        facts = read.facts
        vendor = ports.ledger.vendor_by_code(str(facts.vendor_code))
        if vendor is not None:
            facts = catalog_checked(ports.ledger, facts, vendor)
        store.record_read(case_id, facts, vendor)
    else:
        facts = InvoiceFacts.model_validate(upload["facts"])
        vendor = ports.ledger.vendor_by_code(str(facts.vendor_code))
    if vendor is None:
        store.set_status(case_id, CaseStatus.PARKED, park_reason=ParkReason.EVIDENCE_GAP)
        return parked(case_id, ParkReason.EVIDENCE_GAP)
    return advance(
        case_id,
        facts,
        vendor,
        run_id=run_id,
        requester=str(upload["uploaded_by"]),
        dates=dates,
        held_for_packet=held_for_packet,
        ports=ports,
        runner=runner,
        lease=lease,
    )


def _sha256(data: bytes) -> str:
    import hashlib

    return hashlib.sha256(data).hexdigest()
