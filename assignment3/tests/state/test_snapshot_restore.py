"""Snapshot, restore and retention tests for the state sync component (T-MEM-02).

Everything runs against labelled test doubles: an in-process bucket, a fake
Cloud Storage server on 127.0.0.1, and a synthetic Hermes home in a temporary
directory. Nothing here is live evidence.
"""

from __future__ import annotations

import dataclasses
import io
import json
import os
import shutil
import signal
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from a3_state import policy, snapshot
from a3_state.__main__ import main as state_main
from a3_state.bucket import open_bucket
from a3_state.config import Settings, load_settings
from a3_state.logs import JsonLogger, clean_string
from a3_state.restore import (
    LOG_TEXT_NONE,
    OUTCOME_NONE,
    OUTCOME_RESTORED,
    RestoreReport,
    SkippedSnapshot,
    load_restore_record,
    restore_latest,
)
from a3_state.retention import DEFAULT_GRACE_SECONDS, prune, updated_epoch
from a3_state.snapshot import (
    FileEntry,
    Manifest,
    ManifestError,
    SkippedEntry,
    SnapshotResult,
    blob_key,
    boot_suffix,
    latest_manifest,
    load_manifest,
    manifest_bytes,
    next_snapshot_id,
    parse_manifest,
    sha256_hex,
    snapshot_key,
    sqlite_integrity_ok,
    take_snapshot,
)
from a3_state.sync import SyncDaemon

from . import fakes

P = "state"


def entry_of(manifest: Manifest, path: str) -> FileEntry:
    """The manifest entry for a path; the test fails when it is missing."""
    found = manifest.entry(path)
    assert found is not None, path
    return found


class StateCase(unittest.TestCase):
    """A synthetic home, an in-process bucket and helpers shared by the tests."""

    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = fakes.make_home(self.tmp / "source")
        self.settings = fakes.make_settings(self.home, self.tmp / "run")
        self.assertEqual(self.settings.problems, ())
        self.bucket = fakes.MemoryBucket()
        self.stream = io.StringIO()
        self.logger = JsonLogger(self.stream)
        self.clock = fakes.ManualClock()
        # Unique per test and of a fixed length: the test id itself changes with the
        # way the module is invoked, and a boot id is limited to 128 characters.
        self.boot_id = "boot-" + sha256_hex(self.id().encode("ascii"))[:16]

    def snap(
        self, previous: Manifest | None = None, settings: Settings | None = None
    ) -> SnapshotResult:
        self.clock.advance(5.0)
        chosen = settings if settings is not None else self.settings
        return take_snapshot(
            chosen,
            self.bucket,
            previous=previous,
            logger=self.logger,
            clock=self.clock,
            boot_id=self.boot_id,
            spool_dir=chosen.spool_dir,
        )

    def good_snap(self, previous: Manifest | None = None) -> Manifest:
        result = self.snap(previous)
        self.assertTrue(result.ok, result.error)
        assert result.manifest is not None
        return result.manifest

    def fresh(self, name: str = "target", env: dict[str, str] | None = None) -> Settings:
        """Settings for a home that does not exist yet."""
        return fakes.make_settings(self.tmp / name / "hermes-home", self.tmp / "run", env)

    def restore(
        self, settings: Settings, bucket: fakes.MemoryBucket | None = None
    ) -> RestoreReport:
        return restore_latest(
            settings,
            self.bucket if bucket is None else bucket,
            logger=self.logger,
            clock=self.clock,
        )

    def records(self, kind: str = "") -> list[dict[str, object]]:
        rows = [json.loads(line) for line in self.stream.getvalue().splitlines()]
        return [row for row in rows if not kind or row["kind"] == kind]

    def manifest_key(self, snapshot_id: str) -> str:
        return snapshot_key(P, snapshot_id, "manifest.json")

    def store_manifest(self, manifest: Manifest) -> None:
        """Write a crafted manifest (with a correct self-checksum) straight into the bucket."""
        self.bucket.set_raw(self.manifest_key(manifest.snapshot_id), manifest_bytes(manifest))

    def staging_leftovers(self) -> list[str]:
        found: list[str] = []
        for directory, dirs, files in os.walk(self.tmp):
            found.extend(
                os.path.join(directory, name)
                for name in dirs + files
                if name.startswith(".a3-restore-")
            )
        return found


class PolicyTests(StateCase):
    def test_plan_lists_exactly_the_snapshot_set(self) -> None:
        planned = policy.plan_files(self.home, {})
        self.assertEqual([item.rel for item in planned], sorted(fakes.INCLUDED_FILES))
        kinds = {item.rel: item.kind for item in planned}
        for rel in fakes.INCLUDED_FILES:
            self.assertEqual(kinds[rel], "sqlite" if rel in fakes.SQLITE_FILES else "file", rel)

    def test_excluded_names_and_paths_are_never_classified(self) -> None:
        for rel in fakes.EXCLUDED_FILES + (
            "state.db-wal",
            "state.db-shm",
            "cron/executions.db-journal",
        ):
            with self.subTest(rel=rel):
                self.assertIsNone(policy.classify(rel))
        for rel in ("../auth.json", "/auth.json", "memories//MEMORY.md", "a\\b", "", "plugin-data"):
            with self.subTest(rel=rel):
                self.assertIsNone(policy.classify(rel))
        listed = " ".join(name for name, _reason in policy.NOT_IN_SET)
        for name in (
            "config.yaml",
            ".env",
            "plugins/",
            "skills/",
            "logs/",
            "cron/output/",
            "gateway.pid",
            "runs_idempotency.db",
            "state-snapshots/",
            "backups/",
        ):
            self.assertIn(name, listed)

    def test_symlinks_are_never_followed(self) -> None:
        outside = self.tmp / "outside-dir"
        outside.mkdir()
        (outside / "secret.json").write_text("{}", encoding="ascii")
        os.symlink(outside, self.home / "pending")
        os.unlink(self.home / "SOUL.md")
        os.symlink(self.tmp / "source" / "outside-target.json", self.home / "SOUL.md")
        rels = [item.rel for item in policy.plan_files(self.home, {})]
        self.assertNotIn("SOUL.md", rels)
        self.assertNotIn(fakes.EXCLUDED_SYMLINK, rels)
        self.assertFalse([rel for rel in rels if rel.startswith("pending/")])

    def test_missing_home_plans_nothing(self) -> None:
        self.assertEqual(policy.plan_files(self.tmp / "nowhere", {}), [])


