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
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from collections.abc import Callable, Mapping
from functools import partial
from pathlib import Path
from typing import IO
from unittest import mock

from a3_state import policy, snapshot
from a3_state.__main__ import main
from a3_state.bucket import Bucket, GcsBucket, MetadataTokenProvider, make_user_agent
from a3_state.config import Settings
from a3_state.logs import JsonLogger
from a3_state.markers import MarkerStore
from a3_state.restore import (
    OUTCOME_NONE,
    OUTCOME_RESTORED,
    RestoreRecord,
    RestoreReport,
    load_restore_record,
    restore_latest,
    write_restore_record,
)
from a3_state.retention import DEFAULT_GRACE_SECONDS
from a3_state.seed import seed_profile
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
        # A test of an outage must not sit out the default restore wait.
        "A3_STATE_RESTORE_WAIT_SECONDS": "0",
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
        self.clock = fakes.ManualClock()
        # The bucket shares the manual clock, so the age of an object is what the test says.
        self.bucket = fakes.MemoryBucket(self.clock)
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
        # A blob that nothing uses any more is deleted once it is older than the grace
        # period (retention.DEFAULT_GRACE_SECONDS), not while it is young.
        self.assertLess(wanted, set(self.bucket.names(f"{P}/blobs/")))
        prunes = events(self.records(), "sync", "prune")
        self.assertEqual(len(prunes), 7)
        self.assertEqual(prunes[-1]["kept_snapshots"], 3)
        self.assertEqual([item["deleted_blobs"] for item in prunes], [0] * 7)
        self.clock.advance(DEFAULT_GRACE_SECONDS + 1)
        replace_text(self.home / MEMORY, "The version written an hour later.")
        late = self.daemon.poll_once()
        assert late is not None
        self.assertTrue(late.ok)
        wanted = set()
        for snapshot_id in self.manifests():
            manifest = load_manifest(self.bucket, P, snapshot_id)
            assert manifest is not None
            wanted |= {blob_key(P, digest) for digest in manifest.digests()}
        self.assertEqual(set(self.bucket.names(f"{P}/blobs/")), wanted)
        self.assertEqual(events(self.records(), "sync", "prune")[-1]["deleted_blobs"], 5)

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
        state_before = fakes.home_state(self.home)
        self.assertFalse(set(fakes.WAL_READER_SIDECARS) & set(state_before))
        self.first_snapshot()
        for _ in range(3):
            self.clock.advance(400)
            self.daemon.poll_once()
            self.daemon.poll_once(force=True)
        self.assertEqual(fakes.tree_digest(self.home), before)
        # Files, links, directories and sidecars: no file changed, none was added or
        # removed and no directory was created. The one stated exception (ADR 0050
        # point 4): SQLite itself may leave the -shm and an empty -wal sidecar of
        # the one WAL-mode database behind.
        state_after = fakes.home_state(self.home)
        changes = fakes.home_changes(state_before, state_after)
        self.assertLessEqual(set(changes), set(fakes.WAL_READER_SIDECARS), changes)
        if "state.db-wal" in state_after:
            self.assertEqual(state_after["state.db-wal"][1], 0, "the -wal sidecar is empty")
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


class LineageCase(RulesCase):
    """Several container lifetimes on one bucket: a home and a runtime directory each."""

    LEARNED = "Learned in the first life: the review moved to Thursday."

    def life(self, name: str, env: Mapping[str, str] | None = None) -> Settings:
        """Settings of a new container: an empty disk and a runtime directory of its own."""
        values = dict(self.ENV)
        values.update(env or {})
        return fakes.make_settings(
            self.root / name / "hermes-home", self.root / name / "rt", values
        )

    def restore(self, settings: Settings) -> RestoreReport:
        return restore_latest(settings, self.bucket, logger=JsonLogger(self.log), clock=self.clock)

    def seed(self, settings: Settings) -> None:
        """What ``python -m a3_state seed`` does at boot: the profile files where absent."""
        profile = self.root / "profile"
        if not profile.exists():
            (profile / "memories").mkdir(parents=True)
            (profile / "SOUL.md").write_text("A synthetic persona.\n", encoding="ascii")
            (profile / "memories" / "USER.md").write_text("Seed user.\n", encoding="ascii")
            (profile / "memories" / "MEMORY.md").write_text("Seed memory.\n", encoding="ascii")
        report = seed_profile(settings.home, profile)
        self.assertEqual(report.errors, ())

    def daemon_for(self, settings: Settings) -> SyncDaemon:
        return SyncDaemon(settings, self.bucket, JsonLogger(self.log), self.clock)

    def first_life(self) -> str:
        """Life 1: a learned fact is in the newest complete snapshot. Returns its id."""
        replace_text(self.home / MEMORY, self.LEARNED)
        self.first_snapshot()
        return self.manifests()[0]

    def deletes(self) -> list[str]:
        return [name for op, name in self.bucket.writes() if op == "delete"]

    def memory_after_a_fresh_restore(self, name: str) -> tuple[RestoreReport, str]:
        settings = self.life(name)
        report = self.restore(settings)
        path = settings.home / MEMORY
        return report, path.read_text(encoding="utf-8") if path.exists() else ""


