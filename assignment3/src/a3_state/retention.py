"""Prune old snapshots and the blobs nothing refers to any more.

Called only by the sync daemon (the single bucket writer) after a successful
snapshot, never while a snapshot is being written. Nothing below
``P/markers/`` is ever listed or deleted here. Blobs are deleted only when the
manifest of every kept snapshot was read, so a bucket error can never make a
kept snapshot lose a file.

A single writer is the rule, but it is not assumed here. A blob younger than
the grace period is never deleted, and when the listing shows the work of
another writer (a recent snapshot directory of another process that has no
manifest yet, or a complete snapshot of another process that is newer than the
caller's own newest one) no blob is deleted in that round and that directory
is left alone: a blob that no kept manifest lists may belong to a snapshot
whose manifest is about to be written.
"""

from __future__ import annotations

import calendar
import time
from collections.abc import Callable
from dataclasses import dataclass

from a3_state.bucket import Bucket, BucketError, ObjectNotFound
from a3_state.config import Settings
from a3_state.logs import KIND_SYNC, JsonLogger
from a3_state.snapshot import (
    MANIFEST_NAME,
    SNAPSHOT_ID,
    ManifestError,
    blobs_prefix,
    fetch_manifest,
    snapshot_key,
    snapshots_prefix,
)

ERROR_NO_BUCKET = "no_bucket"
ERROR_BUCKET_UNAVAILABLE = "bucket_unavailable"
ERROR_INTERNAL = "internal_error"
REASON_FOREIGN_WRITER = "foreign_writer"
# A blob, or another writer's unfinished snapshot, younger than this is never deleted.
DEFAULT_GRACE_SECONDS = 3600.0


@dataclass(frozen=True)
class PruneResult:
    """What ``prune`` did. Counts are of what was actually deleted before any error."""

    ok: bool
    kept_snapshots: int = 0
    deleted_snapshots: int = 0
    deleted_incomplete: int = 0
    deleted_blobs: int = 0
    error: str = ""
    foreign_writer: bool = False


@dataclass
class _Counts:
    kept: int = 0
    snapshots: int = 0
    incomplete: int = 0
    blobs: int = 0
    foreign: int = 0


def updated_epoch(text: str) -> float | None:
    """The ``updated`` time of a listing row as epoch seconds, or None when unreadable."""
    try:
        return float(calendar.timegm(time.strptime(text[:19], "%Y-%m-%dT%H:%M:%S")))
    except (ValueError, OverflowError, TypeError):
        return None


def _recent(updated: str, now: float, grace: float) -> bool:
    """True when the object is younger than the grace period, or its age is unknown."""
    if grace <= 0:
        return False
    stamp = updated_epoch(updated)
    return stamp is None or now - stamp < grace


def _suffix(snapshot_id: str) -> str:
    match = SNAPSHOT_ID.fullmatch(snapshot_id)
    return match.group(2) if match is not None else ""


def _delete_snapshot(bucket: Bucket, prefix: str, snapshot_id: str, names: set[str]) -> None:
    # The manifest goes first: a half-deleted snapshot must look incomplete.
    if MANIFEST_NAME in names:
        bucket.delete(snapshot_key(prefix, snapshot_id, MANIFEST_NAME))
    for name in sorted(names - {MANIFEST_NAME}):
        bucket.delete(snapshot_key(prefix, snapshot_id, name))


