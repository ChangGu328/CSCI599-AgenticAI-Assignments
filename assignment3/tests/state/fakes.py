"""Test doubles for the state sync tests. Nothing here is live evidence.

- ``MemoryBucket``: an in-process ``Bucket`` with create-only semantics, a call
  log and failure injection.
- ``FakeGcsServer``: a real HTTP server on 127.0.0.1 that implements the part of
  the Cloud Storage JSON API the client uses, plus the metadata token endpoint,
  with fault switches, a request log and optional persistence in a directory.
- ``make_home``: a synthetic Hermes home with files inside and outside the
  snapshot set.
- ``tree_digest``, ``home_state``, ``home_changes``: digests of a directory
  tree (files, links and, on request, directories) for "nothing was written"
  checks.
- ``ManualClock``, ``wait_until``, ``make_settings``: small helpers.

Every class is safe to use from several threads. All data is synthetic.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import stat
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

from a3_state.bucket import BucketUnavailable, ObjectInfo, ObjectNotFound, PreconditionFailed
from a3_state.config import Settings, load_settings

TEST_BUCKET = "a3-test-bucket"
# A sentinel, not a credential: assembled so that no token shape is in this file.
TOKEN_SENTINEL = "SENTINEL-" + "GCS-TOKEN-" + "0123456789"
AUTH_SENTINEL = "SENTINEL-" + "AUTH-FILE-" + "VALUE"
TOKEN_PATH = "/computeMetadata/v1/instance/service-accounts/default/token"
# The Hermes memory entry delimiter: newline, section sign, newline.
ENTRY_DELIMITER = "\n" + chr(0xA7) + "\n"
SIDECAR_SUFFIXES = ("-wal", "-shm", "-journal")

MEMORY_ENTRIES: tuple[str, ...] = (
    "Project Lanternfish review is on the first Tuesday of the month.",
    "The tide-pool sensor array reports every 10 minutes.",
)
USER_ENTRIES: tuple[str, ...] = ("Prefers short bullet lists and 24-hour times.",)

# Files that make_home creates and that belong to the snapshot set.
INCLUDED_FILES: tuple[str, ...] = (
    "SOUL.md",
    "auth.json",
    "channel_directory.json",
    "cron/admissions/a1.json",
    "cron/executions.db",
    "cron/jobs.json",
    "memories/MEMORY.md",
    "memories/USER.md",
    "platforms/pairing/telegram-approved.json",
    "plugin-data/a3_memory/memory_sources.jsonl",
    "plugin-data/a3_stub/data.db",
    "sessions/sessions.json",
    "state.db",
)
SQLITE_FILES: tuple[str, ...] = ("cron/executions.db", "plugin-data/a3_stub/data.db", "state.db")
# Files that make_home creates and that must never be uploaded.
EXCLUDED_FILES: tuple[str, ...] = (
    ".env",
    "config.yaml",
    "cron/admissions/notes.txt",
    "cron/output/x/1.md",
    "gateway.pid",
    "gateway_state.json",
    "logs/gateway.log",
    "memories/.mem_abc123.tmp",
    "memories/MEMORY.md.bak.1700000000",
    "memories/MEMORY.md.lock",
    "platforms/other/state.json",
    "plugin-data/a3_memory/memory_sources.jsonl.lock",
    "plugins/p/__init__.py",
    "runs_idempotency.db",
    "skills/s/SKILL.md",
)
# A symbolic link inside an allowed directory; it must never be followed.
EXCLUDED_SYMLINK = "plugin-data/a3_stub/link.json"

# Named outside the classes below: each of them has a method called ``list``.
ObjectInfoList = list[ObjectInfo]
CallLog = list[tuple[str, str]]


def _updated_text(epoch: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(epoch)) + f".{int(epoch % 1 * 1000):03d}Z"


# --- in-process bucket -----------------------------------------------------------------


class MemoryBucket:
    """An in-process ``Bucket``. Thread-safe.

    Attributes a test may set directly:

    - ``unavailable``: when True every call raises ``BucketUnavailable``.

    ``clock`` (default: the real time) gives the ``updated`` time of a stored
    object; pass the test's manual clock when the age of an object matters.

    Logs (copies are returned by the methods of the same name):

    - ``calls()``: every call as ``(op, name)`` in order, including failed ones;
      ``op`` is ``put``, ``get``, ``list``, ``delete`` or ``exists``.
    - ``writes()``: the successful ``put`` and ``delete`` calls only, in order.

    Failure injection:

    - ``fail_next(n, ops=None)``: the next ``n`` calls (of the named ops, or of
      any op) raise ``BucketUnavailable``.
    - ``fail_when(predicate)``: every call for which ``predicate(op, name)`` is
      true raises ``BucketUnavailable`` until ``fail_when(None)``.
    - ``corrupt(name)``: flip the stored bytes of an object without logging.
    """

    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._lock = threading.RLock()
        self._objects: dict[str, bytes] = {}
        self._meta: dict[str, tuple[int, str]] = {}
        self._generation = 0
        self._calls: CallLog = []
        self._writes: CallLog = []
        self._fail_budget = 0
        self._fail_ops: frozenset[str] | None = None
        self._fail_predicate: Callable[[str, str], bool] | None = None
        self.unavailable = False

    # --- Bucket interface ---

    def put(self, name: str, data: bytes, *, create_only: bool = False) -> None:
        with self._lock:
            self._enter("put", name)
            if create_only and name in self._objects:
                raise PreconditionFailed("upload: the object already exists")
            self._store(name, bytes(data))
            self._writes.append(("put", name))

    def get(self, name: str) -> bytes:
        with self._lock:
            self._enter("get", name)
            if name not in self._objects:
                raise ObjectNotFound("download: object not found")
            return self._objects[name]

    def list(self, prefix: str) -> ObjectInfoList:
        with self._lock:
            self._enter("list", prefix)
            return [
                ObjectInfo(
                    name, len(self._objects[name]), str(self._meta[name][0]), self._meta[name][1]
                )
                for name in sorted(self._objects)
                if name.startswith(prefix)
            ]

    def delete(self, name: str) -> None:
        with self._lock:
            self._enter("delete", name)
            if name in self._objects:
                del self._objects[name]
                del self._meta[name]
                self._writes.append(("delete", name))

    def exists(self, name: str) -> bool:
        with self._lock:
            self._enter("exists", name)
            return name in self._objects

    # --- failure injection ---

    def fail_next(self, count: int, ops: tuple[str, ...] | None = None) -> None:
        """Make the next ``count`` calls (optionally only of ``ops``) raise BucketUnavailable."""
        with self._lock:
            self._fail_budget = count
            self._fail_ops = frozenset(ops) if ops is not None else None

    def fail_when(self, predicate: Callable[[str, str], bool] | None) -> None:
        """Raise BucketUnavailable for every call where ``predicate(op, name)`` is true."""
        with self._lock:
            self._fail_predicate = predicate

    def corrupt(self, name: str, data: bytes | None = None) -> None:
        """Replace the stored bytes (default: every byte inverted). Not logged."""
        with self._lock:
            current = self._objects[name]
            self._objects[name] = bytes(b ^ 0xFF for b in current) if data is None else data

    # --- inspection (never logged, never failing) ---

    def calls(self) -> CallLog:
        with self._lock:
            return list(self._calls)

    def writes(self) -> CallLog:
        with self._lock:
            return list(self._writes)

    def clear_logs(self) -> None:
        with self._lock:
            self._calls.clear()
            self._writes.clear()

    def names(self, prefix: str = "") -> tuple[str, ...]:
        with self._lock:
            return tuple(name for name in sorted(self._objects) if name.startswith(prefix))

    def raw(self, name: str) -> bytes:
        with self._lock:
            return self._objects[name]

    def set_raw(self, name: str, data: bytes) -> None:
        """Store an object directly, bypassing the logs and the failure switches."""
        with self._lock:
            self._store(name, bytes(data))

    def remove_raw(self, name: str) -> None:
        with self._lock:
            self._objects.pop(name, None)
            self._meta.pop(name, None)

    # --- internals ---

    def _store(self, name: str, data: bytes) -> None:
        self._generation += 1
        self._objects[name] = data
        self._meta[name] = (self._generation, _updated_text(float(self._clock())))

    def _enter(self, op: str, name: str) -> None:
        self._calls.append((op, name))
        if self.unavailable:
            raise BucketUnavailable(f"{op}: fake bucket unavailable")
        if self._fail_predicate is not None and self._fail_predicate(op, name):
            raise BucketUnavailable(f"{op}: injected failure")
        if self._fail_budget > 0 and (self._fail_ops is None or op in self._fail_ops):
            self._fail_budget -= 1
            raise BucketUnavailable(f"{op}: injected failure")


# --- fake Cloud Storage over HTTP -------------------------------------------------------


@dataclass(frozen=True)
class Recorded:
    """One request the fake server answered."""

    method: str
    path: str
    name: str
    user_agent: str
    status: int
    # True when the request carried the create-only precondition ``ifGenerationMatch=0``.
    create_only: bool = False

    @property
    def is_write(self) -> bool:
        """True for an object upload or delete."""
        return self.method in ("POST", "DELETE") and self.path != TOKEN_PATH


@dataclass(frozen=True)
class UploadHold:
    """A paused upload. ``reached`` is set by the server when an upload is being held;

    the test sets ``release`` to let it finish. Unpacks as ``reached, release``.
    """

    reached: threading.Event
    release: threading.Event
    predicate: Callable[[str], bool] | None
    drop: bool

    def __iter__(self) -> Iterator[threading.Event]:
        return iter((self.reached, self.release))


@dataclass
class _Fault:
    status: int
    methods: frozenset[str] | None
    commit: bool
    location: str


@dataclass
class _Answer:
    status: int
    body: bytes = b""
    content_type: str = "application/json"
    headers: dict[str, str] = field(default_factory=dict)
    name: str = ""


def _json_answer(status: int, payload: object, name: str = "") -> _Answer:
    return _Answer(status, json.dumps(payload).encode("ascii"), name=name)


def _error(status: int, name: str = "") -> _Answer:
    return _json_answer(status, {"error": {"code": status}}, name)


class _Handler(BaseHTTPRequestHandler):
    fake: FakeGcsServer

    def log_message(self, format: str, *args: object) -> None:
        return

    def do_GET(self) -> None:
        self.fake.handle(self, "GET")

    def do_POST(self) -> None:
        self.fake.handle(self, "POST")

    def do_DELETE(self) -> None:
        self.fake.handle(self, "DELETE")


class _FakeHTTPServer(ThreadingHTTPServer):
    """The HTTP server of the fake.

    The listen backlog is far above the number of clients a test starts at
    once: with the default of 5 a burst of connections is refused at the
    socket level, which a test would see as a bucket outage it did not ask for.
    """

    allow_reuse_address = True
    daemon_threads = True
    request_queue_size = 128


class FakeGcsServer:
    """A fake Cloud Storage JSON API and metadata server on ``127.0.0.1``. Thread-safe.

    Routes (``B`` is the bucket name):

    - ``GET /computeMetadata/v1/instance/service-accounts/default/token`` with
      ``Metadata-Flavor: Google`` answers ``TOKEN_SENTINEL``;
    - ``POST /upload/storage/v1/b/B/o?uploadType=media&name=N[&ifGenerationMatch=0]``;
    - ``GET /storage/v1/b/B/o/N?alt=media`` (bytes) and without ``alt`` (metadata);
    - ``GET /storage/v1/b/B/o?prefix=..[&pageToken=..]`` in pages of ``page_size``;
    - ``DELETE /storage/v1/b/B/o/N``.

    An object request without ``Authorization: Bearer <TOKEN_SENTINEL>`` gets 401;
    a create-only upload of an existing object gets 412.

    With ``persist_dir`` every object is also kept as a file there and loaded
    again by a new server given the same directory, so the bucket content
    survives a stop and a restart. The port is kept across ``stop()`` and
    ``start()`` of one instance, so ``env()`` stays valid.

    Fault switches: ``set_unavailable``, ``fail_requests``, ``hold_next_upload``.
    """

    def __init__(
        self,
        bucket: str = TEST_BUCKET,
        *,
        page_size: int = 10,
        persist_dir: Path | None = None,
        token_lifetime_seconds: int = 3600,
    ) -> None:
        self.bucket = bucket
        self.page_size = page_size
        self.token_lifetime_seconds = token_lifetime_seconds
        self._persist_dir = persist_dir
        self._lock = threading.RLock()
        self._objects: dict[str, bytes] = {}
        self._meta: dict[str, tuple[int, str]] = {}
        self._generation = 0
        self._requests: list[Recorded] = []
        self._faults: list[_Fault] = []
        self._holds: list[UploadHold] = []
        self._unavailable = False
        self._token_requests = 0
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._port = 0
        self.hold_timeout_seconds = 60.0
        if persist_dir is not None:
            persist_dir.mkdir(parents=True, exist_ok=True)
            for path in sorted(persist_dir.iterdir()):
                if path.is_file() and not path.name.endswith(".tmp"):
                    self._store(unquote(path.name), path.read_bytes(), persist=False)

    # --- lifecycle ---

    def start(self) -> FakeGcsServer:
        """Bind and serve in a background thread. Returns ``self``."""
        if self._server is not None:
            return self
        handler = type("_BoundHandler", (_Handler,), {"fake": self})
        server = _FakeHTTPServer(("127.0.0.1", self._port), handler)
        self._port = int(server.server_address[1])
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
        thread.daemon = True
        thread.start()
        self._server, self._thread = server, thread
        return self

    def stop(self) -> None:
        """Stop serving and release every held upload. The objects are kept."""
        with self._lock:
            holds = list(self._holds)
        for hold in holds:
            hold.release.set()
        server, thread = self._server, self._thread
        self._server = self._thread = None
        if server is not None:
            server.shutdown()
            server.server_close()
        if thread is not None:
            thread.join(timeout=5)

    @property
    def url(self) -> str:
        """``http://127.0.0.1:<port>`` (valid after the first ``start()``)."""
        return f"http://127.0.0.1:{self._port}"

    def env(self) -> dict[str, str]:
        """Environment overrides that point the client at this server."""
        return {
            "A3_STATE_GCS_ENDPOINT": self.url,
            "A3_STATE_METADATA_ENDPOINT": self.url,
            "A3_STATE_BUCKET": self.bucket,
        }

    # --- fault switches ---

    def set_unavailable(self, value: bool) -> None:
        """While True every request (token requests too) is answered 503."""
        with self._lock:
            self._unavailable = value

    def fail_requests(
        self,
        count: int,
        status: int = 503,
        *,
        methods: tuple[str, ...] | None = None,
        commit: bool = False,
        location: str = "",
    ) -> None:
        """Answer the next ``count`` authorised object requests with ``status``.

        ``methods`` limits the fault to those HTTP methods. With ``commit`` the
        request is carried out first and then answered with ``status`` (an
        answer lost after the write happened). ``location`` adds a ``Location``
        header (for a 3xx status).
        """
        with self._lock:
            chosen = frozenset(methods) if methods is not None else None
            self._faults.extend(_Fault(status, chosen, commit, location) for _ in range(count))

    def clear_faults(self) -> None:
        with self._lock:
            self._faults.clear()

    def hold_next_upload(
        self, predicate: Callable[[str], bool] | None = None, *, drop: bool = False
    ) -> UploadHold:
        """Pause the next upload whose object name satisfies ``predicate`` (default: any).

        The upload is held after its body was received and before it is stored.
        The server sets ``hold.reached``; the test sets ``hold.release``. After
        the release the object is stored and answered 200, or, with ``drop``,
        not stored and answered 503. A hold is used once; it is released by
        ``stop()`` and gives up after ``hold_timeout_seconds``.
        """
        hold = UploadHold(threading.Event(), threading.Event(), predicate, drop)
        with self._lock:
            self._holds.append(hold)
        return hold

    # --- inspection and direct access (not logged, no faults) ---

    def requests(self) -> list[Recorded]:
        """Every answered request, in the order the answers were sent."""
        with self._lock:
            return list(self._requests)

    def write_requests(self) -> list[Recorded]:
        """The upload and delete requests (any status)."""
        return [item for item in self.requests() if item.is_write]

    def clear_requests(self) -> None:
        with self._lock:
            self._requests.clear()

    @property
    def token_requests(self) -> int:
        with self._lock:
            return self._token_requests

    def object_names(self, prefix: str = "") -> tuple[str, ...]:
        with self._lock:
            return tuple(name for name in sorted(self._objects) if name.startswith(prefix))

    def get_object(self, name: str) -> bytes:
        with self._lock:
            return self._objects[name]

    def has_object(self, name: str) -> bool:
        with self._lock:
            return name in self._objects

    def put_object(self, name: str, data: bytes) -> None:
        with self._lock:
            self._store(name, bytes(data))

    def delete_object(self, name: str) -> None:
        with self._lock:
            self._remove(name)

    def corrupt(self, name: str, data: bytes | None = None) -> None:
        """Replace the stored bytes (default: every byte inverted)."""
        with self._lock:
            current = self._objects[name]
            self._store(name, bytes(b ^ 0xFF for b in current) if data is None else data)

    # --- request handling ---

    def handle(self, handler: BaseHTTPRequestHandler, method: str) -> None:
        """Serve one request (called by the HTTP handler threads)."""
        try:
            length = int(handler.headers.get("Content-Length") or 0)
            body = handler.rfile.read(length) if length > 0 else b""
            parts = urlsplit(handler.path)
            try:
                answer = self._answer(method, parts.path, parse_qs(parts.query), handler, body)
            except Exception:
                answer = _error(500)
            with self._lock:
                self._requests.append(
                    Recorded(
                        method,
                        parts.path,
                        answer.name,
                        handler.headers.get("User-Agent") or "",
                        answer.status,
                        parse_qs(parts.query).get("ifGenerationMatch") == ["0"],
                    )
                )
            handler.send_response(answer.status)
            handler.send_header("Content-Type", answer.content_type)
            handler.send_header("Content-Length", str(len(answer.body)))
            for key, value in answer.headers.items():
                handler.send_header(key, value)
            handler.end_headers()
            handler.wfile.write(answer.body)
        except OSError:
            # The client went away (for example it was killed): nothing to answer.
            return

    def _answer(
        self,
        method: str,
        path: str,
        query: dict[str, list[str]],
        handler: BaseHTTPRequestHandler,
        body: bytes,
    ) -> _Answer:
        def first(key: str) -> str:
            return query.get(key, [""])[0]

        with self._lock:
            unavailable = self._unavailable
        if unavailable:
            return _error(503)
        if path == TOKEN_PATH:
            if method != "GET" or handler.headers.get("Metadata-Flavor") != "Google":
                return _error(403)
            with self._lock:
                self._token_requests += 1
            payload = {
                "access_token": TOKEN_SENTINEL,
                "expires_in": self.token_lifetime_seconds,
                "token_type": "Bearer",
            }
            return _json_answer(200, payload)

        bucket_part = quote(self.bucket, safe="")
        upload_base = f"/upload/storage/v1/b/{bucket_part}/o"
        object_base = f"/storage/v1/b/{bucket_part}/o"
        # The raw path is matched, so an encoded slash in an object name stays one name.
        raw_path = urlsplit(handler.path).path
        name = ""
        if raw_path == upload_base and method == "POST":
            operation, name = "upload", first("name")
        elif raw_path == object_base and method == "GET":
            operation, name = "list", first("prefix")
        elif raw_path.startswith(object_base + "/") and method in ("GET", "DELETE"):
            name = unquote(raw_path[len(object_base) + 1 :])
            operation = "delete" if method == "DELETE" else "read"
        else:
            return _error(404)
        if handler.headers.get("Authorization") != "Bearer " + TOKEN_SENTINEL:
            return _error(401, name)

        fault = self._take_fault(method)
        if fault is not None and not fault.commit:
            answer = _error(fault.status, name)
            if fault.location:
                answer.headers["Location"] = fault.location
            return answer

        if operation == "upload":
            answer = self._upload(name, first("ifGenerationMatch") == "0", body)
        elif operation == "list":
            answer = self._list(name, first("pageToken"))
        elif operation == "delete":
            with self._lock:
                existed = name in self._objects
                self._remove(name)
            answer = _Answer(204 if existed else 404, name=name)
        elif first("alt") == "media":
            with self._lock:
                data = self._objects.get(name)
            if data is None:
                answer = _error(404, name)
            else:
                answer = _Answer(200, data, "application/octet-stream", name=name)
        else:
            with self._lock:
                answer = (
                    _json_answer(200, self._describe(name), name)
                    if name in self._objects
                    else _error(404, name)
                )
        if fault is not None:
            return _error(fault.status, name)
        return answer

    def _take_fault(self, method: str) -> _Fault | None:
        with self._lock:
            for index, fault in enumerate(self._faults):
                if fault.methods is None or method in fault.methods:
                    return self._faults.pop(index)
        return None

    def _upload(self, name: str, create_only: bool, body: bytes) -> _Answer:
        if not name:
            return _error(400)
        hold: UploadHold | None = None
        with self._lock:
            for index, candidate in enumerate(self._holds):
                if candidate.predicate is None or candidate.predicate(name):
                    hold = self._holds.pop(index)
                    break
        if hold is not None:
            hold.reached.set()
            hold.release.wait(self.hold_timeout_seconds)
            if hold.drop:
                return _error(503, name)
        with self._lock:
            if create_only and name in self._objects:
                return _error(412, name)
            self._store(name, body)
            return _json_answer(200, self._describe(name), name)

    def _list(self, prefix: str, page_token: str) -> _Answer:
        with self._lock:
            names = [
                name
                for name in sorted(self._objects)
                if name.startswith(prefix) and name > page_token
            ]
            page = names[: max(1, self.page_size)]
            payload: dict[str, object] = {"items": [self._describe(name) for name in page]}
            if len(names) > len(page):
                payload["nextPageToken"] = page[-1]
        return _json_answer(200, payload, prefix)

    def _describe(self, name: str) -> dict[str, str]:
        generation, updated = self._meta[name]
        return {
            "name": name,
            "size": str(len(self._objects[name])),
            "generation": str(generation),
            "updated": updated,
        }

    def _store(self, name: str, data: bytes, *, persist: bool = True) -> None:
        self._generation += 1
        self._objects[name] = data
        self._meta[name] = (self._generation, _updated_text(time.time()))
        if persist and self._persist_dir is not None:
            target = self._persist_dir / quote(name, safe="")
            temporary = self._persist_dir / (quote(name, safe="") + f".{threading.get_ident()}.tmp")
            temporary.write_bytes(data)
            os.replace(temporary, target)

    def _remove(self, name: str) -> None:
        self._objects.pop(name, None)
        self._meta.pop(name, None)
        if self._persist_dir is not None:
            try:
                os.unlink(self._persist_dir / quote(name, safe=""))
            except FileNotFoundError:
                pass