class LineageGateTests(LineageCase):
    @staticmethod
    def is_get_of(wanted: str, op: str, name: str) -> bool:
        return op == "get" and name == wanted

    def test_an_outage_at_boot_then_recovery_never_shadows_the_learned_memory(self) -> None:
        learned_id = self.first_life()
        self.bucket.unavailable = True
        second = self.life("life2")
        report = self.restore(second)
        self.assertEqual((report.outcome, report.reason), (OUTCOME_NONE, "bucket_unavailable"))
        self.seed(second)
        self.assertTrue((second.home / MEMORY).exists(), "the seeded home is not empty")
        daemon = self.daemon_for(second)
        down = daemon.poll_once()
        assert down is not None
        self.assertEqual(down.error, "bucket_unavailable")

        self.bucket.unavailable = False
        self.bucket.clear_logs()
        self.clock.advance(15)
        blocked = daemon.poll_once()
        assert blocked is not None
        self.assertEqual((blocked.ok, blocked.error), (False, "restore_not_applied"))
        for trigger in ("request", "shutdown"):
            with self.subTest(trigger=trigger):
                forced = daemon.poll_once(force=True, trigger=trigger)
                assert forced is not None
                self.assertEqual((forced.ok, forced.error), (False, "restore_not_applied"))
                self.assertEqual(daemon._describe(forced)["status"], "blocked")
        attempts = 0
        for _ in range(400):  # twenty simulated minutes of polling
            self.clock.advance(3)
            attempts += daemon.poll_once() is not None
        self.assertLessEqual(attempts, 12, "blocked attempts back off")
        self.assertEqual(self.manifests(), [learned_id], "no snapshot of the seed-only home")
        self.assertEqual(self.bucket.writes(), [], "nothing written and nothing pruned")
        status = daemon.status()
        self.assertEqual(
            (status["blocked"], status["blocked_reason"], status["pending"]),
            (True, "restore_not_applied", True),
        )
        lines = events(self.records(), "sync", "snapshot_blocked")
        self.assertGreaterEqual(len(lines), 2)
        self.assertLessEqual(len(lines), attempts + 1, "at most one line per blocked attempt")
        self.assertEqual(
            (lines[0]["reason"], lines[0]["error"], lines[0]["snapshot_id"], lines[0]["blocked"]),
            ("restore_not_applied", "bucket_unavailable", learned_id, True),
        )

        report, memory = self.memory_after_a_fresh_restore("life3")
        self.assertEqual((report.outcome, report.snapshot_id), (OUTCOME_RESTORED, learned_id))
        self.assertEqual(memory, self.LEARNED, "the learned fact survives the outage at boot")

    def test_a_missing_stale_or_unreadable_record_blocks_the_writer(self) -> None:
        learned_id = self.first_life()
        stale = "20200101T000000Z-abcdef"
        self.assertLess(stale, learned_id)
        cases: dict[str, bytes | None] = {
            "missing": None,
            "unreadable": b"{not json",
            "wrong shape": json.dumps({"schema": 1, "outcome": "restored"}).encode("ascii"),
        }
        for name, content in cases.items():
            with self.subTest(case=name):
                settings = self.life("case-" + name.replace(" ", "-"))
                self.seed(settings)
                if content is not None:
                    settings.runtime_dir.mkdir(parents=True)
                    settings.restore_record_path.write_bytes(content)
                result = self.daemon_for(settings).poll_once()
                assert result is not None
                self.assertEqual(result.error, "restore_not_applied")
        with self.subTest(case="stale"):
            settings = self.life("case-stale")
            self.seed(settings)
            earlier = RestoreRecord(
                outcome=OUTCOME_RESTORED, snapshot_id=stale, head=stale, prune_allowed=True
            )
            self.assertTrue(write_restore_record(settings, earlier))
            result = self.daemon_for(settings).poll_once()
            assert result is not None
            self.assertEqual(result.error, "restore_not_applied")
        self.assertEqual(self.manifests(), [learned_id])
        self.assertEqual(self.deletes(), [])

    def test_restore_removes_the_record_of_an_earlier_boot_before_it_starts(self) -> None:
        learned_id = self.first_life()
        settings = self.life("life2")
        self.assertEqual(self.restore(settings).outcome, OUTCOME_RESTORED)
        record = load_restore_record(settings)
        assert record is not None
        self.assertEqual(
            (record.outcome, record.head, record.prune_allowed, record.written_by),
            (OUTCOME_RESTORED, learned_id, True, "restore"),
        )
        self.bucket.unavailable = True
        self.assertEqual(self.restore(settings).reason, "bucket_unavailable")
        record = load_restore_record(settings)
        assert record is not None
        self.assertEqual(
            (record.outcome, record.head, record.prune_allowed), (OUTCOME_NONE, "", False)
        )
        with mock.patch("a3_state.restore.write_restore_record", return_value=False):
            self.restore(settings)
        self.assertIsNone(load_restore_record(settings), "a stale record never survives a run")

    def test_the_first_boot_on_an_empty_bucket_snapshots_the_seeded_home(self) -> None:
        settings = self.life("first-ever")
        report = self.restore(settings)
        self.assertEqual((report.outcome, report.reason), (OUTCOME_NONE, "no_snapshot_found"))
        self.seed(settings)
        daemon = self.daemon_for(settings)
        result = daemon.poll_once()
        assert result is not None
        self.assertTrue(result.ok, result.error)
        self.assertEqual(len(self.manifests()), 1)
        self.assertEqual(daemon.status()["blocked"], False)
        self.assertEqual(len(events(self.records(), "sync", "prune")), 1, "prune runs as before")
        record = load_restore_record(settings)
        assert record is not None
        self.assertEqual(record.head, self.manifests()[0], "the home descends from its own copy")

    def test_no_restore_and_an_empty_bucket_is_not_blocked(self) -> None:
        # No record at all (no restore ran): safe only because nothing can be shadowed.
        self.assertIsNone(load_restore_record(self.settings))
        self.first_snapshot()
        gate = events(self.records(), "sync", "snapshot_gate")
        self.assertEqual((gate[0]["outcome"], gate[0]["reason"]), ("open", "no_restore_record"))
        record = load_restore_record(self.settings)
        assert record is not None
        self.assertEqual((record.written_by, record.head), ("sync", self.manifests()[0]))
        # A daemon started again in the same container (same runtime directory) goes on.
        replace_text(self.home / MEMORY, "After the daemon came back.")
        again = self.make_daemon().poll_once()
        assert again is not None
        self.assertTrue(again.ok, again.error)

    def test_a_restored_boot_writes_and_prunes_as_before(self) -> None:
        learned_id = self.first_life()
        second = self.life("life2")
        self.assertEqual(self.restore(second).snapshot_id, learned_id)
        replace_text(second.home / MEMORY, self.LEARNED + " And a second fact.")
        daemon = self.daemon_for(second)
        result = daemon.poll_once()
        assert result is not None
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.uploaded_blobs, 1)
        self.assertEqual(len(events(self.records(), "sync", "prune")), 2)
        report, memory = self.memory_after_a_fresh_restore("life3")
        self.assertEqual(report.snapshot_id, result.snapshot_id)
        self.assertEqual(memory, self.LEARNED + " And a second fact.")

    def test_a_partly_unread_restore_does_not_shadow_the_newer_snapshot(self) -> None:
        self.first_life()
        newer_text = self.LEARNED + " NEW FACT of the second snapshot."
        replace_text(self.home / MEMORY, newer_text)
        self.clock.advance(15)
        second = self.daemon.poll_once()
        assert second is not None and second.ok
        older_id, newer_id = self.manifests()
        faults = {
            "blob": blob_key(P, sha256_hex(newer_text.encode("utf-8"))),
            "manifest": f"{P}/snapshots/{newer_id}/manifest.json",
        }
        for name, broken in faults.items():
            with self.subTest(fault=name):
                self.bucket.fail_when(partial(self.is_get_of, broken))
                settings = self.life("partial-" + name)
                report = self.restore(settings)
                self.assertEqual((report.outcome, report.snapshot_id), (OUTCOME_RESTORED, older_id))
                self.assertEqual(
                    [(item.snapshot_id, item.reason) for item in report.skipped],
                    [(newer_id, "bucket_unavailable")],
                )
                record = load_restore_record(settings)
                assert record is not None
                self.assertEqual((record.head, record.unread), (older_id, (newer_id,)))
                self.bucket.fail_when(None)
                daemon = self.daemon_for(settings)
                for _ in range(3):
                    self.clock.advance(400)
                    blocked = daemon.poll_once(force=True)
                    assert blocked is not None
                    self.assertEqual(blocked.error, "restore_not_applied")
                self.assertEqual(self.manifests(), [older_id, newer_id])
                report, memory = self.memory_after_a_fresh_restore("after-" + name)
                self.assertEqual(report.snapshot_id, newer_id)
                self.assertEqual(memory, newer_text, "the newer snapshot was never superseded")

    def test_no_complete_snapshot_the_daemon_writes_but_never_prunes(self) -> None:
        damaged_id = self.first_life()
        damaged = self.newest()
        entry = damaged.entry("SOUL.md")
        assert entry is not None
        self.bucket.corrupt(blob_key(P, entry.sha256))
        settings = self.life("life2", {"A3_STATE_KEEP_SNAPSHOTS": "1"})
        report = self.restore(settings)
        self.assertEqual((report.outcome, report.reason), (OUTCOME_NONE, "no_complete_snapshot"))
        self.seed(settings)
        daemon = self.daemon_for(settings)
        self.bucket.clear_logs()
        for number in range(4):
            replace_text(settings.home / MEMORY, f"Version {number} after the damaged boot.")
            self.clock.advance(20)
            result = daemon.poll_once()
            assert result is not None
            self.assertTrue(result.ok, result.error)
        self.assertEqual(len(self.manifests()), 5, "keep is 1, and still nothing was removed")
        self.assertIn(damaged_id, self.manifests())
        self.assertEqual(self.deletes(), [])
        self.assertEqual(events(self.records(), "sync", "prune")[1:], [], "only life 1 pruned")
        skipped = events(self.records(), "sync", "prune_skipped")
        self.assertEqual([item["reason"] for item in skipped], ["no_complete_snapshot"])
        # A daemon restarted in the same container keeps the rule for that boot.
        replace_text(settings.home / MEMORY, "Version after the daemon restart.")
        again = self.daemon_for(settings).poll_once()
        assert again is not None
        self.assertTrue(again.ok, again.error)
        self.assertEqual(self.deletes(), [])

    def test_the_block_ends_when_nothing_is_left_to_shadow(self) -> None:
        learned_id = self.first_life()
        settings = self.life("life2")
        self.seed(settings)
        daemon = self.daemon_for(settings)
        blocked = daemon.poll_once()
        assert blocked is not None
        self.assertEqual(blocked.error, "restore_not_applied")
        self.bucket.remove_raw(f"{P}/snapshots/{learned_id}/manifest.json")
        self.clock.advance(15)
        result = daemon.poll_once()
        assert result is not None
        self.assertTrue(result.ok, result.error)
        status = daemon.status()
        self.assertEqual((status["blocked"], status["blocked_reason"]), (False, ""))
        gate = events(self.records(), "sync", "snapshot_gate")
        self.assertEqual(gate[-1]["outcome"], "unblocked")
        self.assertEqual(self.deletes(), [], "no record of a restore: nothing is pruned")

    def test_the_blocked_line_is_logged_at_most_once_per_minimum_interval(self) -> None:
        self.first_life()
        settings = self.life("life2")
        self.seed(settings)
        daemon = self.daemon_for(settings)
        for _ in range(50):
            forced = daemon.poll_once(force=True)
            assert forced is not None
            self.assertEqual(forced.error, "restore_not_applied")
        self.assertEqual(len(events(self.records(), "sync", "snapshot_blocked")), 1)
        self.clock.advance(15)
        daemon.poll_once(force=True)
        self.assertEqual(len(events(self.records(), "sync", "snapshot_blocked")), 2)


