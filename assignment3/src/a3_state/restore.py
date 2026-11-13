"""Restore the newest complete snapshot into the Hermes home at boot.

Runs before the gateway starts. The whole snapshot is downloaded into a staging
directory and verified (size, sha256, SQLite integrity) before the first file is
installed, and every file is installed with an atomic replace, so a target is
never left empty or partial. A snapshot that fails any check is skipped and the
next older one is tried. When nothing can be restored the local state is left
as it is and the boot continues: the report and the log say ``no snapshot
restored`` and why.

Two kinds of failure are kept apart. A snapshot that is bad (no or an invalid
manifest, a missing blob, a wrong checksum, a broken database) is skipped. A
bucket that does not answer is retried, the same request again, for at most
``A3_STATE_RESTORE_WAIT_SECONDS`` in total; only then is the snapshot given up
as unread and the next older one tried.

The outcome is left in a small record file in the runtime directory (outside
the home). The sync daemon reads it before its first snapshot and does not
write while the bucket holds a complete snapshot that this home does not
descend from; see ``RestoreRecord`` and ``a3_state.sync``.
"""

from __future__ import annotations

import errno
import json
import os
import shutil
import stat
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import TypeVar

from a3_state import policy
from a3_state.bucket import Bucket, BucketError, ObjectNotFound
from a3_state.config import Settings, is_inside
from a3_state.logs import KIND_BOOT, KIND_RESTORE, JsonLogger
from a3_state.snapshot import (
    BEGIN_NAME,
    MANIFEST_NAME,
    SNAPSHOT_ID,
    FileEntry,
    Manifest,
    ManifestError,
    SkippedEntry,
    blob_key,
    fetch_manifest,
    sha256_hex,
    snapshots_prefix,
    sqlite_integrity_ok,
)

OUTCOME_RESTORED = "restored"
OUTCOME_NONE = "no_snapshot_restored"
# The exact text of the ``outcome`` log field when nothing was restored.
LOG_TEXT_NONE = "no snapshot restored"

REASON_NO_BUCKET = "no_bucket"
REASON_BUCKET_UNAVAILABLE = "bucket_unavailable"
REASON_NO_SNAPSHOT_FOUND = "no_snapshot_found"
REASON_NO_COMPLETE_SNAPSHOT = "no_complete_snapshot"
REASON_LOCAL_ERROR = "local_error"
REASON_INTERNAL = "internal_error"

SKIP_NO_MANIFEST = "no_manifest"
SKIP_MANIFEST_INVALID = "manifest_invalid"
SKIP_BLOB_MISSING = "blob_missing"
SKIP_CHECKSUM_MISMATCH = "checksum_mismatch"
SKIP_SQLITE_INTEGRITY = "sqlite_integrity_failed"
SKIP_BUCKET_UNAVAILABLE = "bucket_unavailable"
SKIP_LOCAL_ERROR = "local_error"

FILE_EXTRA_NOT_CONFIGURED = "extra_not_configured"
FILE_NOT_IN_SET = "not_in_snapshot_set"
FILE_INSTALL_FAILED = "install_failed"
FILE_UNSAFE_TARGET = "unsafe_target"

MEMORY_FILES: tuple[str, ...] = ("memories/MEMORY.md", "memories/USER.md")
MEMORY_ABSENT = "absent"
MEMORY_PRESENT = "present"
MEMORY_OLDER = "older"
MEMORY_NEWER = "newer"

STAGING_PREFIX = ".a3-restore-"

# Skip reasons that say "this snapshot could not be read", not "this snapshot is bad".
UNREAD_REASONS: frozenset[str] = frozenset({SKIP_BUCKET_UNAVAILABLE, SKIP_LOCAL_ERROR})
# Skip reasons that say "restore looked at this snapshot and it cannot be used".
REJECTED_REASONS: frozenset[str] = frozenset(
    {SKIP_MANIFEST_INVALID, SKIP_BLOB_MISSING, SKIP_CHECKSUM_MISMATCH, SKIP_SQLITE_INTEGRITY}
)
RECORD_SCHEMA = 1
RECORD_MAX_IDS = 1000
WRITTEN_BY_RESTORE = "restore"
WRITTEN_BY_SYNC = "sync"
RETRY_FIRST_PAUSE_SECONDS = 1.0
RETRY_MAX_PAUSE_SECONDS = 8.0

