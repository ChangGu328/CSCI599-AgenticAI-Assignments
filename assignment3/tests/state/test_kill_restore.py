"""Kill-and-restore trials for the idempotency markers (T-MEM-04).

The question: a job delivered, the container was killed before the next
snapshot, and the restored state says the job is still due. Does the user get
the message twice?

Each trial runs real processes: the sync daemon (``python -m a3_state sync``)
and a stub job runner (``stub_job.py``, a labelled stub standing in for the
delivery code of a later milestone) that appends a line to a sink file instead
of sending a message. The bucket is a fake Cloud Storage server on 127.0.0.1.
Nothing here is live evidence.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
import unittest
from pathlib import Path

from a3_state.markers import MARKER_HTTP_TIMEOUT_SECONDS
from a3_state.restore import OUTCOME_NONE, OUTCOME_RESTORED, RestoreReport, restore_latest
from a3_state.service import DEFAULT_CLIENT_TIMEOUT, MarkerClient

from . import fakes, stub_job
from . import test_sync as helpers

P = "state"
JOB = stub_job.DEFAULT_JOB
JOB_SCRIPT = Path(__file__).resolve().parent / "stub_job.py"
TRIALS = 10
# One snapshot at start, then none for an hour: a kill always comes before the next one.
LONG = {"A3_STATE_MIN_INTERVAL_SECONDS": "3600", "A3_STATE_MAX_INTERVAL_SECONDS": "3600"}


class KillRestoreCase(unittest.TestCase):
    def setUp(self) -> None:
        self.server = fakes.FakeGcsServer().start()
        self.addCleanup(self.server.stop)
        self.root = helpers.short_dir(self, "a3k")
        self.sink = self.root / "delivered.log"
        self.lives = 0

    # --- processes ---

    def new_runtime(self) -> Path:
        """A fresh runtime directory: each container lifetime has its own."""
        self.lives += 1
        return self.root / f"rt{self.lives}"

    def spawn_daemon(self, home: Path, runtime: Path) -> helpers.Daemon:
        env = helpers.child_env(home, runtime, self.server.env(), **LONG)
        daemon = helpers.Daemon(self, env)
        self.assertTrue(daemon.wait_ready(), daemon.text())
        return daemon

    def spawn_job(self, home: Path, runtime: Path, *flags: str) -> subprocess.Popen[str]:
        env = {
            "PATH": os.environ.get("PATH", ""),
            "PYTHONPATH": str(helpers.SRC),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        process = subprocess.Popen(
            [sys.executable, str(JOB_SCRIPT), str(home), str(runtime), str(self.sink), *flags],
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

    def run_job(self, home: Path, runtime: Path, *flags: str) -> dict[str, object]:
        """Run the stub job to its end and return the line it printed."""
        process = self.spawn_job(home, runtime, *flags)
        out, err = process.communicate(timeout=120)
        self.assertEqual(process.returncode, 0, err)
        report = json.loads(out.strip().splitlines()[-1])
        assert isinstance(report, dict)
        return report

    def run_job_until_killed(self, home: Path, runtime: Path, die_at: str) -> None:
        process = self.spawn_job(home, runtime, "--die-at", die_at)
        process.communicate(timeout=120)
        self.assertEqual(process.returncode, -signal.SIGKILL)

    # --- state ---

    def restore(self, home: Path, runtime: Path) -> RestoreReport:
        settings = fakes.make_settings(home, runtime, self.server.env())
        return restore_latest(settings, helpers.fast_bucket(settings, "restore"), logger=None)

    def delivered(self) -> list[str]:
        try:
            return self.sink.read_text(encoding="ascii").splitlines()
        except FileNotFoundError:
            return []

    def manifests(self) -> list[str]:
        return helpers.manifest_ids(self.server.object_names())

    def job_state_in(self, snapshot_id: str) -> dict[str, str]:
        manifest = json.loads(self.server.get_object(f"{P}/snapshots/{snapshot_id}/manifest.json"))
        by_path = {item["path"]: item["sha256"] for item in manifest["files"]}
        state = json.loads(self.server.get_object(f"{P}/blobs/{by_path[stub_job.JOB_STATE_FILE]}"))
        assert isinstance(state, dict)
        return state

    def claim_uploads(self, slot: str, agent: str) -> list[int]:
        """The statuses of the claim uploads for a slot that came from one process."""
        name = f"{P}/markers/{JOB}/{slot}.claim"
        return [
            item.status
            for item in self.server.requests()
            if item.method == "POST" and item.name == name and item.user_agent == agent
        ]

    def claim_preconditions(self, slot: str) -> list[bool]:
        """Whether each claim upload for a slot carried the create-only precondition."""
        name = f"{P}/markers/{JOB}/{slot}.claim"
        return [
            item.create_only
            for item in self.server.requests()
            if item.method == "POST" and item.name == name
        ]

    def first_life(self, slot: str) -> tuple[Path, helpers.Daemon, Path, str]:
        """Fresh home, restore, daemon up, snapshot S1 in which the slot is still due."""
        runtime = self.new_runtime()
        home = self.root / f"life-{self.lives}" / "hermes-home"
        report = self.restore(home, runtime)
        if report.outcome == OUTCOME_NONE:
            self.assertEqual(report.reason, "no_snapshot_found")
            home = fakes.make_home(home.parent)
        else:
            self.assertEqual(report.outcome, OUTCOME_RESTORED)
        stub_job.write_job_state(home, slot)
        earlier = set(self.manifests())
        daemon = self.spawn_daemon(home, runtime)
        self.assertTrue(
            fakes.wait_until(lambda: bool(set(self.manifests()) - earlier), 30.0, 0.02),
            daemon.text(),
        )
        s1 = self.manifests()[-1]
        self.assertNotIn(s1, earlier)
        self.assertEqual(self.job_state_in(s1)["next_slot"], slot, "S1 says the slot is due")
        return home, daemon, runtime, s1

    def second_life(self, home: Path, s1: str, slot: str) -> tuple[helpers.Daemon, Path]:
        """Wipe the home, restore (S1 comes back: the slot looks due again), daemon up."""
        shutil.rmtree(home)
        runtime = self.new_runtime()
        report = self.restore(home, runtime)
        self.assertEqual((report.outcome, report.snapshot_id), (OUTCOME_RESTORED, s1))
        self.assertEqual(stub_job.read_next_slot(home), slot, "the restored state says: still due")
        return self.spawn_daemon(home, runtime), runtime


class KillAndRestoreTests(KillRestoreCase):
    def test_ten_kill_and_restore_trials_give_no_duplicate_delivery(self) -> None:
        slots = [f"2026-11-{17 + number:02d}T08-00" for number in range(TRIALS)]
        self.assertEqual(len(set(slots)), 10)
        for number, slot in enumerate(slots):
            with self.subTest(trial=number, slot=slot):
                home, daemon, runtime, s1 = self.first_life(slot)

                # Delivery 1. The job stays alive so that it is killed with the daemon.
                job = self.spawn_job(home, runtime, "--linger")
                assert job.stdout is not None
                first = json.loads(job.stdout.readline())
                self.assertEqual(
                    (first["decision"], first["status"], first["delivered"], first["confirmed"]),
                    ("deliver", "created", True, True),
                )
                self.assertEqual(self.delivered().count(f"{JOB} {slot}"), 1)
                self.assertEqual(stub_job.read_next_slot(home), "", "the job advanced its state")

                # The container dies before any new snapshot.
                daemon.signal(signal.SIGKILL)
                job.send_signal(signal.SIGKILL)
                self.assertEqual(daemon.wait(), -signal.SIGKILL)
                job.communicate(timeout=30)
                self.assertEqual(job.returncode, -signal.SIGKILL)
                self.assertEqual(self.manifests()[-1], s1, "no snapshot after the delivery")

                # A new container: empty disk, restore, the same job runs again.
                successor, runtime2 = self.second_life(home, s1, slot)
                self.assertFalse((runtime2 / "local-markers").exists())
                second = self.run_job(home, runtime2)
                self.assertEqual(
                    (second["decision"], second["status"], second["delivered"]),
                    ("skip", "exists_done", False),
                )
                self.assertFalse(second["degraded"])
                self.assertEqual(
                    self.claim_uploads(slot, successor.user_agent),
                    [412],
                    "the second attempt got the precondition error from the bucket",
                )
                self.assertEqual(self.claim_uploads(slot, daemon.user_agent), [200])
                self.assertEqual(
                    self.claim_preconditions(slot),
                    [True, True],
                    "both claim uploads asked for create-only (ifGenerationMatch=0)",
                )
                self.assertEqual(self.delivered().count(f"{JOB} {slot}"), 1)

                # A clean stop copies the advanced job state for the next trial.
                successor.signal(signal.SIGTERM)
                self.assertEqual(successor.wait(), 0, successor.text())
                self.assertEqual(self.job_state_in(self.manifests()[-1])["last_slot"], slot)

        delivered = self.delivered()
        self.assertEqual(delivered, [f"{JOB} {slot}" for slot in slots])
        self.assertEqual(len(delivered), len(set(delivered)), "0 duplicates in 10 trials")
        markers = self.server.object_names(f"{P}/markers/{JOB}/")
        self.assertEqual(len(markers), 2 * TRIALS, "one claim and one done marker per slot")
        writers = {item.user_agent.split("/")[1] for item in self.server.write_requests()}
        self.assertEqual(writers, {"sync"}, "only sync daemons wrote to the bucket")

    def test_killed_between_claim_and_delivery_is_skipped_after_restore(self) -> None:
        """The known at-most-once window: 0 duplicates, and this one delivery is missed."""
        slot = "2026-12-01T08-00"
        home, daemon, runtime, s1 = self.first_life(slot)
        self.run_job_until_killed(home, runtime, stub_job.DIE_AFTER_CLAIM)
        self.assertEqual(self.delivered(), [], "the job died before it delivered")
        self.assertTrue(self.server.has_object(f"{P}/markers/{JOB}/{slot}.claim"))
        self.assertFalse(self.server.has_object(f"{P}/markers/{JOB}/{slot}.done"))
        daemon.signal(signal.SIGKILL)
        self.assertEqual(daemon.wait(), -signal.SIGKILL)

        successor, runtime2 = self.second_life(home, s1, slot)
        second = self.run_job(home, runtime2)
        self.assertEqual(
            (second["decision"], second["status"], second["delivered"]),
            ("skip", "exists_unconfirmed", False),
        )
        self.assertEqual(self.claim_uploads(slot, successor.user_agent), [412])
        deliveries = self.delivered()
        self.assertEqual(len(deliveries), 0, "0 duplicates, and 1 missed delivery (at most once)")
        successor.signal(signal.SIGTERM)
        self.assertEqual(successor.wait(), 0, successor.text())

    def test_killed_between_delivery_and_confirmation_is_not_delivered_twice(self) -> None:
        slot = "2026-12-02T08-00"
        home, daemon, runtime, s1 = self.first_life(slot)
        self.run_job_until_killed(home, runtime, stub_job.DIE_AFTER_DELIVERY)
        self.assertEqual(self.delivered(), [f"{JOB} {slot}"])
        self.assertFalse(self.server.has_object(f"{P}/markers/{JOB}/{slot}.done"))
        self.assertEqual(stub_job.read_next_slot(home), slot, "the state was not advanced")
        daemon.signal(signal.SIGKILL)
        self.assertEqual(daemon.wait(), -signal.SIGKILL)

        successor, runtime2 = self.second_life(home, s1, slot)
        second = self.run_job(home, runtime2)
        self.assertEqual((second["decision"], second["status"]), ("skip", "exists_unconfirmed"))
        self.assertEqual(self.delivered(), [f"{JOB} {slot}"], "exactly 1 delivery")
        successor.signal(signal.SIGTERM)
        self.assertEqual(successor.wait(), 0, successor.text())

    def test_same_container_retry_after_a_job_crash_is_skipped_too(self) -> None:
        slot = "2026-12-03T08-00"
        home, daemon, runtime, _s1 = self.first_life(slot)
        self.run_job_until_killed(home, runtime, stub_job.DIE_AFTER_DELIVERY)
        retry = self.run_job(home, runtime)
        self.assertEqual((retry["decision"], retry["status"]), ("skip", "exists_unconfirmed"))
        self.assertEqual(self.delivered(), [f"{JOB} {slot}"])
        daemon.signal(signal.SIGTERM)
        self.assertEqual(daemon.wait(), 0, daemon.text())


class DegradedDeliveryTests(KillRestoreCase):
    def test_daemon_down_and_bucket_down_delivers_once_per_container_lifetime(self) -> None:
        slot = "2026-12-04T08-00"
        home = fakes.make_home(self.root / "degraded")
        runtime = self.new_runtime()
        self.server.set_unavailable(True)
        stub_job.write_job_state(home, slot)

        first = self.run_job(home, runtime)
        self.assertEqual(
            (first["decision"], first["status"], first["degraded"], first["delivered"]),
            ("deliver_degraded", "degraded", True, True),
        )
        self.assertEqual(first["local_marker"], "created")
        self.assertFalse(first["confirmed"], "no done marker could be written")
        self.assertEqual(self.delivered(), [f"{JOB} {slot}"])

        # The same slot comes up again in this container (a retry, or lost job state).
        for _ in range(3):
            stub_job.write_job_state(home, slot)
            again = self.run_job(home, runtime)
            self.assertEqual(
                (again["decision"], again["degraded"], again["delivered"]), ("skip", True, False)
            )
            self.assertEqual(again["local_marker"], "exists")
        self.assertEqual(self.delivered(), [f"{JOB} {slot}"], "exactly once in this lifetime")
        self.assertEqual(self.server.requests(), [], "the job never talked to the bucket")

        # The limit of the degraded mode, stated plainly: a new container has a new
        # runtime directory, so with the bucket still away it delivers again.
        stub_job.write_job_state(home, slot)
        other_life = self.run_job(home, self.new_runtime())
        self.assertEqual(
            (other_life["decision"], other_life["degraded"]), ("deliver_degraded", True)
        )
        self.assertEqual(len(self.delivered()), 2)

    def test_daemon_up_and_bucket_down_delivers_once_and_flags_it(self) -> None:
        slot = "2026-12-05T08-00"
        home = fakes.make_home(self.root / "degraded")
        runtime = self.new_runtime()
        stub_job.write_job_state(home, slot)
        self.server.set_unavailable(True)
        daemon = self.spawn_daemon(home, runtime)

        first = self.run_job(home, runtime)
        self.assertEqual(
            (first["decision"], first["status"], first["degraded"]),
            ("deliver_degraded", "degraded", True),
        )
        stub_job.write_job_state(home, slot)
        again = self.run_job(home, runtime)
        self.assertEqual((again["decision"], again["degraded"]), ("skip", True))
        self.assertEqual(self.delivered(), [f"{JOB} {slot}"])
        self.assertEqual(self.server.object_names(), ())
        marker_lines = [
            (item["op"], item["status"])
            for item in daemon.records()
            if item["kind"] == "marker" and item.get("op") in ("claim", "peek")
        ]
        # The first attempt holds the local marker and asks for the bucket marker; the
        # second finds the local marker and only reads.
        self.assertEqual(marker_lines, [("claim", "degraded"), ("peek", "degraded")])

        # The bucket comes back: the daemon stops cleanly and its final snapshot is whole.
        self.server.set_unavailable(False)
        daemon.signal(signal.SIGTERM)
        self.assertEqual(daemon.wait(), 0, daemon.text())
        self.assertEqual(len(self.manifests()), 1)

    def test_a_degraded_delivery_is_not_repeated_when_the_bucket_is_back(self) -> None:
        slot = "2026-12-06T08-00"
        home = fakes.make_home(self.root / "degraded")
        runtime = self.new_runtime()
        stub_job.write_job_state(home, slot)
        self.server.set_unavailable(True)
        daemon = self.spawn_daemon(home, runtime)
        first = self.run_job(home, runtime)
        self.assertEqual(
            (first["decision"], first["status"], first["delivered"]),
            ("deliver_degraded", "degraded", True),
        )
        self.assertFalse(first["confirmed"])

        # The bucket is back and the same slot comes up again in this container.
        self.server.set_unavailable(False)
        for _ in range(2):
            stub_job.write_job_state(home, slot)
            again = self.run_job(home, runtime)
            self.assertEqual(
                (again["decision"], again["status"], again["degraded"], again["delivered"]),
                ("skip", "unclaimed", False, False),
            )
            self.assertEqual(again["local_marker"], "exists")
        self.assertEqual(self.delivered(), [f"{JOB} {slot}"], "exactly once in this lifetime")
        self.assertEqual(
            self.server.object_names(f"{P}/markers/"), (), "a follower never claims in the bucket"
        )
        daemon.signal(signal.SIGTERM)
        self.assertEqual(daemon.wait(), 0, daemon.text())

    def test_a_delivery_made_without_a_daemon_is_not_repeated_when_the_daemon_is_up(self) -> None:
        slot = "2026-12-07T08-00"
        home = fakes.make_home(self.root / "degraded")
        runtime = self.new_runtime()
        stub_job.write_job_state(home, slot)
        first = self.run_job(home, runtime)
        self.assertEqual(
            (first["decision"], first["status"], first["delivered"]),
            ("deliver_degraded", "degraded", True),
        )
        self.assertEqual(os.stat(runtime).st_mode & 0o777, 0o700, "the job made it private")

        daemon = self.spawn_daemon(home, runtime)
        stub_job.write_job_state(home, slot)
        again = self.run_job(home, runtime)
        self.assertEqual(
            (again["decision"], again["status"], again["delivered"]), ("skip", "unclaimed", False)
        )
        self.assertEqual(self.delivered(), [f"{JOB} {slot}"])
        daemon.signal(signal.SIGTERM)
        self.assertEqual(daemon.wait(), 0, daemon.text())


class SlowBucketTests(KillRestoreCase):
    def test_a_stalled_bucket_request_does_not_turn_a_done_slot_into_a_delivery(self) -> None:
        """The client with its default timeout outlasts the daemon's marker budget."""
        slot = "2026-12-08T08-00"
        claim_name = f"{P}/markers/{JOB}/{slot}.claim"
        home = fakes.make_home(self.root / "slow")
        runtime = self.new_runtime()
        # The slot was delivered and confirmed by an earlier container.
        self.server.put_object(claim_name, b"{}")
        self.server.put_object(f"{P}/markers/{JOB}/{slot}.done", b"{}")
        daemon = self.spawn_daemon(home, runtime)
        self.assertTrue(fakes.wait_until(lambda: bool(self.manifests()), 30.0, 0.02), daemon.text())

        # One bucket request of the claim stalls for longer than the marker timeout
        # (and than the 5 seconds the client used to wait).
        stall = MARKER_HTTP_TIMEOUT_SECONDS + 5.0
        self.assertLess(stall, DEFAULT_CLIENT_TIMEOUT)
        self.server.hold_timeout_seconds = stall
        hold = self.server.hold_next_upload(lambda name: name == claim_name)
        self.addCleanup(hold.release.set)
        started = time.monotonic()
        claim = MarkerClient(runtime).claim(JOB, slot)
        elapsed = time.monotonic() - started
        self.assertTrue(hold.reached.is_set(), "the stall happened")
        self.assertEqual(
            (claim.decision, claim.status, claim.degraded, claim.reason),
            ("skip", "exists_done", False, ""),
            daemon.text(),
        )
        self.assertGreaterEqual(elapsed, MARKER_HTTP_TIMEOUT_SECONDS * 0.9)
        self.assertLess(elapsed, stall, "the daemon gave up on the stalled request itself")
        hold.release.set()
        daemon.signal(signal.SIGTERM)
        self.assertEqual(daemon.wait(), 0, daemon.text())


if __name__ == "__main__":
    unittest.main()