class PartialSnapshotTests(RulesCase):
    """A file that could not be captured stays pending and is tried again."""

    def commit_row(self, text: str) -> None:
        connection = sqlite3.connect(str(self.home / "state.db"))
        try:
            connection.execute("INSERT INTO notes (body) VALUES (?)", (text,))
            connection.commit()
        finally:
            connection.close()

    def state_db_digest(self) -> str:
        entry = self.newest().entry("state.db")
        assert entry is not None
        return entry.sha256

    def test_a_database_carried_forward_is_retried_until_it_is_copied(self) -> None:
        self.first_snapshot()
        before = self.state_db_digest()
        self.commit_row("committed just before the spool broke")
        self.clock.advance(15)
        with mock.patch("a3_state.snapshot._prepare_spool", return_value=False):
            carried = self.daemon.poll_once()
            assert carried is not None
            self.assertTrue(carried.ok)
            self.assertEqual(carried.carried_forward, len(fakes.SQLITE_FILES))
            status = self.daemon.status()
            self.assertEqual((status["pending"], status["uncaptured"]), (True, 3))
            self.assertEqual(self.daemon._describe(carried)["status"], "partial")
            # A request or the final snapshot tries again; it does not answer "unchanged".
            forced = self.daemon.poll_once(force=True, trigger="shutdown")
            assert forced is not None, "a forced poll must attempt the uncaptured file"
            self.assertEqual(self.daemon._outcome_of(forced), "partial")
            self.assertIsNone(self.daemon.poll_once(), "an ordinary poll waits for the backoff")
        self.assertEqual(self.state_db_digest(), before, "the bucket still has the old database")
        self.assertTrue(self.daemon.status()["pending"])
        self.assertEqual(len(self.manifests()), 1, "no manifest that only repeats the old copy")

        self.clock.advance(120)
        copied = self.daemon.poll_once()
        assert copied is not None
        self.assertTrue(copied.ok)
        self.assertEqual((copied.carried_forward, copied.uploaded_blobs), (0, 1))
        self.assertNotEqual(self.state_db_digest(), before)
        status = self.daemon.status()
        self.assertEqual((status["pending"], status["uncaptured"], status["queued"]), (False, 0, 0))
        self.assertIsNone(self.daemon.poll_once(force=True))
        partial = events(self.records(), "sync", "snapshot_partial")
        self.assertEqual([item["uncaptured"] for item in partial], [3, 3])

        target = fakes.make_settings(self.root / "t" / "hermes-home", self.root / "t" / "rt")
        report = restore_latest(target, self.bucket, logger=None, clock=self.clock)
        self.assertEqual(report.outcome, OUTCOME_RESTORED)
        rows = fakes.db_rows(target.home / "state.db")
        self.assertEqual(rows[-1][1], "committed just before the spool broke")

    def test_a_persistent_fault_backs_off_and_does_not_churn_the_retention_window(self) -> None:
        self.first_snapshot()
        good_id = self.manifests()[0]
        (self.home / "cron" / "executions.db").write_bytes(b"this is not a database " * 64)
        attempts = 0
        for _ in range(1200):  # one simulated hour, a poll every 3 seconds
            self.clock.advance(3)
            attempts += self.daemon.poll_once() is not None
        self.assertGreaterEqual(attempts, 3)
        self.assertLessEqual(attempts, 3600 // 120 + 4, "the wait grows up to the maximum interval")
        self.assertEqual(self.manifests(), [good_id], "keep is 3 and the good snapshot is still it")
        self.assertTrue(self.daemon.status()["pending"])
        self.assertEqual([name for op, name in self.bucket.writes() if op == "delete"], [])

        # Another file still goes out after the minimum interval, not after the backoff.
        replace_text(self.home / MEMORY, "Told while the cron database was broken.")
        self.clock.advance(15)
        result = self.daemon.poll_once()
        assert result is not None
        self.assertTrue(result.ok)
        self.assertEqual((result.uploaded_blobs, result.carried_forward), (1, 1))
        entry = self.newest().entry(MEMORY)
        assert entry is not None
        self.assertEqual(entry.sha256, sha256_hex(b"Told while the cron database was broken."))
        self.assertEqual(self.daemon._describe(result)["status"], "partial")
        self.assertIn(good_id, self.manifests())

    def test_an_unstable_plain_file_is_retried_too(self) -> None:
        self.first_snapshot()
        real = snapshot._stable_read

        def unstable(path: Path) -> tuple[bytes, int] | str:
            return "unstable" if path.name == "MEMORY.md" else real(path)

        replace_text(self.home / MEMORY, "Torn while the snapshot read it.")
        self.clock.advance(15)
        with mock.patch.object(snapshot, "_stable_read", unstable):
            carried = self.daemon.poll_once()
            assert carried is not None
            self.assertTrue(carried.ok)
            self.assertEqual(carried.carried_forward, 1)
        self.assertEqual(
            (self.daemon.status()["pending"], self.daemon.status()["uncaptured"]), (True, 1)
        )
        self.clock.advance(15)
        copied = self.daemon.poll_once()
        assert copied is not None
        self.assertEqual((copied.ok, copied.uploaded_blobs, copied.carried_forward), (True, 1, 0))
        entry = self.newest().entry(MEMORY)
        assert entry is not None
        self.assertEqual(entry.sha256, sha256_hex(b"Torn while the snapshot read it."))
        self.assertFalse(self.daemon.status()["pending"])


class _HookedBucket(fakes.MemoryBucket):
    """A MemoryBucket that runs a hook once, just before one manifest is stored."""

    def __init__(self, clock: fakes.ManualClock) -> None:
        super().__init__(clock)
        self.before_manifest: Callable[[], None] | None = None

    def put(self, name: str, data: bytes, *, create_only: bool = False) -> None:
        hook = self.before_manifest
        if hook is not None and name.endswith("/manifest.json"):
            self.before_manifest = None
            hook()
        super().put(name, data, create_only=create_only)


class TwoWritersTests(LineageCase):
    def test_prune_of_one_writer_spares_the_blobs_of_a_snapshot_in_flight(self) -> None:
        bucket = _HookedBucket(self.clock)
        self.bucket = bucket
        writer_a = self.make_daemon()
        first = writer_a.poll_once()
        assert first is not None and first.ok
        second = self.life("writer-b")
        self.assertEqual(self.restore(second).outcome, OUTCOME_RESTORED)
        writer_b = self.daemon_for(second)
        learned = "B learned X while A was still running."
        replace_text(second.home / MEMORY, learned)

        def a_snapshots_and_prunes() -> None:
            replace_text(self.home / MEMORY, "A wrote this at the same time.")
            self.clock.advance(20)
            result = writer_a.poll_once()
            assert result is not None and result.ok

        bucket.before_manifest = a_snapshots_and_prunes
        self.clock.advance(20)
        result = writer_b.poll_once()
        assert result is not None
        self.assertTrue(result.ok, result.error)
        blob = blob_key(P, sha256_hex(learned.encode("utf-8")))
        self.assertTrue(bucket.exists(blob), "A's prune ran while B's manifest was not there yet")
        # A saw B's unfinished snapshot; B then saw that A's snapshot is newer than its own.
        foreign = events(self.records(), "sync", "foreign_writer")
        self.assertEqual(len(foreign), 2)
        prunes = events(self.records(), "sync", "prune")
        self.assertEqual((prunes[1]["reason"], prunes[1]["deleted_blobs"]), ("foreign_writer", 0))

        # B's snapshot is whole. (A's has the later id; without it restore must use B's.)
        newest = self.manifests()[-1]
        self.assertNotEqual(newest, result.snapshot_id)
        bucket.remove_raw(f"{P}/snapshots/{newest}/manifest.json")
        report, memory = self.memory_after_a_fresh_restore("reader")
        self.assertEqual(
            (report.outcome, report.snapshot_id), (OUTCOME_RESTORED, result.snapshot_id)
        )
        self.assertEqual([item.reason for item in report.skipped], ["no_manifest"])
        self.assertEqual(memory, learned)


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


class BlockedDaemonRunTests(RunCase):
    """Outage while ``restore`` runs, then seed, then the daemon: the real commands (T-MEM-02)."""

    LEARNED = "Learned in the first life: the review moved to Thursday."

    def command(self, *argv: str, env: Mapping[str, str]) -> list[dict[str, object]]:
        out = io.StringIO()
        self.assertEqual(main(list(argv), env=env, stdout=out), 0)
        return json_lines(out.getvalue())

    def test_blocked_after_an_outage_at_boot_markers_work_and_status_says_why(self) -> None:
        # Life 1: a learned fact reaches the bucket.
        first = fakes.make_settings(self.home, self.root / "rt1", self.env())
        replace_text(self.home / MEMORY, self.LEARNED)
        taken = SyncDaemon(first, fast_bucket(first), None).poll_once()
        assert taken is not None and taken.ok
        learned_id = self.manifests()[0]

        # Life 2: an empty disk, and the bucket answers 503 while restore runs.
        self.home = self.root / "life2" / "hermes-home"
        env = {"HERMES_HOME": str(self.home), "A3_STATE_RUNTIME_DIR": str(self.runtime)}
        env.update(self.env(A3_STATE_RESTORE_WAIT_SECONDS="0", A3_STATE_MIN_INTERVAL_SECONDS="0.2"))
        self.server.set_unavailable(True)
        restored = events(self.command("restore", env=env), "restore", "restore")[0]
        self.assertEqual(
            (restored["outcome"], restored["reason"], restored["degraded"], restored["recorded"]),
            ("no snapshot restored", "bucket_unavailable", True, True),
        )
        profile = self.root / "profile"
        (profile / "memories").mkdir(parents=True)
        (profile / "SOUL.md").write_text("A synthetic persona.\n", encoding="ascii")
        (profile / "memories" / "USER.md").write_text("Seed user.\n", encoding="ascii")
        (profile / "memories" / "MEMORY.md").write_text("Seed memory.\n", encoding="ascii")
        seeded = self.command("seed", "--profile-dir", str(profile), env=env)
        self.assertEqual(seeded[-1]["kind"], "seed")
        self.assertTrue((self.home / MEMORY).exists())
        self.server.set_unavailable(False)
        self.server.clear_requests()

        daemon = self.start(A3_STATE_MIN_INTERVAL_SECONDS="0.2", A3_STATE_MAX_INTERVAL_SECONDS="1")
        blocked = fakes.wait_until(
            lambda: len(events(self.records(), "sync", "snapshot_blocked")) >= 2, 20.0
        )
        self.assertTrue(blocked, self.log.getvalue())
        line = events(self.records(), "sync", "snapshot_blocked")[0]
        self.assertEqual(
            (line["reason"], line["error"], line["snapshot_id"]),
            ("restore_not_applied", "bucket_unavailable", learned_id),
        )
        self.assertEqual(daemon.status()["blocked"], True)

        # Markers are create-only objects of their own: they are served as always.
        client = MarkerClient(self.runtime, timeout=10.0)
        claim = client.claim("a3-briefing", "2026-11-17T08-00")
        self.assertEqual(
            (claim.status, claim.decision, claim.degraded), ("created", "deliver", False)
        )
        self.assertTrue(client.confirm("a3-briefing", "2026-11-17T08-00").ok)
        again = client.claim("a3-briefing", "2026-11-17T08-00")
        self.assertEqual(again.decision, "skip")

        status = events(self.command("status", env=env), "config", "status")[0]
        self.assertEqual(
            (status["status"], status["blocked"], status["reason"], status["pending"]),
            ("daemon_running", True, "restore_not_applied", True),
        )
        asked = events(self.command("snapshot", env=env), "sync", "snapshot_request")[0]
        self.assertEqual((asked["status"], asked["reason"]), ("blocked", "restore_not_applied"))

        self.finish()
        self.assertEqual(self.codes, [0])
        final = events(self.records(), "shutdown", "final_snapshot")[0]
        self.assertEqual(final["outcome"], "blocked")
        self.assertEqual(self.manifests(), [learned_id], "the seed-only home never became newest")
        written = {item.name for item in self.server.write_requests()}
        self.assertEqual(
            written,
            {
                f"{P}/markers/a3-briefing/2026-11-17T08-00.claim",
                f"{P}/markers/a3-briefing/2026-11-17T08-00.done",
            },
            "marker objects only: no snapshot object, no blob, no delete",
        )

        # Life 3: the learned fact is still what a restore brings back.
        third = fakes.make_settings(
            self.root / "life3" / "hermes-home", self.root / "rt3", self.server.env()
        )
        report = restore_latest(third, fast_bucket(third, "restore"), logger=None)
        self.assertEqual((report.outcome, report.snapshot_id), (OUTCOME_RESTORED, learned_id))
        self.assertEqual((third.home / MEMORY).read_text(encoding="utf-8"), self.LEARNED)

    def test_status_without_a_daemon_reports_not_blocked(self) -> None:
        env = {"HERMES_HOME": str(self.home), "A3_STATE_RUNTIME_DIR": str(self.runtime)}
        env.update(self.env())
        status = events(self.command("status", env=env), "config", "status")[0]
        self.assertEqual(
            (status["status"], status["blocked"], status["reason"]),
            ("daemon_not_running", False, ""),
        )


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