class SnapshotTests(StateCase):
    def test_manifest_is_the_last_write_and_begin_the_first(self) -> None:
        result = self.snap()
        self.assertTrue(result.ok)
        writes = self.bucket.writes()
        self.assertEqual(writes[0], ("put", snapshot_key(P, result.snapshot_id, "begin.json")))
        self.assertEqual(writes[-1], ("put", self.manifest_key(result.snapshot_id)))
        middle = writes[1:-1]
        self.assertEqual(len(middle), len(fakes.INCLUDED_FILES))
        self.assertTrue(all(name.startswith(f"{P}/blobs/") for _op, name in middle))
        self.assertEqual(result.files, len(fakes.INCLUDED_FILES))
        self.assertEqual(result.uploaded_blobs, len(fakes.INCLUDED_FILES))
        self.assertEqual((result.reused_blobs, result.carried_forward, result.skipped), (0, 0, ()))

    def test_manifest_shape_is_canonical_and_self_checked(self) -> None:
        result = self.snap()
        raw = self.bucket.raw(self.manifest_key(result.snapshot_id))
        body = json.loads(raw)
        self.assertEqual(raw, snapshot.canonical_json(body))
        self.assertTrue(raw.isascii())
        self.assertEqual(
            set(body),
            {
                "schema",
                "snapshot_id",
                "created_utc",
                "boot_id",
                "home_label",
                "files",
                "skipped",
                "manifest_sha256",
            },
        )
        self.assertEqual((body["schema"], body["home_label"]), (1, "hermes_home"))
        claimed = body.pop("manifest_sha256")
        self.assertEqual(claimed, sha256_hex(snapshot.canonical_json(body)))
        self.assertIsInstance(body["files"], list)
        for item in body["files"]:
            self.assertEqual(
                set(item), {"path", "sha256", "size", "mode", "kind", "carried_forward"}
            )
        soul = next(item for item in body["files"] if item["path"] == "SOUL.md")
        self.assertEqual(
            (soul["mode"], soul["kind"], soul["carried_forward"]), (0o644, "file", False)
        )
        self.assertRegex(result.snapshot_id, r"^\d{8}T\d{6}Z-[0-9a-f]{6}$")

    def test_excluded_files_are_never_uploaded(self) -> None:
        manifest = self.good_snap()
        self.assertEqual(sorted(item.path for item in manifest.files), sorted(fakes.INCLUDED_FILES))
        blobs = {name.rsplit("/", 1)[1] for name in self.bucket.names(f"{P}/blobs/")}
        self.assertEqual(blobs, set(manifest.digests()))
        for rel in fakes.EXCLUDED_FILES:
            data = (self.home / rel).read_bytes()
            if data:
                self.assertNotIn(sha256_hex(data), blobs, rel)
        outside = (self.tmp / "source" / "outside-target.json").read_bytes()
        self.assertNotIn(sha256_hex(outside), blobs, "the symlink target was not followed")
        everything = b"".join(self.bucket.raw(name) for name in self.bucket.names())
        self.assertNotIn(b"PLACEHOLDER_NAME", everything)

    def test_second_snapshot_uploads_changed_files_only(self) -> None:
        first = self.good_snap()
        self.bucket.clear_logs()
        memory = self.home / "memories" / "MEMORY.md"
        memory.write_bytes(memory.read_bytes() + fakes.ENTRY_DELIMITER.encode() + b"A new entry.")
        second = self.snap(first)
        self.assertTrue(second.ok)
        blob_puts = [name for op, name in self.bucket.writes() if "/blobs/" in name]
        self.assertEqual(blob_puts, [blob_key(P, sha256_hex(memory.read_bytes()))])
        self.assertEqual(second.uploaded_blobs, 1)
        self.assertEqual(second.reused_blobs, len(fakes.INCLUDED_FILES) - 1)
        self.assertGreater(second.snapshot_id, first.snapshot_id)
        self.bucket.clear_logs()
        third = self.snap(second.manifest)
        self.assertEqual(third.uploaded_blobs, 0)
        self.assertEqual(len(self.bucket.writes()), 2, "begin and manifest only")

    def test_snapshot_leaves_the_home_unchanged(self) -> None:
        before = fakes.tree_digest(self.home)
        everything_before = fakes.tree_digest(self.home, ignore_sqlite_sidecars=False)
        first = self.good_snap()
        self.good_snap(first)
        self.assertEqual(fakes.tree_digest(self.home), before)
        created = set(fakes.tree_digest(self.home, ignore_sqlite_sidecars=False)) - set(
            everything_before
        )
        # SQLite may create sidecars for the WAL-mode database only.
        self.assertLessEqual(created, {"state.db-wal", "state.db-shm"})
        self.assertEqual(os.listdir(self.settings.spool_dir), [], "spool copies are deleted")
        self.assertEqual(fakes.db_journal_mode(self.home / "cron" / "executions.db"), "delete")

    def test_sqlite_copy_includes_rows_still_in_the_wal(self) -> None:
        writer = sqlite3.connect(str(self.home / "state.db"))
        self.addCleanup(writer.close)
        writer.execute("INSERT INTO notes (body) VALUES ('committed while open')")
        writer.commit()
        self.assertGreater((self.home / "state.db-wal").stat().st_size, 0)
        manifest = self.good_snap()
        target = self.fresh()
        self.assertEqual(self.restore(target).outcome, OUTCOME_RESTORED)
        rows = fakes.db_rows(target.home / "state.db")
        self.assertEqual(rows, fakes.db_rows(self.home / "state.db"))
        self.assertEqual(rows[-1][1], "committed while open")
        entry = manifest.entry("state.db")
        assert entry is not None
        raw_copy = sha256_hex((self.home / "state.db").read_bytes())
        self.assertNotEqual(entry.sha256, raw_copy, "a raw file copy would miss the WAL rows")

    def test_bucket_failure_midway_writes_no_manifest(self) -> None:
        self.bucket.fail_when(lambda op, name: op == "put" and name.endswith("manifest.json"))
        result = self.snap()
        self.assertEqual((result.ok, result.error), (False, "bucket_unavailable"))
        self.assertIsNone(result.manifest)
        self.assertEqual(
            self.bucket.names(f"{P}/snapshots/"),
            (snapshot_key(P, result.snapshot_id, "begin.json"),),
        )
        self.bucket.fail_when(None)
        self.assertIsNone(latest_manifest(self.bucket, P))
        retry = self.snap()
        self.assertTrue(retry.ok)
        self.assertEqual(retry.uploaded_blobs, 0, "blobs of the failed attempt are reused")
        self.assertEqual(retry.reused_blobs, len(fakes.INCLUDED_FILES))
        self.assertGreater(retry.snapshot_id, result.snapshot_id)
        self.assertEqual(os.listdir(self.settings.spool_dir), [])

    def test_no_bucket_and_unavailable_bucket_never_raise(self) -> None:
        none = take_snapshot(
            self.settings,
            None,
            previous=None,
            logger=self.logger,
            clock=self.clock,
            boot_id=self.boot_id,
            spool_dir=self.settings.spool_dir,
        )
        self.assertEqual((none.ok, none.error, none.snapshot_id), (False, "no_bucket", ""))
        self.bucket.unavailable = True
        down = self.snap()
        self.assertEqual((down.ok, down.error), (False, "bucket_unavailable"))
        self.assertEqual(self.bucket.names(), ())
        lines = self.records("snapshot")
        self.assertEqual([line["outcome"] for line in lines], ["failed", "failed"])
        self.assertEqual([line["error"] for line in lines], ["no_bucket", "bucket_unavailable"])

    def test_internal_error_is_reported_not_raised(self) -> None:
        with mock.patch.object(policy, "plan_files", side_effect=RuntimeError("boom")):
            result = self.snap()
        self.assertEqual((result.ok, result.error), (False, "internal_error"))
        self.assertEqual(self.records("snapshot")[-1]["error_type"], "RuntimeError")

    def test_invalid_auth_file_is_skipped_and_never_uploaded(self) -> None:
        cases = {
            "empty": b"",
            "blank": b"  \n",
            "not json": b"{broken",
            "a list": b'["x"]',
            "empty object": b"{}",
        }
        for name, content in cases.items():
            with self.subTest(case=name):
                (self.home / "auth.json").write_bytes(content)
                result = self.snap()
                self.assertTrue(result.ok)
                self.assertEqual(
                    result.skipped, (SkippedEntry("auth.json", "invalid_credential_file"),)
                )
                assert result.manifest is not None
                self.assertIsNone(result.manifest.entry("auth.json"))
                self.assertEqual(result.files, len(fakes.INCLUDED_FILES) - 1)
                if content:
                    self.assertFalse(self.bucket.exists(blob_key(P, sha256_hex(content))))

    def test_credential_value_never_reaches_the_log(self) -> None:
        manifest = self.good_snap()
        self.restore(self.fresh())
        entry = manifest.entry("auth.json")
        assert entry is not None
        self.assertIn(fakes.AUTH_SENTINEL.encode(), self.bucket.raw(blob_key(P, entry.sha256)))
        self.assertNotIn(fakes.AUTH_SENTINEL, self.stream.getvalue())
        self.assertNotIn("Lanternfish", self.stream.getvalue())

    def test_unstable_file_is_carried_forward_or_skipped(self) -> None:
        first = self.good_snap()
        real = snapshot._stable_read

        def unstable(path: Path) -> tuple[bytes, int] | str:
            return "unstable" if path.name == "MEMORY.md" else real(path)

        (self.home / "memories" / "MEMORY.md").write_bytes(b"torn while reading")
        with mock.patch.object(snapshot, "_stable_read", unstable):
            carried = self.snap(first)
            alone = self.snap(None)
        self.assertTrue(carried.ok)
        self.assertEqual((carried.carried_forward, carried.skipped), (1, ()))
        assert carried.manifest is not None
        entry = carried.manifest.entry("memories/MEMORY.md")
        self.assertEqual(entry, dataclasses.replace(first.files[6], carried_forward=True))
        self.assertEqual(first.files[6].path, "memories/MEMORY.md")
        self.assertTrue(alone.ok)
        self.assertEqual(alone.skipped, (SkippedEntry("memories/MEMORY.md", "unstable"),))
        self.assertFalse(self.bucket.exists(blob_key(P, sha256_hex(b"torn while reading"))))

    def test_stable_read_repeats_when_a_writer_was_active(self) -> None:
        target = self.home / "memories" / "USER.md"
        real_fstat = os.fstat
        calls = {"count": 0}

        def fstat(descriptor: int) -> os.stat_result:
            calls["count"] += 1
            result = real_fstat(descriptor)
            if calls["count"] == 1:
                with open(target, "ab") as handle:
                    handle.write(b" appended in place")
            return result

        with mock.patch("os.fstat", fstat):
            outcome = snapshot._stable_read(target)
        assert isinstance(outcome, tuple)
        self.assertEqual(outcome[0], target.read_bytes())
        self.assertTrue(outcome[0].endswith(b" appended in place"))
        self.assertEqual(calls["count"], 4, "one repeated read")

        def always_changing(descriptor: int) -> os.stat_result:
            with open(target, "ab") as handle:
                handle.write(b"x")
            return real_fstat(descriptor)

        with mock.patch("os.fstat", always_changing):
            self.assertEqual(snapshot._stable_read(target), "unstable")
        self.assertEqual(snapshot._stable_read(self.home / "missing.md"), "vanished")

    def test_broken_database_is_carried_forward_or_skipped(self) -> None:
        first = self.good_snap()
        (self.home / "cron" / "executions.db").write_bytes(b"this is not a database " * 64)
        carried = self.snap(first)
        self.assertTrue(carried.ok)
        assert carried.manifest is not None
        entry = carried.manifest.entry("cron/executions.db")
        assert entry is not None
        self.assertTrue(entry.carried_forward)
        self.assertEqual(entry.sha256, entry_of(first, "cron/executions.db").sha256)
        alone = self.snap(None)
        self.assertEqual(
            alone.skipped, (SkippedEntry("cron/executions.db", "sqlite_backup_failed"),)
        )
        self.assertEqual(os.listdir(self.settings.spool_dir), [])

    def test_a_database_another_process_keeps_locked_does_not_stop_the_snapshot(self) -> None:
        # Regression: Connection.backup repeats a locked step without any limit, so a
        # writer that kept its lock made the snapshot (and every later one) wait for ever.
        rel = "cron/executions.db"
        first = self.good_snap()
        memory = self.home / "memories" / "MEMORY.md"
        memory.write_bytes(b"changed while the database was locked")
        blocker = sqlite3.connect(str(self.home / rel), isolation_level=None)
        self.addCleanup(blocker.close)
        blocker.execute("BEGIN EXCLUSIVE")
        results: list[SnapshotResult] = []
        with mock.patch.object(snapshot, "SQLITE_LOCK_WAIT_SECONDS", 0.05):
            worker = threading.Thread(target=lambda: results.append(self.snap(first)))
            worker.daemon = True
            worker.start()
            worker.join(20.0)
            returned = not worker.is_alive()
            if not returned:
                blocker.execute("ROLLBACK")  # let the stuck backup end before failing
                worker.join(20.0)
        self.assertTrue(returned, "the snapshot waited for the lock without a bound")
        result = results[0]
        self.assertTrue(result.ok, result.error)
        assert result.manifest is not None
        locked = entry_of(result.manifest, rel)
        self.assertTrue(locked.carried_forward)
        self.assertEqual(locked.sha256, entry_of(first, rel).sha256)
        self.assertEqual(
            entry_of(result.manifest, "memories/MEMORY.md").sha256,
            sha256_hex(b"changed while the database was locked"),
        )
        self.assertFalse(entry_of(result.manifest, "state.db").carried_forward)
        self.assertEqual(os.listdir(self.settings.spool_dir), [])
        # Once the lock is gone the database is copied again.
        blocker.execute("ROLLBACK")
        after = self.good_snap(result.manifest)
        self.assertFalse(entry_of(after, rel).carried_forward)

    def test_spool_inside_the_home_is_refused(self) -> None:
        before = fakes.tree_digest(self.home, ignore_sqlite_sidecars=False)
        result = take_snapshot(
            self.settings,
            self.bucket,
            previous=None,
            logger=None,
            clock=self.clock,
            boot_id=self.boot_id,
            spool_dir=self.home / "spool",
        )
        self.assertTrue(result.ok)
        self.assertEqual({item.reason for item in result.skipped}, {"sqlite_backup_failed"})
        self.assertEqual(len(result.skipped), len(fakes.SQLITE_FILES))
        self.assertEqual(fakes.tree_digest(self.home, ignore_sqlite_sidecars=False), before)

    def test_snapshot_ids_sort_in_time_order(self) -> None:
        boot = self.boot_id + "-ids"
        first = next_snapshot_id(1_800_000_000.0, boot)
        same_second = next_snapshot_id(1_800_000_000.5, boot)
        clock_back = next_snapshot_id(1_700_000_000.0, boot)
        later = next_snapshot_id(1_800_000_100.0, boot)
        self.assertEqual(first[:16], "20270115T080000Z")
        self.assertLess(first, same_second)
        self.assertLess(same_second, clock_back)
        self.assertLess(clock_back, later)
        self.assertEqual(
            {item[-6:] for item in (first, same_second, clock_back, later)},
            {snapshot.boot_suffix(boot)},
        )
        other = next_snapshot_id(1_600_000_000.0, "another-" + boot, previous_id=later)
        self.assertGreater(other, later, "a new process continues after the previous snapshot")
        self.assertNotEqual(snapshot.new_boot_id(), snapshot.new_boot_id())


