"""The marker service of the sync daemon, and its client.

The sync daemon is the only process that writes to the bucket. A job in
another process (a cron script gate, the delivery code) therefore does not
touch the bucket: it asks the daemon over a Unix domain socket at
``<runtime dir>/a3-state.sock`` (mode 0600 in a private directory, see below).

Protocol: the client sends one JSON object on one line and reads one JSON
object on one line.

- ``{"op":"claim","job":J,"slot":S}`` -> ``{"ok":true,"status":"created" |
  "exists_done" | "exists_unconfirmed" | "degraded", ...}``
- ``{"op":"peek","job":J,"slot":S}`` -> ``{"ok":true,"status":"unclaimed" |
  "exists_done" | "exists_unconfirmed" | "degraded", ...}``; reads the bucket
  markers of the slot and writes nothing
- ``{"op":"confirm","job":J,"slot":S}`` -> ``{"ok":true,"status":"confirmed" | "degraded"}``
- ``{"op":"status"}`` -> ``{"ok":true,"status":"running", ...}``
- ``{"op":"snapshot_now"[,"timeout":seconds]}`` -> ``{"ok":true,"status":"complete" |
  "unchanged" | "partial" | "blocked" | "failed" | "timeout" | "stopping", ...}``
- anything else -> ``{"ok":false,"error":"bad_request"}``

The runtime directory
---------------------
The service creates the directory that holds the socket with mode 0700. A
directory that is already there is never changed: the service starts in it only
when it is a real directory (not a symbolic link), owned by the user of this
process, with no access for group or others. Otherwise it does not start and
logs ``service_start ok=false error=runtime_dir_not_private``; jobs then get the
degraded answer described below.

The local marker
----------------
``MarkerClient`` never writes to the bucket. It keeps one create-only file per
slot, ``<runtime dir>/local-markers/<job>/<slot>.claim``, which lives as long as
the container does. Every claim takes that file FIRST, before it asks the
daemon, and the file is the only arbiter between attempts of one container
lifetime:

- the attempt that created the file is the **holder**. Only the holder sends
  ``claim`` (the request that can create the bucket marker), and only the
  holder can get ``deliver`` or ``deliver_degraded`` out of a ``created`` or
  ``degraded`` answer;
- an attempt that found the file is a **follower**. It sends ``peek``, which
  cannot create anything, and skips, except for the one case in which the
  caller asked for redelivery and the bucket really shows a claim without a
  done marker.

A follower must not send ``claim``: if it won the bucket marker, the holder
would be told ``exists_unconfirmed`` and skip while the follower skips because
it is a follower, and the slot would never be delivered.

Decisions. "local" is what this call got for the file; "error" (the file could
not be created or looked at) is treated like "created", so a broken runtime
directory never blocks a delivery (and then gives no protection either).

==========  ===================  ==============  ================  =============
local       daemon answer        on_unconfirmed  decision          request sent
==========  ===================  ==============  ================  =============
created     created              skip/redeliver  deliver           claim
created     exists_done          skip/redeliver  skip              claim
created     exists_unconfirmed   skip            skip              claim
created     exists_unconfirmed   redeliver       deliver [1]       claim
created     degraded             skip/redeliver  deliver_degraded  claim
created     no or bad reply      skip/redeliver  deliver_degraded  claim
exists      unclaimed            skip/redeliver  skip [2]          peek
exists      exists_done          skip/redeliver  skip              peek
exists      exists_unconfirmed   skip            skip              peek
exists      exists_unconfirmed   redeliver       deliver [1]       peek
exists      degraded             skip/redeliver  skip [3]          peek
exists      no or bad reply      skip/redeliver  skip [3]          peek
exists      created              (cannot be answered to a peek; taken as a bad
                                 reply: skip)
==========  ===================  ==============  ================  =============

[1] Redelivery is the caller's explicit choice of at least once. It follows
    the bucket and ignores the local file, which the crashed earlier attempt
    of this container may have left. As before, it needs a done marker that
    was really read as absent (``done_known``).
[2] The file exists and the bucket has no marker: the holder delivered in
    degraded mode, or is asking the daemon right now, or died after it took
    the file. In the first two cases a second delivery would be a duplicate;
    the third is the same at-most-once window as a bucket claim without a
    done marker. The answer is reported with reason ``local_marker_exists``.
[3] The bucket cannot be asked, so the file decides, also under ``redeliver``:
    redelivery never happens on a done marker that could not be read.

So one container lifetime gives at most one delivery per slot from the
``created`` and ``degraded`` answers together, whatever the order of an outage
and its end: a slot delivered in degraded mode is skipped after the bucket or
the daemon is back (the follower rows), and of two attempts at once only the
holder can deliver.

The file is kept when the holder is told to skip. It is not removed and it
carries no state, because no later decision depends on why it is there: a
later attempt is a follower, and every follower row above is right for each
way the file can have come to exist (delivered, in flight, skipped because the
bucket had the claim, holder died). Removing it would be worse: a later attempt
during an outage would become a holder again and deliver in degraded mode a
slot that this container had already seen claimed in the bucket.

Across container lifetimes the local file is gone and only the bucket markers
count. A delivery made while the bucket was away is confirmed as soon as the
bucket answers (``confirm`` writes the claim and the done marker), so the next
container skips it; if the container is replaced before any confirmation
reaches the bucket, the slot is delivered again. That is the stated limit of
the degraded mode.

Time budget
-----------
The daemon answers a marker request within ``MARKER_BUDGET_SECONDS`` (see
``a3_state.markers``): its marker bucket handle has short timeouts and few
attempts. ``DEFAULT_CLIENT_TIMEOUT`` is that budget plus a margin, so while the
daemon is alive its answer decides, and ``daemon_unreachable`` means that no
daemon answered.
"""