def _prune(
    settings: Settings,
    bucket: Bucket,
    keep: int,
    counts: _Counts,
    own_suffix: str,
    now: float,
    grace: float,
) -> None:
    prefix = settings.prefix
    start = len(snapshots_prefix(prefix))
    groups: dict[str, set[str]] = {}
    fresh: set[str] = set()
    for info in bucket.list(snapshots_prefix(prefix)):
        snapshot_id, separator, rest = info.name[start:].partition("/")
        if snapshot_id and separator:
            groups.setdefault(snapshot_id, set()).add(rest)
            if _recent(info.updated, now, grace):
                fresh.add(snapshot_id)

    referenced: set[str] = set()
    kept: list[str] = []
    not_complete: list[str] = []
    surplus: list[str] = []
    for snapshot_id in sorted(groups, reverse=True):
        if MANIFEST_NAME not in groups[snapshot_id]:
            not_complete.append(snapshot_id)
        elif len(kept) >= keep:
            surplus.append(snapshot_id)
        else:
            try:
                manifest = fetch_manifest(bucket, prefix, snapshot_id)
            except (ManifestError, ObjectNotFound):
                not_complete.append(snapshot_id)
                continue
            kept.append(snapshot_id)
            referenced |= manifest.digests()
    counts.kept = len(kept)
    if not kept:
        # Nothing complete: nothing is known to be safe to delete.
        return

    # The work of another writer. ``own_suffix`` empty: the caller did not say who it is.
    in_flight: set[str] = set()
    if own_suffix:
        in_flight = {
            snapshot_id
            for snapshot_id in not_complete
            if snapshot_id in fresh and _suffix(snapshot_id) not in ("", own_suffix)
        }
        complete = kept + surplus
        own_newest = max((item for item in complete if _suffix(item) == own_suffix), default="")
        overtaken = [
            item
            for item in complete
            if own_newest and item > own_newest and _suffix(item) not in ("", own_suffix)
        ]
        counts.foreign = len(in_flight) + len(overtaken)

    newest = kept[0]
    for snapshot_id in surplus:
        _delete_snapshot(bucket, prefix, snapshot_id, groups[snapshot_id])
        counts.snapshots += 1
    for snapshot_id in not_complete:
        if snapshot_id < newest and snapshot_id not in in_flight:
            _delete_snapshot(bucket, prefix, snapshot_id, groups[snapshot_id])
            counts.incomplete += 1
    if counts.foreign:
        # A blob no kept manifest lists may belong to the other writer's next manifest.
        return

    start = len(blobs_prefix(prefix))
    for info in bucket.list(blobs_prefix(prefix)):
        if info.name[start:] not in referenced and not _recent(info.updated, now, grace):
            bucket.delete(info.name)
            counts.blobs += 1


def prune(
    settings: Settings,
    bucket: Bucket | None,
    *,
    keep: int,
    logger: JsonLogger | None,
    own_suffix: str = "",
    clock: Callable[[], float] = time.time,
    grace_seconds: float = DEFAULT_GRACE_SECONDS,
) -> PruneResult:
    """Keep the newest ``keep`` complete snapshots and delete what they do not need.

    Deleted: complete snapshots beyond ``keep``; incomplete (or unreadable)
    snapshot directories older than the newest complete one; blobs that no
    kept manifest lists and that are older than ``grace_seconds`` (by the
    ``updated`` time of the listing against ``clock``, a wall clock in epoch
    seconds; an unreadable time counts as young). ``own_suffix`` is the
    ``boot_suffix`` of the calling daemon: with it, signs of another writer
    are detected (see the module text), no blob is deleted in that round, and
    a ``foreign_writer`` line is logged. ``keep`` below 1 is treated as 1.
    Never raises.
    """
    counts = _Counts()
    error = ""
    error_type = ""
    if bucket is None:
        error = ERROR_NO_BUCKET
    else:
        try:
            _prune(
                settings,
                bucket,
                max(1, int(keep)),
                counts,
                own_suffix,
                float(clock()),
                float(grace_seconds),
            )
        except BucketError:
            error = ERROR_BUCKET_UNAVAILABLE
        except Exception as failure:
            error = ERROR_INTERNAL
            error_type = type(failure).__name__
    result = PruneResult(
        ok=not error,
        kept_snapshots=counts.kept,
        deleted_snapshots=counts.snapshots,
        deleted_incomplete=counts.incomplete,
        deleted_blobs=counts.blobs,
        error=error,
        foreign_writer=counts.foreign > 0,
    )
    if logger is not None:
        if result.foreign_writer:
            logger.emit(
                KIND_SYNC,
                event="foreign_writer",
                ok=False,
                reason=REASON_FOREIGN_WRITER,
                count=counts.foreign,
            )
        logger.emit(
            KIND_SYNC,
            event="prune",
            ok=result.ok,
            keep=keep,
            kept_snapshots=result.kept_snapshots,
            deleted_snapshots=result.deleted_snapshots,
            deleted_incomplete=result.deleted_incomplete,
            deleted_blobs=result.deleted_blobs,
            reason=REASON_FOREIGN_WRITER if result.foreign_writer else "",
            error=result.error,
            error_type=error_type,
        )
    return result
