"""Take one snapshot of the Hermes home and write it to the bucket.

Object layout under the configured prefix ``P``:

- ``P/blobs/<sha256>``: file bodies, content-addressed, written create-only;
- ``P/snapshots/<id>/begin.json``: written first;
- ``P/snapshots/<id>/manifest.json``: written last. A snapshot without a
  manifest is incomplete by definition and restore never uses it.

Plain files are read with a stable-read loop; SQLite databases are copied with
the online backup API into a spool directory outside the home and checked
before upload. Nothing under the home is created, changed or deleted, with one
exception that SQLite itself makes: attaching a reader to a database in WAL
mode may create that database's ``-shm`` and ``-wal`` sidecars. A database that
is not in WAL mode gets no sidecar, because the source is opened read-only.
"""

from __future__ import annotations

import calendar
import hashlib
import json
import os
import re
import sqlite3
import stat
import threading
import time
import uuid
from collections.abc import Callable, Collection
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from a3_state import policy
from a3_state.bucket import Bucket, BucketError, PreconditionFailed
from a3_state.config import EXTRA_NAME, Settings, is_inside
from a3_state.logs import KIND_SNAPSHOT, JsonLogger

SCHEMA = 1
HOME_LABEL = "hermes_home"
BEGIN_NAME = "begin.json"
MANIFEST_NAME = "manifest.json"
STABLE_READ_ATTEMPTS = 5
# How long the backup of one database waits for a lock that another process holds.
# The wait is checked after each attempt, so the real bound is about twice this.
SQLITE_LOCK_WAIT_SECONDS = 5.0
_SQLITE_LOCKED_CODES = (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
SPOOL_PREFIX = "a3spool-"
SNAPSHOT_ID = re.compile(r"(\d{8}T\d{6}Z)-([0-9a-f]{6})")
_STAMP_FORMAT = "%Y%m%dT%H%M%SZ"
_CREATED_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
_SHA256 = re.compile(r"[0-9a-f]{64}")

ERROR_NO_BUCKET = "no_bucket"
ERROR_BUCKET_UNAVAILABLE = "bucket_unavailable"
ERROR_INTERNAL = "internal_error"
REASON_UNSTABLE = "unstable"
REASON_UNREADABLE = "unreadable"
REASON_VANISHED = "vanished"
REASON_SQLITE_BACKUP_FAILED = "sqlite_backup_failed"
# A file could not be read now and the blob of its earlier copy is gone from the bucket.
REASON_BLOB_MISSING = "blob_missing"
# Reasons that mean "not captured this time, try again": the file itself is still there.
RETRY_REASONS: frozenset[str] = frozenset(
    {REASON_UNSTABLE, REASON_UNREADABLE, REASON_SQLITE_BACKUP_FAILED, REASON_BLOB_MISSING}
)
OUTCOME_COMPLETE = "complete"
OUTCOME_FAILED = "failed"
OUTCOME_NOT_WRITTEN = "not_written"


class ManifestError(ValueError):
    """A manifest is not acceptable. The message is a short code."""


@dataclass(frozen=True)
class FileEntry:
    """One file of a snapshot."""

    path: str
    sha256: str
    size: int
    mode: int
    kind: str
    carried_forward: bool = False


@dataclass(frozen=True)
class SkippedEntry:
    """A file that was left out, with a short reason code."""

    path: str
    reason: str


@dataclass(frozen=True)
class Manifest:
    """A validated manifest."""

    snapshot_id: str
    created_utc: str
    boot_id: str
    files: tuple[FileEntry, ...]
    skipped: tuple[SkippedEntry, ...] = ()
    manifest_sha256: str = ""

    def entry(self, path: str) -> FileEntry | None:
        """The entry for a path, or None."""
        for item in self.files:
            if item.path == path:
                return item
        return None

    def digests(self) -> frozenset[str]:
        """The sha256 of every blob the manifest refers to."""
        return frozenset(item.sha256 for item in self.files)

    def created_epoch(self) -> float:
        """``created_utc`` as seconds since the epoch (0.0 when unreadable)."""
        try:
            return float(calendar.timegm(time.strptime(self.created_utc, _CREATED_FORMAT)))
        except (ValueError, OverflowError):
            return 0.0


@dataclass(frozen=True)
class SnapshotResult:
    """What ``take_snapshot`` did. ``manifest`` is set only when ``ok`` is True.

    ``manifest_written`` is False when ``ok`` is True and nothing was written:
    the capture gave exactly the files of the previous snapshot and at least
    one of them could only be carried forward (see ``skip_unchanged``). Then
    ``snapshot_id`` is the id of that previous snapshot and ``manifest`` is the
    manifest that was not written, with its ``carried_forward`` flags.
    The same holds when a file was skipped for a reason in ``RETRY_REASONS``.
    """

    ok: bool
    snapshot_id: str = ""
    files: int = 0
    uploaded_blobs: int = 0
    reused_blobs: int = 0
    carried_forward: int = 0
    skipped: tuple[SkippedEntry, ...] = ()
    error: str = ""
    manifest: Manifest | None = None
    manifest_written: bool = True


# --- object names -------------------------------------------------------------------


def snapshots_prefix(prefix: str) -> str:
    return f"{prefix}/snapshots/"


def blobs_prefix(prefix: str) -> str:
    return f"{prefix}/blobs/"


def markers_prefix(prefix: str) -> str:
    return f"{prefix}/markers/"


def blob_key(prefix: str, sha256: str) -> str:
    return f"{prefix}/blobs/{sha256}"


def snapshot_key(prefix: str, snapshot_id: str, name: str) -> str:
    return f"{prefix}/snapshots/{snapshot_id}/{name}"


# --- small helpers ------------------------------------------------------------------


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_json(value: object) -> bytes:
    """The one JSON form used for manifests and their checksum."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
        "ascii"
    )


def new_boot_id() -> str:
    """A fresh identifier for one process lifetime."""
    return uuid.uuid4().hex


def boot_suffix(boot_id: str) -> str:
    """Six lowercase hex characters that stand for a boot id in a snapshot id."""
    return hashlib.sha256(boot_id.encode("utf-8", "replace")).hexdigest()[:6]


def utc_text(epoch: float) -> str:
    """``created_utc`` text for a clock value."""
    return time.strftime(_CREATED_FORMAT, time.gmtime(epoch))


_ID_LOCK = threading.Lock()
_LAST_STAMP: dict[str, str] = {}
_MAX_TRACKED_BOOTS = 256


def _bump(stamp: str) -> str:
    return time.strftime(
        _STAMP_FORMAT, time.gmtime(calendar.timegm(time.strptime(stamp, _STAMP_FORMAT)) + 1)
    )


def next_snapshot_id(now: float, boot_id: str, previous_id: str = "") -> str:
    """``<UTC stamp>-<6 hex of the boot id>``; string order is time order.

    A later id from the same boot id always sorts after an earlier one, and
    after ``previous_id``: when the clock did not advance or went back, the
    stamp is bumped by one second from the last one used.
    """
    stamp = time.strftime(_STAMP_FORMAT, time.gmtime(now))
    with _ID_LOCK:
        floor = _LAST_STAMP.get(boot_id, "")
        match = SNAPSHOT_ID.fullmatch(previous_id)
        if match is not None and match.group(1) > floor:
            floor = match.group(1)
        if floor and stamp <= floor:
            stamp = _bump(floor)
        if boot_id not in _LAST_STAMP and len(_LAST_STAMP) >= _MAX_TRACKED_BOOTS:
            _LAST_STAMP.pop(next(iter(_LAST_STAMP)))
        _LAST_STAMP[boot_id] = stamp
    return f"{stamp}-{boot_suffix(boot_id)}"


def sqlite_integrity_ok(path: Path) -> bool:
    """True when ``PRAGMA integrity_check`` on the file answers ``ok``.

    The file is opened read-only and immutable, so no sidecar is created
    beside it. Use only on a private copy that nothing else writes.
    """
    connection: sqlite3.Connection | None = None
    try:
        uri = f"file:{quote(str(path))}?mode=ro&immutable=1"
        connection = sqlite3.connect(uri, uri=True, timeout=5)
        rows = connection.execute("PRAGMA integrity_check").fetchall()
        return rows == [("ok",)]
    except (sqlite3.Error, OSError, ValueError):
        return False
    finally:
        if connection is not None:
            try:
                connection.close()
            except sqlite3.Error:
                pass


# --- manifest -----------------------------------------------------------------------


def _manifest_body(manifest: Manifest) -> dict[str, object]:
    return {
        "schema": SCHEMA,
        "snapshot_id": manifest.snapshot_id,
        "created_utc": manifest.created_utc,
        "boot_id": manifest.boot_id,
        "home_label": HOME_LABEL,
        "files": [
            {
                "path": item.path,
                "sha256": item.sha256,
                "size": item.size,
                "mode": item.mode,
                "kind": item.kind,
                "carried_forward": item.carried_forward,
            }
            for item in manifest.files
        ],
        "skipped": [{"path": item.path, "reason": item.reason} for item in manifest.skipped],
    }


def manifest_bytes(manifest: Manifest) -> bytes:
    """The stored form: canonical JSON including ``manifest_sha256``."""
    body = _manifest_body(manifest)
    body["manifest_sha256"] = sha256_hex(canonical_json(body))
    return canonical_json(body)


def valid_manifest_path(path: object, extra_names: Collection[str] | None = None) -> bool:
    """Path safety for a manifest entry.

    Relative, POSIX, no "..", no empty segment, no backslash. ``extra/<name>``
    is the only form allowed below ``extra``; when ``extra_names`` is given the
    name must be one of them.
    """
    if not isinstance(path, str) or not policy.safe_relative_path(path):
        return False
    if not policy.manifest_safe_path(path):
        return False
    if path == "extra" or path.startswith(policy.EXTRA_PREFIX):
        name = path[len(policy.EXTRA_PREFIX) :]
        if not EXTRA_NAME.fullmatch(name):
            return False
        return extra_names is None or name in extra_names
    return True


def _text(value: object, limit: int) -> str:
    if not isinstance(value, str) or not value or len(value) > limit or not value.isascii():
        raise ManifestError("bad_field")
    return value


def _count(value: object, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= high:
        raise ManifestError("bad_field")
    return value


def parse_manifest(
    data: bytes, *, expected_id: str = "", extra_names: Collection[str] | None = None
) -> Manifest:
    """Validate manifest bytes fully. Raises ManifestError with a short code."""
    try:
        body = json.loads(data)
    except (ValueError, RecursionError):
        raise ManifestError("not_json") from None
    if not isinstance(body, dict):
        raise ManifestError("not_an_object")
    claimed = body.pop("manifest_sha256", None)
    if not isinstance(claimed, str) or claimed != sha256_hex(canonical_json(body)):
        raise ManifestError("checksum_mismatch")
    if body.get("schema") != SCHEMA or isinstance(body.get("schema"), bool):
        raise ManifestError("unknown_schema")
    if body.get("home_label") != HOME_LABEL:
        raise ManifestError("bad_field")
    snapshot_id = _text(body.get("snapshot_id"), 64)
    if not SNAPSHOT_ID.fullmatch(snapshot_id) or (expected_id and snapshot_id != expected_id):
        raise ManifestError("wrong_snapshot_id")
    raw_files, raw_skipped = body.get("files"), body.get("skipped")
    if not isinstance(raw_files, list) or not isinstance(raw_skipped, list):
        raise ManifestError("bad_field")
    files: list[FileEntry] = []
    seen: set[str] = set()
    for item in raw_files:
        if not isinstance(item, dict):
            raise ManifestError("bad_entry")
        path = item.get("path")
        if not valid_manifest_path(path, extra_names) or not isinstance(path, str):
            raise ManifestError("unsafe_path")
        if path in seen:
            raise ManifestError("duplicate_path")
        seen.add(path)
        digest = item.get("sha256")
        if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
            raise ManifestError("bad_entry")
        kind = item.get("kind")
        carried = item.get("carried_forward")
        if kind not in (policy.KIND_FILE, policy.KIND_SQLITE) or not isinstance(carried, bool):
            raise ManifestError("bad_entry")
        files.append(
            FileEntry(
                path=path,
                sha256=digest,
                size=_count(item.get("size"), 2**62),
                mode=_count(item.get("mode"), 0o7777),
                kind=str(kind),
                carried_forward=carried,
            )
        )
    skipped: list[SkippedEntry] = []
    for item in raw_skipped:
        if not isinstance(item, dict):
            raise ManifestError("bad_entry")
        skipped.append(
            SkippedEntry(
                _text(item.get("path"), policy.MAX_MANIFEST_PATH_CHARS),
                _text(item.get("reason"), 64),
            )
        )
    return Manifest(
        snapshot_id=snapshot_id,
        created_utc=_text(body.get("created_utc"), 32),
        boot_id=_text(body.get("boot_id"), 128),
        files=tuple(files),
        skipped=tuple(skipped),
        manifest_sha256=claimed,
    )


def fetch_manifest(
    bucket: Bucket, prefix: str, snapshot_id: str, *, extra_names: Collection[str] | None = None
) -> Manifest:
    """Download and validate one manifest.

    Raises ObjectNotFound, another BucketError, or ManifestError.
    """
    data = bucket.get(snapshot_key(prefix, snapshot_id, MANIFEST_NAME))
    return parse_manifest(data, expected_id=snapshot_id, extra_names=extra_names)


def load_manifest(
    bucket: Bucket, prefix: str, snapshot_id: str, *, extra_names: Collection[str] | None = None
) -> Manifest | None:
    """The validated manifest of a snapshot, or None.

    None covers every failure: no such object, bucket unavailable, bad schema,
    wrong self-checksum, unsafe path. With ``extra_names`` given, an
    ``extra/<name>`` entry whose name is not in it also makes the manifest
    unacceptable. Never raises.
    """
    try:
        return fetch_manifest(bucket, prefix, snapshot_id, extra_names=extra_names)
    except (BucketError, ManifestError):
        return None
    except Exception:
        return None


def latest_manifest(
    bucket: Bucket, prefix: str, *, extra_names: Collection[str] | None = None
) -> Manifest | None:
    """The newest complete, valid manifest in the bucket, or None. Never raises.

    A daemon uses it at start as ``previous``, so that the first snapshot after
    a restart uploads changed files only.
    """
    try:
        names = [info.name for info in bucket.list(snapshots_prefix(prefix))]
    except Exception:
        return None
    start = len(snapshots_prefix(prefix))
    ids = {name[start:].split("/")[0] for name in names if name.endswith("/" + MANIFEST_NAME)}
    for snapshot_id in sorted(ids, reverse=True):
        manifest = load_manifest(bucket, prefix, snapshot_id, extra_names=extra_names)
        if manifest is not None:
            return manifest
    return None


def manifest_candidates(bucket: Bucket, prefix: str) -> tuple[list[str], bool]:
    """The ids of the snapshots that have a manifest object, newest first.

    The second value is True when the bucket holds any snapshot object at all
    (complete or not). Unlike ``latest_manifest`` this raises ``BucketError``:
    the caller must be able to tell "nothing there" from "no answer".
    """
    start = len(snapshots_prefix(prefix))
    names = [info.name for info in bucket.list(snapshots_prefix(prefix))]
    ids = {name[start:].split("/")[0] for name in names if name.endswith("/" + MANIFEST_NAME)}
    return sorted(ids, reverse=True), bool(names)


# --- capture ------------------------------------------------------------------------


@dataclass
class _Captured:
    entry: FileEntry
    data: bytes | None = None
    spool: Path | None = None


def _stable_read(path: Path) -> tuple[bytes, int] | str:
    """Bytes and mode of a regular file read whole, or a reason code.

    The size and modification time are taken from the open descriptor before
    and after the read; a difference means a writer was active and the read is
    repeated. A file written by atomic replace is always read whole, because
    the descriptor keeps pointing at one complete version.
    """
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    reason = REASON_UNSTABLE
    for _ in range(STABLE_READ_ATTEMPTS):
        try:
            descriptor = os.open(path, flags)
        except FileNotFoundError:
            return REASON_VANISHED
        except OSError:
            return REASON_UNREADABLE
        try:
            before = os.fstat(descriptor)
            if not stat.S_ISREG(before.st_mode):
                return REASON_UNREADABLE
            chunks: list[bytes] = []
            while True:
                chunk = os.read(descriptor, 1 << 20)
                if not chunk:
                    break
                chunks.append(chunk)
            after = os.fstat(descriptor)
        except OSError:
            reason = REASON_UNREADABLE
            continue
        finally:
            os.close(descriptor)
        data = b"".join(chunks)
        unchanged = before.st_size == after.st_size and before.st_mtime_ns == after.st_mtime_ns
        if unchanged and len(data) == after.st_size:
            return data, stat.S_IMODE(after.st_mode)
        reason = REASON_UNSTABLE
    return reason


def _remove_quietly(path: Path) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


def remove_spool_copy(path: Path) -> None:
    """Delete a spool copy and any sidecar SQLite left beside it."""
    for suffix in ("",) + policy.SQLITE_SIDECAR_SUFFIXES:
        _remove_quietly(Path(str(path) + suffix))


def _backup_sqlite(source: Path, destination: Path) -> bool:
    """Copy a live database with the online backup API and check the copy.

    The wait for a lock held by another process is bounded. ``Connection.backup``
    itself repeats a step that found the database locked without any limit, so
    a writer that keeps its lock would stop every later snapshot; the progress
    callback ends the backup once ``SQLITE_LOCK_WAIT_SECONDS`` have passed and
    the step still reports a lock. A copy that completed is never discarded.
    """
    reader: sqlite3.Connection | None = None
    writer: sqlite3.Connection | None = None
    copied = False
    wait = SQLITE_LOCK_WAIT_SECONDS
    deadline = time.monotonic() + wait

    def give_up_when_locked(status: int, _remaining: int, _total: int) -> None:
        if status in _SQLITE_LOCKED_CODES and time.monotonic() >= deadline:
            raise TimeoutError("the database stayed locked")

    try:
        reader = sqlite3.connect(f"file:{quote(str(source))}?mode=ro", uri=True, timeout=wait)
        writer = sqlite3.connect(str(destination), timeout=wait)
        reader.backup(writer, progress=give_up_when_locked)
        copied = True
    except (sqlite3.Error, OSError, ValueError):
        copied = False
    finally:
        for connection in (writer, reader):
            if connection is not None:
                try:
                    connection.close()
                except sqlite3.Error:
                    copied = False
    return copied and sqlite_integrity_ok(destination)


def _prepare_spool(spool_dir: Path, home: Path) -> bool:
    """Create the spool directory and drop copies left by a process that died."""
    if is_inside(spool_dir, home):
        return False
    try:
        os.makedirs(spool_dir, mode=0o700, exist_ok=True)
        own = f"{SPOOL_PREFIX}{os.getpid()}-"
        for name in os.listdir(spool_dir):
            if name.startswith(SPOOL_PREFIX) and not name.startswith(own):
                _remove_quietly(spool_dir / name)
    except OSError:
        return False
    return os.path.isdir(spool_dir) and not is_inside(spool_dir, home)


def _capture_sqlite(item: policy.PlannedFile, spool: Path) -> FileEntry | None:
    """Back a database up into ``spool`` and describe the copy, or None on any failure."""
    try:
        mode = stat.S_IMODE(os.lstat(item.path).st_mode)
        remove_spool_copy(spool)
        if not _backup_sqlite(item.path, spool):
            return None
        digest = hashlib.sha256()
        size = 0
        with open(spool, "rb") as handle:
            while True:
                chunk = handle.read(1 << 20)
                if not chunk:
                    break
                digest.update(chunk)
                size += len(chunk)
        return FileEntry(item.rel, digest.hexdigest(), size, mode, item.kind)
    except OSError:
        return None


def _capture(
    planned: list[policy.PlannedFile],
    previous: Manifest | None,
    spool_dir: Path,
    spool_ready: bool,
    snapshot_id: str,
    captured: list[_Captured],
    skipped: list[SkippedEntry],
) -> None:
    for index, item in enumerate(planned):
        earlier = previous.entry(item.rel) if previous is not None else None
        problem = ""
        if item.kind == policy.KIND_SQLITE:
            problem = REASON_SQLITE_BACKUP_FAILED
            if not os.path.lexists(item.path):
                skipped.append(SkippedEntry(item.rel, REASON_VANISHED))
                continue
            if spool_ready:
                spool = spool_dir / f"{SPOOL_PREFIX}{os.getpid()}-{snapshot_id}-{index}.db"
                entry = _capture_sqlite(item, spool)
                if entry is not None:
                    captured.append(_Captured(entry, spool=spool))
                    continue
                remove_spool_copy(spool)
        else:
            outcome = _stable_read(item.path)
            if isinstance(outcome, tuple):
                data, mode = outcome
                if item.rel in policy.CREDENTIAL_FILES and not policy.valid_credential_bytes(data):
                    skipped.append(SkippedEntry(item.rel, policy.REASON_INVALID_CREDENTIAL))
                    continue
                entry = FileEntry(item.rel, sha256_hex(data), len(data), mode, item.kind)
                captured.append(_Captured(entry, data=data))
                continue
            problem = outcome
            if problem == REASON_VANISHED:
                # Deleted between planning and reading: it is simply not in the set.
                skipped.append(SkippedEntry(item.rel, problem))
                continue
        if earlier is not None and earlier.kind == item.kind:
            carried = FileEntry(
                earlier.path, earlier.sha256, earlier.size, earlier.mode, earlier.kind, True
            )
            captured.append(_Captured(carried))
        else:
            skipped.append(SkippedEntry(item.rel, problem))


def _same_content(new: Manifest, old: Manifest) -> bool:
    """True when two manifests list the same files with the same bytes and the same skips."""

    def files(manifest: Manifest) -> dict[str, tuple[str, int, int, str]]:
        return {
            item.path: (item.sha256, item.size, item.mode, item.kind) for item in manifest.files
        }

    return files(new) == files(old) and set(new.skipped) == set(old.skipped)


def _local_bytes(item: _Captured) -> bytes | None:
    """The bytes captured in this run, or None for a file that was only carried forward."""
    if item.entry.carried_forward:
        return None
    if item.spool is not None:
        data = item.spool.read_bytes()
        if sha256_hex(data) != item.entry.sha256:
            raise OSError("spool copy changed")
        return data
    return item.data if item.data is not None else b""


def _take(
    settings: Settings,
    bucket: Bucket,
    previous: Manifest | None,
    now: float,
    boot_id: str,
    spool_dir: Path,
    skip_unchanged: bool,
) -> SnapshotResult:
    prefix = settings.prefix
    snapshot_id = next_snapshot_id(
        now, boot_id, previous.snapshot_id if previous is not None else ""
    )
    created = utc_text(now)
    planned = policy.plan_files(settings.home, settings.extra_map)
    unsupported = policy.unsupported_paths(settings.home)
    spool_ready = _prepare_spool(spool_dir, settings.home)
    captured: list[_Captured] = []
    # A file whose path a manifest cannot carry is reported and left out, so that
    # one such file never makes the whole snapshot unusable.
    skipped = [SkippedEntry(path, policy.REASON_UNSUPPORTED_PATH) for path in unsupported]
    uploaded = reused = 0

    def build() -> tuple[Manifest, bytes]:
        manifest = Manifest(
            snapshot_id=snapshot_id,
            created_utc=created,
            boot_id=boot_id,
            files=tuple(item.entry for item in captured),
            skipped=tuple(skipped),
        )
        stored = manifest_bytes(manifest)
        # Validated exactly as restore will: a manifest restore would reject is
        # never written. ManifestError here ends the snapshot before any upload.
        return parse_manifest(stored, expected_id=snapshot_id), stored

    def carried_count() -> int:
        return sum(1 for item in captured if item.entry.carried_forward)

    try:
        _capture(planned, previous, spool_dir, spool_ready, snapshot_id, captured, skipped)
        checked, stored = build()
        if (
            skip_unchanged
            and previous is not None
            and (carried_count() or any(item.reason in RETRY_REASONS for item in skipped))
            and _same_content(checked, previous)
        ):
            # Nothing new could be captured: another manifest would only push the
            # older snapshots out of the retention window.
            return SnapshotResult(
                ok=True,
                snapshot_id=previous.snapshot_id,
                files=len(captured),
                reused_blobs=len(captured),
                carried_forward=carried_count(),
                skipped=tuple(skipped),
                manifest=checked,
                manifest_written=False,
            )
        known = set(previous.digests()) if previous is not None else set()
        # Digests taken on trust from the previous manifest, not uploaded in this run.
        trusted: set[str] = set()
        try:
            begin = {
                "schema": SCHEMA,
                "snapshot_id": snapshot_id,
                "created_utc": created,
                "boot_id": boot_id,
            }
            bucket.put(snapshot_key(prefix, snapshot_id, BEGIN_NAME), canonical_json(begin))
            for item in captured:
                digest = item.entry.sha256
                if item.entry.carried_forward or digest in known:
                    reused += 1
                    trusted.add(digest)
                    continue
                data = _local_bytes(item)
                try:
                    bucket.put(blob_key(prefix, digest), data or b"", create_only=True)
                    uploaded += 1
                except PreconditionFailed:
                    # Content-addressed: the blob is already there.
                    reused += 1
                known.add(digest)
            if trusted:
                # The previous manifest is not proof that a blob still exists (another
                # writer's prune, or a loss in the bucket). One listing checks every
                # reused digest; a missing one is uploaded again from the local bytes.
                start = len(blobs_prefix(prefix))
                present = {info.name[start:] for info in bucket.list(blobs_prefix(prefix))}
                dropped = False
                for item in list(captured):
                    digest = item.entry.sha256
                    if digest not in trusted or digest in present:
                        continue
                    data = _local_bytes(item)
                    reused -= 1
                    if data is None:
                        # Carried forward and its blob is gone: restore would reject
                        # the whole snapshot for it, so the entry is left out.
                        captured.remove(item)
                        skipped.append(SkippedEntry(item.entry.path, REASON_BLOB_MISSING))
                        dropped = True
                        continue
                    try:
                        bucket.put(blob_key(prefix, digest), data, create_only=True)
                    except PreconditionFailed:
                        pass
                    uploaded += 1
                    present.add(digest)
                if dropped:
                    checked, stored = build()
            # Last write: only now does the snapshot exist for restore.
            bucket.put(snapshot_key(prefix, snapshot_id, MANIFEST_NAME), stored)
        except BucketError:
            return SnapshotResult(
                ok=False,
                snapshot_id=snapshot_id,
                files=len(captured),
                uploaded_blobs=uploaded,
                reused_blobs=reused,
                carried_forward=carried_count(),
                skipped=tuple(skipped),
                error=ERROR_BUCKET_UNAVAILABLE,
            )
        return SnapshotResult(
            ok=True,
            snapshot_id=snapshot_id,
            files=len(captured),
            uploaded_blobs=uploaded,
            reused_blobs=reused,
            carried_forward=carried_count(),
            skipped=tuple(skipped),
            manifest=checked,
        )
    finally:
        for item in captured:
            if item.spool is not None:
                remove_spool_copy(item.spool)


def take_snapshot(
    settings: Settings,
    bucket: Bucket | None,
    *,
    previous: Manifest | None,
    logger: JsonLogger | None,
    clock: Callable[[], float],
    boot_id: str,
    spool_dir: Path,
    skip_unchanged: bool = False,
) -> SnapshotResult:
    """Write one snapshot of the snapshot set. Never raises.

    ``previous`` is the last complete manifest (or None): a blob it already
    lists is not uploaded again, and a file that cannot be read whole now is
    carried forward from it. ``clock`` is a wall clock in epoch seconds.
    ``spool_dir`` must be outside the home; when it is not, SQLite files are
    carried forward or skipped. On a bucket failure the result has ``ok``
    False and error ``bucket_unavailable`` and no manifest is written.

    Before the manifest is written, every blob that was not uploaded in this
    run is looked up in one listing of the blobs; a missing one is uploaded
    again, or, for a carried-forward file, its entry becomes a skipped entry
    with reason ``blob_missing``. With ``skip_unchanged``, a capture that
    equals ``previous`` and in which a file could not be captured (carried
    forward, or skipped for a reason in ``RETRY_REASONS``) writes nothing (see
    ``SnapshotResult.manifest_written``).
    """
    started = time.monotonic()
    error_type = ""
    try:
        if bucket is None:
            result = SnapshotResult(ok=False, error=ERROR_NO_BUCKET)
        else:
            result = _take(
                settings, bucket, previous, float(clock()), boot_id, spool_dir, skip_unchanged
            )
    except Exception as error:
        error_type = type(error).__name__
        result = SnapshotResult(ok=False, error=ERROR_INTERNAL)
    if logger is not None:
        logger.emit(
            KIND_SNAPSHOT,
            event="snapshot",
            outcome=(
                OUTCOME_FAILED
                if not result.ok
                else OUTCOME_COMPLETE
                if result.manifest_written
                else OUTCOME_NOT_WRITTEN
            ),
            ok=result.ok,
            snapshot_id=result.snapshot_id,
            previous_snapshot_id=previous.snapshot_id if previous is not None else "",
            files=result.files,
            uploaded_blobs=result.uploaded_blobs,
            reused_blobs=result.reused_blobs,
            carried_forward=result.carried_forward,
            skipped=len(result.skipped),
            skipped_files=[f"{item.path}:{item.reason}" for item in result.skipped],
            error=result.error,
            error_type=error_type,
            duration_ms=int((time.monotonic() - started) * 1000),
        )
    return result