from __future__ import annotations

import json
import os
import socket
import stat
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from a3_state.config import SOCKET_NAME
from a3_state.logs import KIND_MARKER, JsonLogger
from a3_state.markers import (
    CLAIM_STATUSES,
    CLAIM_SUFFIX,
    DECISION_DELIVER_DEGRADED,
    DECISION_SKIP,
    MARKER_BUDGET_SECONDS,
    PEEK_STATUSES,
    STATUS_DEGRADED,
    STATUS_EXISTS_UNCONFIRMED,
    ClaimResult,
    MarkerStore,
    OnUnconfirmed,
    decide,
    marker_key,
)

MAX_REQUEST_BYTES = 4096
MAX_DRAIN_BYTES = 1 << 20
LOCAL_MARKER_DIR = "local-markers"
CLIENT_TIMEOUT_MARGIN_SECONDS = 5.0
# Longer than the daemon can take for one marker request, so its answer decides.
DEFAULT_CLIENT_TIMEOUT = MARKER_BUDGET_SECONDS + CLIENT_TIMEOUT_MARGIN_SECONDS
DEFAULT_CONNECTION_TIMEOUT = 5.0
DEFAULT_SNAPSHOT_WAIT = 30.0
MAX_SNAPSHOT_WAIT = 600.0
ACCEPT_POLL_SECONDS = 0.1

STATUS_CONFIRMED = "confirmed"
STATUS_RUNNING = "running"
ERROR_BAD_REQUEST = "bad_request"
ERROR_NOT_AVAILABLE = "not_available"
ERROR_INTERNAL = "internal_error"
ERROR_NOT_PRIVATE = "runtime_dir_not_private"

REASON_NO_DAEMON = "daemon_unreachable"
REASON_BAD_REPLY = "bad_reply"
REASON_LOCAL_EXISTS = "local_marker_exists"

LOCAL_CREATED = "created"
LOCAL_EXISTS = "exists"
LOCAL_ERROR = "error"

SnapshotNow = Callable[[float], Mapping[str, object]]
StatusSource = Callable[[], Mapping[str, object]]


def _bad_request() -> dict[str, object]:
    return {"ok": False, "error": ERROR_BAD_REQUEST}


class RuntimeDirNotPrivate(Exception):
    """The directory for the socket exists and is not a private directory of this user."""


def ensure_private_dir(path: Path) -> None:
    """Create ``path`` with mode 0700, or accept it unchanged when it is already private.

    The mode of an existing directory is never changed: it may be shared with
    other users. Raises ``RuntimeDirNotPrivate`` when the existing path is not
    a real directory, belongs to another user, or gives group or others any
    access; raises ``OSError`` when it cannot be created or looked at.
    """
    os.makedirs(path.parent, exist_ok=True)
    try:
        os.mkdir(path, 0o700)
        return
    except FileExistsError:
        pass
    info = os.lstat(path)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise RuntimeDirNotPrivate(ERROR_NOT_PRIVATE)


