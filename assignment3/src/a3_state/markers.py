"""Idempotency markers: one delivery per (job, slot), kept in the bucket.

A job that is about to deliver something first claims the marker of its slot.
The claim is a create-only object write (``ifGenerationMatch=0``), so of any
number of attempts for one slot exactly one gets "created"; every other
attempt gets the precondition error from the bucket and is told to skip. After
the delivery the job confirms, which writes a second create-only object.

Objects, under the configured prefix ``P``:

- ``P/markers/<job>/<slot>.claim``: written before the delivery;
- ``P/markers/<job>/<slot>.done``: written after it.

A claim without a done marker means an earlier attempt claimed the slot and
then stopped; whether it delivered is unknown. The default decision is to skip
(at most once). The slot helpers map a late tick and a catch-up run to the same
slot name, so that a restart cannot turn one scheduled run into two slots.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from a3_state.bucket import Bucket, BucketError, PreconditionFailed
from a3_state.snapshot import markers_prefix, utc_text

CLAIM_SUFFIX = ".claim"
DONE_SUFFIX = ".done"

STATUS_CREATED = "created"
STATUS_EXISTS_DONE = "exists_done"
STATUS_EXISTS_UNCONFIRMED = "exists_unconfirmed"
STATUS_DEGRADED = "degraded"
CLAIM_STATUSES = frozenset(
    {STATUS_CREATED, STATUS_EXISTS_DONE, STATUS_EXISTS_UNCONFIRMED, STATUS_DEGRADED}
)

DECISION_DELIVER = "deliver"
DECISION_SKIP = "skip"
DECISION_DELIVER_DEGRADED = "deliver_degraded"

STATE_NONE = "none"
STATE_CLAIMED = "claimed"
STATE_DONE = "done"

REASON_NO_BUCKET = "no_bucket"
REASON_BUCKET_UNAVAILABLE = "bucket_unavailable"
REASON_DONE_UNKNOWN = "done_marker_unknown"
REASON_INTERNAL = "internal_error"

Decision = Literal["deliver", "skip", "deliver_degraded"]
OnUnconfirmed = Literal["skip", "redeliver"]

_JOB = re.compile(r"[a-z0-9_-]{1,64}")
_SLOT = re.compile(r"[A-Za-z0-9_.:-]{1,80}")
_HHMM = re.compile(r"([01][0-9]|2[0-3]):([0-5][0-9])")
_SLOT_FORMAT = "%Y-%m-%dT%H-%M"
_EVENT_PREFIX = "ev-"
_EVENT_HEX_CHARS = 32


def marker_key(job: str, slot: str) -> str:
    """``markers/<job>/<slot>`` after strict checking; ``:`` in the slot becomes ``-``.

    Raises ``ValueError`` for anything else (a caller bug); nothing is written
    for such a name. A slot made only of dots is refused as well.
    """
    if not isinstance(job, str) or not _JOB.fullmatch(job):
        raise ValueError("invalid marker job name")
    if not isinstance(slot, str) or not _SLOT.fullmatch(slot) or not slot.strip("."):
        raise ValueError("invalid marker slot name")
    return f"markers/{job}/{slot.replace(':', '-')}"


def marker_object(prefix: str, job: str, slot: str, suffix: str) -> str:
    """The full object name of a claim or done marker."""
    return markers_prefix(prefix) + marker_key(job, slot)[len("markers/") :] + suffix


def _aware(now: datetime) -> datetime:
    """A datetime without a zone is taken as UTC."""
    return now.replace(tzinfo=UTC) if now.tzinfo is None else now


def daily_slot(now: datetime, tz: str, hhmm: str) -> str:
    """The most recent scheduled local time that is not after ``now``.

    ``daily_slot(08:00:59 local, tz, "08:00")`` and a catch-up run at 09:30
    local both give ``<date>T08-00``; a run at 07:59 gives the day before.
    ``tz`` is an IANA zone name. Raises ``ValueError`` for a bad zone or time.
    """
    match = _HHMM.fullmatch(hhmm) if isinstance(hhmm, str) else None
    if match is None:
        raise ValueError("invalid schedule time, expected HH:MM")
    try:
        zone = ZoneInfo(tz)
    except Exception:
        raise ValueError("unknown time zone") from None
    local = _aware(now).astimezone(zone)
    scheduled = local.replace(
        hour=int(match.group(1)), minute=int(match.group(2)), second=0, microsecond=0
    )
    if scheduled > local:
        day = (local - timedelta(days=1)).date()
        scheduled = scheduled.replace(year=day.year, month=day.month, day=day.day)
    return scheduled.strftime(_SLOT_FORMAT)


def interval_slot(now: datetime, minutes: int) -> str:
    """``now`` floored to a multiple of ``minutes`` since the epoch, in UTC."""
    if isinstance(minutes, bool) or not isinstance(minutes, int) or minutes < 1:
        raise ValueError("invalid interval, expected whole minutes >= 1")
    seconds = minutes * 60
    floored = int(_aware(now).timestamp()) // seconds * seconds
    return datetime.fromtimestamp(floored, UTC).strftime(_SLOT_FORMAT) + "Z"


def event_slot(event_id: str) -> str:
    """A slot name for an event: a prefix of the sha256 of its identifier."""
    if not isinstance(event_id, str) or not event_id:
        raise ValueError("invalid event identifier")
    digest = hashlib.sha256(event_id.encode("utf-8")).hexdigest()
    return _EVENT_PREFIX + digest[:_EVENT_HEX_CHARS]


@dataclass(frozen=True)
class ClaimResult:
    """The outcome of one claim.

    ``done_known`` is False when a claim object exists and the done marker
    could not be read; ``decide`` then never redelivers. ``reason`` is a short
    code for a degraded result.
    """

    status: str
    job: str = ""
    slot: str = ""
    reason: str = ""
    done_known: bool = True


def decide(result: ClaimResult, *, on_unconfirmed: OnUnconfirmed = "skip") -> Decision:
    """What the job must do with a claim result.

    created: deliver. exists_done: skip. exists_unconfirmed: skip by default,
    because the earlier attempt may have delivered (at most once); with
    ``on_unconfirmed="redeliver"`` deliver again (at least once), but only when
    the done marker was really read. degraded: deliver and flag it.
    """
    if result.status == STATUS_CREATED:
        return "deliver"
    if result.status == STATUS_EXISTS_DONE:
        return "skip"
    if result.status == STATUS_EXISTS_UNCONFIRMED:
        if on_unconfirmed == "redeliver" and result.done_known:
            return "deliver"
        return "skip"
    return "deliver_degraded"


class MarkerStore:
    """Claims and confirmations against the bucket. No method raises on a bucket fault.

    ``clock`` is a wall clock in epoch seconds. Every claim body carries the
    boot id and a fresh nonce, so "the stored bytes equal mine" can only mean
    this very call wrote them (a retried upload whose first answer was lost).
    """

    def __init__(
        self,
        bucket: Bucket | None,
        prefix: str,
        clock: Callable[[], float],
        boot_id: str,
    ) -> None:
        self._bucket = bucket
        self._prefix = prefix
        self._clock = clock
        self._boot_id = boot_id

    def _body(self, kind: str, job: str, slot: str) -> bytes:
        try:
            stamp = utc_text(float(self._clock()))
        except Exception:
            stamp = ""
        record = {
            "schema": 1,
            "kind": kind,
            "job": job,
            "slot": slot,
            "boot_id": self._boot_id,
            "nonce": uuid.uuid4().hex,
            "written_utc": stamp,
        }
        return json.dumps(record, sort_keys=True, separators=(",", ":")).encode("ascii")

    def claim(self, job: str, slot: str) -> ClaimResult:
        """Claim the slot. Raises ``ValueError`` only for an invalid job or slot name."""
        claim_name = marker_object(self._prefix, job, slot, CLAIM_SUFFIX)
        done_name = marker_object(self._prefix, job, slot, DONE_SUFFIX)
        bucket = self._bucket
        if bucket is None:
            return ClaimResult(STATUS_DEGRADED, job, slot, REASON_NO_BUCKET)
        body = self._body("claim", job, slot)
        try:
            bucket.put(claim_name, body, create_only=True)
            return ClaimResult(STATUS_CREATED, job, slot)
        except PreconditionFailed:
            pass
        except BucketError:
            return ClaimResult(STATUS_DEGRADED, job, slot, REASON_BUCKET_UNAVAILABLE)
        except Exception:
            return ClaimResult(STATUS_DEGRADED, job, slot, REASON_INTERNAL)
        # The claim object exists. It is ours only if it holds this call's nonce.
        try:
            if bucket.get(claim_name) == body:
                return ClaimResult(STATUS_CREATED, job, slot)
        except Exception:
            pass
        try:
            done = bucket.exists(done_name)
        except Exception:
            return ClaimResult(
                STATUS_EXISTS_UNCONFIRMED, job, slot, REASON_DONE_UNKNOWN, done_known=False
            )
        return ClaimResult(STATUS_EXISTS_DONE if done else STATUS_EXISTS_UNCONFIRMED, job, slot)

    def confirm(self, job: str, slot: str) -> bool:
        """Write the done marker. True when it is in the bucket now (a 412 is success)."""
        done_name = marker_object(self._prefix, job, slot, DONE_SUFFIX)
        bucket = self._bucket
        if bucket is None:
            return False
        try:
            bucket.put(done_name, self._body("done", job, slot), create_only=True)
        except PreconditionFailed:
            return True
        except Exception:
            return False
        return True

    def state(self, job: str, slot: str) -> str:
        """``none``, ``claimed``, ``done``, or ``degraded`` when the bucket cannot be read."""
        claim_name = marker_object(self._prefix, job, slot, CLAIM_SUFFIX)
        done_name = marker_object(self._prefix, job, slot, DONE_SUFFIX)
        bucket = self._bucket
        if bucket is None:
            return STATUS_DEGRADED
        try:
            if bucket.exists(done_name):
                return STATE_DONE
            return STATE_CLAIMED if bucket.exists(claim_name) else STATE_NONE
        except Exception:
            return STATUS_DEGRADED
