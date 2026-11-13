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
        daemon = self.spawn_daemon()
        self.wait_manifests(daemon, 1)
        self.assertTrue(daemon.wait_ready())
        digest_before = fakes.tree_digest(self.home)
        names_before = set(fakes.tree_digest(self.home, ignore_sqlite_sidecars=False))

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

        # 6. The daemon wrote nothing into the home.
        digest_after = fakes.tree_digest(self.home)
        for digest in (digest_before, digest_after):
            digest.pop(MEMORY)
            digest.pop(MEMORY + ".lock", None)
        self.assertEqual(digest_after, digest_before)
        added = set(fakes.tree_digest(self.home, ignore_sqlite_sidecars=False)) - names_before
        self.assertLessEqual(added, {"state.db-wal", "state.db-shm", MEMORY + ".lock"})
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

    def restore_after_the_kill(self, name: str, allowed: set[str]) -> RestoreReport:
        """What a new container would get right now, while the daemon is still running."""
        target = self.root / name / "hermes-home"
        settings = fakes.make_settings(target, self.root / name / "rt", self.server.env())
        report = restore_latest(settings, helpers.fast_bucket(settings, "restore"), logger=None)
        self.assertEqual(report.outcome, OUTCOME_RESTORED)
        self.assertIn(report.snapshot_id, self.manifests())
        self.assertEqual(report.skipped_files, ())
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
        daemon = self.spawn_daemon()
        self.wait_manifests(daemon, 1)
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

        # A kill during a write leaves a complete snapshot restorable: restore now, with
        # the leftover still on disk and the daemon still running.
        self.restore_after_the_kill("after-kill", allowed)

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
        after = self.restore_after_the_kill("after-next-snapshot", allowed)
        self.assertGreaterEqual(after.snapshot_id, last_id)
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
        time.sleep(0.05)
        victim.send_signal(signal.SIGKILL)
        victim.communicate(timeout=60)
        self.assertEqual(victim.returncode, -signal.SIGKILL)

        allowed = {writer.entry_text("solo-a", n) for n in range(100_000)}
        allowed |= set(fakes.MEMORY_ENTRIES)
        entries = self.assert_whole_entries(self.memory_path.read_bytes(), allowed, "local")
        self.assertGreater(len(entries), 40)
        self.assertLessEqual(len(self.leftovers()), 1)
        self.restore_after_the_kill("after-kill", allowed)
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
