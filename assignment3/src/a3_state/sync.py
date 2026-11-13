"""The sync daemon: the only process that writes to the bucket.

It watches the snapshot set without any hook into Hermes: every poll it
computes a fingerprint, ``(size, mtime_ns, inode, ctime_ns)`` of each file of the
set (and of a non-empty ``-wal`` sidecar of each SQLite file). A memory-tool call and a cron
run both change a file of the set, so both are seen here.

Rules:

- no snapshot is taken while the fingerprint equals that of the last
  successful snapshot, and none when the set is empty;
- a change is copied once ``A3_STATE_MIN_INTERVAL_SECONDS`` have passed since
  the last attempt;
- a change of a credential file or of an extra file is copied at once;
- after a failed attempt the change stays queued and is retried with a growing
  wait, never shorter than the minimum interval and never longer than
  ``A3_STATE_MAX_INTERVAL_SECONDS``; a failure never stops the loop;
- on stop one final snapshot is taken if anything changed, bounded by
  ``A3_STATE_SHUTDOWN_TIMEOUT_SECONDS``; an unavailable bucket never blocks
  the exit;
- before its first snapshot the daemon checks the lineage of the home: it reads
  the record that ``restore`` left in the runtime directory and lists the
  bucket. While the bucket holds a complete snapshot that is newer than the one
  this home descends from, and that restore did not find unusable, nothing is
  written and nothing is pruned. The log line has ``event``
  ``snapshot_blocked`` and ``reason`` ``restore_not_applied``; its ``error``
  field holds the reason of the restore record (``no_restore_record`` when
  there is none) and ``snapshot_id`` the snapshot that blocks. A snapshot of
  this home would become the newest one and replace state that was never
  restored. A missing or unreadable record is
  treated like a failed restore. The check is repeated at every attempt and
  the block ends by itself when the bucket holds no such snapshot; it applies
  to requests and to the final snapshot as well. The marker service is not
  affected;
- a file that could not be captured (carried forward from the previous
  snapshot, or skipped for a passing reason) stays "changed": it is retried
  with a growing wait, a request or the final snapshot tries it again, and the
  result is reported as ``partial``, never as ``complete`` or ``unchanged``;
- after a boot in which nothing could be restored although snapshots exist,
  the daemon may write but does not prune, so the damaged snapshots stay
  available.

All snapshots run in one worker thread, so two never overlap and the main
thread stays free to notice the stop request. The daemon also hosts the marker
service. It writes nothing under the Hermes home.
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from a3_state import policy
from a3_state.bucket import Bucket, BucketError, ObjectNotFound
from a3_state.config import Settings, is_inside
from a3_state.logs import KIND_CONFIG, KIND_SHUTDOWN, KIND_SNAPSHOT, KIND_SYNC, JsonLogger
from a3_state.markers import MarkerStore, marker_bucket
from a3_state.restore import (
    WRITTEN_BY_SYNC,
    RestoreRecord,
    advance_restore_record,
    load_restore_record,
    write_restore_record,
)
from a3_state.retention import prune
from a3_state.service import MarkerService
from a3_state.snapshot import (
    ERROR_BUCKET_UNAVAILABLE,
    RETRY_REASONS,
    Manifest,
    ManifestError,
    SnapshotResult,
    boot_suffix,
    fetch_manifest,
    latest_manifest,
    manifest_candidates,
    new_boot_id,
    take_snapshot,
)

Fingerprint = dict[str, tuple[int, ...]]

TRIGGER_CHANGE = "change"
TRIGGER_IMMEDIATE = "immediate"
TRIGGER_RETRY = "retry"
TRIGGER_REQUEST = "request"
TRIGGER_SHUTDOWN = "shutdown"

OUTCOME_COMPLETE = "complete"
OUTCOME_FAILED = "failed"
OUTCOME_UNCHANGED = "unchanged"
OUTCOME_TIMEOUT = "timeout"
OUTCOME_STOPPING = "stopping"
OUTCOME_BLOCKED = "blocked"
OUTCOME_PARTIAL = "partial"

# The bucket holds a complete snapshot that this home does not descend from.
ERROR_RESTORE_NOT_APPLIED = "restore_not_applied"
REASON_NO_RECORD = "no_restore_record"

WAL_SUFFIX = "-wal"
MAIN_WAIT_SECONDS = 0.5
_MAX_BACKOFF_DOUBLINGS = 16


@dataclass
class _Request:
    """One ``snapshot_now`` request waiting for the worker."""

    done: threading.Event = field(default_factory=threading.Event)
    reply: dict[str, object] = field(default_factory=dict)


def _stat_pair(path: str) -> tuple[int, ...] | None:
    try:
        info = os.lstat(path)
    except OSError:
        return None
    # The inode and the change time are part of the tuple: an atomic replace gives the
    # file a new inode even when size and modification time happen to stay the same.
    return int(info.st_size), int(info.st_mtime_ns), int(info.st_ino), int(info.st_ctime_ns)


def changed_paths(current: Fingerprint, earlier: Fingerprint | None) -> list[str]:
    """The paths whose entry differs between two fingerprints (added, removed, changed)."""
    if earlier is None:
        return sorted(current)
    names = set(current) | set(earlier)
    return sorted(name for name in names if current.get(name) != earlier.get(name))


class SyncDaemon:
    """Polls the snapshot set and writes snapshots. See the module text for the rules.

    ``clock`` is a wall clock in epoch seconds; it is used both for snapshot
    ids and for the intervals. ``sleep`` replaces the wait between two polls
    (tests); by default the worker waits on an event, so a stop request or a
    ``snapshot_now`` request wakes it at once.
    """

    def __init__(
        self,
        settings: Settings,
        bucket: Bucket | None,
        logger: JsonLogger | None = None,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] | None = None,
        *,
        boot_id: str = "",
    ) -> None:
        self._settings = settings
        self._bucket = bucket
        self._logger = logger
        self._clock = clock
        self._sleep = sleep
        self.boot_id = boot_id or new_boot_id()
        self.stop_signal = ""
        self._previous: Manifest | None = None
        self._last_ok: Fingerprint | None = None
        self._attempted: Fingerprint | None = None
        self._last_attempt: float | None = None
        self._failures = 0
        self._snapshots = 0
        self._last_snapshot_id = ""
        self._pending = False
        self._state_lock = threading.Lock()
        self._poll_lock = threading.Lock()
        self._requests: list[_Request] = []
        self._wake = threading.Event()
        self._stopping = threading.Event()
        self._worker_done = threading.Event()
        self._final_outcome = OUTCOME_UNCHANGED
        self._final_snapshot_id = ""
        # Lineage gate: closed until the first check finds nothing this home would shadow.
        self._gate_open = False
        self._record: RestoreRecord | None = None
        self._blocked_reason = ""
        self._blocked_by = ""
        self._last_blocked_log: float | None = None
        self._prune_allowed = False
        self._prune_note_logged = False
        # Fingerprint keys of files the last snapshot could not capture.
        self._uncaptured: frozenset[str] = frozenset()
        self._partials = 0

    # --- small helpers ---

    def _log(self, kind: str, **fields: object) -> None:
        if self._logger is not None:
            self._logger.emit(kind, **fields)

    def fingerprint(self) -> Fingerprint:
        """``path -> (size, mtime_ns, inode, ctime_ns)`` for the snapshot set as it is now.

        An empty ``-wal`` sidecar is left out: SQLite creates one when a reader
        attaches (the snapshot itself does), and it holds no data.
        """
        found: Fingerprint = {}
        settings = self._settings
        for item in policy.plan_files(settings.home, settings.extra_map):
            pair = _stat_pair(str(item.path))
            if pair is None:
                continue
            found[item.rel] = pair
            if item.kind == policy.KIND_SQLITE:
                wal = _stat_pair(str(item.path) + WAL_SUFFIX)
                if wal is not None and wal[0] > 0:
                    found[item.rel + WAL_SUFFIX] = wal
        return found

    def retry_wait(self) -> float:
        """Seconds that must pass after the last attempt before the next ordinary one."""
        return self._backoff(self._failures)

    def _backoff(self, failures: int) -> float:
        settings = self._settings
        if failures <= 0:
            return settings.min_interval_seconds
        base = max(settings.min_interval_seconds, settings.poll_seconds)
        grown = base * float(2 ** min(failures - 1, _MAX_BACKOFF_DOUBLINGS))
        return max(settings.min_interval_seconds, min(settings.max_interval_seconds, grown))

    def _wait_for(self, changed: list[str]) -> float:
        """The wait before the next ordinary attempt, given what differs from the last copy."""
        if self._failures:
            return self.retry_wait()
        if self._partials and all(path in self._uncaptured for path in changed):
            # Only files that could not be captured are left: back off like a failure.
            return self._backoff(self._partials)
        return self._settings.min_interval_seconds

    def status(self) -> dict[str, object]:
        """Counters for the ``status`` request of the marker service. No content."""
        with self._state_lock:
            return {
                "pid": os.getpid(),
                "boot_id": self.boot_id,
                "bucket_configured": self._bucket is not None,
                "pending": self._pending,
                "queued": self._failures,
                "snapshots": self._snapshots,
                "snapshot_id": self._last_snapshot_id,
                "blocked": bool(self._blocked_reason),
                "blocked_reason": self._blocked_reason,
                "uncaptured": len(self._uncaptured),
            }

    # --- one poll ---

    def poll_once(self, *, force: bool = False, trigger: str = "") -> SnapshotResult | None:
        """Look at the snapshot set once and take a snapshot when one is due.

        Returns the snapshot result, or None when no snapshot was attempted.
        ``force`` skips the waiting rules (a request or the shutdown), but
        never the "nothing changed" rule. Never raises.
        """
        with self._poll_lock:
            try:
                return self._poll(force, trigger)
            except Exception as error:
                self._log(KIND_SYNC, event="poll", ok=False, error_type=type(error).__name__)
                return None

    def _poll(self, force: bool, trigger: str) -> SnapshotResult | None:
        current = self.fingerprint()
        if not current or current == self._last_ok:
            with self._state_lock:
                self._pending = False
            return None
        now = float(self._clock())
        changed = changed_paths(current, self._last_ok)
        fresh = changed_paths(current, self._attempted) if self._attempted is not None else []
        immediate = any(policy.is_immediate(path) for path in fresh)
        if not self._pending:
            with self._state_lock:
                self._pending = True
            self._log(KIND_SYNC, event="change_detected", changed=len(changed), pending=True)
        if force:
            chosen = trigger or TRIGGER_REQUEST
        elif self._last_attempt is None:
            chosen = TRIGGER_CHANGE
        elif immediate:
            chosen = TRIGGER_IMMEDIATE
        else:
            elapsed = now - self._last_attempt
            if 0 <= elapsed < self._wait_for(changed):
                return None
            again = self._failures or all(path in self._uncaptured for path in changed)
            chosen = TRIGGER_RETRY if again else TRIGGER_CHANGE
        return self._snapshot(current, now, chosen, len(changed), immediate)

    # --- the lineage gate ---

    def _lineage_gate(self, now: float) -> SnapshotResult | None:
        """None when this home may be written to the bucket, else the failed result.

        The home descends from ``head``: the snapshot restored in this boot or,
        later, the newest one written from this home. Every complete snapshot
        newer than ``head`` must be one that restore read and found unusable;
        any other one would be shadowed by a snapshot of this home.
        """
        bucket = self._bucket
        if self._gate_open or bucket is None:
            return None
        settings = self._settings
        record = load_restore_record(settings)
        head = record.head if record is not None else ""
        rejected = set(record.rejected) if record is not None else set()
        blocking = ""
        try:
            candidates, any_objects = manifest_candidates(bucket, settings.prefix)
            for snapshot_id in candidates:
                if head and snapshot_id <= head:
                    break
                if snapshot_id in rejected:
                    continue
                try:
                    fetch_manifest(bucket, settings.prefix, snapshot_id)
                except (ManifestError, ObjectNotFound):
                    continue  # restore would skip it too: nothing restorable is shadowed
                blocking = snapshot_id
                break
        except BucketError:
            return SnapshotResult(ok=False, error=ERROR_BUCKET_UNAVAILABLE)
        if blocking:
            with self._state_lock:
                self._blocked_reason = ERROR_RESTORE_NOT_APPLIED
                self._blocked_by = blocking
            self._record = record
            return SnapshotResult(ok=False, error=ERROR_RESTORE_NOT_APPLIED)
        if record is None:
            # No restore ran here and the bucket holds nothing a snapshot could shadow.
            record = RestoreRecord(
                outcome="",
                reason=REASON_NO_RECORD,
                prune_allowed=not any_objects,
                written_by=WRITTEN_BY_SYNC,
            )
            write_restore_record(settings, record)
        was_blocked = bool(self._blocked_reason)
        with self._state_lock:
            self._blocked_reason = ""
            self._blocked_by = ""
        self._record = record
        self._prune_allowed = record.prune_allowed
        self._gate_open = True
        self._log(
            KIND_SYNC,
            event="snapshot_gate",
            outcome="unblocked" if was_blocked else "open",
            reason=record.reason,
            previous_snapshot_id=head,
            prune_allowed=record.prune_allowed,
        )
        return None

    def _log_blocked(self, now: float, failures: int) -> None:
        """One clear line per blocked attempt, at most one per minimum interval."""
        settings = self._settings
        window = max(settings.min_interval_seconds, settings.poll_seconds)
        last = self._last_blocked_log
        if last is not None and 0 <= now - last < window:
            return
        self._last_blocked_log = now
        record = self._record
        self._log(
            KIND_SYNC,
            event="snapshot_blocked",
            ok=False,
            blocked=True,
            reason=ERROR_RESTORE_NOT_APPLIED,
            error=record.reason if record is not None else REASON_NO_RECORD,
            snapshot_id=self._blocked_by,
            previous_snapshot_id=record.head if record is not None else "",
            pending=True,
            queued=failures,
            interval_seconds=self.retry_wait(),
        )

    def _snapshot(
        self, current: Fingerprint, now: float, trigger: str, changed: int, immediate: bool
    ) -> SnapshotResult:
        settings = self._settings
        self._last_attempt = now
        self._attempted = current
        self._log(
            KIND_SYNC,
            event="snapshot_due",
            trigger=trigger,
            changed=changed,
            immediate=immediate,
            attempt=self._failures + 1,
        )
        blocked = self._lineage_gate(now)
        if blocked is not None:
            with self._state_lock:
                self._failures += 1
                failures = self._failures
            if blocked.error == ERROR_RESTORE_NOT_APPLIED:
                self._log_blocked(now, failures)
            else:
                # The bucket did not answer the lineage check: a failed snapshot attempt,
                # logged in the same shape as one that failed while uploading.
                self._log(
                    KIND_SNAPSHOT,
                    event="snapshot",
                    outcome=OUTCOME_FAILED,
                    ok=False,
                    snapshot_id="",
                    error=blocked.error,
                )
                self._log_queued(failures, blocked.error)
            return blocked
        if self._previous is None and self._bucket is not None:
            # After a restart: upload only what differs from the newest snapshot.
            self._previous = latest_manifest(self._bucket, settings.prefix)
        result = take_snapshot(
            settings,
            self._bucket,
            previous=self._previous,
            logger=self._logger,
            clock=self._clock,
            boot_id=self.boot_id,
            spool_dir=settings.spool_dir,
            skip_unchanged=True,
        )
        if not result.ok:
            with self._state_lock:
                self._failures += 1
                failures = self._failures
            self._log_queued(failures, result.error)
            return result

        # Files that are in the manifest only as an older copy, or not at all although
        # they exist, were not captured: their fingerprint is not adopted, so they stay
        # "changed" and are tried again.
        missed: set[str] = {item.path for item in result.skipped if item.reason in RETRY_REASONS}
        if result.manifest is not None:
            missed |= {item.path for item in result.manifest.files if item.carried_forward}
        keys = frozenset(
            key
            for key in current
            if key in missed or (key.endswith(WAL_SUFFIX) and key[: -len(WAL_SUFFIX)] in missed)
        )
        self._last_ok = {key: value for key, value in current.items() if key not in keys}
        if result.manifest_written and result.manifest is not None:
            self._previous = result.manifest
            if self._record is not None:
                # The home now descends from this snapshot: a daemon restarted in the
                # same container must not take it for a snapshot it never restored.
                self._record = advance_restore_record(settings, self._record, result.snapshot_id)
        with self._state_lock:
            self._failures = 0
            self._uncaptured = keys
            self._partials = self._partials + 1 if keys else 0
            self._pending = bool(keys)
            partials = self._partials
            if result.manifest_written:
                self._snapshots += 1
                self._last_snapshot_id = result.snapshot_id
        if keys:
            self._log(
                KIND_SYNC,
                event="snapshot_partial",
                ok=False,
                pending=True,
                uncaptured=len(missed),
                queued=partials,
                snapshot_id=result.snapshot_id,
                interval_seconds=self._backoff(partials),
            )
        if result.manifest_written:
            self._prune()
        return result

    def _log_queued(self, failures: int, error: str) -> None:
        self._log(
            KIND_SYNC,
            event="snapshot_queued",
            pending=True,
            queued=failures,
            error=error,
            interval_seconds=self.retry_wait(),
        )

    def _prune(self) -> None:
        settings = self._settings
        if not self._prune_allowed:
            if not self._prune_note_logged:
                self._prune_note_logged = True
                record = self._record
                self._log(
                    KIND_SYNC,
                    event="prune_skipped",
                    reason=record.reason if record is not None else REASON_NO_RECORD,
                    prune_allowed=False,
                )
            return
        try:
            prune(
                settings,
                self._bucket,
                keep=settings.keep_snapshots,
                logger=self._logger,
                own_suffix=boot_suffix(self.boot_id),
                clock=self._clock,
            )
        except Exception as error:  # retention must never stop the loop
            self._log(KIND_SYNC, event="prune", ok=False, error_type=type(error).__name__)

    # --- requests from the marker service ---

    def request_snapshot(self, timeout: float) -> dict[str, object]:
        """Ask the worker for a snapshot now and wait for it at most ``timeout`` seconds."""
        if self._stopping.is_set() or self._worker_done.is_set():
            return {"status": OUTCOME_STOPPING}
        request = _Request()
        with self._state_lock:
            self._requests.append(request)
        self._wake.set()
        if not request.done.wait(max(0.0, timeout)):
            return {"status": OUTCOME_TIMEOUT}
        return dict(request.reply)

    def _serve_requests(self) -> None:
        with self._state_lock:
            waiting, self._requests = self._requests, []
        if not waiting:
            return
        result = self.poll_once(force=True, trigger=TRIGGER_REQUEST)
        reply = self._describe(result)
        for request in waiting:
            request.reply = dict(reply)
            request.done.set()

    def _describe(self, result: SnapshotResult | None) -> dict[str, object]:
        if result is None:
            with self._state_lock:
                return {"status": OUTCOME_UNCHANGED, "snapshot_id": self._last_snapshot_id}
        outcome = self._outcome_of(result)
        if outcome == OUTCOME_BLOCKED:
            return {"status": outcome, "reason": result.error, "error": result.error}
        if not result.ok:
            return {"status": outcome, "error": result.error}
        reply: dict[str, object] = {"status": outcome, "snapshot_id": result.snapshot_id}
        if outcome == OUTCOME_PARTIAL:
            with self._state_lock:
                reply["uncaptured"] = len(self._uncaptured)
        return reply

    def _outcome_of(self, result: SnapshotResult) -> str:
        """``complete`` only when every file of the set is in the bucket as it is now."""
        if not result.ok:
            blocked = result.error == ERROR_RESTORE_NOT_APPLIED
            return OUTCOME_BLOCKED if blocked else OUTCOME_FAILED
        with self._state_lock:
            return OUTCOME_PARTIAL if self._uncaptured else OUTCOME_COMPLETE

    # --- the loop ---

    def _work(self) -> None:
        try:
            while not self._stopping.is_set():
                try:
                    self._serve_requests()
                    self.poll_once()
                except Exception as error:
                    self._log(KIND_SYNC, event="loop", ok=False, error_type=type(error).__name__)
                if self._stopping.is_set():
                    break
                if self._sleep is not None:
                    try:
                        self._sleep(self._settings.poll_seconds)
                    except Exception:
                        self._wake.wait(self._settings.poll_seconds)
                else:
                    self._wake.wait(self._settings.poll_seconds)
                self._wake.clear()
            final = self.poll_once(force=True, trigger=TRIGGER_SHUTDOWN)
            if final is None:
                self._final_outcome = OUTCOME_UNCHANGED
            else:
                self._final_outcome = self._outcome_of(final)
                self._final_snapshot_id = final.snapshot_id
        except Exception as error:
            self._final_outcome = OUTCOME_FAILED
            self._log(KIND_SYNC, event="loop", ok=False, error_type=type(error).__name__)
        finally:
            with self._state_lock:
                waiting, self._requests = self._requests, []
            for request in waiting:
                request.reply = {"status": OUTCOME_STOPPING}
                request.done.set()
            self._worker_done.set()

    def _start_service(self) -> MarkerService | None:
        settings = self._settings
        if is_inside(settings.runtime_dir, settings.home):
            # Never create a socket or a marker file inside the Hermes home.
            self._log(KIND_SYNC, event="service_start", ok=False, error="runtime_dir_inside_home")
            return None
        try:
            # The marker path has its own handle with short timeouts, so that a
            # marker request is answered inside the client's wait.
            store = MarkerStore(
                marker_bucket(settings, self._bucket), settings.prefix, self._clock, self.boot_id
            )
            service = MarkerService(
                settings.socket_path,
                store,
                logger=self._logger,
                snapshot_now=self.request_snapshot,
                status=self.status,
            )
            service.start()
            return service
        except Exception as error:
            self._log(KIND_SYNC, event="service_start", ok=False, error_type=type(error).__name__)
            return None

    def run(self, stop: threading.Event) -> int:
        """Run until ``stop`` is set, then shut down within the configured timeout. Returns 0."""
        settings = self._settings
        started = time.monotonic()
        try:
            if settings.problems:
                self._log(KIND_CONFIG, event="settings", problems=list(settings.problems))
            self._log(
                KIND_SYNC,
                event="start",
                boot_id=self.boot_id,
                bucket_configured=self._bucket is not None,
                prefix=settings.prefix,
                home=str(settings.home),
                runtime_dir=str(settings.runtime_dir),
                interval_seconds=settings.min_interval_seconds,
                keep=settings.keep_snapshots,
            )
            service = self._start_service()
            worker = threading.Thread(target=self._work, name="a3-state-sync", daemon=True)
            worker.start()
            while not stop.wait(MAIN_WAIT_SECONDS):
                pass
            stop_at = time.monotonic()
            self._log(
                KIND_SHUTDOWN,
                event="stop_received",
                signal=self.stop_signal,
                timeout_seconds=settings.shutdown_timeout_seconds,
            )
            self._stopping.set()
            self._wake.set()
            finished = self._worker_done.wait(settings.shutdown_timeout_seconds)
            waited_ms = int((time.monotonic() - stop_at) * 1000)
            if finished:
                self._log(
                    KIND_SHUTDOWN,
                    event="final_snapshot",
                    outcome=self._final_outcome,
                    snapshot_id=self._final_snapshot_id,
                    waited_ms=waited_ms,
                )
            else:
                self._log(
                    KIND_SHUTDOWN,
                    event="final_snapshot",
                    outcome=OUTCOME_TIMEOUT,
                    reason="shutdown_timeout",
                    timeout_seconds=settings.shutdown_timeout_seconds,
                    waited_ms=waited_ms,
                )
            if service is not None:
                service.stop()
        except Exception as error:
            self._log(KIND_SHUTDOWN, event="run", ok=False, error_type=type(error).__name__)
        with self._state_lock:
            snapshots = self._snapshots
        self._log(
            KIND_SHUTDOWN,
            event="exit",
            exit_code=0,
            count=snapshots,
            duration_ms=int((time.monotonic() - started) * 1000),
        )
        return 0
