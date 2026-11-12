"""Sync daemon tests: change detection, waiting rules, queueing, shutdown, single writer.

The rules are tested in-process with a manual clock and an in-process bucket;
the run loop in a thread against a fake Cloud Storage server on 127.0.0.1; and
signals with the daemon as a real process. All doubles are labelled test
doubles and nothing here is live evidence.

The helpers at the top (``short_dir``, ``child_env``, ``Daemon``, ...) are also
used by the concurrency and kill-and-restore tests.
"""

from __future__ import annotations

import dataclasses
import io
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from collections.abc import Mapping
from pathlib import Path
from typing import IO
from unittest import mock

from a3_state import policy
from a3_state.__main__ import main
from a3_state.bucket import Bucket, GcsBucket, MetadataTokenProvider, make_user_agent
from a3_state.config import Settings
from a3_state.logs import JsonLogger
from a3_state.markers import MarkerStore
from a3_state.service import MarkerClient
from a3_state.snapshot import Manifest, blob_key, latest_manifest, load_manifest, sha256_hex
from a3_state.sync import SyncDaemon, changed_paths

from . import fakes

P = "state"
SRC = Path(__file__).resolve().parents[2] / "src"
MEMORY = "memories/MEMORY.md"
PROCESS_WAIT = 30.0


# --- helpers shared with the other process tests ------------------------------------------


def short_dir(case: unittest.TestCase, prefix: str = "a3s") -> Path:
    """A temporary directory with a short path (a Unix socket path has about 100 bytes)."""
    base = "/tmp" if os.path.isdir("/tmp") else None
    path = Path(tempfile.mkdtemp(prefix=prefix, dir=base))
    case.addCleanup(shutil.rmtree, path, True)
    return path


def fast_bucket(settings: Settings, role: str = "sync") -> Bucket:
    """The real client with the given role and no waiting between retries."""
    agent = make_user_agent(role)
    tokens = MetadataTokenProvider(settings.metadata_endpoint, None, timeout=5.0, user_agent=agent)
    return GcsBucket(
        settings.bucket,
        settings.gcs_endpoint,
        tokens,
        None,
        settings.http_timeout_seconds,
        agent,
        sleep=lambda _seconds: None,
    )


def json_lines(text: str) -> list[dict[str, object]]:
    """The JSON objects of a log text; a line that is not JSON fails the test."""
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def events(records: list[dict[str, object]], kind: str, event: str) -> list[dict[str, object]]:
    return [item for item in records if item.get("kind") == kind and item.get("event") == event]


