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
  the exit.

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
from a3_state.bucket import Bucket
from a3_state.config import Settings, is_inside
from a3_state.logs import KIND_CONFIG, KIND_SHUTDOWN, KIND_SYNC, JsonLogger
from a3_state.markers import MarkerStore
from a3_state.retention import prune
from a3_state.service import MarkerService
from a3_state.snapshot import Manifest, SnapshotResult, latest_manifest, new_boot_id, take_snapshot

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
        settings = self._settings
        if self._failures <= 0:
            return settings.min_interval_seconds
        base = max(settings.min_interval_seconds, settings.poll_seconds)
        grown = base * float(2 ** min(self._failures - 1, _MAX_BACKOFF_DOUBLINGS))
        return max(settings.min_interval_seconds, min(settings.max_interval_seconds, grown))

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
            if 0 <= elapsed < self.retry_wait():
                return None
            chosen = TRIGGER_RETRY if self._failures else TRIGGER_CHANGE
        return self._snapshot(current, now, chosen, len(changed), immediate)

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
        )
        if result.ok:
            if result.manifest is not None:
                self._previous = result.manifest
            self._last_ok = current
            with self._state_lock:
                self._failures = 0
                self._pending = False
                self._snapshots += 1
                self._last_snapshot_id = result.snapshot_id
            try:
                prune(settings, self._bucket, keep=settings.keep_snapshots, logger=self._logger)
            except Exception as error:  # retention must never stop the loop
                self._log(KIND_SYNC, event="prune", ok=False, error_type=type(error).__name__)
        else:
            with self._state_lock:
                self._failures += 1
                failures = self._failures
            self._log(
                KIND_SYNC,
                event="snapshot_queued",
                pending=True,
                queued=failures,
                error=result.error,
                interval_seconds=self.retry_wait(),
            )
        return result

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
        if result.ok:
            return {"status": OUTCOME_COMPLETE, "snapshot_id": result.snapshot_id}
        return {"status": OUTCOME_FAILED, "error": result.error}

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
                self._final_outcome = OUTCOME_COMPLETE if final.ok else OUTCOME_FAILED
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
            store = MarkerStore(self._bucket, settings.prefix, self._clock, self.boot_id)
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