class ManifestValidationTests(StateCase):
    def crafted(self, files: tuple[FileEntry, ...]) -> bytes:
        return manifest_bytes(
            Manifest("20270115T080000Z-abcdef", "2027-01-15T08:00:00Z", "boot", files)
        )

    def entry(self, path: str) -> FileEntry:
        return FileEntry(path, "a" * 64, 1, 0o600, "file")

    def test_valid_manifest_round_trips(self) -> None:
        manifest = self.good_snap()
        raw = self.bucket.raw(self.manifest_key(manifest.snapshot_id))
        self.assertEqual(parse_manifest(raw, expected_id=manifest.snapshot_id), manifest)
        self.assertEqual(manifest_bytes(manifest), raw)
        self.assertEqual(load_manifest(self.bucket, P, manifest.snapshot_id), manifest)
        self.assertEqual(latest_manifest(self.bucket, P), manifest)
        self.assertEqual(manifest.created_epoch(), float(int(self.clock())))

    def test_unsafe_paths_are_rejected(self) -> None:
        unsafe = (
            "../evil",
            "/etc/passwd",
            "a/../../b",
            "a\\b",
            "a//b",
            "",
            "a/./b",
            "a/",
            "extra",
            "extra/",
            "extra/a/b",
            "extra/..",
            "extra/UPPER",
            "caf" + chr(0xE9),
        )
        for path in unsafe:
            with self.subTest(path=path):
                with self.assertRaises(ManifestError) as caught:
                    parse_manifest(self.crafted(files=(self.entry(path),)))
                self.assertEqual(str(caught.exception), "unsafe_path")
        parse_manifest(self.crafted(files=(self.entry("extra/tailscale"),)))
        parse_manifest(
            self.crafted(files=(self.entry("extra/tailscale"),)), extra_names=["tailscale"]
        )
        with self.assertRaises(ManifestError):
            parse_manifest(
                self.crafted(files=(self.entry("extra/other"),)), extra_names=["tailscale"]
            )

    def test_every_other_defect_is_rejected(self) -> None:
        good = json.loads(self.crafted(files=(self.entry("SOUL.md"),)))
        good.pop("manifest_sha256")

        def sealed(body: dict[str, object]) -> bytes:
            body = dict(body)
            body["manifest_sha256"] = sha256_hex(snapshot.canonical_json(body))
            return snapshot.canonical_json(body)

        def with_file(**changes: object) -> bytes:
            item = {**good["files"][0], **changes}
            return sealed({**good, "files": [item]})

        parse_manifest(sealed(good))
        defects: dict[str, bytes] = {
            "not json": b"{nope",
            "not an object": b"[]",
            "no checksum": snapshot.canonical_json(good),
            "wrong checksum": snapshot.canonical_json({**good, "manifest_sha256": "0" * 64}),
            "tampered after sealing": sealed(good).replace(b"SOUL.md", b"SOUL.MD"),
            "schema 2": sealed({**good, "schema": 2}),
            "schema true": sealed({**good, "schema": True}),
            "home label": sealed({**good, "home_label": "other"}),
            "bad id": sealed({**good, "snapshot_id": "../../x"}),
            "files is a map": sealed({**good, "files": {"SOUL.md": "a" * 64}}),
            "skipped missing": sealed({k: v for k, v in good.items() if k != "skipped"}),
            "duplicate path": sealed({**good, "files": good["files"] * 2}),
            "short digest": with_file(sha256="abc"),
            "upper digest": with_file(sha256="A" * 64),
            "negative size": with_file(size=-1),
            "size as text": with_file(size="1"),
            "size as bool": with_file(size=True),
            "mode too big": with_file(mode=0o10000),
            "unknown kind": with_file(kind="directory"),
            "carried not bool": with_file(carried_forward=0),
            "entry not object": sealed({**good, "files": ["SOUL.md"]}),
            "created missing": sealed({k: v for k, v in good.items() if k != "created_utc"}),
        }
        for name, raw in defects.items():
            with self.subTest(defect=name):
                with self.assertRaises(ManifestError):
                    parse_manifest(raw)
        with self.assertRaises(ManifestError):
            parse_manifest(sealed(good), expected_id="20270115T080001Z-abcdef")

    def test_load_manifest_returns_none_for_every_failure(self) -> None:
        manifest = self.good_snap()
        self.assertIsNone(load_manifest(self.bucket, P, "20200101T000000Z-000000"))
        self.bucket.corrupt(self.manifest_key(manifest.snapshot_id))
        self.assertIsNone(load_manifest(self.bucket, P, manifest.snapshot_id))
        self.bucket.unavailable = True
        self.assertIsNone(load_manifest(self.bucket, P, manifest.snapshot_id))
        self.assertIsNone(latest_manifest(self.bucket, P))