class MarkerService:
    """Serves marker requests on a Unix socket. One thread per connection.

    Nothing a client sends can stop the service: a malformed request gets
    ``bad_request`` and any other failure is answered ``internal_error``.
    """

    def __init__(
        self,
        socket_path: Path,
        store: MarkerStore,
        *,
        logger: JsonLogger | None = None,
        snapshot_now: SnapshotNow | None = None,
        status: StatusSource | None = None,
        connection_timeout: float = DEFAULT_CONNECTION_TIMEOUT,
        snapshot_wait: float = DEFAULT_SNAPSHOT_WAIT,
    ) -> None:
        self._path = socket_path
        self._store = store
        self._logger = logger
        self._snapshot_now = snapshot_now
        self._status = status
        self._connection_timeout = connection_timeout
        self._snapshot_wait = snapshot_wait
        self._listener: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stopped = threading.Event()
        self._identity: tuple[int, int] | None = None

    @property
    def running(self) -> bool:
        return self._listener is not None

    def _log(self, **fields: object) -> None:
        if self._logger is not None:
            self._logger.emit(KIND_MARKER, **fields)

    # --- lifecycle ---

    def start(self) -> bool:
        """Bind the socket and serve in a background thread. False when that is impossible."""
        if self._listener is not None:
            return True
        try:
            listener = self._bind()
        except RuntimeDirNotPrivate:
            self._log(event="service_start", ok=False, error=ERROR_NOT_PRIVATE)
            return False
        except Exception as error:
            self._log(event="service_start", ok=False, error_type=type(error).__name__)
            return False
        if listener is None:
            self._log(event="service_start", ok=False, error="socket_in_use")
            return False
        self._listener = listener
        self._stopped.clear()
        thread = threading.Thread(target=self._serve, name="a3-state-markers", daemon=True)
        thread.start()
        self._thread = thread
        self._log(event="service_start", ok=True)
        return True

    def _bind(self) -> socket.socket | None:
        ensure_private_dir(self._path.parent)
        if os.path.lexists(self._path):
            if self._answers():
                return None  # another daemon is serving here; do not take its socket
            os.unlink(self._path)
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            previous = os.umask(0o177)
            try:
                listener.bind(str(self._path))
            finally:
                os.umask(previous)
            os.chmod(self._path, 0o600)
            listener.listen(64)
            listener.settimeout(ACCEPT_POLL_SECONDS)
            info = os.lstat(self._path)
            self._identity = (info.st_dev, info.st_ino)
        except Exception:
            listener.close()
            raise
        return listener

    def _answers(self) -> bool:
        """True when something accepts connections on the existing socket path."""
        try:
            if not stat.S_ISSOCK(os.lstat(self._path).st_mode):
                return False
        except OSError:
            return False
        probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            probe.settimeout(1.0)
            probe.connect(str(self._path))
        except OSError:
            return False
        finally:
            probe.close()
        return True

    def stop(self) -> None:
        """Stop accepting and remove the socket (only if it is still the one bound here)."""
        self._stopped.set()
        listener, thread = self._listener, self._thread
        self._listener = self._thread = None
        if listener is not None:
            try:
                listener.close()
            except OSError:
                pass
        if thread is not None:
            thread.join(timeout=2.0)
        if self._identity is not None:
            try:
                info = os.lstat(self._path)
                if (info.st_dev, info.st_ino) == self._identity:
                    os.unlink(self._path)
            except OSError:
                pass
            self._identity = None

    # --- serving ---

    def _serve(self) -> None:
        listener = self._listener
        while listener is not None and not self._stopped.is_set():
            try:
                connection, _address = listener.accept()
            except TimeoutError:
                continue
            except OSError:
                if self._stopped.is_set():
                    return
                # A transient accept failure (for example too many open files).
                self._stopped.wait(ACCEPT_POLL_SECONDS)
                continue
            try:
                worker = threading.Thread(
                    target=self._handle, args=(connection,), name="a3-state-marker", daemon=True
                )
                worker.start()
            except Exception:
                try:
                    connection.close()
                except OSError:
                    pass

    def _handle(self, connection: socket.socket) -> None:
        try:
            with connection:
                connection.settimeout(self._connection_timeout)
                line = _read_line(connection)
                try:
                    reply = self.answer(line)
                except Exception:
                    reply = {"ok": False, "error": ERROR_INTERNAL}
                data = json.dumps(reply, separators=(",", ":"), ensure_ascii=True, default=str)
                connection.sendall(data.encode("ascii") + b"\n")
        except Exception:
            # The client went away or sent nothing usable in time.
            return

    def answer(self, line: bytes) -> dict[str, object]:
        """The reply to one request line (also used directly by tests)."""
        try:
            request = json.loads(line)
        except (ValueError, RecursionError):
            return _bad_request()
        if not isinstance(request, dict):
            return _bad_request()
        op = request.get("op")
        if op in ("claim", "peek", "confirm"):
            return self._marker(op, request.get("job"), request.get("slot"))
        if op == "status":
            reply: dict[str, object] = {"ok": True, "status": STATUS_RUNNING}
            if self._status is not None:
                reply.update({k: v for k, v in self._status().items() if k not in reply})
            return reply
        if op == "snapshot_now":
            return self._snapshot(request.get("timeout"))
        return _bad_request()

    def _marker(self, op: str, job: object, slot: object) -> dict[str, object]:
        if not isinstance(job, str) or not isinstance(slot, str):
            return _bad_request()
        try:
            marker_key(job, slot)
        except ValueError:
            return _bad_request()
        if op in ("claim", "peek"):
            result = self._store.claim(job, slot) if op == "claim" else self._store.peek(job, slot)
            self._log(op=op, job=job, slot=slot, status=result.status, reason=result.reason)
            return {
                "ok": True,
                "status": result.status,
                "reason": result.reason,
                "done_known": result.done_known,
            }
        confirmed = self._store.confirm(job, slot)
        status = STATUS_CONFIRMED if confirmed else STATUS_DEGRADED
        self._log(op="confirm", job=job, slot=slot, status=status)
        return {"ok": True, "status": status}

    def _snapshot(self, timeout: object) -> dict[str, object]:
        if self._snapshot_now is None:
            return {"ok": False, "error": ERROR_NOT_AVAILABLE}
        wait = self._snapshot_wait
        if isinstance(timeout, int | float) and not isinstance(timeout, bool):
            if timeout == timeout and 0 < timeout <= MAX_SNAPSHOT_WAIT:
                wait = float(timeout)
        reply: dict[str, object] = {"ok": True}
        reply.update({k: v for k, v in self._snapshot_now(wait).items() if k != "ok"})
        return reply