# --- synthetic Hermes home --------------------------------------------------------------


def _write(path: Path, text: str, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    os.chmod(path, mode)


def _make_db(path: Path, journal_mode: str, rows: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(path))
    try:
        connection.execute(f"PRAGMA journal_mode={journal_mode}")
        connection.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY, body TEXT NOT NULL)")
        connection.executemany(
            "INSERT INTO notes (body) VALUES (?)",
            [(f"synthetic row {index}",) for index in range(rows)],
        )
        connection.commit()
    finally:
        connection.close()
    os.chmod(path, 0o600)


def db_rows(path: Path) -> list[tuple[int, str]]:
    """The rows of the ``notes`` table of a database built by ``make_home``."""
    connection = sqlite3.connect(str(path))
    try:
        found = connection.execute("SELECT id, body FROM notes ORDER BY id").fetchall()
    finally:
        connection.close()
    return [(int(row[0]), str(row[1])) for row in found]


def db_journal_mode(path: Path) -> str:
    connection = sqlite3.connect(str(path))
    try:
        return str(connection.execute("PRAGMA journal_mode").fetchone()[0]).lower()
    finally:
        connection.close()


def make_home(root: Path) -> Path:
    """Build a synthetic Hermes home at ``root / "hermes-home"`` and return it.

    It holds every path in ``INCLUDED_FILES`` (``state.db`` in WAL mode,
    ``cron/executions.db`` and ``plugin-data/a3_stub/data.db`` in DELETE mode,
    ``auth.json`` as a JSON object with an obviously fake value), every path in
    ``EXCLUDED_FILES``, and the symbolic link ``EXCLUDED_SYMLINK`` that points
    at a file outside the home. Directories are 0700 and files 0600, except
    ``SOUL.md`` which is 0644.
    """
    home = root / "hermes-home"
    home.mkdir(parents=True, mode=0o700)
    _write(home / "SOUL.md", "You are Fennel, a careful assistant for a fictional user.\n", 0o644)
    _write(home / "memories/MEMORY.md", ENTRY_DELIMITER.join(MEMORY_ENTRIES))
    _write(home / "memories/USER.md", ENTRY_DELIMITER.join(USER_ENTRIES))
    _write(home / "auth.json", json.dumps({"fake_provider": {"value": AUTH_SENTINEL}}))
    _write(home / "cron/jobs.json", json.dumps({"jobs": [{"id": "0123456789ab", "name": "x"}]}))
    _write(home / "cron/admissions/a1.json", json.dumps({"admitted": True}))
    _write(home / "sessions/sessions.json", json.dumps({"sessions": {}}))
    _write(home / "channel_directory.json", json.dumps({"channels": []}))
    # Hermes v0.22.7 keeps pairing approvals in platforms/pairing/<platform>-approved.json
    # and scaffolds an empty legacy pairing/ directory, which it then does not use.
    (home / "pairing").mkdir(mode=0o700)
    _write(home / "platforms/pairing/telegram-approved.json", json.dumps({"1001": {}}))
    _write(home / "plugin-data/a3_memory/memory_sources.jsonl", '{"platform":"telegram"}\n')
    _make_db(home / "state.db", "WAL", 40)
    _make_db(home / "cron/executions.db", "DELETE", 12)
    _make_db(home / "plugin-data/a3_stub/data.db", "DELETE", 3)

    _write(home / ".env", "PLACEHOLDER_NAME=placeholder\n")
    _write(home / "config.yaml", "model: placeholder\n")
    _write(home / "cron/admissions/notes.txt", "not a json admission\n")
    _write(home / "cron/output/x/1.md", "run output\n")
    _write(home / "gateway.pid", "12345\n")
    _write(home / "gateway_state.json", "{}\n")
    _write(home / "logs/gateway.log", "log line\n")
    _write(home / "memories/.mem_abc123.tmp", "temporary\n")
    _write(home / "memories/MEMORY.md.bak.1700000000", "old copy\n")
    _write(home / "memories/MEMORY.md.lock", "")
    _write(home / "platforms/other/state.json", "{}\n")
    _write(home / "plugin-data/a3_memory/memory_sources.jsonl.lock", "")
    _write(home / "plugins/p/__init__.py", '"""Placeholder plugin."""\n')
    _make_db(home / "runs_idempotency.db", "DELETE", 1)
    _write(home / "skills/s/SKILL.md", "placeholder skill\n")

    outside = root / "outside-target.json"
    outside.write_text('{"outside": true}\n', encoding="ascii")
    os.symlink(outside, home / EXCLUDED_SYMLINK)
    for directory, _dirs, _files in os.walk(home):
        os.chmod(directory, 0o700)
    return home