class RestoreTests(StateCase):
    def assert_tree_equals_snapshot(self, home: Path, manifest: Manifest) -> None:
        for entry in manifest.files:
            restored = home / entry.path
            data = restored.read_bytes()
            self.assertEqual(sha256_hex(data), entry.sha256, entry.path)
            self.assertEqual(len(data), entry.size, entry.path)
            source = self.home / entry.path
            if entry.kind == "sqlite":
                self.assertTrue(sqlite_integrity_ok(restored), entry.path)
                self.assertEqual(fakes.db_rows(restored), fakes.db_rows(source), entry.path)
                self.assertEqual(data, self.bucket.raw(blob_key(P, entry.sha256)), entry.path)
            else:
                self.assertEqual(data, source.read_bytes(), entry.path)

    def test_round_trip_restores_the_tree_byte_for_byte(self) -> None:
        manifest = self.good_snap()
        target = self.fresh()
        report = self.restore(target)
        self.assertEqual(report.outcome, OUTCOME_RESTORED)
        self.assertEqual(report.snapshot_id, manifest.snapshot_id)
        self.assertEqual(report.files_restored, len(fakes.INCLUDED_FILES))
        self.assertEqual((report.skipped, report.skipped_files, report.reason), ((), (), ""))
        self.assert_tree_equals_snapshot(target.home, manifest)
        restored = fakes.tree_digest(target.home)
        self.assertEqual(sorted(restored), sorted(fakes.INCLUDED_FILES), "nothing else appears")
        self.assertEqual(fakes.db_journal_mode(target.home / "state.db"), "wal")
        self.assertEqual(self.staging_leftovers(), [])
        self.assertEqual(
            report.local_memory_before,
            {"memories/MEMORY.md": "absent", "memories/USER.md": "absent"},
        )

    def test_restore_sets_modes_600_and_700(self) -> None:
        self.good_snap()
        target = self.fresh()
        old_mask = os.umask(0)
        self.addCleanup(os.umask, old_mask)
        self.restore(target)
        for directory, dirs, files in os.walk(target.home):
            for name in dirs:
                mode = stat.S_IMODE(os.lstat(os.path.join(directory, name)).st_mode)
                self.assertEqual(mode, 0o700, name)
            for name in files:
                mode = stat.S_IMODE(os.lstat(os.path.join(directory, name)).st_mode)
                self.assertEqual(mode, 0o600, name)
        self.assertEqual(stat.S_IMODE(os.lstat(target.home).st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(os.lstat(self.home / "SOUL.md").st_mode), 0o644)

    def test_restore_log_lines_boot_first_then_restore(self) -> None:
        manifest = self.good_snap()
        self.stream.truncate(0)
        self.stream.seek(0)
        self.restore(self.fresh())
        kinds = [row["kind"] for row in self.records()]
        self.assertEqual(kinds, ["boot", "restore"])
        boot, restore = self.records()
        self.assertEqual((boot["memory_present"], boot["memory_absent"]), (0, 2))
        self.assertEqual(restore["outcome"], "restored")
        self.assertEqual(restore["snapshot_id"], manifest.snapshot_id)
        self.assertEqual(restore["files_restored"], len(fakes.INCLUDED_FILES))
        self.assertEqual(restore["skipped_snapshots"], [])

    def test_local_memory_state_is_reported_before_install(self) -> None:
        manifest = self.good_snap()
        target = self.fresh()
        memories = target.home / "memories"
        memories.mkdir(parents=True)
        (memories / "MEMORY.md").write_bytes(b"local newer text")
        (memories / "USER.md").write_bytes(b"local older text")
        created = manifest.created_epoch()
        os.utime(memories / "MEMORY.md", (created + 60, created + 60))
        os.utime(memories / "USER.md", (created - 60, created - 60))
        report = self.restore(target)
        self.assertEqual(
            report.local_memory_before, {"memories/MEMORY.md": "newer", "memories/USER.md": "older"}
        )
        boot = self.records("boot")[-1]
        self.assertEqual(
            (
                boot["memory_present"],
                boot["memory_absent"],
                boot["memory_older"],
                boot["memory_newer"],
            ),
            (2, 0, 1, 1),
        )
        self.assert_tree_equals_snapshot(target.home, manifest)

    def test_local_files_outside_the_snapshot_are_left_untouched(self) -> None:
        manifest = self.good_snap()
        target = self.fresh()
        (target.home / "logs").mkdir(parents=True)
        (target.home / "logs" / "gateway.log").write_bytes(b"local log")
        (target.home / "config.yaml").write_bytes(b"image: owned")
        (target.home / "pending" / "memory").mkdir(parents=True)
        (target.home / "pending" / "memory" / "local-only.json").write_bytes(b"{}")
        self.restore(target)
        self.assertEqual((target.home / "logs" / "gateway.log").read_bytes(), b"local log")
        self.assertEqual((target.home / "config.yaml").read_bytes(), b"image: owned")
        self.assertEqual(
            (target.home / "pending" / "memory" / "local-only.json").read_bytes(), b"{}"
        )
        self.assert_tree_equals_snapshot(target.home, manifest)

    def test_incomplete_newer_snapshot_is_skipped_and_reported(self) -> None:
        complete = self.good_snap()
        (self.home / "memories" / "MEMORY.md").write_bytes(b"newer text, never completed")
        self.bucket.fail_when(lambda op, name: op == "put" and name.endswith("manifest.json"))
        broken = self.snap(complete)
        self.bucket.fail_when(None)
        self.assertFalse(broken.ok)
        self.assertTrue(self.bucket.exists(snapshot_key(P, broken.snapshot_id, "begin.json")))
        self.assertTrue(self.bucket.exists(blob_key(P, sha256_hex(b"newer text, never completed"))))
        target = self.fresh()
        report = self.restore(target)
        self.assertEqual(
            (report.outcome, report.snapshot_id), (OUTCOME_RESTORED, complete.snapshot_id)
        )
        self.assertEqual(report.skipped, (SkippedSnapshot(broken.snapshot_id, "no_manifest"),))
        self.assertEqual(
            self.records("restore")[-1]["skipped_snapshots"], [f"{broken.snapshot_id}:no_manifest"]
        )
        restored = (target.home / "memories" / "MEMORY.md").read_bytes()
        self.assertEqual(restored, fakes.ENTRY_DELIMITER.join(fakes.MEMORY_ENTRIES).encode())

    def test_checksum_mismatch_is_skipped(self) -> None:
        first = self.good_snap()
        memory = self.home / "memories" / "MEMORY.md"
        memory.write_bytes(b"second version")
        second = self.good_snap(first)
        self.bucket.corrupt(blob_key(P, sha256_hex(b"second version")))
        target = self.fresh()
        report = self.restore(target)
        self.assertEqual(
            (report.outcome, report.snapshot_id), (OUTCOME_RESTORED, first.snapshot_id)
        )
        self.assertEqual(
            report.skipped, (SkippedSnapshot(second.snapshot_id, "checksum_mismatch"),)
        )
        self.assertEqual(
            (target.home / "memories" / "MEMORY.md").read_bytes(),
            fakes.ENTRY_DELIMITER.join(fakes.MEMORY_ENTRIES).encode(),
            "the restored bytes are those of the first snapshot",
        )
        self.assertEqual(self.staging_leftovers(), [])

    def three_versions(self) -> tuple[Manifest, Manifest, Manifest]:
        """Three complete snapshots; MEMORY.md differs in each."""
        first = self.good_snap()
        memory = self.home / "memories" / "MEMORY.md"
        memory.write_bytes(b"second version")
        second = self.good_snap(first)
        memory.write_bytes(b"third version")
        third = self.good_snap(second)
        self.assertLess(first.snapshot_id, second.snapshot_id)
        self.assertLess(second.snapshot_id, third.snapshot_id)
        return first, second, third

    def assert_second_of_three_is_restored(
        self, manifests: tuple[Manifest, Manifest, Manifest], reason: str
    ) -> None:
        """The newest complete snapshot wins: the second, not the oldest complete one."""
        first, second, third = manifests
        target = self.fresh()
        report = self.restore(target)
        self.assertEqual(
            (report.outcome, report.snapshot_id), (OUTCOME_RESTORED, second.snapshot_id)
        )
        self.assertNotEqual(report.snapshot_id, first.snapshot_id)
        self.assertEqual(report.skipped, (SkippedSnapshot(third.snapshot_id, reason),))
        line = self.records("restore")[-1]
        self.assertEqual(line["snapshot_id"], second.snapshot_id)
        self.assertEqual(line["skipped_snapshots"], [f"{third.snapshot_id}:{reason}"])
        self.assertEqual(report.files_restored, len(fakes.INCLUDED_FILES))
        self.assertEqual(set(fakes.tree_digest(target.home)), set(fakes.INCLUDED_FILES))
        self.assertEqual((target.home / "memories" / "MEMORY.md").read_bytes(), b"second version")
        for entry in second.files:
            with self.subTest(restored=entry.path):
                data = (target.home / entry.path).read_bytes()
                self.assertEqual((sha256_hex(data), len(data)), (entry.sha256, entry.size))
        self.assertEqual(self.staging_leftovers(), [])

    def test_newest_of_three_without_a_manifest_restores_the_second(self) -> None:
        manifests = self.three_versions()
        newest = manifests[2].snapshot_id
        self.bucket.remove_raw(self.manifest_key(newest))
        self.assertTrue(self.bucket.exists(snapshot_key(P, newest, "begin.json")))
        self.assertTrue(self.bucket.exists(blob_key(P, sha256_hex(b"third version"))))
        self.assert_second_of_three_is_restored(manifests, "no_manifest")

    def test_newest_of_three_with_a_checksum_mismatch_restores_the_second(self) -> None:
        manifests = self.three_versions()
        self.bucket.corrupt(blob_key(P, sha256_hex(b"third version")))
        self.assert_second_of_three_is_restored(manifests, "checksum_mismatch")

    def test_wrong_size_and_missing_blob_are_skipped(self) -> None:
        first = self.good_snap()
        (self.home / "memories" / "MEMORY.md").write_bytes(b"second version")
        second = self.good_snap(first)
        (self.home / "memories" / "MEMORY.md").write_bytes(b"third version")
        third = self.good_snap(second)
        self.bucket.remove_raw(blob_key(P, sha256_hex(b"third version")))
        wrong_size = tuple(
            dataclasses.replace(item, size=item.size + 1) if item.path == "SOUL.md" else item
            for item in second.files
        )
        self.store_manifest(dataclasses.replace(second, files=wrong_size))
        report = self.restore(self.fresh())
        self.assertEqual(report.snapshot_id, first.snapshot_id)
        self.assertEqual(
            report.skipped,
            (
                SkippedSnapshot(third.snapshot_id, "blob_missing"),
                SkippedSnapshot(second.snapshot_id, "checksum_mismatch"),
            ),
        )

    def test_manifest_self_checksum_mismatch_is_skipped(self) -> None:
        first = self.good_snap()
        second = self.good_snap(first)
        key = self.manifest_key(second.snapshot_id)
        body = json.loads(self.bucket.raw(key))
        body["files"][0]["size"] += 1
        self.bucket.set_raw(key, snapshot.canonical_json(body))
        report = self.restore(self.fresh())
        self.assertEqual(
            (report.outcome, report.snapshot_id), (OUTCOME_RESTORED, first.snapshot_id)
        )
        self.assertEqual(report.skipped, (SkippedSnapshot(second.snapshot_id, "manifest_invalid"),))

    def test_corrupt_sqlite_blob_is_skipped(self) -> None:
        first = self.good_snap()
        valid = self.bucket.raw(blob_key(P, entry_of(first, "state.db").sha256))
        damaged = bytearray(valid)
        damaged[4096 : 4096 + 64] = b"\xff" * 64
        cases = {"not a database": b"this is not a database " * 64, "damaged page": bytes(damaged)}
        for name, content in cases.items():
            with self.subTest(case=name):
                # The blob matches its checksum, so only the integrity check can catch it.
                self.bucket.set_raw(blob_key(P, sha256_hex(content)), content)
                files = tuple(
                    dataclasses.replace(item, sha256=sha256_hex(content), size=len(content))
                    if item.path == "state.db"
                    else item
                    for item in first.files
                )
                self.clock.advance(5.0)
                crafted_id = next_snapshot_id(self.clock(), self.boot_id)
                self.store_manifest(dataclasses.replace(first, snapshot_id=crafted_id, files=files))
                target = self.fresh("target-" + name.replace(" ", "-"))
                report = self.restore(target)
                self.assertEqual(report.snapshot_id, first.snapshot_id)
                self.assertEqual(
                    report.skipped[0], SkippedSnapshot(crafted_id, "sqlite_integrity_failed")
                )
                self.assertTrue(sqlite_integrity_ok(target.home / "state.db"))
                self.bucket.remove_raw(self.manifest_key(crafted_id))

    def test_no_bucket_unavailable_bucket_and_empty_bucket_let_the_boot_continue(self) -> None:
        target = self.fresh()
        target.home.mkdir(parents=True)
        (target.home / "memories").mkdir()
        (target.home / "memories" / "MEMORY.md").write_bytes(b"local state stays")
        before = fakes.tree_digest(target.home, ignore_sqlite_sidecars=False)
        down = fakes.MemoryBucket()
        down.unavailable = True
        cases: dict[str, tuple[fakes.MemoryBucket | None, str]] = {
            "missing": (None, "no_bucket"),
            "unavailable": (down, "bucket_unavailable"),
            "empty": (fakes.MemoryBucket(), "no_snapshot_found"),
        }
        for name, (bucket, reason) in cases.items():
            with self.subTest(case=name):
                self.stream.truncate(0)
                self.stream.seek(0)
                report = restore_latest(target, bucket, logger=self.logger, clock=self.clock)
                self.assertEqual((report.outcome, report.reason), (OUTCOME_NONE, reason))
                self.assertEqual((report.snapshot_id, report.files_restored), ("", 0))
                self.assertEqual(
                    report.local_memory_before,
                    {"memories/MEMORY.md": "present", "memories/USER.md": "absent"},
                )
                boot, line = self.records()
                self.assertEqual((boot["kind"], line["kind"]), ("boot", "restore"))
                self.assertEqual(line["outcome"], "no snapshot restored")
                self.assertEqual(line["outcome"], LOG_TEXT_NONE)
                self.assertEqual(line["reason"], reason)
                self.assertIn('"outcome":"no snapshot restored"', self.stream.getvalue())
                self.assertEqual(
                    fakes.tree_digest(target.home, ignore_sqlite_sidecars=False), before
                )

    def test_missing_home_is_not_created_when_nothing_is_restored(self) -> None:
        target = self.fresh()
        report = restore_latest(target, None, logger=None)
        self.assertEqual(report.outcome, OUTCOME_NONE)
        self.assertFalse(target.home.exists())

    def test_only_incomplete_or_broken_snapshots_means_no_complete_snapshot(self) -> None:
        only = self.good_snap()
        self.bucket.corrupt(blob_key(P, entry_of(only, "SOUL.md").sha256))
        report = self.restore(self.fresh())
        self.assertEqual((report.outcome, report.reason), (OUTCOME_NONE, "no_complete_snapshot"))
        self.assertEqual(report.skipped, (SkippedSnapshot(only.snapshot_id, "checksum_mismatch"),))
        self.assertEqual(self.records("restore")[-1]["outcome"], "no snapshot restored")

    def test_failure_on_the_last_blob_leaves_every_target_unchanged(self) -> None:
        manifest = self.good_snap()
        target = self.fresh()
        for entry in manifest.files:
            path = target.home / entry.path
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"local version of " + entry.path.encode())
        before = fakes.tree_digest(target.home, ignore_sqlite_sidecars=False)
        last = blob_key(P, manifest.files[-1].sha256)
        self.bucket.fail_when(lambda op, name: op == "get" and name == last)
        report = self.restore(target)
        self.assertEqual((report.outcome, report.reason), (OUTCOME_NONE, "bucket_unavailable"))
        self.assertEqual(
            report.skipped, (SkippedSnapshot(manifest.snapshot_id, "bucket_unavailable"),)
        )
        self.assertEqual(fakes.tree_digest(target.home, ignore_sqlite_sidecars=False), before)
        for entry in manifest.files:
            self.assertGreater((target.home / entry.path).stat().st_size, 0)
        self.assertEqual(self.staging_leftovers(), [])
        gets = [name for op, name in self.bucket.calls() if op == "get" and "/blobs/" in name]
        self.assertEqual(len(gets), len(manifest.files), "every earlier blob had been downloaded")

    def test_stale_sidecars_are_removed_for_a_restored_database(self) -> None:
        self.good_snap()
        target = self.fresh()
        (target.home / "cron").mkdir(parents=True)
        stale = [
            target.home / "state.db-wal",
            target.home / "state.db-shm",
            target.home / "cron" / "executions.db-journal",
        ]
        (target.home / "state.db").write_bytes(b"old database bytes")
        for path in stale:
            path.write_bytes(b"stale sidecar of the old database")
        keep = target.home / "memories.md-wal"
        keep.write_bytes(b"not a sidecar of a restored database")
        self.restore(target)
        for path in stale:
            self.assertFalse(path.exists(), path.name)
        self.assertTrue(keep.exists())
        self.assertEqual(
            fakes.db_rows(target.home / "state.db"), fakes.db_rows(self.home / "state.db")
        )

    def test_path_traversal_in_a_manifest_is_rejected(self) -> None:
        first = self.good_snap()
        payload = b"planted outside the home"
        self.bucket.set_raw(blob_key(P, sha256_hex(payload)), payload)
        for path in (
            "../escaped.txt",
            "memories/../../escaped.txt",
            "/" + str(self.tmp / "abs.txt"),
        ):
            with self.subTest(path=path):
                self.clock.advance(5.0)
                crafted_id = next_snapshot_id(self.clock(), self.boot_id)
                evil = FileEntry(path, sha256_hex(payload), len(payload), 0o600, "file")
                self.store_manifest(
                    dataclasses.replace(first, snapshot_id=crafted_id, files=first.files + (evil,))
                )
                target = self.fresh("target-traversal")
                report = self.restore(target)
                self.assertEqual(report.snapshot_id, first.snapshot_id)
                self.assertEqual(report.skipped[0], SkippedSnapshot(crafted_id, "manifest_invalid"))
                self.bucket.remove_raw(self.manifest_key(crafted_id))
        planted = [p for p in self.tmp.rglob("*") if p.name in ("escaped.txt", "abs.txt")]
        self.assertEqual(planted, [])

    def test_manifest_cannot_install_files_outside_the_snapshot_set(self) -> None:
        first = self.good_snap()
        payload = b"import os  # planted code"
        self.bucket.set_raw(blob_key(P, sha256_hex(payload)), payload)
        planted = tuple(
            FileEntry(path, sha256_hex(payload), len(payload), 0o600, "file")
            for path in ("plugins/evil/__init__.py", "config.yaml", ".env", "state.db-wal")
        )
        self.clock.advance(5.0)
        crafted_id = next_snapshot_id(self.clock(), self.boot_id)
        self.store_manifest(
            dataclasses.replace(first, snapshot_id=crafted_id, files=first.files + planted)
        )
        target = self.fresh()
        report = self.restore(target)
        self.assertEqual((report.outcome, report.snapshot_id), (OUTCOME_RESTORED, crafted_id))
        self.assertEqual(report.files_restored, len(fakes.INCLUDED_FILES))
        self.assertEqual(
            report.skipped_files,
            tuple(SkippedEntry(item.path, "not_in_snapshot_set") for item in planted),
        )
        for item in planted:
            self.assertFalse((target.home / item.path).exists(), item.path)

    def test_restore_does_not_write_through_a_symlinked_directory(self) -> None:
        self.good_snap()
        target = self.fresh()
        elsewhere = self.tmp / "elsewhere"
        elsewhere.mkdir()
        target.home.mkdir(parents=True)
        os.symlink(elsewhere, target.home / "memories")
        report = self.restore(target)
        self.assertEqual(report.outcome, OUTCOME_RESTORED)
        self.assertEqual(os.listdir(elsewhere), [])
        self.assertEqual(
            report.skipped_files,
            (
                SkippedEntry("memories/MEMORY.md", "unsafe_target"),
                SkippedEntry("memories/USER.md", "unsafe_target"),
            ),
        )
        self.assertEqual(report.files_restored, len(fakes.INCLUDED_FILES) - 2)

    def test_extra_file_round_trip(self) -> None:
        node_state = self.tmp / "tailscale" / "node.state"
        node_state.parent.mkdir()
        node_state.write_bytes(b'{"synthetic": "node state"}')
        extra = {"A3_STATE_EXTRA_FILES": f"tailscale={node_state}"}
        source = fakes.make_settings(self.home, self.tmp / "run", extra)
        result = self.snap(settings=source)
        assert result.manifest is not None
        entry = result.manifest.entry("extra/tailscale")
        assert entry is not None
        self.assertEqual((entry.kind, entry.size), ("file", node_state.stat().st_size))
        self.assertTrue(policy.is_immediate("extra/tailscale"))
        self.assertTrue(policy.is_immediate("auth.json"))
        self.assertFalse(policy.is_immediate("memories/MEMORY.md"))

        restored_state = self.tmp / "new-machine" / "ts" / "node.state"
        target = self.fresh(env={"A3_STATE_EXTRA_FILES": f"tailscale={restored_state}"})
        report = self.restore(target)
        self.assertEqual(report.files_restored, len(fakes.INCLUDED_FILES) + 1)
        self.assertEqual(restored_state.read_bytes(), node_state.read_bytes())
        self.assertEqual(stat.S_IMODE(os.lstat(restored_state).st_mode), 0o600)
        self.assertFalse((target.home / "extra").exists())

        unconfigured = self.fresh("target-without-extra")
        report = self.restore(unconfigured)
        self.assertEqual(report.outcome, OUTCOME_RESTORED)
        self.assertEqual(report.files_restored, len(fakes.INCLUDED_FILES))
        self.assertEqual(
            report.skipped_files, (SkippedEntry("extra/tailscale", "extra_not_configured"),)
        )
        self.assertFalse((unconfigured.home / "extra").exists())
        self.assertEqual(
            self.records("restore")[-1]["skipped_files"], ["extra/tailscale:extra_not_configured"]
        )

    def test_restore_works_when_the_parent_of_the_home_is_read_only(self) -> None:
        manifest = self.good_snap()
        target = self.fresh()
        target.home.mkdir(parents=True)
        os.chmod(target.home.parent, 0o500)
        self.addCleanup(os.chmod, target.home.parent, 0o700)
        report = self.restore(target)
        self.assertEqual(report.outcome, OUTCOME_RESTORED)
        self.assert_tree_equals_snapshot(target.home, manifest)
        self.assertEqual(self.staging_leftovers(), [])
        self.assertEqual(os.listdir(target.home.parent), ["hermes-home"])

    def test_stale_staging_directory_of_a_dead_process_is_removed(self) -> None:
        self.good_snap()
        target = self.fresh()
        target.home.mkdir(parents=True)
        stale = target.home.parent / ".a3-restore-20200101T000000Z-000000-999999999"
        stale.mkdir()
        (stale / "f000000").write_bytes(b"left behind")
        self.restore(target)
        self.assertFalse(stale.exists())

    def test_unexpected_error_is_reported_not_raised(self) -> None:
        self.good_snap()
        with mock.patch("a3_state.restore._stage", side_effect=RuntimeError("boom")):
            report = self.restore(self.fresh())
        self.assertEqual((report.outcome, report.reason), (OUTCOME_NONE, "internal_error"))
        line = self.records("restore")[-1]
        self.assertEqual(
            (line["outcome"], line["error_type"]), ("no snapshot restored", "RuntimeError")
        )
        self.assertEqual(self.staging_leftovers(), [])