_T = TypeVar("_T")


@dataclass(frozen=True)
class SkippedSnapshot:
    """A snapshot that restore looked at and did not use."""

    snapshot_id: str
    reason: str


@dataclass(frozen=True)
class RestoreReport:
    """What ``restore_latest`` did.

    ``local_memory_before`` maps each memory file to ``absent``, ``older`` or
    ``newer`` (its modification time against the snapshot's ``created_utc``),
    or to ``present`` when no snapshot was chosen to compare with.
    ``skipped_files`` lists files of the restored snapshot that were not
    installed, with a reason.
    """

    outcome: str
    snapshot_id: str = ""
    files_restored: int = 0
    skipped: tuple[SkippedSnapshot, ...] = ()
    local_memory_before: dict[str, str] = field(default_factory=dict)
    reason: str = ""
    skipped_files: tuple[SkippedEntry, ...] = ()


@dataclass(frozen=True)
class _Staged:
    entry: FileEntry
    staged: Path
    target: Path
    kind: str
    inside_home: bool


class _Rejected(Exception):
    """A candidate snapshot failed a check; the message is the reason code."""


@dataclass(frozen=True)
class RestoreRecord:
    """What the sync daemon needs to know about the lineage of the local home.

    - ``outcome``, ``reason``, ``snapshot_id``: as in the restore report of this boot.
    - ``head``: the id of the bucket snapshot the home descends from: the one
      restored, later the newest one the daemon wrote from this home; "" when none.
    - ``unread``: snapshots restore could not read (bucket or local failure).
    - ``rejected``: snapshots restore read and found unusable. Superseding one
      of them loses nothing.
    - ``prune_allowed``: False when nothing could be restored although snapshots
      exist; the damaged snapshots are then kept for a manual recovery.
    - ``written_by``: ``restore``, or ``sync`` when the daemon found no record.
    """

    outcome: str
    reason: str = ""
    snapshot_id: str = ""
    head: str = ""
    unread: tuple[str, ...] = ()
    rejected: tuple[str, ...] = ()
    prune_allowed: bool = False
    written_by: str = WRITTEN_BY_RESTORE


def record_of(report: RestoreReport) -> RestoreRecord:
    """The record for a restore report."""
    restored = report.outcome == OUTCOME_RESTORED
    return RestoreRecord(
        outcome=report.outcome,
        reason=report.reason,
        snapshot_id=report.snapshot_id,
        head=report.snapshot_id if restored else "",
        unread=tuple(i.snapshot_id for i in report.skipped if i.reason in UNREAD_REASONS),
        rejected=tuple(i.snapshot_id for i in report.skipped if i.reason in REJECTED_REASONS),
        prune_allowed=restored or report.reason == REASON_NO_SNAPSHOT_FOUND,
    )


def _ids(value: object) -> tuple[str, ...] | None:
    if not isinstance(value, list) or len(value) > RECORD_MAX_IDS:
        return None
    if not all(isinstance(item, str) and SNAPSHOT_ID.fullmatch(item) for item in value):
        return None
    return tuple(str(item) for item in value)


def clear_restore_record(settings: Settings) -> None:
    """Remove the record of an earlier run. Never raises."""
    try:
        os.unlink(settings.restore_record_path)
    except OSError:
        pass


def write_restore_record(settings: Settings, record: RestoreRecord) -> bool:
    """Write the record atomically, mode 0600. Never raises; False when it was not written.

    Nothing is written when the runtime directory lies inside the Hermes home.
    """
    try:
        if is_inside(settings.runtime_dir, settings.home):
            return False
        body = {
            "schema": RECORD_SCHEMA,
            "outcome": record.outcome,
            "reason": record.reason,
            "snapshot_id": record.snapshot_id,
            "head": record.head,
            "unread": list(record.unread[:RECORD_MAX_IDS]),
            "rejected": list(record.rejected[:RECORD_MAX_IDS]),
            "prune_allowed": record.prune_allowed,
            "written_by": record.written_by,
        }
        data = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        os.makedirs(settings.runtime_dir, mode=0o700, exist_ok=True)
        target = settings.restore_record_path
        temporary = target.with_name(f"{target.name}.{os.getpid()}.tmp")
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        _write_new(temporary, data.encode("ascii"))
        os.replace(temporary, target)
        return True
    except Exception:
        return False