def _read_line(connection: socket.socket) -> bytes:
    """One request line without its newline; empty when it is longer than the limit.

    An over-long line is read to its end (up to ``MAX_DRAIN_BYTES``) before the
    answer is sent, so that the client is not reset while it is still writing.
    """
    chunks: list[bytes] = []
    size = 0
    drained = 0
    while drained <= MAX_DRAIN_BYTES:
        chunk = connection.recv(65536)
        if not chunk:
            break
        drained += len(chunk)
        head, newline, _rest = chunk.partition(b"\n")
        if size <= MAX_REQUEST_BYTES:
            chunks.append(head)
        size += len(head)
        if newline:
            break
    return b"".join(chunks) if size <= MAX_REQUEST_BYTES else b""


# --- client -----------------------------------------------------------------------------


@dataclass(frozen=True)
class ClientClaim:
    """What a job got for its claim, with the decision already made.

    ``status`` is the daemon's answer (``unclaimed`` can only be the answer to
    a follower, see the module text). ``degraded`` is True when the bucket
    marker could not be used (no daemon, or the daemon could not reach the
    bucket); the decision then rests on the local marker only. ``local_marker``
    is what this call got for the local file: ``created``, ``exists`` or
    ``error``.
    """

    status: str
    decision: str
    degraded: bool
    job: str
    slot: str
    reason: str = ""
    local_marker: str = ""


@dataclass(frozen=True)
class ClientConfirm:
    """What a job got for its confirmation. ``ok`` is True when the done marker is stored."""

    ok: bool
    status: str
    degraded: bool
    job: str
    slot: str
    reason: str = ""