class PairingLayoutTests(StateCase):
    """Hermes v0.22.7 keeps pairing approvals in ``platforms/pairing`` (legacy: ``pairing``)."""

    def test_both_pairing_locations_are_in_the_set_and_nothing_else_of_platforms(self) -> None:
        for rel in (
            "platforms/pairing/telegram-approved.json",
            "platforms/pairing/telegram-pending.json",
            "platforms/pairing/_rate_limits.json",
            "pairing/telegram-approved.json",
        ):
            with self.subTest(rel=rel):
                self.assertEqual(policy.classify(rel), "file")
        for rel in (
            "platforms/other/state.json",
            "platforms/pairing",
            "platforms/telegram-approved.json",
            "platforms/pairing/telegram-approved.json.lock",
            "platforms/pairing/x.db-wal",
            "platforms-pairing/x.json",
        ):
            with self.subTest(rel=rel):
                self.assertIsNone(policy.classify(rel))
        self.assertEqual(policy.classify("platforms/pairing/store.db"), "file", "not SQLite")

    def test_approvals_of_a_fresh_container_survive_a_restart(self) -> None:
        # The layout of a fresh home: an empty legacy directory, the store under platforms/.
        self.assertEqual(os.listdir(self.home / "pairing"), [])
        approved = self.home / "platforms" / "pairing" / "telegram-approved.json"
        approved.write_text(json.dumps({"1001": {"user_name": "synthetic"}}), encoding="ascii")
        (approved.parent / "telegram-pending.json").write_text("{}", encoding="ascii")
        rels = [item.rel for item in policy.plan_files(self.home, {})]
        self.assertIn("platforms/pairing/telegram-approved.json", rels)
        self.assertIn("platforms/pairing/telegram-pending.json", rels)
        self.assertFalse([rel for rel in rels if rel.startswith("platforms/other/")])
        self.good_snap()
        target = self.fresh()
        self.assertEqual(self.restore(target).outcome, OUTCOME_RESTORED)
        restored = target.home / "platforms" / "pairing" / "telegram-approved.json"
        self.assertEqual(restored.read_bytes(), approved.read_bytes())
        self.assertFalse((target.home / "platforms" / "other").exists())
        self.assertFalse((target.home / "pairing").exists(), "the legacy directory stays unused")

    def test_a_symlinked_platforms_directory_is_not_followed(self) -> None:
        outside = self.tmp / "outside-platforms"
        (outside / "pairing").mkdir(parents=True)
        (outside / "pairing" / "telegram-approved.json").write_text("{}", encoding="ascii")
        shutil.rmtree(self.home / "platforms")
        os.symlink(outside, self.home / "platforms")
        rels = [item.rel for item in policy.plan_files(self.home, {})]
        self.assertFalse([rel for rel in rels if rel.startswith("platforms/")])


class UnsupportedPathTests(StateCase):
    """One file whose path a manifest cannot carry must not disable persistence."""

    DIRECTORIES = ("plugin-data/p", "pairing", "platforms/pairing", "pending/sub")

    def daemon(self) -> SyncDaemon:
        return SyncDaemon(self.settings, self.bucket, self.logger, self.clock)

    def check_excluded_and_reported(self, directory: str, name: str) -> None:
        odd = self.home / directory / name
        odd.parent.mkdir(parents=True, exist_ok=True)
        odd.write_bytes(b'{"odd": true}')
        printable = policy.printable_path(f"{directory}/{name}")
        self.assertTrue(printable.isascii())
        self.assertEqual(policy.unsupported_paths(self.home), [printable])
        self.assertNotIn(f"{directory}/{name}", [i.rel for i in policy.plan_files(self.home, {})])

        memory = self.home / "memories" / "MEMORY.md"
        daemon = self.daemon()
        ids: list[str] = []
        for number in range(1, 5):
            memory.write_bytes(f"v{number}\n".encode("ascii"))
            self.clock.advance(400)
            result = daemon.poll_once(force=True)
            assert result is not None
            self.assertTrue(result.ok, result.error)
            self.assertIn(SkippedEntry(printable, "unsupported_path"), result.skipped)
            assert result.manifest is not None
            self.assertEqual(
                {item.path for item in result.manifest.files}, set(fakes.INCLUDED_FILES)
            )
            ids.append(result.snapshot_id)
        self.assertEqual(ids, sorted(set(ids)), "every snapshot advanced")
        status = daemon.status()
        self.assertEqual((status["snapshots"], status["queued"], status["pending"]), (4, 0, False))
        self.assertIsNone(daemon.poll_once(force=True), "the odd file is not an endless change")
        logged = self.records("snapshot")[-1]["skipped_files"]
        assert isinstance(logged, list)
        self.assertIn(clean_string(f"{printable}:unsupported_path"), logged)

        target = self.fresh("target-" + directory.replace("/", "-"))
        report = self.restore(target)
        self.assertEqual((report.outcome, report.snapshot_id), (OUTCOME_RESTORED, ids[-1]))
        self.assertEqual(report.skipped, ())
        self.assertEqual((target.home / "memories" / "MEMORY.md").read_bytes(), b"v4\n")

    def test_a_non_ascii_file_name_is_left_out_and_reported(self) -> None:
        name = "caf" + chr(0xE9) + ".json"
        for directory in self.DIRECTORIES:
            with self.subTest(directory=directory):
                self.setUp()
                self.check_excluded_and_reported(directory, name)

    def test_an_over_long_path_is_left_out_and_reported(self) -> None:
        # The real limit is 1024 characters; a short one keeps the path creatable everywhere.
        self.assertEqual(policy.MAX_MANIFEST_PATH_CHARS, 1024)
        self.assertIsNone(policy.classify("plugin-data/" + "a" * 1013))
        self.assertEqual(policy.classify("plugin-data/" + "a" * 1012), "file")
        longest = max(len(rel) for rel in fakes.INCLUDED_FILES)
        for directory in self.DIRECTORIES:
            with self.subTest(directory=directory):
                self.setUp()
                with mock.patch.object(policy, "MAX_MANIFEST_PATH_CHARS", longest + 8):
                    self.check_excluded_and_reported(directory, "n" * (longest + 9) + ".json")

    def test_a_manifest_that_restore_would_reject_is_never_written(self) -> None:
        real = snapshot._capture

        def capture_with_a_bad_path(*args: Any) -> None:
            real(*args)
            args[5].append(
                snapshot._Captured(
                    FileEntry("plugin-data/caf" + chr(0xE9) + ".json", "0" * 64, 1, 0o600, "file"),
                    data=b"x",
                )
            )

        with mock.patch.object(snapshot, "_capture", capture_with_a_bad_path):
            result = self.snap()
        self.assertEqual((result.ok, result.error), (False, "internal_error"))
        self.assertEqual(self.bucket.writes(), [], "not even begin.json or a blob")