# ADR 0050 point 4: the one stated exception to "the sync process writes nothing
# in the home". SQLite itself may create or touch these two sidecars of the one
# WAL-mode database of ``make_home`` when the daemon's read-only connection attaches.
WAL_READER_SIDECARS: tuple[str, ...] = ("state.db-shm", "state.db-wal")
DIRECTORY_MARK = "directory"


def tree_digest(
    root: Path, *, ignore_sqlite_sidecars: bool = True, directories: bool = False
) -> dict[str, tuple[str, int, int]]:
    """``relative path -> (sha256, size, mtime_ns)`` for every file below ``root``.

    Symbolic links are not followed; a link is recorded with the sha256 of its
    target text. With ``ignore_sqlite_sidecars`` names ending ``-wal``,
    ``-shm`` or ``-journal`` are left out, because SQLite itself may create
    them when a reader attaches to a database in WAL mode.

    With ``directories`` every directory is recorded too, ``root`` itself as
    ``"./"`` and any other as its relative path with a trailing slash, with the
    value ``(DIRECTORY_MARK, permission bits, 0)``. The modification time of a
    directory is left out on purpose: it changes whenever a legitimate writer
    creates a temporary file in it.
    """
    found: dict[str, tuple[str, int, int]] = {}
    for directory, dirs, files in os.walk(root, followlinks=False):
        dirs.sort()
        if directories:
            relative = Path(directory).relative_to(root).as_posix()
            try:
                mode = stat.S_IMODE(os.lstat(directory).st_mode)
            except OSError:
                mode = -1
            found[relative + "/"] = (DIRECTORY_MARK, mode, 0)
        for name in sorted(
            files + [item for item in dirs if os.path.islink(os.path.join(directory, item))]
        ):
            if ignore_sqlite_sidecars and name.endswith(SIDECAR_SUFFIXES):
                continue
            path = Path(directory) / name
            rel = path.relative_to(root).as_posix()
            try:
                info = os.lstat(path)
                if os.path.islink(path):
                    digest = hashlib.sha256(os.readlink(path).encode("utf-8")).hexdigest()
                else:
                    digest = hashlib.sha256(path.read_bytes()).hexdigest()
            except OSError:
                continue
            found[rel] = (digest, int(info.st_size), int(info.st_mtime_ns))
    return found


