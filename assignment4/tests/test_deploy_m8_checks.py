"""The M8 Compose check runner (deploy/m8_checks.py) on TEST DOUBLES of Docker's answers; no container runs.

T-MEM-04 is an integration test on the running Compose stack and its evidence is that run's record; these tests
check how the runner reads `docker inspect` and the write attempts and when it passes (ADR 0040, item 5).

Checks: T-MEM-04
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from typing import Any, ClassVar
from unittest import mock

ASSIGNMENT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT))

from deploy import m8_checks  # noqa: E402


class FakeDocker:
    """TEST DOUBLE of the inspected stack: per service its read-only flag, its mounts and its write outcome."""

    def __init__(self, read_only: dict[str, bool], volumes: dict[str, list[str]], refused: dict[str, bool]) -> None:
        self.read_only = read_only
        self.volumes = volumes
        self.refused = refused

    def containers(self, name: str) -> dict[str, str]:
        return {service: f"{name}-{service}-1" for service in self.read_only}

    def mounts_of(self, container: str) -> list[dict[str, Any]]:
        service = container.split("-")[-2]
        return [
            {"type": "volume", "name": volume, "destination": "/data", "read_write": True}
            for volume in self.volumes.get(service, [])
        ]

    def read_only_root(self, container: str) -> bool:
        return self.read_only[container.split("-")[-2]]

    def write_attempt(self, container: str) -> dict[str, Any]:
        refused = self.refused[container.split("-")[-2]]
        return {"exit_status": 3 if refused else 0, "output": "", "refused": refused}


def run_with(fake: FakeDocker) -> dict[str, Any]:
    with (
        mock.patch.object(m8_checks, "containers", fake.containers),
        mock.patch.object(m8_checks, "mounts_of", fake.mounts_of),
        mock.patch.object(m8_checks, "read_only_root", fake.read_only_root),
        mock.patch.object(m8_checks, "write_attempt", fake.write_attempt),
    ):
        return m8_checks.check_t_mem_04({"A4_COMPOSE_PROJECT": "csci599-a4-m8"})


SOUND = {"db": False, "desk": True, "gate": True, "counterparty": True, "tick": True}


class TMem04Tests(unittest.TestCase):
    sound: ClassVar[dict[str, bool]] = SOUND

    def test_a_sound_stack_passes(self) -> None:
        fake = FakeDocker(self.sound, {"db": ["csci599-a4-m8_db-data"]}, dict.fromkeys(self.sound, True))
        result = run_with(fake)
        self.assertTrue(result["passed"], result["criteria"])
        self.assertEqual(result["named_volumes"], [{"service": "db", "volume": "csci599-a4-m8_db-data"}])

    def test_a_writable_root_a_second_volume_or_a_write_that_lands_fails(self) -> None:
        cases = {
            "writable root": FakeDocker(dict(self.sound, gate=False), {"db": ["v"]}, dict.fromkeys(self.sound, True)),
            "second volume": FakeDocker(self.sound, {"db": ["v"], "desk": ["w"]}, dict.fromkeys(self.sound, True)),
            "write lands": FakeDocker(self.sound, {"db": ["v"]}, dict(dict.fromkeys(self.sound, True), desk=False)),
        }
        for name, fake in cases.items():
            with self.subTest(case=name):
                self.assertFalse(run_with(fake)["passed"])