class BlobReuseTests(StateCase):
    """The previous manifest is not proof that a blob is still in the bucket."""

    def test_a_reused_blob_that_is_gone_is_uploaded_again(self) -> None:
        first = self.good_snap()
        lost = blob_key(P, entry_of(first, "memories/MEMORY.md").sha256)
        self.bucket.remove_raw(lost)
        (self.home / "memories" / "USER.md").write_bytes(b"changed, so a snapshot is due")
        second = self.snap(first)
        self.assertTrue(second.ok, second.error)
        self.assertEqual(second.uploaded_blobs, 2, "the changed file and the lost blob")
        self.assertTrue(self.bucket.exists(lost))
        self.assertEqual(second.uploaded_blobs + second.reused_blobs, second.files)
        target = self.fresh()
        report = self.restore(target)
        self.assertEqual(
            (report.outcome, report.snapshot_id), (OUTCOME_RESTORED, second.snapshot_id)
        )
        self.assertEqual(report.skipped, ())
        self.assertEqual(
            (target.home / "memories" / "MEMORY.md").read_bytes(),
            (self.home / "memories" / "MEMORY.md").read_bytes(),
        )

    def test_a_lost_sqlite_blob_is_uploaded_again_from_a_fresh_copy(self) -> None:
        first = self.good_snap()
        lost = blob_key(P, entry_of(first, "state.db").sha256)
        self.bucket.remove_raw(lost)
        second = self.snap(first)
        self.assertTrue(second.ok, second.error)
        self.assertTrue(self.bucket.exists(lost))
        self.assertEqual(self.restore(self.fresh()).snapshot_id, second.snapshot_id)

    def test_a_carried_forward_file_whose_blob_is_gone_is_left_out_not_listed(self) -> None:
        first = self.good_snap()
        lost = blob_key(P, entry_of(first, "cron/executions.db").sha256)
        (self.home / "cron" / "executions.db").write_bytes(b"this is not a database " * 64)
        self.bucket.remove_raw(lost)
        second = self.snap(first)
        self.assertTrue(second.ok, second.error)
        assert second.manifest is not None
        self.assertIsNone(second.manifest.entry("cron/executions.db"))
        self.assertIn(SkippedEntry("cron/executions.db", "blob_missing"), second.skipped)
        self.assertEqual(second.carried_forward, 0)
        self.assertEqual(second.files, len(fakes.INCLUDED_FILES) - 1)
        report = self.restore(self.fresh())
        self.assertEqual(
            (report.outcome, report.snapshot_id), (OUTCOME_RESTORED, second.snapshot_id)
        )
        self.assertEqual(report.skipped, (), "restore does not reject the snapshot for the blob")

    def test_a_bucket_that_cannot_list_the_blobs_writes_no_manifest(self) -> None:
        first = self.good_snap()
        (self.home / "memories" / "USER.md").write_bytes(b"changed")
        self.bucket.fail_when(lambda op, name: op == "list" and name.endswith("/blobs/"))
        result = self.snap(first)
        self.assertEqual((result.ok, result.error), (False, "bucket_unavailable"))
        self.assertEqual(len(self.bucket.names(f"{P}/snapshots/")), 3, "begin.json only")

    def test_the_daemon_heals_a_snapshot_whose_blob_was_deleted(self) -> None:
        daemon = SyncDaemon(self.settings, self.bucket, self.logger, self.clock)
        first = daemon.poll_once()
        assert first is not None and first.manifest is not None
        lost = blob_key(P, entry_of(first.manifest, "memories/MEMORY.md").sha256)
        self.bucket.remove_raw(lost)
        (self.home / "memories" / "USER.md").write_bytes(b"another change")
        self.clock.advance(400)
        second = daemon.poll_once()
        assert second is not None
        self.assertTrue(second.ok, second.error)
        report = self.restore(self.fresh())
        self.assertEqual((report.snapshot_id, report.skipped), (second.snapshot_id, ()))


class RetentionSafetyTests(StateCase):
    """Prune never deletes what another writer, or a snapshot in flight, may still need."""

    def setUp(self) -> None:
        super().setUp()
        self.bucket = fakes.MemoryBucket(self.clock)

    def orphan(self, tag: str) -> str:
        name = blob_key(P, sha256_hex(tag.encode("ascii")))
        self.bucket.set_raw(name, tag.encode("ascii"))
        return name

    def test_a_young_blob_is_kept_and_an_old_one_is_deleted(self) -> None:
        self.good_snap()
        orphan = self.orphan("uploaded for a manifest that is not written yet")
        young = prune(self.settings, self.bucket, keep=5, logger=None, clock=self.clock)
        self.assertEqual((young.ok, young.deleted_blobs), (True, 0))
        self.assertTrue(self.bucket.exists(orphan))
        self.clock.advance(DEFAULT_GRACE_SECONDS - 10)
        self.assertEqual(
            prune(self.settings, self.bucket, keep=5, logger=None, clock=self.clock).deleted_blobs,
            0,
        )
        self.clock.advance(20)
        old = prune(self.settings, self.bucket, keep=5, logger=None, clock=self.clock)
        self.assertEqual(old.deleted_blobs, 1)
        self.assertFalse(self.bucket.exists(orphan))

    def test_an_unreadable_time_counts_as_young(self) -> None:
        self.assertIsNone(updated_epoch(""))
        self.assertIsNone(updated_epoch("not a time"))
        self.assertEqual(updated_epoch("2027-01-15T08:00:00.123Z"), 1_800_000_000.0)
        self.good_snap()
        orphan = self.orphan("no usable time")
        with mock.patch("a3_state.retention.updated_epoch", return_value=None):
            result = prune(self.settings, self.bucket, keep=5, logger=None, clock=self.clock)
        self.assertEqual(result.deleted_blobs, 0)
        self.assertTrue(self.bucket.exists(orphan))

    def test_an_unfinished_snapshot_of_another_writer_stops_blob_deletion(self) -> None:
        mine = self.good_snap()
        own = boot_suffix(self.boot_id)
        other = "20260101T000000Z-" + ("0" * 6 if own != "0" * 6 else "1" * 6)
        self.assertLess(other, mine.snapshot_id, "an id that sorts before the newest complete one")
        self.clock.advance(DEFAULT_GRACE_SECONDS + 60)  # every blob so far is old
        blob = self.orphan("B uploaded this for its coming manifest")
        self.bucket.set_raw(snapshot_key(P, other, "begin.json"), b"{}")
        self.clock.advance(60)
        # Grace 0: only the detection of the other writer protects the blob here.
        result = prune(
            self.settings,
            self.bucket,
            keep=5,
            logger=self.logger,
            own_suffix=own,
            clock=self.clock,
            grace_seconds=0,
        )
        self.assertEqual((result.ok, result.foreign_writer), (True, False), "grace 0: not recent")
        self.assertFalse(self.bucket.exists(blob))

        blob = self.orphan("B uploaded this one as well")
        self.bucket.set_raw(snapshot_key(P, other, "begin.json"), b"{}")
        result = prune(
            self.settings, self.bucket, keep=5, logger=self.logger, own_suffix=own, clock=self.clock
        )
        self.assertEqual(
            (result.ok, result.foreign_writer, result.deleted_blobs, result.deleted_incomplete),
            (True, True, 0, 0),
        )
        self.assertTrue(self.bucket.exists(blob))
        self.assertTrue(self.bucket.exists(snapshot_key(P, other, "begin.json")))
        lines = [row for row in self.records("sync") if row["event"] == "foreign_writer"]
        self.assertEqual((len(lines), lines[0]["count"]), (1, 1))

        # Once that directory is old (its writer is gone) it is cleaned up as before.
        self.clock.advance(DEFAULT_GRACE_SECONDS + 1)
        later = prune(
            self.settings, self.bucket, keep=5, logger=None, own_suffix=own, clock=self.clock
        )
        self.assertEqual((later.foreign_writer, later.deleted_incomplete), (False, 1))
        self.assertFalse(self.bucket.exists(blob))

    def test_a_newer_complete_snapshot_of_another_writer_stops_blob_deletion(self) -> None:
        mine = self.good_snap()
        self.clock.advance(DEFAULT_GRACE_SECONDS + 60)
        blob = self.orphan("old and unreferenced")
        self.clock.advance(DEFAULT_GRACE_SECONDS + 60)
        other_boot = self.boot_id + "-other"
        (self.home / "memories" / "USER.md").write_bytes(b"written by the other writer")
        theirs = take_snapshot(
            self.settings,
            self.bucket,
            previous=mine,
            logger=None,
            clock=self.clock,
            boot_id=other_boot,
            spool_dir=self.settings.spool_dir,
        )
        self.assertTrue(theirs.ok)
        self.assertGreater(theirs.snapshot_id, mine.snapshot_id)
        self.clock.advance(DEFAULT_GRACE_SECONDS + 60)
        result = prune(
            self.settings,
            self.bucket,
            keep=5,
            logger=None,
            own_suffix=boot_suffix(self.boot_id),
            clock=self.clock,
        )
        self.assertEqual((result.foreign_writer, result.deleted_blobs), (True, 0))
        self.assertTrue(self.bucket.exists(blob))
        # The same listing seen by the writer of the newest snapshot: nothing foreign.
        result = prune(
            self.settings,
            self.bucket,
            keep=5,
            logger=None,
            own_suffix=boot_suffix(other_boot),
            clock=self.clock,
        )
        self.assertEqual((result.foreign_writer, result.deleted_blobs), (False, 1))


