"""Concurrent writers against a running sync daemon, and kills at the worst moments (T-MEM-03).

Four writer processes (two stand for cron jobs, two for message handlers) each
add 100 entries to ``memories/MEMORY.md`` with the Hermes write protocol (see
``memory_writer.py``, a test double), while the sync daemon, a fifth process,
takes snapshots into a fake Cloud Storage server on 127.0.0.1. Nothing here is
live evidence.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import signal
import sqlite3
import subprocess
import sys
import time
import unittest
from pathlib import Path

from a3_state.restore import OUTCOME_RESTORED, RestoreReport, restore_latest
from a3_state.snapshot import sqlite_integrity_ok

from . import fakes
from . import memory_writer as writer
from . import test_sync as helpers

P = "state"
MEMORY = "memories/MEMORY.md"
WRITER_SCRIPT = Path(__file__).resolve().parent / "memory_writer.py"
LABELS = ("cron-1", "cron-2", "handler-1", "handler-2")
ROUNDS = 100
ENTRY = re.compile(r"\A(cron-[12]|handler-[12]|solo-[a-z]) round (\d+)\Z")
SIDECARS = ("-wal", "-shm", "-journal")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class ConcurrencyCase(unittest.TestCase):
    def setUp(self) -> None:
        self.server = fakes.FakeGcsServer().start()
        self.addCleanup(self.server.stop)
        self.root = helpers.short_dir(self, "a3c")
        self.home = fakes.make_home(self.root)
        self.runtime = self.root / "rt"
        self.memory_path = self.home / MEMORY

    def spawn_daemon(self, **overrides: str) -> helpers.Daemon:
        settings = {
            "A3_STATE_POLL_SECONDS": "0.02",
            "A3_STATE_MIN_INTERVAL_SECONDS": "0.05",
            "A3_STATE_MAX_INTERVAL_SECONDS": "1",
            "A3_STATE_KEEP_SNAPSHOTS": "10000",
        }
        settings.update(overrides)
        env = helpers.child_env(self.home, self.runtime, self.server.env(), **settings)
        return helpers.Daemon(self, env)

    def spawn_writer(self, label: str, rounds: int, *extra: str) -> subprocess.Popen[str]:
        env = {"PATH": os.environ.get("PATH", ""), "PYTHONDONTWRITEBYTECODE": "1"}
        process = subprocess.Popen(
            [sys.executable, str(WRITER_SCRIPT), str(self.home), label, str(rounds), *extra],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=str(self.root),
        )
        self.addCleanup(self.reap, process)
        return process

    @staticmethod
    def reap(process: subprocess.Popen[str]) -> None:
        if process.poll() is None:
            process.kill()
        try:
            process.communicate(timeout=30)
        except (subprocess.TimeoutExpired, ValueError):
            pass

    def wait_ready(self, process: subprocess.Popen[str]) -> None:
        assert process.stdout is not None
        self.assertEqual(process.stdout.readline().strip(), "ready")

    def manifests(self) -> list[str]:
        return helpers.manifest_ids(self.server.object_names())

    def wait_manifests(self, daemon: helpers.Daemon, count: int) -> None:
        reached = fakes.wait_until(lambda: len(self.manifests()) >= count, 30.0, 0.02)
        self.assertTrue(reached, daemon.text())

    def manifest(self, snapshot_id: str) -> dict[str, dict[str, object]]:
        data = json.loads(self.server.get_object(f"{P}/snapshots/{snapshot_id}/manifest.json"))
        return {str(item["path"]): item for item in data["files"]}

    def memory_blob(self, snapshot_id: str) -> bytes:
        digest = str(self.manifest(snapshot_id)[MEMORY]["sha256"])
        data = self.server.get_object(f"{P}/blobs/{digest}")
        self.assertEqual(sha256(data), digest)
        return data

    def wait_latest_holds_local_memory(self, daemon: helpers.Daemon) -> str:
        local = sha256(self.memory_path.read_bytes())

        def copied() -> bool:
            ids = self.manifests()
            return bool(ids) and self.manifest(ids[-1])[MEMORY]["sha256"] == local

        self.assertTrue(fakes.wait_until(copied, 30.0, 0.02), daemon.text())
        return self.manifests()[-1]

    def hold_next_manifest(self) -> fakes.UploadHold:
        """Pause the next manifest upload: until the release no new snapshot can complete."""
        hold = self.server.hold_next_upload(lambda name: name.endswith("/manifest.json"))
        self.addCleanup(hold.release.set)
        return hold

    def assert_daemon_left_the_home_alone(
        self, before: dict[str, tuple[str, int, int]], writer_owned: frozenset[str] = frozenset()
    ) -> None:
        """Nothing in the home changed since ``before`` except what the writers own.

        ``before`` is a ``fakes.home_state`` taken before the daemon was started,
        so what the daemon does at boot and in its first snapshot is covered.
        Files, links, sidecars and directories are compared. The one stated
        exception (ADR 0050 point 4): SQLite itself may create or touch the
        ``-shm`` and an empty ``-wal`` sidecar of the WAL-mode database.
        """
        after = fakes.home_state(self.home)
        changes = fakes.home_changes(before, after)
        for rel in writer_owned:
            changes.pop(rel, None)
        self.assertLessEqual(set(changes), set(fakes.WAL_READER_SIDECARS), changes)
        if "state.db-wal" in after:
            self.assertEqual(after["state.db-wal"][1], 0, "the -wal sidecar is empty")

    def assert_whole_entries(self, data: bytes, allowed: set[str], where: str) -> list[str]:
        """The bytes are a whole memory file: complete, known, unique entries, in order."""
        text = data.decode("utf-8")
        entries = writer.parse_entries(text)
        self.assertEqual(writer.ENTRY_DELIMITER.join(entries), text, f"torn file in {where}")
        self.assertEqual(len(entries), len(set(entries)), f"duplicate entry in {where}")
        self.assertLessEqual(set(entries), allowed, f"unknown entry in {where}")
        rounds: dict[str, list[int]] = {}
        for entry in entries:
            match = ENTRY.fullmatch(entry)
            if match is None:
                self.assertIn(entry, fakes.MEMORY_ENTRIES, f"partial entry in {where}")
            else:
                rounds.setdefault(match.group(1), []).append(int(match.group(2)))
        for label, numbers in rounds.items():
            self.assertEqual(numbers, list(range(len(numbers))), f"{label} has a gap in {where}")
        return entries


class ConcurrentWritersTests(ConcurrencyCase):
    def test_four_writers_100_rounds_with_snapshots_running(self) -> None:
        # The baseline is taken before the daemon exists, so that a write into the
        # home at its boot or during its first snapshot would be seen as well.
        state_before = fakes.home_state(self.home)
        self.assertFalse(set(fakes.WAL_READER_SIDECARS) & set(state_before))
        self.assertIn("memories/", state_before)
        daemon = self.spawn_daemon()
        self.wait_manifests(daemon, 1)
        self.assertTrue(daemon.wait_ready())

        start_file = self.root / "go"
        writers = [
            self.spawn_writer(label, ROUNDS, "--pause-ms", "20", "--start-file", str(start_file))
            for label in LABELS
        ]
        for process in writers:
            self.wait_ready(process)
        snapshots_before = len(self.manifests())
        start_file.write_text("go\n", encoding="ascii")
        for process in writers:
            _out, err = process.communicate(timeout=120)
            self.assertEqual(process.returncode, 0, err)
        snapshots_during = len(self.manifests()) - snapshots_before

        # 1. No lost update: 4 x 100 entries, each exactly once.
        expected = {writer.entry_text(label, n) for label in LABELS for n in range(ROUNDS)}
        self.assertEqual(len(expected), 400)
        allowed = expected | set(fakes.MEMORY_ENTRIES)
        local_entries = self.assert_whole_entries(self.memory_path.read_bytes(), allowed, "local")
        self.assertEqual(len(local_entries), 400 + len(fakes.MEMORY_ENTRIES))
        self.assertEqual(set(local_entries), allowed, "lost updates")

        # 2. Snapshots really ran while the writers were writing.
        self.assertGreaterEqual(snapshots_during, 3, daemon.text())

        # 3. The snapshot after the writers finished holds the final file.
        self.wait_latest_holds_local_memory(daemon)
        daemon.signal(signal.SIGTERM)
        self.assertEqual(daemon.wait(), 0, daemon.text())
        last_id = self.manifests()[-1]
        self.assertEqual(
            self.manifest(last_id)[MEMORY]["sha256"], sha256(self.memory_path.read_bytes())
        )

        # 4. No completed snapshot holds a torn memory file.
        sizes: list[int] = []
        for snapshot_id in self.manifests():
            entries = self.assert_whole_entries(self.memory_blob(snapshot_id), allowed, snapshot_id)
            sizes.append(len(entries))
        self.assertEqual(sizes, sorted(sizes), "a later snapshot never holds fewer entries")
        self.assertEqual(sizes[-1], len(local_entries))

        # 5. The daemon was the only bucket writer.
        writes = self.server.write_requests()
        self.assertGreater(len(writes), 20)
        self.assertEqual({item.user_agent for item in writes}, {daemon.user_agent})

        # 6. The daemon wrote nothing into the home: apart from the memory file and
        # its lock file, which belong to the writers, no file changed, none was
        # added or removed and no directory was created (sidecar exception inside).
        self.assertEqual(
            fakes.home_changes(state_before, fakes.home_state(self.home))[MEMORY], "changed"
        )
        self.assert_daemon_left_the_home_alone(state_before, frozenset({MEMORY, MEMORY + ".lock"}))
        self.assertEqual(list((self.runtime / "spool").iterdir()), [], "spool copies are removed")

        # 7. The last snapshot restores to a tree equal to the local one.
        fresh = self.root / "restored" / "hermes-home"
        settings = fakes.make_settings(fresh, self.root / "rt-restore", self.server.env())
        report = restore_latest(settings, helpers.fast_bucket(settings, "restore"), logger=None)
        self.assertEqual((report.outcome, report.snapshot_id), (OUTCOME_RESTORED, last_id))
        self.assertEqual(report.files_restored, len(fakes.INCLUDED_FILES))
        self.assertEqual(set(fakes.tree_digest(fresh)), set(fakes.INCLUDED_FILES))
        for rel in fakes.INCLUDED_FILES:
            with self.subTest(restored=rel):
                if rel in fakes.SQLITE_FILES:
                    self.assertTrue(sqlite_integrity_ok(fresh / rel))
                    self.assertEqual(fakes.db_rows(fresh / rel), fakes.db_rows(self.home / rel))
                else:
                    self.assertEqual((fresh / rel).read_bytes(), (self.home / rel).read_bytes())
        self.assertEqual(
            {item.user_agent for item in self.server.write_requests()}, {daemon.user_agent}
        )


class HomeStateCheckTests(unittest.TestCase):
    """The "wrote nothing into the home" check sees each kind of write (a control)."""

    def test_each_kind_of_write_into_the_home_is_reported(self) -> None:
        root = helpers.short_dir(self, "a3h")
        home = fakes.make_home(root)
        wal = home / "state.db-wal"
        wal.write_bytes(b"")
        before = fakes.home_state(home)
        self.assertEqual(fakes.home_changes(before, fakes.home_state(home)), {})
        self.assertEqual(before["./"], (fakes.DIRECTORY_MARK, 0o700, 0))
        self.assertIn("cron/output/x/", before)
        self.assertNotIn("cron/output/x/", fakes.tree_digest(home))

        (home / "spool").mkdir()  # an empty directory
        (home / "memories" / "new.tmp").write_bytes(b"x")  # a new file
        (home / "gateway.pid").unlink()  # a removed file
        os.chmod(home / "logs", 0o755)  # a directory whose mode changed
        soul = home / "SOUL.md"
        stamp = os.lstat(soul).st_mtime_ns
        soul.write_bytes(soul.read_bytes())  # same bytes, written again
        os.utime(soul, ns=(stamp + 1_000_000_000, stamp + 1_000_000_000))
        wal.write_bytes(b"not empty any more")  # an existing sidecar
        (home / "cron" / "executions.db-journal").write_bytes(
            b""
        )  # a sidecar outside the exception
        self.assertEqual(
            fakes.home_changes(before, fakes.home_state(home)),
            {
                "SOUL.md": "changed",
                "cron/executions.db-journal": "added",
                "gateway.pid": "removed",
                "logs/": "changed",
                "memories/new.tmp": "added",
                "spool/": "added",
                "state.db-wal": "changed",
            },
        )


class NoLocalLockTests(unittest.TestCase):
    """T-MEM-03: no step relies on a local file lock for bucket safety.

    A static check of the source, not a behavioural proof: no module of
    ``a3_state`` imports a file-locking module or names a locking call or flag.
    (The only lock in these tests is in the writer double, ``memory_writer.py``,
    which stands for Hermes and is not part of ``a3_state``.)
    """

    MODULES = frozenset(
        {"fcntl", "msvcrt", "filelock", "portalocker", "lockfile", "oslo_concurrency"}
    )
    NAMES = frozenset(
        {"flock", "lockf", "locking", "LOCK_EX", "LOCK_SH", "LOCK_NB", "LOCK_UN"}
        | {"O_EXLOCK", "O_SHLOCK", "F_SETLK", "F_SETLKW", "F_OFD_SETLK", "F_OFD_SETLKW"}
    )

    def findings(self, tree: ast.AST) -> list[str]:
        found: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                found += [a.name for a in node.names if a.name.split(".")[0] in self.MODULES]
            elif isinstance(node, ast.ImportFrom):
                if (node.module or "").split(".")[0] in self.MODULES:
                    found.append(node.module or "")
                found += [alias.name for alias in node.names if alias.name in self.NAMES]
            elif isinstance(node, ast.Attribute) and node.attr in self.NAMES:
                found.append(node.attr)
            elif isinstance(node, ast.Name) and node.id in self.NAMES:
                found.append(node.id)
            elif isinstance(node, ast.Constant) and node.value in self.MODULES:
                found.append(str(node.value))  # importlib.import_module("fcntl")
        return found

    def test_no_module_of_the_state_package_uses_a_file_lock(self) -> None:
        package = helpers.SRC / "a3_state"
        modules = sorted(package.rglob("*.py"))
        names = {path.name for path in modules}
        self.assertGreaterEqual(len(modules), 10, "the walk covered the package")
        for expected in ("snapshot.py", "sync.py", "restore.py", "retention.py", "markers.py"):
            self.assertIn(expected, names)
        for path in modules:
            with self.subTest(module=path.name):
                tree = ast.parse(path.read_text(encoding="ascii"), filename=str(path))
                self.assertEqual(self.findings(tree), [])

    def test_the_check_recognises_each_form_of_lock_use(self) -> None:
        samples = (
            "import fcntl",
            "import os, msvcrt",
            "from fcntl import flock",
            "from filelock import FileLock",
            "import os\nos.lockf(3, os.F_LOCK, 0)",
            "import os\nos.open('x', os.O_RDWR | os.O_EXLOCK)",
            "import importlib\nimportlib.import_module('fcntl')",
            "from os import O_SHLOCK",
        )
        for source in samples:
            with self.subTest(source=source):
                self.assertTrue(self.findings(ast.parse(source)))
        self.assertEqual(self.findings(ast.parse("import os\nos.replace('a', 'b')")), [])
        self.assertTrue(self.findings(ast.parse(WRITER_SCRIPT.read_text(encoding="ascii"))))


class KillDuringWriteTests(ConcurrencyCase):
    def leftovers(self) -> list[str]:
        known = {"MEMORY.md", "MEMORY.md.lock", "USER.md", "MEMORY.md.bak.1700000000"}
        known.add(".mem_abc123.tmp")  # placed there by make_home
        return sorted(set(os.listdir(self.home / "memories")) - known)

    def restore_after_the_kill(
        self, name: str, allowed: set[str], expected_id: str, expected_memory: bytes
    ) -> RestoreReport:
        """What a new container would get right now, while the daemon is still running.

        The snapshot and the memory bytes are pinned: exactly ``expected_id``
        is restored and the restored memory file equals ``expected_memory``.
        """
        target = self.root / name / "hermes-home"
        settings = fakes.make_settings(target, self.root / name / "rt", self.server.env())
        report = restore_latest(settings, helpers.fast_bucket(settings, "restore"), logger=None)
        self.assertEqual((report.outcome, report.snapshot_id), (OUTCOME_RESTORED, expected_id))
        self.assertEqual(report.skipped_files, ())
        self.assertEqual((target / MEMORY).read_bytes(), expected_memory)
        self.assertEqual(report.files_restored, len(fakes.INCLUDED_FILES))
        # Exactly the snapshot set: no half-written temporary file and no lock file.
        self.assertEqual(set(fakes.tree_digest(target)), set(fakes.INCLUDED_FILES))
        self.assertEqual(
            sorted(os.listdir(target / "memories")), ["MEMORY.md", "USER.md"], "no leftover"
        )
        self.assert_whole_entries((target / MEMORY).read_bytes(), allowed, f"restore {name}")
        for rel in fakes.SQLITE_FILES:
            self.assertTrue(sqlite_integrity_ok(target / rel), rel)
        return report

    def test_a_writer_killed_in_the_middle_of_a_write_leaves_whole_entries(self) -> None:
        original = self.memory_path.read_bytes()
        daemon = self.spawn_daemon()
        self.wait_manifests(daemon, 1)
        # The previous complete snapshot: taken before any writer ran. The next manifest
        # is held back, so no later snapshot can complete before the restore below.
        previous_id = self.manifests()[0]
        self.assertEqual(self.memory_blob(previous_id), original)
        hold = self.hold_next_manifest()
        self.assertEqual(self.manifests(), [previous_id])
        start_file = self.root / "go"
        victim = self.spawn_writer(
            "solo-a", 50, "--kill-after", "20", "--pause-ms", "2", "--start-file", str(start_file)
        )
        partner = self.spawn_writer(
            "solo-b", 50, "--pause-ms", "2", "--start-file", str(start_file)
        )
        self.wait_ready(victim)
        self.wait_ready(partner)
        start_file.write_text("go\n", encoding="ascii")
        victim.communicate(timeout=60)
        _out, err = partner.communicate(timeout=60)
        self.assertEqual(victim.returncode, -signal.SIGKILL, "the writer killed itself mid-write")
        self.assertEqual(partner.returncode, 0, err)

        allowed = {writer.entry_text("solo-a", n) for n in range(20)}
        allowed |= {writer.entry_text("solo-b", n) for n in range(50)}
        allowed |= set(fakes.MEMORY_ENTRIES)
        entries = self.assert_whole_entries(self.memory_path.read_bytes(), allowed, "local")
        self.assertEqual(set(entries), allowed, "every finished round is there; round 20 is not")
        # The half-written temporary file is still on disk, and it never became the memory file.
        leftovers = self.leftovers()
        self.assertEqual(len(leftovers), 1, leftovers)
        self.assertTrue(leftovers[0].startswith(".mem_") and leftovers[0].endswith(".tmp"))
        partial = (self.home / "memories" / leftovers[0]).read_bytes()
        self.assertGreater(len(partial), 0)
        self.assertLess(len(partial), len(self.memory_path.read_bytes()))

        # A kill during a write leaves the previous complete snapshot restorable: restore
        # now, with the leftover still on disk and the daemon still running. The daemon
        # is in the middle of its next snapshot (the manifest is held), so the snapshot
        # restored is exactly the one completed before the kill, with its exact content.
        self.assertTrue(hold.reached.wait(30.0), daemon.text())
        self.assertEqual(self.manifests(), [previous_id])
        self.restore_after_the_kill("after-kill", allowed, previous_id, original)
        hold.release.set()

        # The lock died with the process: another writer gets through at once.
        late = self.spawn_writer("solo-c", 5)
        _out, err = late.communicate(timeout=60)
        self.assertEqual(late.returncode, 0, err)
        allowed |= {writer.entry_text("solo-c", n) for n in range(5)}

        # The next snapshot is complete, whole, and does not hold the leftover.
        last_id = self.wait_latest_holds_local_memory(daemon)
        self.assertEqual(
            set(self.assert_whole_entries(self.memory_blob(last_id), allowed, last_id)), allowed
        )
        self.assertEqual(set(self.manifest(last_id)), set(fakes.INCLUDED_FILES))
        for snapshot_id in self.manifests():
            self.assert_whole_entries(self.memory_blob(snapshot_id), allowed, snapshot_id)
        # The snapshot taken after the kill restores as well.
        self.assertEqual(self.manifests()[-1], last_id, "no file changed since")
        self.restore_after_the_kill(
            "after-next-snapshot", allowed, last_id, self.memory_path.read_bytes()
        )
        writes = {item.user_agent for item in self.server.write_requests()}
        self.assertEqual(writes, {daemon.user_agent}, "only the daemon ever wrote to the bucket")
        daemon.signal(signal.SIGTERM)
        self.assertEqual(daemon.wait(), 0, daemon.text())

    def test_a_writer_killed_from_outside_at_an_arbitrary_moment(self) -> None:
        daemon = self.spawn_daemon()
        self.wait_manifests(daemon, 1)
        victim = self.spawn_writer("solo-a", 100_000)
        self.wait_ready(victim)
        grown = fakes.wait_until(
            lambda: len(writer.parse_entries(self.memory_path.read_text(encoding="utf-8"))) > 40,
            30.0,
            0.005,
        )
        self.assertTrue(grown)
        # Snapshots ran while the writer wrote. The next manifest is held back while
        # the writer is still running; the newest complete snapshot at that moment is
        # the previous one, and its id and bytes are pinned before the kill.
        hold = self.hold_next_manifest()
        self.assertTrue(hold.reached.wait(30.0), daemon.text())
        previous_id = self.manifests()[-1]
        previous_memory = self.memory_blob(previous_id)
        self.assertIsNone(victim.poll(), "the writer is still writing")
        time.sleep(0.05)
        victim.send_signal(signal.SIGKILL)
        victim.communicate(timeout=60)
        self.assertEqual(victim.returncode, -signal.SIGKILL)

        allowed = {writer.entry_text("solo-a", n) for n in range(100_000)}
        allowed |= set(fakes.MEMORY_ENTRIES)
        entries = self.assert_whole_entries(self.memory_path.read_bytes(), allowed, "local")
        self.assertGreater(len(entries), 40)
        self.assertLessEqual(len(self.leftovers()), 1)
        self.assertEqual(self.manifests()[-1], previous_id, "no snapshot completed since")
        self.assert_whole_entries(previous_memory, allowed, previous_id)
        self.restore_after_the_kill("after-kill", allowed, previous_id, previous_memory)
        hold.release.set()
        last_id = self.wait_latest_holds_local_memory(daemon)
        self.assertEqual(
            self.assert_whole_entries(self.memory_blob(last_id), allowed, last_id), entries
        )
        for snapshot_id in self.manifests():
            self.assert_whole_entries(self.memory_blob(snapshot_id), allowed, snapshot_id)
        daemon.signal(signal.SIGTERM)
        self.assertEqual(daemon.wait(), 0, daemon.text())


class KillDuringSnapshotTests(ConcurrencyCase):
    def begun(self) -> list[str]:
        start = f"{P}/snapshots/"
        return sorted(
            name[len(start) :].split("/")[0]
            for name in self.server.object_names(start)
            if name.endswith("/begin.json")
        )

    def blob_names(self) -> set[str]:
        return set(self.server.object_names(f"{P}/blobs/"))

    def assert_previous_snapshot_is_restored(
        self, name: str, complete_id: str, original: bytes, skipped: list[tuple[str, str]]
    ) -> None:
        """A new container gets exactly ``complete_id`` with the bytes it was taken from."""
        fresh = self.root / name / "hermes-home"
        settings = fakes.make_settings(fresh, self.root / name / "rt", self.server.env())
        self.server.clear_requests()
        report = restore_latest(settings, helpers.fast_bucket(settings, "restore"), logger=None)
        self.assertEqual((report.outcome, report.snapshot_id), (OUTCOME_RESTORED, complete_id))
        self.assertEqual([(item.snapshot_id, item.reason) for item in report.skipped], skipped)
        self.assertEqual(report.skipped_files, ())
        self.assertEqual(report.files_restored, len(fakes.INCLUDED_FILES))
        self.assertEqual((fresh / MEMORY).read_bytes(), original)
        self.assertEqual(set(fakes.tree_digest(fresh)), set(fakes.INCLUDED_FILES))
        entries = self.manifest(complete_id)
        for rel in fakes.INCLUDED_FILES:
            with self.subTest(restored=rel):
                data = (fresh / rel).read_bytes()
                self.assertEqual(sha256(data), entries[rel]["sha256"])
                if rel in fakes.SQLITE_FILES:
                    self.assertTrue(sqlite_integrity_ok(fresh / rel))
                    self.assertEqual(fakes.db_rows(fresh / rel), fakes.db_rows(self.home / rel))
        self.assertEqual(self.server.write_requests(), [], "restore never writes to the bucket")

    def test_a_daemon_killed_during_a_blob_upload_while_a_writer_is_writing(self) -> None:
        original = self.memory_path.read_bytes()
        state_before = fakes.home_state(self.home)
        daemon = self.spawn_daemon()
        self.wait_manifests(daemon, 1)
        complete_id = self.manifests()[0]
        self.assertEqual(self.memory_blob(complete_id), original)
        self.assertTrue(daemon.wait_ready())
        blobs_before = self.blob_names()
        self.assertEqual(len(blobs_before), len(fakes.INCLUDED_FILES))

        hold = self.server.hold_next_upload(lambda name: name.startswith(f"{P}/blobs/"), drop=True)
        self.addCleanup(hold.release.set)
        busy = self.spawn_writer("solo-a", 100_000, "--pause-ms", "2")
        self.wait_ready(busy)
        self.assertTrue(hold.reached.wait(30.0), daemon.text())
        # The daemon is inside a blob upload and the writer is in the middle of its run.
        self.assertIsNone(busy.poll(), "the writer is still writing")
        daemon.signal(signal.SIGKILL)
        self.assertEqual(daemon.wait(), -signal.SIGKILL)
        hold.release.set()
        at_kill = len(writer.parse_entries(self.memory_path.read_text(encoding="utf-8")))
        self.assertTrue(
            fakes.wait_until(
                lambda: (
                    len(writer.parse_entries(self.memory_path.read_text(encoding="utf-8")))
                    > at_kill
                ),
                30.0,
                0.005,
            ),
            "the writer kept writing through the kill of the daemon",
        )
        busy.send_signal(signal.SIGKILL)
        busy.communicate(timeout=60)
        time.sleep(0.2)  # let the server finish the dropped request

        # The cut-off snapshot has begin.json only: no manifest and no new blob.
        self.assertEqual(self.manifests(), [complete_id])
        begun = self.begun()
        self.assertEqual(len(begun), 2)
        cut_off = begun[-1]
        self.assertGreater(cut_off, complete_id)
        self.assertEqual(self.blob_names(), blobs_before, "the held blob was never stored")
        dropped = [item for item in self.server.write_requests() if item.status == 503]
        self.assertEqual(len(dropped), 1)
        self.assertTrue(dropped[0].name.startswith(f"{P}/blobs/"))

        allowed = {writer.entry_text("solo-a", n) for n in range(100_000)}
        allowed |= set(fakes.MEMORY_ENTRIES)
        local = self.assert_whole_entries(self.memory_path.read_bytes(), allowed, "local")
        self.assertGreater(len(local), len(fakes.MEMORY_ENTRIES))
        self.assert_previous_snapshot_is_restored(
            "second-life", complete_id, original, [(cut_off, "no_manifest")]
        )
        self.assert_daemon_left_the_home_alone(
            state_before, frozenset({MEMORY, MEMORY + ".lock"} | set(self.memory_leftovers()))
        )

    def memory_leftovers(self) -> list[str]:
        """Temporary files a killed writer left in the memory directory."""
        return [
            f"memories/{name}"
            for name in os.listdir(self.home / "memories")
            if name.startswith(writer.TEMP_PREFIX) and name != ".mem_abc123.tmp"
        ]

    def test_a_daemon_killed_during_the_sqlite_backup_step(self) -> None:
        original = self.memory_path.read_bytes()
        state_before = fakes.home_state(self.home)
        daemon = self.spawn_daemon()
        self.wait_manifests(daemon, 1)
        complete_id = self.manifests()[0]
        self.assertEqual(self.memory_blob(complete_id), original)
        self.assertTrue(daemon.wait_ready())
        spool = self.runtime / "spool"
        # The spool copies of a snapshot are removed after its manifest is uploaded,
        # so the manifest can be visible a moment before the directory is empty.
        self.assertTrue(
            fakes.wait_until(lambda: not list(spool.iterdir()), 30.0, 0.005), daemon.text()
        )
        objects_before = self.server.object_names()

        # A database writer holds the exclusive lock of the first SQLite file of the
        # set, so the daemon's backup of it cannot read a page: the daemon stays
        # inside the backup step until it is killed.
        blocker = sqlite3.connect(str(self.home / fakes.SQLITE_FILES[0]), isolation_level=None)
        self.addCleanup(blocker.close)
        blocker.execute("BEGIN EXCLUSIVE")
        self.server.clear_requests()
        helpers.replace_text(self.memory_path, "Written just before the daemon was killed.")

        def copies() -> list[Path]:
            return sorted(item for item in spool.iterdir() if item.name.endswith(".db"))

        self.assertTrue(fakes.wait_until(lambda: bool(copies()), 30.0, 0.005), daemon.text())
        time.sleep(0.1)
        inside = copies()
        self.assertEqual(len(inside), 1, "the first database of the set is being copied")
        self.assertTrue(inside[0].name.startswith(f"a3spool-{daemon.pid}-"))
        self.assertEqual(inside[0].stat().st_size, 0, "no page of the copy was written yet")
        self.assertIsNone(daemon.process.poll())
        daemon.signal(signal.SIGKILL)
        self.assertEqual(daemon.wait(), -signal.SIGKILL)
        blocker.execute("ROLLBACK")
        blocker.close()

        # Killed while capturing, before any upload: the bucket is exactly as it was.
        self.assertEqual(self.server.write_requests(), [])
        self.assertEqual(self.server.object_names(), objects_before)
        self.assertEqual(self.manifests(), [complete_id])
        self.assertEqual(self.begun(), [complete_id])
        self.assertEqual(copies(), inside, "the killed daemon left its spool copy behind")
        self.assert_previous_snapshot_is_restored("second-life", complete_id, original, [])
        self.assert_daemon_left_the_home_alone(state_before, frozenset({MEMORY}))

        # A new daemon on the old home removes the leftover copy and completes a snapshot.
        successor = self.spawn_daemon()
        self.wait_manifests(successor, 2)
        newest = self.manifests()[-1]
        self.assertGreater(newest, complete_id)
        self.assertEqual(self.memory_blob(newest), b"Written just before the daemon was killed.")
        successor.signal(signal.SIGTERM)
        self.assertEqual(successor.wait(), 0, successor.text())
        self.assertEqual(list(spool.iterdir()), [], "the leftover spool copy was cleaned up")
        self.assert_previous_snapshot_is_restored(
            "third-life", newest, b"Written just before the daemon was killed.", []
        )

    def test_a_daemon_killed_before_the_manifest_leaves_an_invisible_snapshot(self) -> None:
        original = self.memory_path.read_bytes()
        daemon = self.spawn_daemon()
        self.wait_manifests(daemon, 1)
        complete_id = self.manifests()[0]
        self.assertTrue(daemon.wait_ready())

        hold = self.server.hold_next_upload(lambda name: name.endswith("/manifest.json"), drop=True)
        self.addCleanup(hold.release.set)
        helpers.replace_text(self.memory_path, "Written just before the daemon was killed.")
        self.assertTrue(hold.reached.wait(30.0), daemon.text())
        daemon.signal(signal.SIGKILL)
        self.assertEqual(daemon.wait(), -signal.SIGKILL)
        hold.release.set()
        time.sleep(0.2)  # let the server finish the dropped request

        # The newest snapshot has begin.json and blobs, and no manifest.
        self.assertEqual(self.manifests(), [complete_id])
        begun = self.begun()
        self.assertEqual(len(begun), 2)
        cut_off = begun[-1]
        self.assertGreater(cut_off, complete_id)
        new_blob = f"{P}/blobs/{sha256(b'Written just before the daemon was killed.')}"
        self.assertTrue(self.server.has_object(new_blob), "its blobs were already uploaded")

        # Restore into a fresh directory, as a new container would at boot.
        fresh = self.root / "second-life" / "hermes-home"
        env = helpers.child_env(fresh, self.root / "rt2", self.server.env())
        self.server.clear_requests()
        done = subprocess.run(
            [sys.executable, "-m", "a3_state", "restore"],
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
            cwd=str(self.root),
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        records = helpers.json_lines(done.stdout)
        kinds = [item["kind"] for item in records]
        self.assertLess(kinds.index("boot"), kinds.index("restore"))
        restored = next(item for item in records if item["kind"] == "restore")
        self.assertEqual((restored["outcome"], restored["snapshot_id"]), ("restored", complete_id))
        self.assertEqual(restored["skipped_snapshots"], [f"{cut_off}:no_manifest"])
        self.assertEqual(restored["files_restored"], len(fakes.INCLUDED_FILES))
        self.assertEqual((fresh / MEMORY).read_bytes(), original)
        self.assertEqual(set(fakes.tree_digest(fresh)), set(fakes.INCLUDED_FILES))
        for rel in fakes.SQLITE_FILES:
            self.assertTrue(sqlite_integrity_ok(fresh / rel))
            self.assertEqual(fakes.db_rows(fresh / rel), fakes.db_rows(self.home / rel))
        self.assertEqual(self.server.write_requests(), [], "restore never writes to the bucket")
        self.assertTrue(
            all("/restore/" in item.user_agent for item in self.server.requests()),
            "the restore process identifies itself with its own role",
        )

        # The same result through the function, with the report object.
        again = self.root / "third-life" / "hermes-home"
        settings = fakes.make_settings(again, self.root / "rt3", self.server.env())
        report = restore_latest(settings, helpers.fast_bucket(settings, "restore"), logger=None)
        self.assertEqual((report.outcome, report.snapshot_id), (OUTCOME_RESTORED, complete_id))
        self.assertEqual(
            [(item.snapshot_id, item.reason) for item in report.skipped], [(cut_off, "no_manifest")]
        )

        # A new daemon on the old home completes a snapshot, and restore then uses that one.
        # (Ids order by second and then by a per-process suffix, so a cut-off snapshot of the
        # same second may still sort after it; without a manifest it stays invisible.)
        successor = self.spawn_daemon()
        self.wait_manifests(successor, 2)
        newest = self.manifests()[-1]
        self.assertGreater(newest, complete_id)
        self.assertEqual(self.memory_blob(newest), b"Written just before the daemon was killed.")
        later = self.root / "fourth-life" / "hermes-home"
        settings = fakes.make_settings(later, self.root / "rt4", self.server.env())
        report = restore_latest(settings, helpers.fast_bucket(settings, "restore"), logger=None)
        self.assertEqual((report.outcome, report.snapshot_id), (OUTCOME_RESTORED, newest))
        self.assertEqual(
            (later / MEMORY).read_bytes(), b"Written just before the daemon was killed."
        )
        self.assertLessEqual({item.snapshot_id for item in report.skipped}, {cut_off})
        successor.signal(signal.SIGTERM)
        self.assertEqual(successor.wait(), 0, successor.text())
        leftover = [item.name for item in (self.runtime / "spool").iterdir()]
        self.assertEqual(leftover, [], "the killed daemon's spool copies were cleaned up")


if __name__ == "__main__":
    unittest.main()