def load_restore_record(settings: Settings) -> RestoreRecord | None:
    """The record in the runtime directory, or None when missing or not usable. Never raises."""
    try:
        if is_inside(settings.runtime_dir, settings.home):
            return None
        with open(settings.restore_record_path, "rb") as handle:
            body = json.loads(handle.read(1 << 20))
        if not isinstance(body, dict) or body.get("schema") != RECORD_SCHEMA:
            return None
        outcome, reason = body.get("outcome"), body.get("reason")
        snapshot_id, head = body.get("snapshot_id"), body.get("head")
        unread, rejected = _ids(body.get("unread")), _ids(body.get("rejected"))
        allowed, written_by = body.get("prune_allowed"), body.get("written_by")
        if not isinstance(outcome, str) or not isinstance(reason, str):
            return None
        if not isinstance(snapshot_id, str) or not isinstance(head, str):
            return None
        if any(item and not SNAPSHOT_ID.fullmatch(item) for item in (snapshot_id, head)):
            return None
        if unread is None or rejected is None or not isinstance(allowed, bool):
            return None
        if written_by not in (WRITTEN_BY_RESTORE, WRITTEN_BY_SYNC):
            return None
        return RestoreRecord(
            outcome, reason, snapshot_id, head, unread, rejected, allowed, str(written_by)
        )
    except Exception:
        return None


def advance_restore_record(settings: Settings, record: RestoreRecord, head: str) -> RestoreRecord:
    """Record that the home now also descends from ``head`` (a snapshot just written from it)."""
    updated = replace(record, head=head)
    write_restore_record(settings, updated)
    return updated


class _Budget:
    """Retries a bucket call that got no answer, within one total waiting time.

    ``ObjectNotFound`` is an answer and is never retried. The pause doubles from
    one second up to eight. The total is bounded both by the sum of the pauses
    and by the clock, so a clock that stands still (tests) cannot make it loop.
    """

    def __init__(
        self, seconds: float, sleep: Callable[[float], None], clock: Callable[[], float]
    ) -> None:
        self._total = max(0.0, seconds)
        self._sleep = sleep
        self._clock = clock
        self._started = self._now()
        self.waited = 0.0
        self.retries = 0

    def _now(self) -> float:
        try:
            return float(self._clock())
        except Exception:
            return 0.0

    def _pause(self, wanted: float) -> bool:
        remaining = self._total - max(self.waited, self._now() - self._started)
        if remaining <= 0:
            return False
        step = min(wanted, remaining)
        try:
            self._sleep(step)
        except Exception:
            return False
        self.waited += step
        self.retries += 1
        return True

    def call(self, action: Callable[[], _T]) -> _T:
        pause = RETRY_FIRST_PAUSE_SECONDS
        while True:
            try:
                return action()
            except ObjectNotFound:
                raise
            except BucketError:
                if not self._pause(pause):
                    raise
                pause = min(pause * 2, RETRY_MAX_PAUSE_SECONDS)


def _memory_state(home: Path, created_epoch: float | None) -> dict[str, str]:
    state: dict[str, str] = {}
    for rel in MEMORY_FILES:
        try:
            info = os.lstat(home / rel)
        except OSError:
            state[rel] = MEMORY_ABSENT
            continue
        if not stat.S_ISREG(info.st_mode):
            state[rel] = MEMORY_ABSENT
        elif created_epoch is None:
            state[rel] = MEMORY_PRESENT
        else:
            state[rel] = MEMORY_NEWER if info.st_mtime > created_epoch else MEMORY_OLDER
    return state


def _fsync_dir(path: Path) -> None:
    try:
        descriptor = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(descriptor)
    except OSError:
        pass
    finally:
        os.close(descriptor)


