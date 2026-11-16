"""Unit tests of the start supervisor parts (M7): restart switch, local-path recovery
(T-REL-09), helper restarts (T-DEP-04), web key check, masking, and the sign-in seed."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any

from a3_supervisor import config, health, home
from a3_supervisor.children import Child, ChildSpec
from a3_supervisor.gcp import SecretValue
from a3_supervisor.logs import REDACTED, Log, Masker
from a3_supervisor.restart import (
    Switch,
    first_slot_at_or_after,
    parse_switch,
    planned_slot,
)
from a3_supervisor.supervisor import Supervisor
from a3_supervisor.tailnet import Observation, RecoveryPolicy, summarize
from a3_web.server import key_matches, usable_api_key


class SwitchTests(unittest.TestCase):
    def test_missing_unreadable_and_paused_mean_no_restart(self) -> None:
        self.assertEqual(parse_switch("missing", b"").state, "missing")
        self.assertEqual(parse_switch("unavailable", b"").state, "unavailable")
        self.assertEqual(parse_switch("ok", b"not json").state, "unreadable")
        self.assertEqual(parse_switch("ok", b'{"enabled": "yes"}').state, "unreadable")
        self.assertEqual(
            parse_switch("ok", b'{"enabled": true, "interval_minutes": 5}').state, "unreadable"
        )
        paused = parse_switch("ok", b'{"enabled": false}')
        self.assertEqual(paused.state, "paused")
        for switch in (paused, Switch("missing"), Switch("unreadable")):
            self.assertIsNone(
                planned_slot(switch, boot_wall=0.0, enabled_since=0.0, min_uptime_seconds=0.0)
            )

    def test_slots_are_fixed_utc_times(self) -> None:
        switch = parse_switch(
            "ok", b'{"enabled": true, "interval_minutes": 180, "offset_minutes": 37}'
        )
        self.assertTrue(switch.enabled)
        base = 1_794_700_800.0  # 2026-11-15T00:00:00Z
        self.assertEqual(first_slot_at_or_after(base, 180, 37), base + 37 * 60)
        self.assertEqual(first_slot_at_or_after(base + 37 * 60, 180, 37), base + 37 * 60)
        self.assertEqual(first_slot_at_or_after(base + 38 * 60, 180, 37), base + 217 * 60)

    def test_the_first_slot_waits_for_the_minimum_uptime_and_the_switch(self) -> None:
        switch = Switch("enabled", 180, 37)
        base = 1_794_700_800.0
        boot = base + 30 * 60  # 00:30, 7 minutes before the 00:37 slot
        slot = planned_slot(switch, boot_wall=boot, enabled_since=boot, min_uptime_seconds=600)
        self.assertEqual(slot, base + 217 * 60)  # 03:37, not 00:37
        later = planned_slot(
            switch, boot_wall=boot, enabled_since=base + 5 * 3600, min_uptime_seconds=600
        )
        self.assertEqual(later, base + (6 * 60 + 37) * 60)  # enabled at 05:00 -> 06:37


class FakeGcp:
    def __init__(self, body: bytes) -> None:
        self.body = body

    def read_object(self, bucket: str, name: str) -> tuple[str, bytes]:
        return "ok", self.body

    def secret(self, name: str, *, with_time: bool = False) -> SecretValue:
        return SecretValue("missing")


class HeartbeatGcp(FakeGcp):
    def __init__(self) -> None:
        super().__init__(b'{"enabled": false}')
        self.created: list[tuple[str, str, bytes]] = []

    def create_object(self, bucket: str, name: str, data: bytes) -> str:
        self.created.append((bucket, name, data))
        return "ok" if len(self.created) == 1 else "unavailable"


class HeartbeatTests(unittest.TestCase):
    """ADR 0074: one heartbeat line and one create-only bucket object per beat."""

    def test_a_beat_writes_a_line_and_an_object_with_the_boot_id_and_statuses(self) -> None:
        out = io.StringIO()
        gcp = HeartbeatGcp()
        sup = Supervisor(config.load({"A3_STATE_BUCKET": "b"}), Log(out), gcp=gcp)  # type: ignore[arg-type]
        sup.heartbeat()
        sup.heartbeat()
        lines = [json.loads(line) for line in out.getvalue().splitlines()]
        beats = [line for line in lines if line["kind"] == "heartbeat"]
        self.assertEqual(len(beats), 2)
        record = beats[0]["heartbeat"]
        self.assertEqual(record["bootId"], sup.log.boot_id)
        self.assertIn("uptimeSeconds", record)
        self.assertEqual(set(record["dependencies"]), set(health.FAULT_DEPENDENCIES))
        bucket, name, data = gcp.created[0]
        self.assertEqual(bucket, "b")
        self.assertTrue(name.startswith("evidence/heartbeat/"))
        self.assertTrue(name.endswith(f"-{sup.log.boot_id}.json"))
        self.assertEqual(json.loads(data)["bootId"], sup.log.boot_id)
        failures = [line for line in lines if line["kind"] == "heartbeat_object_failed"]
        self.assertEqual(len(failures), 1)


class PlannedRestartTests(unittest.TestCase):
    def test_an_enabled_switch_past_its_slot_starts_a_clean_planned_restart(self) -> None:
        out = io.StringIO()
        settings = config.load({"A3_RESTART_MIN_UPTIME_SECONDS": "0", "A3_STATE_BUCKET": "b"})
        body = b'{"enabled": true, "interval_minutes": 180, "offset_minutes": 37}'
        sup = Supervisor(settings, Log(out), gcp=FakeGcp(body))  # type: ignore[arg-type]
        sup.boot_wall = time.time() - 6 * 3600
        sup.poll_control()
        self.assertFalse(sup.planned.is_set())  # just enabled: the next slot is ahead
        self.assertEqual(sup.health_payload()["restartSwitch"]["state"], "enabled")
        sup.enabled_since = time.time() - 4 * 3600
        sup.poll_control()
        self.assertTrue(sup.planned.is_set())
        self.assertTrue(sup.stop_event.is_set())
        kinds = [json.loads(line)["kind"] for line in out.getvalue().splitlines()]
        self.assertEqual(kinds.count("restart_switch"), 1)
        self.assertEqual(kinds.count("planned_restart"), 1)
        self.assertEqual(sup.shutdown(), 0)
        self.assertIn('"reason": "planned_restart"', out.getvalue())

    def test_a_paused_switch_never_restarts(self) -> None:
        settings = config.load({"A3_RESTART_MIN_UPTIME_SECONDS": "0"})
        sup = Supervisor(settings, Log(io.StringIO()), gcp=FakeGcp(b'{"enabled": false}'))  # type: ignore[arg-type]
        sup.boot_wall = time.time() - 6 * 3600
        sup.enabled_since = time.time() - 4 * 3600
        sup.poll_control()
        self.assertFalse(sup.planned.is_set())
        self.assertEqual(sup.health_payload()["restartSwitch"]["state"], "paused")


class RecoveryTests(unittest.TestCase):
    """T-REL-09: tailscaled alone, at most 3 times per hour, only after a fresh request."""

    def setUp(self) -> None:
        self.now = 1000.0
        self.policy = RecoveryPolicy(3, clock=lambda: self.now)
        self.fresh_requests = 0

    def confirm(self, outcome: str) -> Any:
        def run() -> str:
            self.fresh_requests += 1
            return outcome

        return run

    def test_repeated_transport_failure_restarts_tailscaled_three_times_an_hour(self) -> None:
        seen = Observation(False, "Running", True)
        actions = []
        for _ in range(6):
            actions.append(self.policy.decide(seen, self.confirm("unreachable")).action)
            self.now += 60
        self.assertEqual(actions.count("restart_tailscaled"), 3)
        self.assertEqual(self.fresh_requests, 3)
        self.now += 3600
        self.assertEqual(
            self.policy.decide(seen, self.confirm("unreachable")).action, "restart_tailscaled"
        )

    def test_offline_or_unseen_laptop_gets_no_action_and_no_request(self) -> None:
        for online in (False, None):
            decision = self.policy.decide(
                Observation(False, "Running", online), self.confirm("unreachable")
            )
            self.assertEqual(decision.action, "none")
        self.assertEqual(self.fresh_requests, 0)

    def test_missing_model_and_http_error_get_no_action(self) -> None:
        for outcome in ("model_missing", "http_error", "ok"):
            decision = self.policy.decide(
                Observation(False, "Running", True), self.confirm(outcome)
            )
            self.assertEqual(decision.action, "none")
        self.assertEqual(self.policy.actions_in_last_hour(), 0)

    def test_daemon_not_ready_and_local_up_get_no_action(self) -> None:
        self.assertEqual(
            self.policy.decide(Observation(False, None, True), self.confirm("x")).action, "none"
        )
        self.assertEqual(
            self.policy.decide(Observation(True, "Running", True), self.confirm("x")).action, "none"
        )
        self.assertEqual(self.fresh_requests, 0)

    def test_a_node_that_needs_login_gets_tailscale_up_bounded(self) -> None:
        seen = Observation(False, "NeedsLogin", None)
        actions = [self.policy.decide(seen, self.confirm("x")).action for _ in range(5)]
        self.assertEqual(actions.count("tailscale_up"), 3)

    def test_summary_finds_the_laptop_by_address_and_names_no_address(self) -> None:
        status = {
            "BackendState": "Running",
            "Self": {"HostName": "csci599-a3"},
            "Peer": {
                "k": {
                    "DNSName": "laptop.example.ts.net.",
                    "TailscaleIPs": ["100.64.0.9"],
                    "Online": True,
                }
            },
        }
        summary = summarize(status, "100.64.0.9")
        self.assertEqual(
            summary, {"backend": "Running", "selfName": "csci599-a3", "laptopOnline": True}
        )
        self.assertIsNone(summarize(None, "x")["backend"])


class ChildRestartTests(unittest.TestCase):
    """T-DEP-04: a helper that dies is restarted with a growing wait, at most N times per
    window, then reported as failed; no restart loop."""

    def test_a_dying_helper_is_given_up_after_the_limit(self) -> None:
        out = io.StringIO()
        stop = threading.Event()
        spec = ChildSpec("flaky", [sys.executable, "-c", "import sys; sys.exit(3)"], {})
        child = Child(spec, Log(out), limit=3, window=60.0, first_backoff=0.05, stop=stop)
        child.start()
        deadline = time.monotonic() + 10
        while child.state != "failed" and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual(child.state, "failed")
        info = child.describe()
        self.assertEqual(info["restartsInWindow"], 3)
        self.assertEqual(info["lastExit"], 3)
        time.sleep(0.5)
        starts = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual(sum(1 for line in starts if line["kind"] == "child_started"), 4)
        self.assertEqual(sum(1 for line in starts if line["kind"] == "child_given_up"), 1)
        stop.set()
        child.stop()

    def test_a_killed_helper_is_restarted_and_counted(self) -> None:
        out = io.StringIO()
        stop = threading.Event()
        script = "import time\nwhile True: time.sleep(1)"
        child = Child(
            ChildSpec("sleeper", [sys.executable, "-c", script], {}),
            Log(out),
            limit=5,
            window=600.0,
            first_backoff=0.05,
            stop=stop,
        )
        child.start()
        deadline = time.monotonic() + 10
        while child.describe()["pid"] is None and time.monotonic() < deadline:
            time.sleep(0.05)
        first = child.describe()["pid"]
        import os
        import signal

        os.kill(first, signal.SIGKILL)
        while (child.describe()["pid"] in (None, first)) and time.monotonic() < deadline:
            time.sleep(0.05)
        info = child.describe()
        self.assertEqual(info["state"], "running")
        self.assertEqual(info["restartsInWindow"], 1)
        self.assertNotEqual(info["pid"], first)
        stop.set()
        self.assertIsNotNone(child.stop())


class WebAndMaskTests(unittest.TestCase):
    def test_key_rules(self) -> None:
        key = "k" * 32
        self.assertTrue(usable_api_key(key))
        self.assertFalse(usable_api_key("k" * 15))
        self.assertFalse(usable_api_key(None))
        self.assertTrue(key_matches(f"Bearer {key}", key))
        self.assertTrue(key_matches(f"bearer {key}", key))
        self.assertFalse(key_matches(f"Bearer {key}x", key))
        self.assertFalse(key_matches(key, key))
        self.assertFalse(key_matches(None, key))

    def test_masker_hides_every_loaded_value_in_every_line(self) -> None:
        out = io.StringIO()
        log = Log(out)
        secret = "SENTINEL-SECRET-VALUE-0123456789"
        log.masker.add(secret)
        log.emit("x", note=f"value {secret} here")
        log.forward("child", "stderr", f"plain line with {secret}")
        log.forward("child", "stdout", json.dumps({"kind": "y", "v": secret}))
        text = out.getvalue()
        self.assertNotIn(secret, text)
        self.assertEqual(text.count(REDACTED), 3)
        self.assertIn("Masker(<", repr(log.masker))
        self.assertNotIn(secret, repr(Masker()))

    def test_secret_value_repr_hides_the_value(self) -> None:
        self.assertNotIn("abc-secret", repr(SecretValue("ok", "abc-secret", "1")))


class SeedTests(unittest.TestCase):
    def test_the_sign_in_seed_never_replaces_a_restored_file_or_seeds_after_an_outage(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            value = json.dumps({"providers": {"x": 1}})
            self.assertEqual(
                home.seed_auth(
                    root, {"outcome": "no_snapshot_restored", "reason": "bucket_unavailable"}, value
                ),
                "not_seeded_restore_unsafe",
            )
            self.assertEqual(
                home.seed_auth(
                    root, {"outcome": "no_snapshot_restored", "reason": "no_snapshot_found"}, None
                ),
                "not_seeded_no_secret",
            )
            self.assertEqual(
                home.seed_auth(
                    root, {"outcome": "no_snapshot_restored", "reason": "no_snapshot_found"}, "[]"
                ),
                "not_seeded_secret_invalid",
            )
            self.assertEqual(
                home.seed_auth(
                    root, {"outcome": "no_snapshot_restored", "reason": "no_snapshot_found"}, value
                ),
                "seeded_from_secret",
            )
            self.assertEqual((root / "auth.json").stat().st_mode & 0o777, 0o600)
            (root / "auth.json").write_text(json.dumps({"providers": {"x": 2}}), encoding="utf-8")
            self.assertEqual(home.seed_auth(root, {"outcome": "restored"}, value), "kept_restored")
            self.assertIn('"x": 2', (root / "auth.json").read_text(encoding="utf-8"))

    def test_the_deployment_config_is_the_baseline_plus_the_model_keys(self) -> None:
        from a3_assistant import hermes_config, isolation

        built = home.deployment_config(model="m", context_length=65536, reasoning_effort="low")
        self.assertEqual(
            built["model"], {"default": "m", "provider": "openai-codex", "context_length": 65536}
        )
        self.assertEqual(isolation.check_config(built), ())
        baseline = hermes_config.security_baseline()
        for key, value in baseline.items():
            if key not in ("agent", "auxiliary"):
                self.assertEqual(built[key], value, key)

    def test_health_names_every_fault_matrix_dependency(self) -> None:
        entries = health.dependencies({})
        self.assertEqual(tuple(entries), health.FAULT_DEPENDENCIES)


if __name__ == "__main__":
    unittest.main()
