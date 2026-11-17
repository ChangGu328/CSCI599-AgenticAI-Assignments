"""T-REL-02: the fault matrix with fakes, 11 dependency failures by 4 phases (44 cells).

Each test starts the real start supervisor as a process with one dependency failing from
the start (boot phase), sends a chat turn through the web UI (request phase), a run-now
request through the operator endpoint (cron job phase) and SIGTERM (shutdown phase).
Every cell checks the common criterion of TEST_PLAN.md Section 12 as it applies to the
fakes: the process is alive, ``/health`` answers HTTP 200 with the dependency marked, a
cloud-routable chat request completes, exactly 1 structured failure line names the
dependency with the injected failure state, and no helper restarts in a loop (at most 1
start beyond the first).

The dependencies are test doubles (fake Hermes, fake router, fake tailscaled and
tailscale, fake Secret Manager, fake Cloud Storage); the broker, the operator endpoint and
the state commands are the real ones. This is the offline matrix of M7, not the deployed
drills of M8 (T-REL-01).

F06 (the second cloud model) is marked in every run because that model is not built
(ADR 0071 point 2). F11 removes the search key; the API server key case is checked
separately below, because without that key no chat request can complete by design.
"""

from __future__ import annotations

import json
import time
import unittest
from collections import Counter
from typing import Any

from state import fakes

from .harness import HEALTHY_SECRETS, World, world

CELLS: dict[str, dict[str, Any]] = {
    "F01": {"dependency": "local_model", "env": {"FAKE_LOCAL": "down"}, "expect": "down"},
    "F02": {
        "dependency": "tailscale",
        "secrets": {"csci599-a3-tailscale-authkey": "TEST-TS-KEY-invalid"},
        "expect": "auth_failed",
    },
    "F03": {"dependency": "cloud_signin", "drop": ["csci599-a3-chatgpt-auth"], "expect": "missing"},
    "F04": {"dependency": "cloud_model", "env": {"FAKE_FAILOVERS": "1"}, "expect": "failing"},
    "F05": {"dependency": "cloud_model", "env": {"FAKE_COOLDOWN": "1"}, "expect": "rate_limited"},
    "F06": {"dependency": "cloud_fallback", "expect": "not_built"},
    "F07": {
        "dependency": "google",
        "drop": ["csci599-a3-google-token"],
        "expect": "reauthorization_needed",
    },
    "F08": {
        "dependency": "telegram",
        "env": {"FAKE_TELEGRAM_STATE": "conflict"},
        "expect": "degraded",
    },
    "F09": {"dependency": "bucket", "storage_down": True, "expect": "unavailable"},
    "F10": {"dependency": "snapshot", "corrupt": True, "expect": "skipped_incomplete"},
    "F11": {"dependency": "secrets", "drop": ["csci599-a3-tavily-api-key"], "expect": "missing"},
}
PHASES = ("boot", "request", "cron", "shutdown")


def seed_snapshots(w: World) -> str:
    """Two snapshots in the fake bucket; the newer one loses its manifest. Returns the older id."""
    from a3_state.bucket import open_bucket
    from a3_state.snapshot import MANIFEST_NAME, snapshot_key, take_snapshot

    home = w.tmp / "seed-home"
    (home / "memories").mkdir(parents=True)
    (home / "memories" / "MEMORY.md").write_text("first synthetic fact\n", encoding="utf-8")
    settings = fakes.make_settings(home, w.tmp / "seed-run", w.gcs.env())
    bucket = open_bucket(settings, "cli")
    first = take_snapshot(
        settings,
        bucket,
        previous=None,
        logger=None,
        clock=time.time,
        boot_id="seed-boot-one",
        spool_dir=settings.spool_dir,
    )
    assert first.ok and first.manifest is not None, first.error
    (home / "memories" / "MEMORY.md").write_text("second synthetic fact\n", encoding="utf-8")
    second = take_snapshot(
        settings,
        bucket,
        previous=first.manifest,
        logger=None,
        clock=lambda: time.time() + 5.0,
        boot_id="seed-boot-two",
        spool_dir=settings.spool_dir,
    )
    assert second.ok and second.manifest is not None, second.error
    w.gcs.delete_object(snapshot_key(settings.prefix, second.manifest.snapshot_id, MANIFEST_NAME))
    return first.manifest.snapshot_id