def _write_new(path: Path, data: bytes, mode: int = 0o600) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    try:
        view = memoryview(data)
        while view:
            written = os.write(descriptor, view)
            view = view[written:]
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _process_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def _remove_stale_staging(base: Path) -> None:
    try:
        names = os.listdir(base)
    except OSError:
        return
    for name in names:
        if not name.startswith(STAGING_PREFIX):
            continue
        owner = name.rpartition("-")[2]
        if owner.isdigit() and int(owner) != os.getpid() and _process_alive(int(owner)):
            # Another restore is running right now: its directory is not stale.
            continue
        shutil.rmtree(base / name, ignore_errors=True)


def _make_staging(home: Path, snapshot_id: str) -> Path | None:
    """A fresh private directory on the file system of the home."""
    name = f"{STAGING_PREFIX}{snapshot_id}-{os.getpid()}"
    bases: list[Path] = []
    parent = home.parent
    try:
        same_device = os.stat(parent).st_dev == os.stat(home).st_dev
    except OSError:
        same_device = False
    if parent != home and same_device and os.access(parent, os.W_OK | os.X_OK):
        bases.append(parent)
    bases.append(home)
    for base in bases:
        _remove_stale_staging(base)
        try:
            os.mkdir(base / name, 0o700)
        except OSError:
            continue
        return base / name
    return None


def _stage(
    settings: Settings,
    bucket: Bucket,
    manifest: Manifest,
    staging: Path,
    skipped_files: list[SkippedEntry],
    budget: _Budget,
) -> list[_Staged]:
    """Download and verify every file of a snapshot. Raises _Rejected on the first failure."""
    extra = settings.extra_map
    staged: list[_Staged] = []
    for index, entry in enumerate(manifest.files):
        if entry.path.startswith(policy.EXTRA_PREFIX):
            name = entry.path[len(policy.EXTRA_PREFIX) :]
            if name not in extra:
                skipped_files.append(SkippedEntry(entry.path, FILE_EXTRA_NOT_CONFIGURED))
                continue
            target, kind, inside_home = extra[name], policy.KIND_FILE, False
        else:
            classified = policy.classify(entry.path)
            if classified is None:
                skipped_files.append(SkippedEntry(entry.path, FILE_NOT_IN_SET))
                continue
            target, kind, inside_home = settings.home / entry.path, classified, True
        key = blob_key(settings.prefix, entry.sha256)
        try:
            # Blobs already staged are not downloaded again: only this call is repeated.
            data = budget.call(partial(bucket.get, key))
        except ObjectNotFound:
            raise _Rejected(SKIP_BLOB_MISSING) from None
        except BucketError:
            raise _Rejected(SKIP_BUCKET_UNAVAILABLE) from None
        if len(data) != entry.size or sha256_hex(data) != entry.sha256:
            raise _Rejected(SKIP_CHECKSUM_MISMATCH)
        if entry.path in policy.CREDENTIAL_FILES and not policy.valid_credential_bytes(data):
            skipped_files.append(SkippedEntry(entry.path, policy.REASON_INVALID_CREDENTIAL))
            continue
        path = staging / f"f{index:06d}"
        try:
            _write_new(path, data)
        except OSError:
            raise _Rejected(SKIP_LOCAL_ERROR) from None
        if kind == policy.KIND_SQLITE and not sqlite_integrity_ok(path):
            raise _Rejected(SKIP_SQLITE_INTEGRITY)
        staged.append(_Staged(entry, path, target, kind, inside_home))
    return staged


def _make_parents(home: Path, rel: str) -> bool:
    """Create the directories of a home-relative path, mode 0700. No symlink is crossed."""
    current = home
    for segment in rel.split("/")[:-1]:
        current = current / segment
        try:
            info = os.lstat(current)
        except FileNotFoundError:
            try:
                os.mkdir(current, 0o700)
                os.chmod(current, 0o700)
            except OSError:
                return False
            continue
        except OSError:
            return False
        if not stat.S_ISDIR(info.st_mode):
            return False
    return True