class RestoreWaitTests(StateCase):
    """A bucket that does not answer is retried; a bad snapshot is not."""

    def setUp(self) -> None:
        super().setUp()
        self.sleeps: list[float] = []

    def target(self, name: str = "target", wait: str = "60") -> Settings:
        env = {"A3_STATE_RESTORE_WAIT_SECONDS": wait}
        return fakes.make_settings(self.tmp / name / "hermes-home", self.tmp / name / "rt", env)

    def restore_with_wait(self, settings: Settings) -> RestoreReport:
        return restore_latest(
            settings, self.bucket, logger=self.logger, clock=self.clock, sleep=self.sleeps.append
        )

    def fail_first(self, count: int, op: str, name: str) -> None:
        left = {"count": count}

        def predicate(seen_op: str, seen_name: str) -> bool:
            if seen_op == op and seen_name == name and left["count"] > 0:
                left["count"] -= 1
                return True
            return False

        self.bucket.fail_when(predicate)

    def two_snapshots(self) -> tuple[Manifest, Manifest, str]:
        (self.home / "memories" / "MEMORY.md").write_bytes(b"v1\n")
        older = self.good_snap()
        (self.home / "memories" / "MEMORY.md").write_bytes(b"v1\nv2 NEW FACT\n")
        newer = self.good_snap(older)
        return older, newer, blob_key(P, sha256_hex(b"v1\nv2 NEW FACT\n"))

    def test_the_default_wait_is_sixty_seconds_and_a_bad_value_is_reported(self) -> None:
        base = {"HERMES_HOME": str(self.home), "A3_STATE_RUNTIME_DIR": str(self.tmp / "run")}
        self.assertEqual(load_settings(base).restore_wait_seconds, 60.0)
        zero = load_settings({**base, "A3_STATE_RESTORE_WAIT_SECONDS": "0"})
        self.assertEqual((zero.restore_wait_seconds, zero.problems), (0.0, ()))
        for bad in ("-1", "soon", "99999", "nan"):
            with self.subTest(bad=bad):
                settings = load_settings({**base, "A3_STATE_RESTORE_WAIT_SECONDS": bad})
                self.assertEqual(settings.restore_wait_seconds, 60.0)
                self.assertEqual(len(settings.problems), 1)

    def test_a_listing_that_fails_at_first_is_retried_and_the_restore_succeeds(self) -> None:
        manifest = self.good_snap()
        self.fail_first(3, "list", f"{P}/snapshots/")
        report = self.restore_with_wait(self.target())
        self.assertEqual(
            (report.outcome, report.snapshot_id), (OUTCOME_RESTORED, manifest.snapshot_id)
        )
        self.assertEqual(self.sleeps, [1.0, 2.0, 4.0])
        line = self.records("restore")[-1]
        self.assertEqual((line["attempt"], line["waited_ms"], line["degraded"]), (4, 7000, False))

    def test_the_wait_is_bounded_and_the_boot_continues(self) -> None:
        self.good_snap()
        self.bucket.unavailable = True
        target = self.target()
        report = self.restore_with_wait(target)
        self.assertEqual((report.outcome, report.reason), (OUTCOME_NONE, "bucket_unavailable"))
        self.assertEqual(self.sleeps, [1.0, 2.0, 4.0, 8.0, 8.0, 8.0, 8.0, 8.0, 8.0, 5.0])
        self.assertEqual(sum(self.sleeps), 60.0)
        self.assertFalse(target.home.exists())
        record = load_restore_record(target)
        assert record is not None
        self.assertEqual(
            (record.reason, record.head, record.prune_allowed), ("bucket_unavailable", "", False)
        )
        self.assertTrue(self.records("restore")[-1]["degraded"])

    def test_no_wait_configured_means_no_retry(self) -> None:
        self.bucket.unavailable = True
        report = self.restore_with_wait(self.target(wait="0"))
        self.assertEqual(report.reason, "bucket_unavailable")
        self.assertEqual(self.sleeps, [])

    def test_a_clock_that_runs_bounds_the_wait_too(self) -> None:
        self.bucket.unavailable = True

        def slow_sleep(seconds: float) -> None:
            self.sleeps.append(seconds)
            self.clock.advance(40.0)  # every pause, and the call after it, took far longer

        report = restore_latest(
            self.target(), self.bucket, logger=None, clock=self.clock, sleep=slow_sleep
        )
        self.assertEqual(report.reason, "bucket_unavailable")
        self.assertEqual(len(self.sleeps), 2, "80 seconds on the clock end a 60 second wait")

    def test_a_sleep_that_raises_ends_the_wait(self) -> None:
        self.bucket.unavailable = True

        def broken(_seconds: float) -> None:
            raise RuntimeError("no sleep here")

        report = restore_latest(
            self.target(), self.bucket, logger=None, clock=self.clock, sleep=broken
        )
        self.assertEqual((report.outcome, report.reason), (OUTCOME_NONE, "bucket_unavailable"))

    def test_a_blob_that_fails_at_first_is_retried_on_the_same_snapshot(self) -> None:
        _older, newer, new_blob = self.two_snapshots()
        self.fail_first(2, "get", new_blob)
        self.bucket.clear_logs()
        target = self.target()
        report = self.restore_with_wait(target)
        self.assertEqual(
            (report.outcome, report.snapshot_id), (OUTCOME_RESTORED, newer.snapshot_id)
        )
        self.assertEqual(report.skipped, (), "the newer snapshot was not given up")
        self.assertEqual(
            (target.home / "memories" / "MEMORY.md").read_bytes(), b"v1\nv2 NEW FACT\n"
        )
        self.assertEqual(self.sleeps, [1.0, 2.0])
        gets = [name for op, name in self.bucket.calls() if op == "get" and "/blobs/" in name]
        self.assertEqual(gets.count(new_blob), 3)
        self.assertEqual(len(gets), len(newer.files) + 2, "no other blob was downloaded twice")

    def test_a_manifest_that_fails_at_first_is_retried_on_the_same_snapshot(self) -> None:
        _older, newer, _blob = self.two_snapshots()
        self.fail_first(1, "get", self.manifest_key(newer.snapshot_id))
        report = self.restore_with_wait(self.target())
        self.assertEqual(
            (report.outcome, report.snapshot_id), (OUTCOME_RESTORED, newer.snapshot_id)
        )
        self.assertEqual(self.sleeps, [1.0])

    def test_a_missing_or_corrupt_blob_is_not_waited_for(self) -> None:
        older, newer, new_blob = self.two_snapshots()
        self.bucket.remove_raw(new_blob)
        report = self.restore_with_wait(self.target("missing"))
        self.assertEqual(
            (report.outcome, report.snapshot_id), (OUTCOME_RESTORED, older.snapshot_id)
        )
        self.assertEqual(report.skipped, (SkippedSnapshot(newer.snapshot_id, "blob_missing"),))
        self.assertEqual(self.sleeps, [], "a bad snapshot is skipped at once")
        record = load_restore_record(self.target("missing"))
        assert record is not None
        self.assertEqual((record.rejected, record.unread), ((newer.snapshot_id,), ()))

    def test_after_the_wait_the_older_snapshot_is_installed_and_the_record_says_unread(
        self,
    ) -> None:
        older, newer, new_blob = self.two_snapshots()
        self.bucket.fail_when(lambda op, name: op == "get" and name == new_blob)
        target = self.target()
        report = self.restore_with_wait(target)
        self.assertEqual(
            (report.outcome, report.snapshot_id), (OUTCOME_RESTORED, older.snapshot_id)
        )
        self.assertEqual(sum(self.sleeps), 60.0)
        record = load_restore_record(target)
        assert record is not None
        self.assertEqual(
            (record.head, record.unread, record.rejected),
            (older.snapshot_id, (newer.snapshot_id,), ()),
        )
        line = self.records("restore")[-1]
        self.assertEqual((line["degraded"], line["recorded"]), (True, True))

    def test_the_record_is_never_written_inside_the_home(self) -> None:
        self.good_snap()
        inside = dataclasses.replace(
            self.target(), runtime_dir=self.tmp / "target" / "hermes-home" / "rt"
        )
        report = restore_latest(inside, self.bucket, logger=self.logger, clock=self.clock)
        self.assertEqual(report.outcome, OUTCOME_RESTORED)
        self.assertFalse(inside.runtime_dir.exists())
        self.assertIsNone(load_restore_record(inside))
        self.assertFalse(self.records("restore")[-1]["recorded"])

    def test_the_record_file_is_private_and_holds_ids_only(self) -> None:
        manifest = self.good_snap()
        target = self.target()
        self.restore_with_wait(target)
        path = target.restore_record_path
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        body = json.loads(path.read_bytes())
        self.assertEqual(
            body,
            {
                "schema": 1,
                "outcome": "restored",
                "reason": "",
                "snapshot_id": manifest.snapshot_id,
                "head": manifest.snapshot_id,
                "unread": [],
                "rejected": [],
                "prune_allowed": True,
                "written_by": "restore",
            },
        )
        self.assertEqual(os.listdir(target.runtime_dir), ["restore-result.json"])


