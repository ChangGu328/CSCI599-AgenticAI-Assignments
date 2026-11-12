"""Prune old snapshots and the blobs nothing refers to any more.

Called only by the sync daemon (the single bucket writer) after a successful
snapshot, never while a snapshot is being written. Nothing below
``P/markers/`` is ever listed or deleted here. Blobs are deleted only when the
manifest of every kept snapshot was read, so a bucket error can never make a
kept snapshot lose a file.
"""

from __future__ import annotations

from dataclasses import dataclass

from a3_state.bucket import Bucket, BucketError, ObjectNotFound
from a3_state.config import Settings
from a3_state.logs import KIND_SYNC, JsonLogger
from a3_state.snapshot import (
    MANIFEST_NAME,
    ManifestError,
    blobs_prefix,
    fetch_manifest,
    snapshot_key,
    snapshots_prefix,
)

ERROR_NO_BUCKET = "no_bucket"
ERROR_BUCKET_UNAVAILABLE = "bucket_unavailable"
ERROR_INTERNAL = "internal_error"


@dataclass(frozen=True)
class PruneResult:
    """What ``prune`` did. Counts are of what was actually deleted before any error."""

    ok: bool
    kept_snapshots: int = 0
    deleted_snapshots: int = 0
    deleted_incomplete: int = 0
    deleted_blobs: int = 0
    error: str = ""


@dataclass
class _Counts:
    kept: int = 0
    snapshots: int = 0
    incomplete: int = 0
    blobs: int = 0


def _delete_snapshot(bucket: Bucket, prefix: str, snapshot_id: str, names: set[str]) -> None:
    # The manifest goes first: a half-deleted snapshot must look incomplete.
    if MANIFEST_NAME in names:
        bucket.delete(snapshot_key(prefix, snapshot_id, MANIFEST_NAME))
    for name in sorted(names - {MANIFEST_NAME}):
        bucket.delete(snapshot_key(prefix, snapshot_id, name))


def _prune(settings: Settings, bucket: Bucket, keep: int, counts: _Counts) -> None:
    prefix = settings.prefix
    start = len(snapshots_prefix(prefix))
    groups: dict[str, set[str]] = {}
    for info in bucket.list(snapshots_prefix(prefix)):
        snapshot_id, separator, rest = info.name[start:].partition("/")
        if snapshot_id and separator:
            groups.setdefault(snapshot_id, set()).add(rest)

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

    newest = kept[0]
    for snapshot_id in surplus:
        _delete_snapshot(bucket, prefix, snapshot_id, groups[snapshot_id])
        counts.snapshots += 1
    for snapshot_id in not_complete:
        if snapshot_id < newest:
            _delete_snapshot(bucket, prefix, snapshot_id, groups[snapshot_id])
            counts.incomplete += 1

    start = len(blobs_prefix(prefix))
    for info in bucket.list(blobs_prefix(prefix)):
        if info.name[start:] not in referenced:
            bucket.delete(info.name)
            counts.blobs += 1


def prune(
    settings: Settings, bucket: Bucket | None, *, keep: int, logger: JsonLogger | None
) -> PruneResult:
    """Keep the newest ``keep`` complete snapshots and delete what they do not need.

    Deleted: complete snapshots beyond ``keep``; incomplete (or unreadable)
    snapshot directories older than the newest complete one; blobs that no
    kept manifest lists. ``keep`` below 1 is treated as 1. Never raises.
    """
    counts = _Counts()
    error = ""
    error_type = ""
    if bucket is None:
        error = ERROR_NO_BUCKET
    else:
        try:
            _prune(settings, bucket, max(1, int(keep)), counts)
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
    )
    if logger is not None:
        logger.emit(
            KIND_SYNC,
            event="prune",
            ok=result.ok,
            keep=keep,
            kept_snapshots=result.kept_snapshots,
            deleted_snapshots=result.deleted_snapshots,
            deleted_incomplete=result.deleted_incomplete,
            deleted_blobs=result.deleted_blobs,
            error=result.error,
            error_type=error_type,
        )
    return result