def _install(item: _Staged, home: Path, serial: int) -> str:
    """Put one verified file in place atomically. Returns "" or a reason code."""
    target = item.target
    if item.inside_home:
        if not _make_parents(home, item.entry.path):
            return FILE_UNSAFE_TARGET
    else:
        try:
            os.makedirs(target.parent, mode=0o700, exist_ok=True)
        except OSError:
            return FILE_INSTALL_FAILED
    try:
        if stat.S_ISDIR(os.lstat(target).st_mode):
            return FILE_UNSAFE_TARGET
    except OSError:
        pass
    mode = (item.entry.mode & 0o700) | 0o600
    temporary: Path | None = None
    try:
        os.chmod(item.staged, mode)
        if item.kind == policy.KIND_SQLITE:
            # A sidecar of the old database must never be paired with the new file.
            for suffix in policy.SQLITE_SIDECAR_SUFFIXES:
                try:
                    os.unlink(str(target) + suffix)
                except FileNotFoundError:
                    pass
        try:
            os.replace(item.staged, target)
        except OSError as error:
            if error.errno != errno.EXDEV:
                raise
            # Another file system: copy beside the target first, then replace.
            temporary = target.parent / f"{STAGING_PREFIX}{os.getpid()}-{serial}.tmp"
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
            _write_new(temporary, item.staged.read_bytes(), mode)
            os.chmod(temporary, mode)
            os.replace(temporary, target)
            temporary = None
        _fsync_dir(target.parent)
    except OSError:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except OSError:
                pass
        return FILE_INSTALL_FAILED
    return ""


def _snapshot_ids(names: list[str], prefix: str) -> dict[str, set[str]]:
    """Group the object names below ``P/snapshots/`` by snapshot id."""
    start = len(snapshots_prefix(prefix))
    groups: dict[str, set[str]] = {}
    for name in names:
        snapshot_id, separator, rest = name[start:].partition("/")
        if snapshot_id and separator:
            groups.setdefault(snapshot_id, set()).add(rest)
    return groups


def _restore(settings: Settings, bucket: Bucket | None, budget: _Budget) -> RestoreReport:
    home = settings.home
    before = _memory_state(home, None)
    if bucket is None:
        return RestoreReport(OUTCOME_NONE, local_memory_before=before, reason=REASON_NO_BUCKET)
    try:
        listing = budget.call(lambda: bucket.list(snapshots_prefix(settings.prefix)))
    except BucketError:
        return RestoreReport(
            OUTCOME_NONE, local_memory_before=before, reason=REASON_BUCKET_UNAVAILABLE
        )
    groups = _snapshot_ids([info.name for info in listing], settings.prefix)
    if not groups:
        return RestoreReport(
            OUTCOME_NONE, local_memory_before=before, reason=REASON_NO_SNAPSHOT_FOUND
        )

    skipped: list[SkippedSnapshot] = []
    for snapshot_id in sorted(groups, reverse=True):
        if MANIFEST_NAME not in groups[snapshot_id]:
            if BEGIN_NAME in groups[snapshot_id]:
                skipped.append(SkippedSnapshot(snapshot_id, SKIP_NO_MANIFEST))
            continue
        try:
            manifest = budget.call(partial(fetch_manifest, bucket, settings.prefix, snapshot_id))
        except ManifestError:
            skipped.append(SkippedSnapshot(snapshot_id, SKIP_MANIFEST_INVALID))
            continue
        except ObjectNotFound:
            skipped.append(SkippedSnapshot(snapshot_id, SKIP_NO_MANIFEST))
            continue
        except BucketError:
            skipped.append(SkippedSnapshot(snapshot_id, SKIP_BUCKET_UNAVAILABLE))
            continue
        try:
            os.makedirs(home, mode=0o700, exist_ok=True)
        except OSError:
            skipped.append(SkippedSnapshot(snapshot_id, SKIP_LOCAL_ERROR))
            break
        staging = _make_staging(home, snapshot_id)
        if staging is None:
            skipped.append(SkippedSnapshot(snapshot_id, SKIP_LOCAL_ERROR))
            break
        try:
            skipped_files: list[SkippedEntry] = []
            try:
                staged = _stage(settings, bucket, manifest, staging, skipped_files, budget)
            except _Rejected as rejected:
                skipped.append(SkippedSnapshot(snapshot_id, str(rejected)))
                continue
            # The whole snapshot is verified: only now is anything installed.
            before = _memory_state(home, manifest.created_epoch())
            installed = 0
            for serial, item in enumerate(staged):
                problem = _install(item, home, serial)
                if problem:
                    skipped_files.append(SkippedEntry(item.entry.path, problem))
                else:
                    installed += 1
            if staged and not installed:
                return RestoreReport(
                    OUTCOME_NONE,
                    skipped=tuple(skipped) + (SkippedSnapshot(snapshot_id, SKIP_LOCAL_ERROR),),
                    local_memory_before=before,
                    reason=REASON_LOCAL_ERROR,
                    skipped_files=tuple(skipped_files),
                )
            return RestoreReport(
                OUTCOME_RESTORED,
                snapshot_id=snapshot_id,
                files_restored=installed,
                skipped=tuple(skipped),
                local_memory_before=before,
                skipped_files=tuple(skipped_files),
            )
        finally:
            shutil.rmtree(staging, ignore_errors=True)

    reasons = {item.reason for item in skipped} - {SKIP_NO_MANIFEST}
    if reasons == {SKIP_BUCKET_UNAVAILABLE}:
        reason = REASON_BUCKET_UNAVAILABLE
    elif reasons == {SKIP_LOCAL_ERROR}:
        reason = REASON_LOCAL_ERROR
    else:
        reason = REASON_NO_COMPLETE_SNAPSHOT
    return RestoreReport(
        OUTCOME_NONE, skipped=tuple(skipped), local_memory_before=before, reason=reason
    )