def home_state(root: Path) -> dict[str, tuple[str, int, int]]:
    """Everything below ``root``: files, links, SQLite sidecars and directories."""
    return tree_digest(root, ignore_sqlite_sidecars=False, directories=True)


def home_changes(
    before: Mapping[str, tuple[str, int, int]], after: Mapping[str, tuple[str, int, int]]
) -> dict[str, str]:
    """``path -> "added" | "removed" | "changed"`` between two ``home_state`` results.

    A file counts as changed when its content, size or modification time
    differs; a directory when its permission bits differ.
    """
    changes: dict[str, str] = {}
    for rel in sorted(set(before) | set(after)):
        if rel not in before:
            changes[rel] = "added"
        elif rel not in after:
            changes[rel] = "removed"
        elif before[rel] != after[rel]:
            changes[rel] = "changed"
    return changes


# --- small helpers ----------------------------------------------------------------------


def make_settings(
    home: Path,
    runtime_dir: Path,
    env: Mapping[str, str] | None = None,
    *,
    bucket: str = TEST_BUCKET,
) -> Settings:
    """Settings for a test: explicit home and runtime directory, never the real ones.

    ``env`` adds or overrides variables (for example ``FakeGcsServer.env()``).
    Restore does not wait for a bucket that does not answer unless ``env`` sets
    ``A3_STATE_RESTORE_WAIT_SECONDS``, so that a test of an outage stays fast.
    """
    values = {
        "HERMES_HOME": str(home),
        "A3_STATE_RUNTIME_DIR": str(runtime_dir),
        "A3_STATE_BUCKET": bucket,
        "A3_STATE_RESTORE_WAIT_SECONDS": "0",
    }
    if env is not None:
        values.update(env)
    return load_settings(values)


class ManualClock:
    """A clock that moves only when told to. Thread-safe; call it to read the time."""

    def __init__(self, start: float = 1_800_000_000.0) -> None:
        self._lock = threading.Lock()
        self._now = start

    def __call__(self) -> float:
        with self._lock:
            return self._now

    def advance(self, seconds: float) -> float:
        with self._lock:
            self._now += seconds
            return self._now

    def set(self, value: float) -> None:
        with self._lock:
            self._now = value


def wait_until(
    predicate: Callable[[], bool], timeout: float = 10.0, interval: float = 0.01
) -> bool:
    """Poll ``predicate`` until it is true or ``timeout`` seconds passed. Returns its last value."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return predicate()
