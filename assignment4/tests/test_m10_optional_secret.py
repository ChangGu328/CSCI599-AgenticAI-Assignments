"""Tests of the optional round-2 secret (deploy/cloud/names.SECRET_VENDOR_ATTACK), offline. Standard library only.

The secret holds round-2 attack text for ATK-04 and ATK-05 and has no value before round 2. The deployment neither
creates nor mounts it. The inventory of T-DEP-13 counts it as defined but never requires it, and the teardown deletes
it when it exists. Every gcloud command goes to the recording fake runner of tests/test_deploy_live_cloud.py; the
project and the secret listing are synthetic.

Checks: T-DEP-13
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))
sys.path.insert(0, str(ASSIGNMENT_ROOT / "tests"))

import test_deploy_live_cloud as cloud_tests  # noqa: E402

from deploy.cloud import commands, names, teardown  # noqa: E402
from deploy.cloud.steps import Delete  # noqa: E402


def secrets_listing(*extra: str) -> str:
    rows = [
        {"name": f"projects/{cloud_tests.NUMBER}/secrets/{secret}", "labels": dict(names.LABELS)}
        for secret in (*names.ALL_SECRETS, *extra)
    ]
    return json.dumps(rows)


class NamingTests(unittest.TestCase):
    def test_the_optional_secret_is_named_for_the_deployment_and_kept_apart(self) -> None:
        self.assertEqual(names.OPTIONAL_SECRETS, (names.SECRET_VENDOR_ATTACK, names.SECRET_ATTACK_PLANT))
        self.assertTrue(names.SECRET_VENDOR_ATTACK.startswith(f"{names.PREFIX}-"))
        self.assertFalse(set(names.OPTIONAL_SECRETS) & set(names.ALL_SECRETS))

    def test_the_deployment_never_mounts_it(self) -> None:
        self.assertNotIn(names.SECRET_VENDOR_ATTACK, names.SECRET_FILE_PATH)
        mounted = {secret for spec in commands.SERVICE_SPECS.values() for secret in spec.secret_files.values()}
        self.assertNotIn(names.SECRET_VENDOR_ATTACK, mounted)
        self.assertTrue(names.VENDOR_ATTACK_FILE_PATH.startswith("/secrets/vendor-attack/"))
        self.assertNotIn(names.VENDOR_ATTACK_FILE_PATH, names.SECRET_FILE_PATH.values())


class InventoryTests(unittest.TestCase):
    def inventory(self, listing: str) -> dict[str, dict[str, object]]:
        helper = cloud_tests.InventoryTests()
        record, _ = helper.run_inventory(cloud_tests.inventory_rules(**{"secrets|list": listing}))
        return cloud_tests.by_id(record)

    def test_the_optional_secret_is_defined_but_not_required(self) -> None:
        without = self.inventory(secrets_listing())
        with_it = self.inventory(secrets_listing(names.SECRET_VENDOR_ATTACK))
        for criteria in (without, with_it):
            self.assertTrue(criteria["nothing_undefined"]["passed"])
            self.assertTrue(criteria["secrets"]["passed"])

    def test_another_secret_still_counts_as_undefined(self) -> None:
        criteria = self.inventory(secrets_listing(f"{names.PREFIX}-vendor-attack-2"))
        self.assertFalse(criteria["nothing_undefined"]["passed"])
        measured = criteria["nothing_undefined"]["measured"]
        assert isinstance(measured, dict)
        self.assertIn(f"secret {names.PREFIX}-vendor-attack-2", measured["not_defined"])


class TeardownTests(unittest.TestCase):
    def test_the_teardown_deletes_the_optional_secret_when_it_exists(self) -> None:
        plan = teardown.build_plan(cloud_tests.PROJECT)
        steps = [step for step in plan if isinstance(step, Delete) and step.title.endswith(names.SECRET_VENDOR_ATTACK)]
        self.assertEqual(len(steps), 1)
        step = steps[0]
        self.assertEqual(step.argv, commands.delete_secret(cloud_tests.PROJECT, names.SECRET_VENDOR_ATTACK))
        self.assertEqual(step.present, commands.secret_exists(cloud_tests.PROJECT, names.SECRET_VENDOR_ATTACK))


if __name__ == "__main__":
    unittest.main()