def replace_text(path: Path, text: str) -> None:
    """Write a file the way Hermes does: a temporary file beside it, then an atomic replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".tmp_{path.name}.{os.getpid()}.tmp")
    temp.write_bytes(text.encode("utf-8"))
    os.replace(temp, path)


def manifest_ids(names: tuple[str, ...], prefix: str = P) -> list[str]:
    """The ids of the complete snapshots among object names, oldest first."""
    start = f"{prefix}/snapshots/"
    return sorted(
        name[len(start) :].split("/")[0]
        for name in names
        if name.startswith(start) and name.endswith("/manifest.json")
    )


def child_env(
    home: Path, runtime: Path, server_env: Mapping[str, str], **overrides: str
) -> dict[str, str]:
    """An explicit environment for a child process: nothing of the real user is passed on."""
    env = {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONPATH": str(SRC),
        "PYTHONDONTWRITEBYTECODE": "1",
        "HERMES_HOME": str(home),
        "A3_STATE_RUNTIME_DIR": str(runtime),
        "A3_STATE_POLL_SECONDS": "0.05",
        "A3_STATE_MIN_INTERVAL_SECONDS": "0.1",
        "A3_STATE_MAX_INTERVAL_SECONDS": "1",
        "A3_STATE_SHUTDOWN_TIMEOUT_SECONDS": "20",
        "A3_STATE_HTTP_TIMEOUT_SECONDS": "30",
    }
    env.update(server_env)
    env.update(overrides)
    return env


class Daemon:
    """``python -m a3_state sync`` as a child process, with its log in a file."""

    def __init__(self, case: unittest.TestCase, env: Mapping[str, str]) -> None:
        self.runtime = Path(env["A3_STATE_RUNTIME_DIR"])
        self.log_path = Path(str(self.runtime) + ".log")
        self._out: IO[bytes] = open(self.log_path, "ab")  # noqa: SIM115 - closed in close()
        self.process = subprocess.Popen(
            [sys.executable, "-m", "a3_state", "sync"],
            env=dict(env),
            stdin=subprocess.DEVNULL,
            stdout=self._out,
            stderr=subprocess.STDOUT,
            cwd=str(self.runtime.parent),
        )
        case.addCleanup(self.close)

    @property
    def pid(self) -> int:
        return self.process.pid

    @property
    def user_agent(self) -> str:
        return f"a3-state/sync/{self.process.pid}"

    def wait_ready(self, timeout: float = PROCESS_WAIT) -> bool:
        """True once the marker service of this process answers."""
        client = MarkerClient(self.runtime, timeout=2.0)

        def answers() -> bool:
            status = client.status()
            return status is not None and status.get("pid") == self.process.pid

        return fakes.wait_until(answers, timeout, 0.02)

    def signal(self, number: int) -> None:
        self.process.send_signal(number)

    def wait(self, timeout: float = PROCESS_WAIT) -> int:
        return self.process.wait(timeout=timeout)

    def kill(self) -> None:
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait(timeout=PROCESS_WAIT)

    def close(self) -> None:
        try:
            self.kill()
        finally:
            self._out.close()

    def text(self) -> str:
        return self.log_path.read_text(encoding="utf-8", errors="replace")

    def records(self) -> list[dict[str, object]]:
        return json_lines(self.text())


# --- the rules, in-process ----------------------------------------------------------------


class RulesCase(unittest.TestCase):
    ENV: dict[str, str] = {
        "A3_STATE_POLL_SECONDS": "2",
        "A3_STATE_MIN_INTERVAL_SECONDS": "15",
        "A3_STATE_MAX_INTERVAL_SECONDS": "120",
        "A3_STATE_KEEP_SNAPSHOTS": "3",
    }

    def setUp(self) -> None:
        self.root = short_dir(self)
        self.home = fakes.make_home(self.root)
        self.runtime = self.root / "rt"
        self.extra = self.root / "extra" / "node.state"
        env = dict(self.ENV)
        env["A3_STATE_EXTRA_FILES"] = f"node={self.extra}"
        self.settings = fakes.make_settings(self.home, self.runtime, env)
        self.assertEqual(self.settings.problems, ())
        self.bucket = fakes.MemoryBucket()
        self.clock = fakes.ManualClock()
        self.log = io.StringIO()
        self.daemon = self.make_daemon()

    def make_daemon(self, bucket: Bucket | None = None, *, none: bool = False) -> SyncDaemon:
        chosen: Bucket | None = None if none else (bucket if bucket is not None else self.bucket)
        return SyncDaemon(self.settings, chosen, JsonLogger(self.log), self.clock)

    def manifests(self) -> list[str]:
        return manifest_ids(self.bucket.names())

    def newest(self) -> Manifest:
        manifest = latest_manifest(self.bucket, P)
        assert manifest is not None
        return manifest

    def first_snapshot(self) -> None:
        result = self.daemon.poll_once()
        assert result is not None
        self.assertTrue(result.ok, result.error)
        self.assertEqual(len(self.manifests()), 1)

    def records(self) -> list[dict[str, object]]:
        return json_lines(self.log.getvalue())


class SyncRulesTests(RulesCase):
    def test_no_change_means_no_upload(self) -> None:
        self.first_snapshot()
        self.bucket.clear_logs()
        for _ in range(6):
            self.clock.advance(400)
            self.assertIsNone(self.daemon.poll_once())
        self.assertEqual(self.bucket.writes(), [])
        self.assertEqual(self.bucket.calls(), [], "an idle poll must not even read the bucket")
        self.assertEqual(len(self.manifests()), 1)
        self.assertFalse(self.daemon.status()["pending"])

    def test_the_first_snapshot_holds_the_whole_set_and_nothing_excluded(self) -> None:
        self.first_snapshot()
        paths = {entry.path for entry in self.newest().files}
        self.assertEqual(paths, set(fakes.INCLUDED_FILES))

    def test_a_memory_change_is_copied_after_the_minimum_interval(self) -> None:
        self.first_snapshot()
        replace_text(self.home / MEMORY, "A new fact, told on telegram.")
        self.clock.advance(5)
        self.assertIsNone(self.daemon.poll_once())
        self.assertTrue(self.daemon.status()["pending"])
        self.clock.advance(9.9)
        self.assertIsNone(self.daemon.poll_once(), "14.9 s after the last attempt is too early")
        self.clock.advance(0.2)
        result = self.daemon.poll_once()
        assert result is not None
        self.assertTrue(result.ok)
        self.assertEqual(result.uploaded_blobs, 1, "changed files only")
        entry = self.newest().entry(MEMORY)
        assert entry is not None
        self.assertEqual(entry.sha256, sha256_hex(b"A new fact, told on telegram."))
        self.assertEqual(len(self.manifests()), 2)
        triggers = [item["trigger"] for item in events(self.records(), "sync", "snapshot_due")]
        self.assertEqual(triggers, ["change", "change"])

    def test_a_cron_store_change_is_seen_without_any_hook(self) -> None:
        self.first_snapshot()
        replace_text(self.home / "cron/jobs.json", json.dumps({"jobs": []}))
        self.clock.advance(15)
        result = self.daemon.poll_once()
        assert result is not None
        self.assertTrue(result.ok)
        self.assertEqual(result.uploaded_blobs, 1)

    def test_a_removed_file_is_a_change(self) -> None:
        self.first_snapshot()
        os.unlink(self.home / "channel_directory.json")
        self.clock.advance(15)
        result = self.daemon.poll_once()
        assert result is not None
        self.assertTrue(result.ok)
        self.assertIsNone(self.newest().entry("channel_directory.json"))

    def test_an_auth_change_is_copied_at_once(self) -> None:
        self.first_snapshot()
        new_auth = json.dumps({"fake_provider": {"value": fakes.AUTH_SENTINEL + "-2"}})
        replace_text(self.home / "auth.json", new_auth)
        result = self.daemon.poll_once()  # the clock did not move at all
        assert result is not None
        self.assertTrue(result.ok)
        entry = self.newest().entry("auth.json")
        assert entry is not None
        self.assertEqual(entry.sha256, sha256_hex(new_auth.encode("utf-8")))
        due = events(self.records(), "sync", "snapshot_due")[-1]
        self.assertEqual((due["trigger"], due["immediate"]), ("immediate", True))
        self.assertNotIn(fakes.AUTH_SENTINEL, self.log.getvalue())

    def test_an_extra_file_change_is_copied_at_once(self) -> None:
        self.first_snapshot()
        replace_text(self.extra, "node state 1")
        first = self.daemon.poll_once()
        assert first is not None
        self.assertTrue(first.ok)
        replace_text(self.extra, "node state 2, longer")
        second = self.daemon.poll_once()
        assert second is not None
        entry = self.newest().entry("extra/node")
        assert entry is not None
        self.assertEqual(entry.sha256, sha256_hex(b"node state 2, longer"))

    def test_bucket_down_the_change_stays_queued_and_is_copied_after_recovery(self) -> None:
        self.first_snapshot()
        self.bucket.unavailable = True
        replace_text(self.home / MEMORY, "Told while the bucket was away.")
        self.clock.advance(15)
        failed = self.daemon.poll_once()
        assert failed is not None
        self.assertFalse(failed.ok)
        self.assertEqual(failed.error, "bucket_unavailable")
        status = self.daemon.status()
        self.assertEqual((status["pending"], status["queued"]), (True, 1))

        calls = len(self.bucket.calls())
        for _ in range(5):
            self.assertIsNone(self.daemon.poll_once(), "no retry before the wait has passed")
        self.assertEqual(len(self.bucket.calls()), calls)

        self.clock.advance(15)  # first retry after the minimum interval
        retry = self.daemon.poll_once()
        assert retry is not None
        self.assertFalse(retry.ok)
        self.assertEqual(self.daemon.retry_wait(), 30.0)
        self.clock.advance(15)
        self.assertIsNone(self.daemon.poll_once(), "the wait grows after repeated failures")
        self.clock.advance(15)
        third = self.daemon.poll_once()
        assert third is not None
        self.assertFalse(third.ok)
        for _ in range(8):
            self.clock.advance(120)
            again = self.daemon.poll_once()
            assert again is not None
            self.assertFalse(again.ok)
        self.assertEqual(self.daemon.retry_wait(), 120.0, "never longer than the maximum interval")
        self.assertEqual(len(self.manifests()), 1)

        self.bucket.unavailable = False
        self.clock.advance(119)
        self.assertIsNone(self.daemon.poll_once())
        self.clock.advance(1)
        recovered = self.daemon.poll_once()
        assert recovered is not None
        self.assertTrue(recovered.ok)
        entry = self.newest().entry(MEMORY)
        assert entry is not None
        self.assertEqual(entry.sha256, sha256_hex(b"Told while the bucket was away."))
        status = self.daemon.status()
        self.assertEqual((status["pending"], status["queued"]), (False, 0))
        self.assertEqual(self.daemon.retry_wait(), 15.0)
        queued = events(self.records(), "sync", "snapshot_queued")
        self.assertEqual(len(queued), 11)
        self.assertEqual(queued[0]["error"], "bucket_unavailable")
        retries = [item["trigger"] for item in events(self.records(), "sync", "snapshot_due")]
        self.assertEqual(retries.count("retry"), 11)

    def test_an_immediate_change_is_not_retried_every_poll_while_the_bucket_is_down(self) -> None:
        self.first_snapshot()
        self.bucket.unavailable = True
        replace_text(self.home / "auth.json", json.dumps({"fake_provider": {"value": "x"}}))
        failed = self.daemon.poll_once()
        assert failed is not None
        self.assertFalse(failed.ok)
        calls = len(self.bucket.calls())
        for _ in range(10):
            self.assertIsNone(self.daemon.poll_once())
        self.assertEqual(len(self.bucket.calls()), calls)
        self.bucket.unavailable = False
        self.clock.advance(15)
        recovered = self.daemon.poll_once()
        assert recovered is not None
        self.assertTrue(recovered.ok)

    def test_a_snapshot_cut_off_in_the_middle_is_retried_and_stays_invisible(self) -> None:
        self.first_snapshot()
        before = self.newest().snapshot_id
        replace_text(self.home / MEMORY, "Second version.")
        self.bucket.fail_when(lambda op, name: op == "put" and name.endswith("/manifest.json"))
        self.clock.advance(15)
        failed = self.daemon.poll_once()
        assert failed is not None
        self.assertFalse(failed.ok)
        self.assertEqual(self.newest().snapshot_id, before, "no manifest, so not visible")
        self.bucket.fail_when(None)
        self.clock.advance(15)
        retried = self.daemon.poll_once()
        assert retried is not None
        self.assertTrue(retried.ok)
        self.assertGreater(self.newest().snapshot_id, before)

    def test_retention_keeps_n_snapshots_and_never_deletes_markers(self) -> None:
        store = MarkerStore(self.bucket, P, self.clock, "boot-markers")
        self.assertEqual(store.claim("a3-briefing", "2026-11-17T08-00").status, "created")
        self.assertTrue(store.confirm("a3-briefing", "2026-11-17T08-00"))
        self.assertEqual(store.claim("a3-watcher", "ev-0123").status, "created")
        markers = self.bucket.names(f"{P}/markers/")
        self.assertEqual(len(markers), 3)

        self.first_snapshot()
        for number in range(6):
            replace_text(self.home / MEMORY, f"Version {number} of the memory file.")
            self.clock.advance(20)
            result = self.daemon.poll_once()
            assert result is not None
            self.assertTrue(result.ok)
        self.assertEqual(len(self.manifests()), 3, "A3_STATE_KEEP_SNAPSHOTS=3")
        self.assertEqual(self.bucket.names(f"{P}/markers/"), markers)
        deleted = [name for op, name in self.bucket.writes() if op == "delete"]
        self.assertTrue(deleted, "older snapshots were deleted")
        self.assertEqual([name for name in deleted if "/markers/" in name], [])
        # Every blob that is left is used by a kept snapshot, and every kept one is whole.
        wanted: set[str] = set()
        for snapshot_id in self.manifests():
            manifest = load_manifest(self.bucket, P, snapshot_id)
            assert manifest is not None
            wanted |= {blob_key(P, digest) for digest in manifest.digests()}
        self.assertEqual(set(self.bucket.names(f"{P}/blobs/")), wanted)
        prunes = events(self.records(), "sync", "prune")
        self.assertEqual(len(prunes), 7)
        self.assertEqual(prunes[-1]["kept_snapshots"], 3)

    def test_a_failing_prune_does_not_fail_the_snapshot(self) -> None:
        self.first_snapshot()
        replace_text(self.home / MEMORY, "Another version.")
        self.clock.advance(15)
        with mock.patch("a3_state.sync.prune", side_effect=RuntimeError("prune failed")):
            result = self.daemon.poll_once()
        assert result is not None
        self.assertTrue(result.ok)
        self.assertEqual(len(self.manifests()), 2)
        self.assertIsNone(self.daemon.poll_once())

    def test_an_empty_home_is_never_snapshotted(self) -> None:
        empty = self.root / "empty-home"
        empty.mkdir()
        settings = fakes.make_settings(empty, self.runtime, self.ENV)
        daemon = SyncDaemon(settings, self.bucket, JsonLogger(self.log), self.clock)
        for _ in range(3):
            self.clock.advance(400)
            self.assertIsNone(daemon.poll_once(force=True))
        self.assertEqual(self.bucket.calls(), [])
        missing = fakes.make_settings(self.root / "no-such-home", self.runtime, self.ENV)
        self.assertIsNone(SyncDaemon(missing, self.bucket, None, self.clock).poll_once(force=True))
        self.assertFalse((self.root / "no-such-home").exists())

    def test_the_daemon_never_writes_into_the_home(self) -> None:
        before = fakes.tree_digest(self.home)
        names_before = set(fakes.tree_digest(self.home, ignore_sqlite_sidecars=False))
        self.first_snapshot()
        for _ in range(3):
            self.clock.advance(400)
            self.daemon.poll_once()
            self.daemon.poll_once(force=True)
        self.assertEqual(fakes.tree_digest(self.home), before)
        added = set(fakes.tree_digest(self.home, ignore_sqlite_sidecars=False)) - names_before
        # SQLite itself may leave the sidecars of the one WAL-mode database behind.
        self.assertLessEqual(added, {"state.db-wal", "state.db-shm"})
        self.assertFalse(policy.is_immediate(MEMORY))
        self.assertTrue(self.runtime.is_dir(), "the spool is in the runtime directory")
        self.assertEqual(list((self.runtime / "spool").iterdir()), [])

    def test_no_bucket_configured_degrades_and_keeps_polling(self) -> None:
        daemon = self.make_daemon(none=True)
        result = daemon.poll_once()
        assert result is not None
        self.assertFalse(result.ok)
        self.assertEqual(result.error, "no_bucket")
        self.assertIsNone(daemon.poll_once())
        self.clock.advance(15)
        again = daemon.poll_once()
        assert again is not None
        self.assertEqual(again.error, "no_bucket")
        self.assertEqual(daemon.status()["bucket_configured"], False)

    def test_a_restarted_daemon_uploads_only_what_changed(self) -> None:
        self.first_snapshot()
        replace_text(self.home / MEMORY, "Changed between two daemon lives.")
        second = self.make_daemon()
        result = second.poll_once()
        assert result is not None
        self.assertTrue(result.ok)
        self.assertEqual(result.uploaded_blobs, 1)
        self.assertGreater(result.reused_blobs + result.carried_forward, 0)
        self.assertNotEqual(second.boot_id, self.daemon.boot_id)

    def test_force_skips_the_wait_but_not_the_no_change_rule(self) -> None:
        self.first_snapshot()
        self.assertIsNone(self.daemon.poll_once(force=True))
        replace_text(self.home / MEMORY, "Forced.")
        forced = self.daemon.poll_once(force=True, trigger="request")
        assert forced is not None
        self.assertTrue(forced.ok)
        self.assertEqual(events(self.records(), "sync", "snapshot_due")[-1]["trigger"], "request")

    def test_a_clock_that_went_back_does_not_block_snapshots(self) -> None:
        self.first_snapshot()
        replace_text(self.home / MEMORY, "After the clock went back.")
        self.clock.advance(-3600)
        result = self.daemon.poll_once()
        assert result is not None
        self.assertTrue(result.ok)
        self.assertEqual(self.manifests(), sorted(self.manifests()))
        self.assertEqual(len(self.manifests()), 2)

    def test_an_internal_error_is_logged_and_the_next_poll_works(self) -> None:
        with mock.patch("a3_state.sync.policy.plan_files", side_effect=RuntimeError("boom")):
            self.assertIsNone(self.daemon.poll_once())
        failed = events(self.records(), "sync", "poll")
        self.assertEqual((failed[0]["ok"], failed[0]["error_type"]), (False, "RuntimeError"))
        self.first_snapshot()

    def test_changed_paths(self) -> None:
        self.assertEqual(changed_paths({"a": (1, 1), "b": (2, 2)}, None), ["a", "b"])
        self.assertEqual(
            changed_paths(
                {"a": (1, 1), "b": (2, 3), "d": (1, 1)}, {"a": (1, 1), "b": (2, 2), "c": (0, 0)}
            ),
            ["b", "c", "d"],
        )

    def test_the_fingerprint_ignores_an_empty_wal_and_sees_a_written_one(self) -> None:
        before = self.daemon.fingerprint()
        self.assertEqual(set(before), set(fakes.INCLUDED_FILES))
        (self.home / "state.db-wal").write_bytes(b"")
        self.assertEqual(self.daemon.fingerprint(), before)
        (self.home / "state.db-wal").write_bytes(b"frames")
        self.assertIn("state.db-wal", changed_paths(self.daemon.fingerprint(), before))
        (self.home / "memories/MEMORY.md.lock").write_bytes(b"x")
        (self.home / "logs/gateway.log").write_bytes(b"more log lines")
        self.assertNotIn("logs/gateway.log", self.daemon.fingerprint())
        self.assertNotIn("memories/MEMORY.md.lock", self.daemon.fingerprint())


# --- the run loop in a thread, against the fake server --------------------------------------


class RunCase(unittest.TestCase):
    ENV: dict[str, str] = {
        "A3_STATE_POLL_SECONDS": "0.02",
        "A3_STATE_MIN_INTERVAL_SECONDS": "3600",
        "A3_STATE_MAX_INTERVAL_SECONDS": "3600",
        "A3_STATE_SHUTDOWN_TIMEOUT_SECONDS": "20",
    }

    def setUp(self) -> None:
        self.server = fakes.FakeGcsServer().start()
        self.addCleanup(self.server.stop)
        self.root = short_dir(self)
        self.home = fakes.make_home(self.root)
        self.runtime = self.root / "rt"
        self.log = io.StringIO()
        self.stop = threading.Event()
        self.codes: list[int] = []
        self.thread: threading.Thread | None = None

    def env(self, **overrides: str) -> dict[str, str]:
        values = dict(self.ENV)
        values.update(self.server.env())
        values.update(overrides)
        return values

    def start(self, **overrides: str) -> SyncDaemon:
        self.settings = fakes.make_settings(self.home, self.runtime, self.env(**overrides))
        self.assertEqual(self.settings.problems, ())
        daemon = SyncDaemon(self.settings, fast_bucket(self.settings), JsonLogger(self.log))
        thread = threading.Thread(target=lambda: self.codes.append(daemon.run(self.stop)))
        thread.daemon = True
        thread.start()
        self.thread = thread
        self.addCleanup(self.finish)
        return daemon

    def finish(self, timeout: float = 30.0) -> None:
        self.stop.set()
        if self.thread is not None:
            self.thread.join(timeout=timeout)
            self.assertFalse(self.thread.is_alive(), "the daemon did not stop")

    def manifests(self) -> list[str]:
        return manifest_ids(self.server.object_names())

    def wait_manifests(self, count: int, timeout: float = 20.0) -> None:
        reached = fakes.wait_until(lambda: len(self.manifests()) >= count, timeout)
        self.assertTrue(
            reached, f"{len(self.manifests())} of {count} snapshots; log: {self.log.getvalue()}"
        )

    def records(self) -> list[dict[str, object]]:
        return json_lines(self.log.getvalue())


class SyncRunTests(RunCase):
    def test_stop_takes_a_final_snapshot_and_run_returns_zero(self) -> None:
        self.start()
        self.wait_manifests(1)
        replace_text(self.home / MEMORY, "Saved just before the stop.")
        digest = fakes.tree_digest(self.home)
        self.finish()
        self.assertEqual(self.codes, [0])
        self.assertEqual(len(self.manifests()), 2, "the debounced change went out at shutdown")
        newest = self.manifests()[-1]
        manifest = json.loads(self.server.get_object(f"{P}/snapshots/{newest}/manifest.json"))
        by_path = {item["path"]: item["sha256"] for item in manifest["files"]}
        self.assertEqual(by_path[MEMORY], sha256_hex(b"Saved just before the stop."))
        self.assertEqual(fakes.tree_digest(self.home), digest, "nothing written into the home")

        shutdown = [item for item in self.records() if item["kind"] == "shutdown"]
        self.assertEqual(
            [item["event"] for item in shutdown], ["stop_received", "final_snapshot", "exit"]
        )
        self.assertEqual(shutdown[1]["outcome"], "complete")
        self.assertEqual(shutdown[1]["snapshot_id"], newest)
        self.assertEqual(shutdown[2]["exit_code"], 0)
        self.assertFalse(os.path.lexists(self.settings.socket_path))

    def test_stop_without_a_change_uploads_nothing(self) -> None:
        self.start()
        self.wait_manifests(1)
        self.assertTrue(fakes.wait_until(lambda: len(events(self.records(), "sync", "prune")) >= 1))
        self.server.clear_requests()
        self.finish()
        self.assertEqual(self.codes, [0])
        self.assertEqual(self.server.write_requests(), [])
        final = events(self.records(), "shutdown", "final_snapshot")
        self.assertEqual(final[0]["outcome"], "unchanged")

    def test_every_write_request_carries_the_sync_role(self) -> None:
        self.start(A3_STATE_MIN_INTERVAL_SECONDS="0.05", A3_STATE_KEEP_SNAPSHOTS="2")
        self.wait_manifests(1)
        client = MarkerClient(self.runtime, timeout=10.0)
        self.assertEqual(client.claim("a3-recap", "2026-11-17T18-00").decision, "deliver")
        self.assertTrue(client.confirm("a3-recap", "2026-11-17T18-00").ok)
        seen = set(self.manifests())
        for number in range(3):
            replace_text(self.home / MEMORY, f"Round {number} of the single writer check.")
            known = frozenset(seen)

            def grew(known: frozenset[str] = known) -> bool:
                return bool(set(self.manifests()) - known)

            self.assertTrue(fakes.wait_until(grew, 20.0), self.log.getvalue())
            seen |= set(self.manifests())
        self.finish()
        writes = self.server.write_requests()
        self.assertGreater(len(writes), 10)
        self.assertEqual({item.user_agent for item in writes}, {make_user_agent("sync")})
        self.assertTrue(any(item.method == "DELETE" for item in writes), "retention ran")
        self.assertEqual(len(self.manifests()), 2)
        self.assertEqual(
            self.server.object_names(f"{P}/markers/"),
            (
                f"{P}/markers/a3-recap/2026-11-17T18-00.claim",
                f"{P}/markers/a3-recap/2026-11-17T18-00.done",
            ),
        )
        self.assertNotIn(fakes.TOKEN_SENTINEL, self.log.getvalue())
        self.assertNotIn(fakes.AUTH_SENTINEL, self.log.getvalue())

    def test_snapshot_now_through_the_socket_and_the_command(self) -> None:
        self.start()
        self.wait_manifests(1)
        client = MarkerClient(self.runtime, timeout=10.0)
        self.assertTrue(fakes.wait_until(lambda: client.status() is not None))
        first_id = self.manifests()[0]
        unchanged = client.snapshot_now(20.0)
        self.assertEqual((unchanged["status"], unchanged["snapshot_id"]), ("unchanged", first_id))

        replace_text(self.home / MEMORY, "Copy me now, although the interval is an hour.")
        reply = client.snapshot_now(20.0)
        self.assertEqual(reply["status"], "complete")
        self.assertEqual(self.manifests(), [first_id, reply["snapshot_id"]])

        env = {"HERMES_HOME": str(self.home), "A3_STATE_RUNTIME_DIR": str(self.runtime)}
        env.update(self.env())
        replace_text(self.home / MEMORY, "And once more through the command.")
        self.server.clear_requests()
        out = io.StringIO()
        self.assertEqual(main(["snapshot"], env=env, stdout=out), 0)
        line = json_lines(out.getvalue())[0]
        self.assertEqual((line["status"], line["degraded"]), ("complete", False))
        self.assertEqual(len(self.manifests()), 3)
        self.assertEqual(
            {item.user_agent for item in self.server.write_requests()},
            {make_user_agent("sync")},
            "the command asked the daemon; it did not write itself",
        )
        status = client.status()
        assert status is not None
        self.assertEqual((status["snapshots"], status["pending"]), (3, False))

    def test_the_snapshot_command_without_a_daemon_reports_degraded_and_writes_nothing(
        self,
    ) -> None:
        env = {"HERMES_HOME": str(self.home), "A3_STATE_RUNTIME_DIR": str(self.runtime)}
        env.update(self.env())
        out = io.StringIO()
        self.assertEqual(main(["snapshot", "--timeout", "1"], env=env, stdout=out), 0)
        line = json_lines(out.getvalue())[0]
        self.assertEqual((line["status"], line["degraded"]), ("degraded", True))
        self.assertEqual(self.server.requests(), [])

    def test_bucket_down_the_loop_survives_and_copies_after_recovery(self) -> None:
        self.server.set_unavailable(True)
        daemon = self.start(
            A3_STATE_MIN_INTERVAL_SECONDS="0.05", A3_STATE_MAX_INTERVAL_SECONDS="0.2"
        )
        queued = fakes.wait_until(
            lambda: len(events(self.records(), "sync", "snapshot_queued")) >= 3, 20.0
        )
        self.assertTrue(queued, self.log.getvalue())
        assert self.thread is not None
        self.assertTrue(self.thread.is_alive())
        self.assertEqual(self.manifests(), [])
        self.assertTrue(daemon.status()["pending"])
        # A marker request during the outage is answered "degraded", not refused.
        claim = MarkerClient(self.runtime, timeout=10.0).claim("a3-watcher", "ev-outage")
        self.assertEqual((claim.status, claim.decision), ("degraded", "deliver_degraded"))

        self.server.set_unavailable(False)
        self.wait_manifests(1)
        self.assertTrue(fakes.wait_until(lambda: not daemon.status()["pending"], 10.0))
        self.finish()
        self.assertEqual(self.codes, [0])
        failed = [item for item in events(self.records(), "snapshot", "snapshot") if not item["ok"]]
        self.assertGreaterEqual(len(failed), 3)
        self.assertEqual({item["error"] for item in failed}, {"bucket_unavailable"})

    def test_no_bucket_configured_the_daemon_runs_and_stops_cleanly(self) -> None:
        settings = fakes.make_settings(self.home, self.runtime, self.ENV, bucket="")
        self.assertFalse(settings.bucket_configured)
        daemon = SyncDaemon(settings, None, JsonLogger(self.log))
        thread = threading.Thread(target=lambda: self.codes.append(daemon.run(self.stop)))
        thread.daemon = True
        thread.start()
        self.thread = thread
        self.addCleanup(self.finish)
        client = MarkerClient(self.runtime, timeout=10.0)
        self.assertTrue(fakes.wait_until(lambda: client.status() is not None))
        claim = client.claim("a3-briefing", "2026-11-17T08-00")
        self.assertEqual((claim.status, claim.decision), ("degraded", "deliver_degraded"))
        self.assertEqual(client.claim("a3-briefing", "2026-11-17T08-00").decision, "skip")
        self.finish()
        self.assertEqual(self.codes, [0])
        self.assertEqual(self.server.requests(), [])
        final = events(self.records(), "shutdown", "final_snapshot")
        self.assertEqual(final[0]["outcome"], "failed")

    def test_a_runtime_directory_inside_the_home_gets_no_socket(self) -> None:
        inside = self.home / "rt-inside"
        settings = fakes.make_settings(self.home, self.runtime, self.env())
        settings = dataclasses.replace(settings, runtime_dir=inside)
        before = fakes.tree_digest(self.home, ignore_sqlite_sidecars=False)
        daemon = SyncDaemon(settings, fast_bucket(settings), JsonLogger(self.log))
        thread = threading.Thread(target=lambda: self.codes.append(daemon.run(self.stop)))
        thread.daemon = True
        thread.start()
        self.thread = thread
        self.addCleanup(self.finish)
        self.wait_manifests(1)
        self.finish()
        self.assertEqual(self.codes, [0])
        self.assertFalse(inside.exists())
        after = fakes.tree_digest(self.home, ignore_sqlite_sidecars=False)
        self.assertEqual(set(after) - set(before), set(), "nothing was created in the home")
        started = events(self.records(), "sync", "service_start")
        self.assertEqual(started[0]["error"], "runtime_dir_inside_home")


# --- the daemon as a process: signals -------------------------------------------------------


class SyncProcessTests(unittest.TestCase):
    def setUp(self) -> None:
        self.server = fakes.FakeGcsServer().start()
        self.addCleanup(self.server.stop)
        self.root = short_dir(self)
        self.home = fakes.make_home(self.root)
        self.runtime = self.root / "rt"

    def spawn(self, **overrides: str) -> Daemon:
        env = child_env(self.home, self.runtime, self.server.env(), **overrides)
        return Daemon(self, env)

    def manifests(self) -> list[str]:
        return manifest_ids(self.server.object_names())

    def wait_manifests(self, daemon: Daemon, count: int, timeout: float = PROCESS_WAIT) -> None:
        reached = fakes.wait_until(lambda: len(self.manifests()) >= count, timeout, 0.02)
        self.assertTrue(
            reached, f"{len(self.manifests())} of {count} snapshots; log: {daemon.text()}"
        )

    def memory_in(self, snapshot_id: str) -> str:
        manifest = json.loads(self.server.get_object(f"{P}/snapshots/{snapshot_id}/manifest.json"))
        by_path = {item["path"]: item["sha256"] for item in manifest["files"]}
        return str(by_path[MEMORY])

    def check_stop_signal(self, number: int, name: str) -> None:
        daemon = self.spawn(
            A3_STATE_MIN_INTERVAL_SECONDS="3600", A3_STATE_MAX_INTERVAL_SECONDS="3600"
        )
        self.wait_manifests(daemon, 1)
        self.assertTrue(daemon.wait_ready())
        text = f"Told just before {name}."
        replace_text(self.home / MEMORY, text)
        digest = fakes.tree_digest(self.home)
        started = time.monotonic()
        daemon.signal(number)
        self.assertEqual(daemon.wait(), 0, daemon.text())
        self.assertLess(time.monotonic() - started, 20.0)

        self.assertEqual(len(self.manifests()), 2, daemon.text())
        self.assertEqual(self.memory_in(self.manifests()[-1]), sha256_hex(text.encode("utf-8")))
        records = daemon.records()
        shutdown = [item for item in records if item["kind"] == "shutdown"]
        self.assertEqual(
            [item["event"] for item in shutdown], ["stop_received", "final_snapshot", "exit"]
        )
        self.assertEqual(shutdown[0]["signal"], name)
        self.assertEqual(shutdown[1]["outcome"], "complete")
        self.assertEqual(shutdown[2]["exit_code"], 0)
        writes = self.server.write_requests()
        self.assertTrue(writes)
        self.assertEqual({item.user_agent for item in writes}, {daemon.user_agent})
        self.assertEqual(fakes.tree_digest(self.home), digest, "nothing written into the home")
        self.assertFalse(os.path.lexists(self.runtime / "a3-state.sock"))
        self.assertNotIn(fakes.TOKEN_SENTINEL, daemon.text())
        self.assertNotIn(fakes.AUTH_SENTINEL, daemon.text())

    def test_sigterm_takes_a_final_snapshot_and_exits_zero(self) -> None:
        self.check_stop_signal(signal.SIGTERM, "SIGTERM")

    def test_sigint_takes_a_final_snapshot_and_exits_zero(self) -> None:
        self.check_stop_signal(signal.SIGINT, "SIGINT")

    def test_sigterm_with_a_hanging_bucket_exits_within_the_shutdown_timeout(self) -> None:
        daemon = self.spawn(
            A3_STATE_MIN_INTERVAL_SECONDS="3600",
            A3_STATE_MAX_INTERVAL_SECONDS="3600",
            A3_STATE_SHUTDOWN_TIMEOUT_SECONDS="2",
        )
        self.wait_manifests(daemon, 1)
        self.assertTrue(daemon.wait_ready())
        replace_text(self.home / MEMORY, "This one cannot be copied in time.")
        hold = self.server.hold_next_upload(drop=True)
        self.addCleanup(hold.release.set)
        started = time.monotonic()
        daemon.signal(signal.SIGTERM)
        self.assertTrue(hold.reached.wait(10.0), "the final snapshot did not start")
        self.assertEqual(daemon.wait(15.0), 0, daemon.text())
        elapsed = time.monotonic() - started
        self.assertGreaterEqual(elapsed, 1.9)
        self.assertLess(elapsed, 2.0 + 4.0, "exit is bounded by the shutdown timeout")
        hold.release.set()

        shutdown = [item for item in daemon.records() if item["kind"] == "shutdown"]
        self.assertEqual(
            [item["event"] for item in shutdown], ["stop_received", "final_snapshot", "exit"]
        )
        self.assertEqual(shutdown[1]["outcome"], "timeout")
        self.assertEqual(shutdown[1]["timeout_seconds"], 2.0)
        self.assertEqual(shutdown[2]["exit_code"], 0)
        self.assertEqual(len(self.manifests()), 1, "the cut-off snapshot has no manifest")

    def test_sigterm_while_a_snapshot_hangs_exits_within_the_shutdown_timeout(self) -> None:
        daemon = self.spawn(A3_STATE_SHUTDOWN_TIMEOUT_SECONDS="1")
        self.wait_manifests(daemon, 1)
        hold = self.server.hold_next_upload(drop=True)
        self.addCleanup(hold.release.set)
        replace_text(self.home / MEMORY, "A snapshot of this is in flight at the signal.")
        self.assertTrue(hold.reached.wait(15.0), daemon.text())
        started = time.monotonic()
        daemon.signal(signal.SIGTERM)
        self.assertEqual(daemon.wait(15.0), 0, daemon.text())
        self.assertLess(time.monotonic() - started, 1.0 + 4.0)
        final = events(daemon.records(), "shutdown", "final_snapshot")
        self.assertEqual((final[0]["outcome"], final[0]["timeout_seconds"]), ("timeout", 1.0))
        self.assertEqual(len(self.manifests()), 1)

    def test_an_auth_change_reaches_the_bucket_within_ten_seconds(self) -> None:
        daemon = self.spawn(
            A3_STATE_POLL_SECONDS="2",
            A3_STATE_MIN_INTERVAL_SECONDS="3600",
            A3_STATE_MAX_INTERVAL_SECONDS="3600",
        )
        self.wait_manifests(daemon, 1)
        new_auth = json.dumps({"fake_provider": {"value": fakes.AUTH_SENTINEL + "-rotated"}})
        started = time.monotonic()
        replace_text(self.home / "auth.json", new_auth)
        wanted = f"{P}/blobs/{sha256_hex(new_auth.encode('utf-8'))}"

        def copied() -> bool:
            return len(self.manifests()) >= 2 and self.server.has_object(wanted)

        self.assertTrue(fakes.wait_until(copied, 10.0, 0.02), daemon.text())
        self.assertLess(time.monotonic() - started, 10.0)
        daemon.signal(signal.SIGTERM)
        self.assertEqual(daemon.wait(), 0)
        self.assertNotIn(fakes.AUTH_SENTINEL, daemon.text())

    def test_the_daemon_starts_and_stops_with_the_bucket_unreachable(self) -> None:
        self.server.stop()  # nothing listens on the port any more
        daemon = self.spawn(A3_STATE_HTTP_TIMEOUT_SECONDS="1")
        self.assertTrue(daemon.wait_ready(), daemon.text())
        claim = MarkerClient(self.runtime, timeout=20.0).claim("a3-briefing", "2026-11-17T08-00")
        self.assertEqual(claim.decision, "deliver_degraded")
        self.assertIsNone(daemon.process.poll(), "the daemon must keep running")
        daemon.signal(signal.SIGTERM)
        self.assertEqual(daemon.wait(), 0, daemon.text())
        records = daemon.records()
        self.assertEqual(events(records, "shutdown", "exit")[0]["exit_code"], 0)


if __name__ == "__main__":
    unittest.main()