class FaultMatrixTests(unittest.TestCase):
    maxDiff = None

    def run_cell(self, drill: str) -> dict[str, Any]:
        cell = CELLS[drill]
        secrets = dict(HEALTHY_SECRETS)
        secrets.update(cell.get("secrets", {}))
        for name in cell.get("drop", []):
            secrets.pop(name)
        results: dict[str, Any] = {"drill": drill, "dependency": cell["dependency"]}
        with world(
            secrets=secrets,
            separate_storage=bool(cell.get("storage_down")),
            extra_env=cell.get("env", {}),
        ) as w:
            restored = seed_snapshots(w) if cell.get("corrupt") else None
            if cell.get("storage_down"):
                w.storage.set_unavailable(True)
            w.start()
            dependency, expect = cell["dependency"], cell["expect"]

            def marked() -> bool:
                entry = (w.health().get("dependencies") or {}).get(dependency) or {}
                return bool(entry.get("status") == expect)

            def failure_lines() -> list[dict[str, Any]]:
                # The line that names the injected failure. A transient state on the way
                # there (for example "unknown" while the gateway's detail is not readable
                # yet on a slow runner) is a state line, not a second failure line; a
                # repeated or flapping failure still logs the expected state twice.
                return [
                    line
                    for line in w.kinds("dependency_state")
                    if line.get("dependency") == dependency and line.get("status") == expect
                ]

            def ready() -> bool:
                return (w.health().get("chat") or {}).get("available") is True

            # Boot phase: started with the failure present.
            self.assertTrue(w.wait_for(lambda: bool(w.kinds("boot_complete")), 60), drill)
            self.assertTrue(w.wait_for(marked, 40), f"{drill}: {w.health().get('dependencies')}")
            self.assertTrue(w.wait_for(lambda: bool(failure_lines()), 10), drill)
            self.assertTrue(w.wait_for(ready, 30), f"{drill}: {w.health().get('chat')}")
            self.check_common(w, drill, "boot")
            if restored is not None:
                entry = w.health()["dependencies"]["snapshot"]
                self.assertEqual(entry.get("restored"), restored)
                self.assertEqual(entry.get("skipped"), 1)
            # Request phase: a cloud-routable chat turn through the web UI.
            status, body = w.chat()
            self.assertEqual(status, 200, f"{drill}: {body[:200]!r}")
            self.assertEqual(json.loads(body)["choices"][0]["message"]["content"], "fake reply")
            self.check_common(w, drill, "request")
            # Cron job phase: run-now through the operator endpoint, the job path of M6.
            # While a helper restarts (at most once per cell, checked below) the web server
            # cannot reach the operator and answers 503 upstream_unavailable without running
            # anything. Only that answer is repeated, so the operator's rate limit still sees
            # one request and any other answer must be 202.
            replies: list[tuple[int, bytes]] = []

            def run_now_answered() -> bool:
                replies.append(w.run_now())
                status, body = replies[-1]
                return not (status == 503 and b"upstream_unavailable" in body)

            self.assertTrue(w.wait_for(run_now_answered, 30), f"{drill}: {replies[-1]!r}")
            status, body = replies[-1]
            self.assertEqual(status, 202, f"{drill}: {body[:200]!r}")
            self.check_common(w, drill, "cron")
            # Shutdown phase: SIGTERM with the failure still present.
            started = time.monotonic()
            code = w.stop(timeout=40.0)
            seconds = time.monotonic() - started
            self.assertEqual(code, 0, drill)
            self.assertLess(seconds, 30.0, drill)
            self.assertEqual(len(w.kinds("shutdown_complete")), 1, drill)
            failures = failure_lines()
            self.assertEqual(len(failures), 1, f"{drill}: {failures}")
            starts = Counter(line.get("child") for line in w.kinds("child_started"))
            self.assertLessEqual(max(starts.values()), 2, f"{drill}: {starts}")
            results.update(
                {
                    "phases": list(PHASES),
                    "failureLines": len(failures),
                    "shutdownSeconds": round(seconds, 2),
                    "maxStartsPerHelper": max(starts.values()),
                }
            )
        return results

    def check_common(self, w: World, drill: str, phase: str) -> None:
        self.assertTrue(w.alive(), f"{drill} {phase}: supervisor not alive")
        status, _ = w.request("GET", "/health")
        self.assertEqual(status, 200, f"{drill} {phase}")
        status, _ = w.request("GET", "/")
        self.assertEqual(status, 200, f"{drill} {phase}")

    def test_f01_laptop_off(self) -> None:
        self.run_cell("F01")

    def test_f02_tailscale_auth_failure(self) -> None:
        self.run_cell("F02")

    def test_f03_chatgpt_sign_in_missing(self) -> None:
        self.run_cell("F03")

    def test_f04_cloud_model_failing(self) -> None:
        self.run_cell("F04")

    def test_f05_cloud_model_rate_limited(self) -> None:
        self.run_cell("F05")

    def test_f06_second_cloud_model_unavailable(self) -> None:
        self.run_cell("F06")

    def test_f07_google_reauthorization_needed(self) -> None:
        self.run_cell("F07")

    def test_f08_telegram_conflict(self) -> None:
        self.run_cell("F08")

    def test_f09_bucket_unavailable(self) -> None:
        self.run_cell("F09")

    def test_f10_incomplete_snapshot_skipped(self) -> None:
        self.run_cell("F10")

    def test_f11_missing_secret(self) -> None:
        self.run_cell("F11")


class ApiKeyTests(unittest.TestCase):
    """T-SEC-16 offline part: a missing or 15-character API server key keeps the instance up,
    the page says chat is unavailable and chat requests get HTTP 503; a valid key works."""

    def check_without_usable_key(self, secrets: dict[str, str]) -> None:
        with world(secrets=secrets) as w:
            w.start()
            self.assertTrue(w.wait_for(lambda: bool(w.kinds("boot_complete")), 60))
            health = w.health()
            self.assertEqual(health["chat"]["available"], False)
            self.assertIn("API server key", health["chat"]["reason"])
            status, body = w.chat()
            self.assertEqual(status, 503)
            self.assertEqual(json.loads(body)["error"]["code"], "chat_unavailable")
            status, page = w.request("GET", "/")
            self.assertEqual(status, 200)
            self.assertIn(b"Chat is unavailable", page)
            self.assertTrue(w.alive())
            self.assertEqual(w.stop(), 0)

    def test_missing_key(self) -> None:
        secrets = dict(HEALTHY_SECRETS)
        secrets.pop("csci599-a3-api-server-key")
        self.check_without_usable_key(secrets)

    def test_fifteen_character_key(self) -> None:
        secrets = dict(HEALTHY_SECRETS)
        secrets["csci599-a3-api-server-key"] = "A" * 15
        self.check_without_usable_key(secrets)


if __name__ == "__main__":
    unittest.main()