class MarkerClient:
    """Talks to the marker service of the sync daemon. Never touches the bucket.

    No method raises for a missing daemon; ``claim`` and ``confirm`` raise
    ``ValueError`` only for an invalid job or slot name (a caller bug).
    """

    def __init__(self, runtime_dir: Path, timeout: float = DEFAULT_CLIENT_TIMEOUT) -> None:
        self._runtime_dir = Path(runtime_dir)
        self._timeout = timeout

    @property
    def socket_path(self) -> Path:
        return self._runtime_dir / SOCKET_NAME

    def request(
        self, payload: Mapping[str, object], timeout: float | None = None
    ) -> dict[str, object] | None:
        """Send one request. None when the daemon does not answer with a JSON object."""
        wait = self._timeout if timeout is None else timeout
        try:
            data = json.dumps(dict(payload), separators=(",", ":"), ensure_ascii=True)
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                connection.settimeout(wait)
                connection.connect(str(self.socket_path))
                connection.sendall(data.encode("ascii") + b"\n")
                chunks: list[bytes] = []
                size = 0
                while size <= 65536:
                    chunk = connection.recv(65536)
                    if not chunk:
                        break
                    chunks.append(chunk)
                    size += len(chunk)
                    if b"\n" in chunk:
                        break
            reply = json.loads(b"".join(chunks).partition(b"\n")[0])
        except Exception:
            return None
        return reply if isinstance(reply, dict) else None

    def _local_claim(self, job: str, slot: str) -> str:
        """Take the local create-only marker: ``created``, ``exists`` or ``error``."""
        key = marker_key(job, slot)
        path = self._runtime_dir / LOCAL_MARKER_DIR / (key[len("markers/") :] + CLAIM_SUFFIX)
        try:
            # The runtime directory is made private here too, in case a job
            # runs before the daemon has created it.
            os.makedirs(self._runtime_dir.parent, exist_ok=True)
            for directory in (self._runtime_dir, path.parent.parent, path.parent):
                try:
                    os.mkdir(directory, 0o700)
                except FileExistsError:
                    pass
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            return LOCAL_EXISTS
        except OSError:
            return LOCAL_ERROR
        os.close(descriptor)
        return LOCAL_CREATED

    def _ask(self, op: str, job: str, slot: str, statuses: frozenset[str]) -> tuple[str, str, bool]:
        """One marker request: (status, reason, done_known); degraded when unanswered."""
        reply = self.request({"op": op, "job": job, "slot": slot})
        if reply is None:
            return STATUS_DEGRADED, REASON_NO_DAEMON, True
        answered = reply.get("status")
        if reply.get("ok") is True and isinstance(answered, str) and answered in statuses:
            reason = str(reply.get("reason") or "")[:80]
            return answered, reason, reply.get("done_known") is not False
        return STATUS_DEGRADED, REASON_BAD_REPLY, True

    def claim(self, job: str, slot: str, *, on_unconfirmed: OnUnconfirmed = "skip") -> ClientClaim:
        """Claim the slot and decide: ``deliver``, ``skip`` or ``deliver_degraded``.

        The local marker is taken first; the table in the module text gives
        the decision for every combination.
        """
        marker_key(job, slot)
        local = self._local_claim(job, slot)
        if local == LOCAL_EXISTS:
            # A follower: another attempt of this container lifetime holds the slot.
            status, reason, done_known = self._ask("peek", job, slot, PEEK_STATUSES)
            if status == STATUS_DEGRADED:
                return ClientClaim(status, DECISION_SKIP, True, job, slot, reason, local)
            result = ClaimResult(status, job, slot, reason, done_known)
            if status == STATUS_EXISTS_UNCONFIRMED:
                decision = decide(result, on_unconfirmed=on_unconfirmed)
                if decision != DECISION_SKIP:
                    return ClientClaim(status, decision, False, job, slot, reason, local)
            return ClientClaim(
                status, DECISION_SKIP, False, job, slot, reason or REASON_LOCAL_EXISTS, local
            )
        # The holder (or the local marker could not be used at all).
        status, reason, done_known = self._ask("claim", job, slot, CLAIM_STATUSES)
        if status == STATUS_DEGRADED:
            return ClientClaim(status, DECISION_DELIVER_DEGRADED, True, job, slot, reason, local)
        decision = decide(
            ClaimResult(status, job, slot, reason, done_known), on_unconfirmed=on_unconfirmed
        )
        return ClientClaim(status, decision, False, job, slot, reason, local)

    def confirm(self, job: str, slot: str) -> ClientConfirm:
        """Ask the daemon to write the done marker."""
        marker_key(job, slot)
        reply = self.request({"op": "confirm", "job": job, "slot": slot})
        if reply is None:
            return ClientConfirm(False, STATUS_DEGRADED, True, job, slot, REASON_NO_DAEMON)
        if reply.get("ok") is True and reply.get("status") == STATUS_CONFIRMED:
            return ClientConfirm(True, STATUS_CONFIRMED, False, job, slot)
        reason = "" if reply.get("status") == STATUS_DEGRADED else REASON_BAD_REPLY
        return ClientConfirm(False, STATUS_DEGRADED, True, job, slot, reason)

    def status(self) -> dict[str, object] | None:
        """The daemon's status reply, or None when no daemon answers."""
        reply = self.request({"op": "status"})
        if reply is None or reply.get("ok") is not True:
            return None
        return reply

    def snapshot_now(self, timeout: float = DEFAULT_SNAPSHOT_WAIT) -> dict[str, object]:
        """Ask the daemon for a snapshot now. Status ``degraded`` when no daemon answers."""
        reply = self.request({"op": "snapshot_now", "timeout": timeout}, timeout=timeout + 5.0)
        if reply is None or reply.get("ok") is not True or not isinstance(reply.get("status"), str):
            reason = REASON_NO_DAEMON if reply is None else REASON_BAD_REPLY
            return {"ok": False, "status": STATUS_DEGRADED, "reason": reason}
        return reply
