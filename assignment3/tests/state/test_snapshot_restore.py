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
import sqlite3
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from a3_state import policy, snapshot
from a3_state.bucket import open_bucket
from a3_state.config import Settings
from a3_state.logs import JsonLogger
from a3_state.restore import (
    LOG_TEXT_NONE,
    OUTCOME_NONE,
    OUTCOME_RESTORED,
    RestoreReport,
    SkippedSnapshot,
    restore_latest,
)
from a3_state.retention import prune
from a3_state.snapshot import (
    FileEntry,
    Manifest,
    ManifestError,
    SkippedEntry,
    SnapshotResult,
    blob_key,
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
        self.boot_id = "boot-" + self.id()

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
        boot = "boot-ids-" + self.id()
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
        self.assertNotEqual(
            (target.home / "memories" / "MEMORY.md").read_bytes(), b"second version"
        )
        self.assertEqual(self.staging_leftovers(), [])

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
        result = prune(self.settings, self.bucket, keep=2, logger=self.logger)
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
        result = prune(self.settings, self.bucket, keep=5, logger=None)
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