class KilledWriterWalTests(StateCase):
    """The snapshot of a database whose writer was killed leaves the home files as they are.

    A WAL with frames and no live connection is the state after the gateway was
    killed. A reader that could write would checkpoint it: rewrite ``state.db``
    and delete the ``-wal`` file. The sync process opens the database read-only.
    """

    ROWS = 300

    def kill_a_writer(self) -> None:
        script = (
            "import os, signal, sqlite3, sys\n"
            "connection = sqlite3.connect(sys.argv[1])\n"
            "connection.execute('PRAGMA wal_autocheckpoint=0')\n"
            "connection.executemany('INSERT INTO notes (body) VALUES (?)',\n"
            "    [('wal only row %d' % n,) for n in range(int(sys.argv[2]))])\n"
            "connection.commit()\n"
            "os.kill(os.getpid(), signal.SIGKILL)\n"
        )
        done = subprocess.run(
            [sys.executable, "-c", script, str(self.home / "state.db"), str(self.ROWS)],
            capture_output=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(done.returncode, -signal.SIGKILL, done.stderr)
        self.assertGreater((self.home / "state.db-wal").stat().st_size, 0, "frames in the WAL")

    def digests(self) -> dict[str, tuple[str, int]]:
        found: dict[str, tuple[str, int]] = {}
        for name in ("state.db", "state.db-wal"):
            data = (self.home / name).read_bytes()
            found[name] = (sha256_hex(data), len(data))
        return found

    def test_the_backup_reads_the_wal_and_leaves_both_files_byte_identical(self) -> None:
        self.kill_a_writer()
        before = self.digests()
        names_before = set(fakes.tree_digest(self.home, ignore_sqlite_sidecars=False))
        copy = self.tmp / "copy.db"
        self.assertTrue(snapshot._backup_sqlite(self.home / "state.db", copy))
        self.assertEqual(self.digests(), before, "state.db and its WAL were not touched")
        self.assertEqual(len(fakes.db_rows(copy)), 40 + self.ROWS, "the copy has the WAL rows")
        added = set(fakes.tree_digest(self.home, ignore_sqlite_sidecars=False)) - names_before
        self.assertLessEqual(added, {"state.db-shm"})

    def test_a_snapshot_and_a_daemon_poll_leave_both_files_byte_identical(self) -> None:
        self.kill_a_writer()
        before = self.digests()
        plain_before = fakes.tree_digest(self.home)
        names_before = set(fakes.tree_digest(self.home, ignore_sqlite_sidecars=False))
        self.good_snap()
        self.assertEqual(self.digests(), before)
        daemon = SyncDaemon(self.settings, self.bucket, self.logger, self.clock)
        for _ in range(2):
            self.clock.advance(400)
            daemon.poll_once(force=True)
        self.assertEqual(self.digests(), before)
        self.assertEqual(fakes.tree_digest(self.home), plain_before)
        added = set(fakes.tree_digest(self.home, ignore_sqlite_sidecars=False)) - names_before
        self.assertLessEqual(added, {"state.db-shm"})

        target = self.fresh()
        self.assertEqual(self.restore(target).outcome, OUTCOME_RESTORED)
        rows = fakes.db_rows(target.home / "state.db")
        self.assertEqual(len(rows), 40 + self.ROWS)
        self.assertEqual(rows[-1][1], f"wal only row {self.ROWS - 1}")


class EndToEndOverHttpTests(unittest.TestCase):
    def test_snapshot_and_restore_through_the_fake_storage_server(self) -> None:
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        server = fakes.FakeGcsServer(page_size=3, persist_dir=tmp / "objects").start()
        self.addCleanup(server.stop)
        home = fakes.make_home(tmp / "source")
        settings = fakes.make_settings(home, tmp / "run", server.env())
        writer = open_bucket(settings, "sync")
        result = take_snapshot(
            settings,
            writer,
            previous=None,
            logger=None,
            clock=fakes.ManualClock(),
            boot_id="boot-http",
            spool_dir=settings.spool_dir,
        )
        self.assertTrue(result.ok, result.error)
        writes = server.write_requests()
        self.assertEqual(len(writes), len(fakes.INCLUDED_FILES) + 2)
        self.assertTrue(writes[-1].name.endswith("/manifest.json"))
        self.assertEqual({item.user_agent for item in writes}, {f"a3-state/sync/{os.getpid()}"})

        server.stop()
        server.start()
        target = fakes.make_settings(tmp / "target" / "hermes-home", tmp / "run", server.env())
        server.clear_requests()
        report = restore_latest(target, open_bucket(target, "restore"), logger=None)
        self.assertEqual(
            (report.outcome, report.snapshot_id), (OUTCOME_RESTORED, result.snapshot_id)
        )
        self.assertEqual(report.files_restored, len(fakes.INCLUDED_FILES))
        self.assertEqual(server.write_requests(), [], "restore never writes to the bucket")
        for rel in fakes.INCLUDED_FILES:
            if rel in fakes.SQLITE_FILES:
                self.assertEqual(fakes.db_rows(target.home / rel), fakes.db_rows(home / rel), rel)
            else:
                self.assertEqual((target.home / rel).read_bytes(), (home / rel).read_bytes(), rel)

        server.set_unavailable(True)
        again = fakes.make_settings(tmp / "target2" / "hermes-home", tmp / "run", server.env())
        stream = io.StringIO()
        down = restore_latest(again, open_bucket(again, "restore"), logger=JsonLogger(stream))
        self.assertEqual((down.outcome, down.reason), (OUTCOME_NONE, "bucket_unavailable"))
        self.assertIn('"outcome":"no snapshot restored"', stream.getvalue())
        self.assertNotIn(fakes.TOKEN_SENTINEL, stream.getvalue())


class RestoreCommandWithoutABucketTests(unittest.TestCase):
    """``python -m a3_state restore`` when there is no bucket to read (T-MEM-02).

    The command must return 0 and say "no snapshot restored", so that the boot
    goes on with the local state. The bucket is absent in two ways: no bucket
    name is configured, and the configured name does not exist (the fake
    Cloud Storage server answers 404 for a bucket it does not hold).
    """

    LOCAL = b"local state stays"

    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = self.tmp / "hermes-home"
        (self.home / "memories").mkdir(parents=True)
        (self.home / "memories" / "MEMORY.md").write_bytes(self.LOCAL)
        self.before = fakes.tree_digest(self.home, ignore_sqlite_sidecars=False, directories=True)
        self.env = {
            "HERMES_HOME": str(self.home),
            "A3_STATE_RUNTIME_DIR": str(self.tmp / "run"),
            "A3_STATE_RESTORE_WAIT_SECONDS": "0",
        }

    def run_restore(self, env: dict[str, str]) -> dict[str, object]:
        """Run the command in this process and return its restore line."""
        out = io.StringIO()
        self.assertEqual(state_main(["restore"], env=env, stdout=out), 0, out.getvalue())
        rows = [json.loads(line) for line in out.getvalue().splitlines()]
        kinds = [row["kind"] for row in rows]
        self.assertEqual(kinds.count("restore"), 1, kinds)
        self.assertLess(kinds.index("boot"), kinds.index("restore"))
        self.assertIn('"outcome":"no snapshot restored"', out.getvalue())
        line: dict[str, object] = rows[kinds.index("restore")]
        return line

    def assert_nothing_restored(self, line: dict[str, object], reason: str) -> None:
        self.assertEqual(line["outcome"], "no snapshot restored")
        self.assertEqual(line["outcome"], LOG_TEXT_NONE)
        self.assertEqual((line["reason"], line["snapshot_id"]), (reason, ""))
        self.assertEqual(line["files_restored"], 0)
        after = fakes.tree_digest(self.home, ignore_sqlite_sidecars=False, directories=True)
        self.assertEqual(after, self.before, "the local state is left as it was")
        self.assertEqual((self.home / "memories" / "MEMORY.md").read_bytes(), self.LOCAL)

    def test_no_bucket_configured_returns_zero_and_reports_no_snapshot_restored(self) -> None:
        for name, extra in {"unset": {}, "empty": {"A3_STATE_BUCKET": ""}}.items():
            with self.subTest(bucket=name):
                self.assert_nothing_restored(self.run_restore({**self.env, **extra}), "no_bucket")

    def test_a_bucket_that_answers_404_returns_zero_and_reports_no_snapshot_restored(self) -> None:
        server = fakes.FakeGcsServer().start()
        self.addCleanup(server.stop)
        # A complete snapshot exists in the bucket the server holds, so "nothing
        # restored" below can only come from the bucket name that does not exist.
        source = fakes.make_home(self.tmp / "source")
        writer = fakes.make_settings(source, self.tmp / "run-source", server.env())
        taken = take_snapshot(
            writer,
            open_bucket(writer, "sync"),
            previous=None,
            logger=None,
            clock=fakes.ManualClock(),
            boot_id="boot-404",
            spool_dir=writer.spool_dir,
        )
        self.assertTrue(taken.ok, taken.error)
        server.clear_requests()

        env = {**self.env, **server.env(), "A3_STATE_BUCKET": "a3-no-such-bucket"}
        line = self.run_restore(env)
        self.assert_nothing_restored(line, "bucket_unavailable")
        listings = [item for item in server.requests() if item.path != fakes.TOKEN_PATH]
        self.assertGreaterEqual(len(listings), 1)
        self.assertEqual({item.status for item in listings}, {404})
        self.assertEqual(server.write_requests(), [], "restore never writes to the bucket")

    def test_the_command_as_a_process_exits_zero_without_a_bucket(self) -> None:
        src = Path(__file__).resolve().parents[2] / "src"
        env = {
            **self.env,
            "PATH": os.environ.get("PATH", ""),
            "PYTHONPATH": str(src),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        done = subprocess.run(
            [sys.executable, "-m", "a3_state", "restore"],
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
            cwd=str(self.tmp),
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        rows = [json.loads(line) for line in done.stdout.splitlines() if line.strip()]
        line = next(row for row in rows if row["kind"] == "restore")
        self.assert_nothing_restored(line, "no_bucket")


class RetentionTests(StateCase):
    def make_history(self, count: int) -> list[Manifest]:
        history: list[Manifest] = []
        previous: Manifest | None = None
        for index in range(count):
            (self.home / "memories" / "MEMORY.md").write_bytes(f"version {index}".encode())
            previous = self.good_snap(previous)
            history.append(previous)
        return history

    def test_keeps_the_newest_and_deletes_older_snapshots_and_orphan_blobs(self) -> None:
        history = self.make_history(5)
        self.bucket.set_raw(f"{P}/markers/a3-briefing/2027-01-15T08-00.claim", b"claim")
        self.bucket.set_raw(f"{P}/markers/a3-briefing/2027-01-15T08-00.done", b"done")
        self.bucket.set_raw(f"{P}/blobs/" + "f" * 64, b"orphan")
        self.bucket.clear_logs()
        # Without the grace period: a young blob is kept (see the grace test below).
        result = prune(self.settings, self.bucket, keep=2, logger=self.logger, grace_seconds=0)
        self.assertTrue(result.ok)
        self.assertEqual((result.kept_snapshots, result.deleted_snapshots), (2, 3))
        self.assertEqual(result.deleted_incomplete, 0)
        self.assertEqual(result.deleted_blobs, 4, "three old memory versions and the orphan")
        kept_ids = {name.split("/")[2] for name in self.bucket.names(f"{P}/snapshots/")}
        self.assertEqual(kept_ids, {history[3].snapshot_id, history[4].snapshot_id})
        blobs = {name.rsplit("/", 1)[1] for name in self.bucket.names(f"{P}/blobs/")}
        self.assertEqual(blobs, set(history[3].digests() | history[4].digests()))
        self.assertEqual(len(self.bucket.names(f"{P}/markers/")), 2, "markers are never deleted")
        touched = [name for _op, name in self.bucket.calls() if "/markers/" in name]
        self.assertEqual(touched, [], "markers are never even listed")
        line = self.records("sync")[-1]
        self.assertEqual(
            (line["event"], line["deleted_snapshots"], line["deleted_blobs"]), ("prune", 3, 4)
        )

        target = self.fresh()
        report = self.restore(target)
        self.assertEqual(report.snapshot_id, history[4].snapshot_id)
        self.assertEqual((target.home / "memories" / "MEMORY.md").read_bytes(), b"version 4")
        self.bucket.remove_raw(self.manifest_key(history[4].snapshot_id))
        older = self.restore(self.fresh("target-older"))
        self.assertEqual(older.snapshot_id, history[3].snapshot_id, "the kept older one is whole")

    def test_incomplete_snapshots_older_than_the_newest_complete_are_deleted(self) -> None:
        first = self.good_snap()
        self.bucket.fail_when(lambda op, name: op == "put" and name.endswith("manifest.json"))
        (self.home / "memories" / "MEMORY.md").write_bytes(b"lost attempt")
        old_incomplete = self.snap(first)
        self.bucket.fail_when(None)
        (self.home / "memories" / "MEMORY.md").write_bytes(b"final text")
        newest = self.good_snap(first)
        self.bucket.fail_when(lambda op, name: op == "put" and name.endswith("manifest.json"))
        new_incomplete = self.snap(newest)
        self.bucket.fail_when(None)
        result = prune(self.settings, self.bucket, keep=5, logger=None, grace_seconds=0)
        self.assertEqual((result.ok, result.kept_snapshots), (True, 2))
        self.assertEqual((result.deleted_snapshots, result.deleted_incomplete), (0, 1))
        ids = {name.split("/")[2] for name in self.bucket.names(f"{P}/snapshots/")}
        self.assertEqual(ids, {first.snapshot_id, newest.snapshot_id, new_incomplete.snapshot_id})
        self.assertNotIn(old_incomplete.snapshot_id, ids)
        self.assertFalse(self.bucket.exists(blob_key(P, sha256_hex(b"lost attempt"))))

    def test_manifest_is_deleted_before_the_rest_of_a_snapshot(self) -> None:
        history = self.make_history(2)
        self.bucket.clear_logs()
        prune(self.settings, self.bucket, keep=1, logger=None)
        deletes = [name for op, name in self.bucket.writes() if op == "delete"]
        self.assertEqual(deletes[0], self.manifest_key(history[0].snapshot_id))
        self.assertEqual(deletes[1], snapshot_key(P, history[0].snapshot_id, "begin.json"))

    def test_bucket_failure_while_reading_a_kept_manifest_deletes_nothing(self) -> None:
        history = self.make_history(3)
        names_before = self.bucket.names()
        kept_manifest = self.manifest_key(history[1].snapshot_id)
        self.bucket.fail_when(lambda op, name: op == "get" and name == kept_manifest)
        result = prune(self.settings, self.bucket, keep=2, logger=self.logger)
        self.assertEqual((result.ok, result.error), (False, "bucket_unavailable"))
        self.assertEqual(self.bucket.names(), names_before)
        self.assertEqual((result.deleted_snapshots, result.deleted_blobs), (0, 0))

    def test_nothing_complete_or_no_bucket_deletes_nothing(self) -> None:
        self.bucket.set_raw(f"{P}/blobs/" + "e" * 64, b"blob of a first snapshot in progress")
        self.bucket.set_raw(snapshot_key(P, "20270101T000000Z-aaaaaa", "begin.json"), b"{}")
        result = prune(self.settings, self.bucket, keep=1, logger=None)
        self.assertEqual((result.ok, result.kept_snapshots, result.deleted_blobs), (True, 0, 0))
        self.assertEqual(len(self.bucket.names()), 2)
        missing = prune(self.settings, None, keep=1, logger=self.logger)
        self.assertEqual((missing.ok, missing.error), (False, "no_bucket"))
        self.bucket.unavailable = True
        down = prune(self.settings, self.bucket, keep=1, logger=None)
        self.assertEqual((down.ok, down.error), (False, "bucket_unavailable"))

    def test_keep_below_one_still_keeps_the_newest(self) -> None:
        history = self.make_history(2)
        result = prune(self.settings, self.bucket, keep=0, logger=None)
        self.assertEqual((result.kept_snapshots, result.deleted_snapshots), (1, 1))
        self.assertEqual(latest_manifest(self.bucket, P), history[1])


if __name__ == "__main__":
    unittest.main()