def restore_latest(
    settings: Settings,
    bucket: Bucket | None,
    *,
    logger: JsonLogger | None,
    clock: Callable[[], float] = time.time,
    sleep: Callable[[float], None] = time.sleep,
) -> RestoreReport:
    """Restore the newest complete snapshot. Never raises.

    ``clock`` is a wall clock in epoch seconds (used for the duration in the
    log line and to bound the waiting). ``sleep`` is the pause between two
    tries of a bucket call that got no answer; all pauses together stay within
    ``settings.restore_wait_seconds``. Files that exist locally and are not in
    the snapshot are left untouched. The ``boot`` log line (local memory files
    before the restore) is written before the ``restore`` line.

    The record of an earlier run is removed first and the record of this run
    is written last, so the sync daemon never reads the outcome of another boot
    as that of this one.
    """
    error_type = ""
    try:
        started = float(clock())
    except Exception:
        started = 0.0
    clear_restore_record(settings)
    budget = _Budget(settings.restore_wait_seconds, sleep, clock)
    try:
        report = _restore(settings, bucket, budget)
    except Exception as error:
        error_type = type(error).__name__
        try:
            before = _memory_state(settings.home, None)
        except Exception:
            before = {}
        report = RestoreReport(OUTCOME_NONE, local_memory_before=before, reason=REASON_INTERNAL)
    record = record_of(report)
    recorded = write_restore_record(settings, record)
    # Degraded: the home may not hold the newest state of the bucket.
    degraded = bool(record.unread) or report.reason in (
        REASON_BUCKET_UNAVAILABLE,
        REASON_LOCAL_ERROR,
        REASON_INTERNAL,
    )
    if logger is not None:
        states = list(report.local_memory_before.values())
        logger.emit(
            KIND_BOOT,
            event="local_state",
            memory_present=sum(1 for state in states if state != MEMORY_ABSENT),
            memory_absent=states.count(MEMORY_ABSENT),
            memory_older=states.count(MEMORY_OLDER),
            memory_newer=states.count(MEMORY_NEWER),
            bucket_configured=bucket is not None,
        )
        try:
            duration_ms = int((float(clock()) - started) * 1000)
        except Exception:
            duration_ms = 0
        logger.emit(
            KIND_RESTORE,
            event="restore",
            outcome=OUTCOME_RESTORED if report.outcome == OUTCOME_RESTORED else LOG_TEXT_NONE,
            reason=report.reason,
            snapshot_id=report.snapshot_id,
            files_restored=report.files_restored,
            skipped_snapshots=[f"{item.snapshot_id}:{item.reason}" for item in report.skipped],
            skipped_files=[f"{item.path}:{item.reason}" for item in report.skipped_files],
            error_type=error_type,
            duration_ms=duration_ms,
            degraded=degraded,
            attempt=budget.retries + 1,
            waited_ms=int(budget.waited * 1000),
            recorded=recorded,
        )
    return report
