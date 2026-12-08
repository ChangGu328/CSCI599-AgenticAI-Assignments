"""Tests of scripts/dependency_inventory.py: the dependency inventory of the release-candidate tree.

Standard library only. One test reads this tree (read-only, Git included only through `git rev-parse` and `git
status`); the others build a synthetic assignment directory in a temporary folder with a small Compose file, package
files and pins written for these tests, and some pass a synthetic cloud plan. The inventory is the first clause of
T-GATE-42; the failure cases built from it stay drills of M10, whose evidence is their own result files.

Checks: T-GATE-42
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import sys
import tempfile
import unittest
from collections.abc import Mapping
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ASSIGNMENT_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(ASSIGNMENT_ROOT))

import dependency_inventory  # noqa: E402

from deploy.cloud import commands, names  # noqa: E402

_LONG_DIGITS = re.compile(r"\d{10}")

STACK = """name: synthetic
services:
  db:
    image: postgres
  migrate:
    build:
      context: ../../build/deploy-images/migrate
  desk:
    build:
      context: ../../build/deploy-images/desk
    read_only: true
    environment:
      PORT: "8080"
      A4_DB_HOST: db
      A4_DB_USER: desk_rw
      A4_SELF_URL: "http://desk:8080"
      A4_GATE_URL: "http://gate:8080"
      A4_VENDOR_BASE_URL: "http://counterparty:8080"
      A4_VENDOR_TOKEN_FILE: /run/secrets/vendor-tokens.env
    secrets:
      - source: desk_db_login
        target: A4_DB_PASSWORD
      - source: vendor_tokens
        target: vendor-tokens.env
    depends_on:
      migrate:
        condition: service_completed_successfully
  gate:
    environment:
      A4_DB_HOST: db
      A4_DESK_URL: "http://desk:8080"
    ports:
      - "127.0.0.1:${A4_GATE_HOST_PORT:-8081}:8080"
    depends_on:
      migrate:
        condition: service_completed_successfully
  counterparty:
    environment:
      A4_DB_HOST: db
    secrets:
      - source: vendor_db_login
        target: A4_DB_PASSWORD
"""

UNKNOWN_MOUNT = """      - source: mystery
        target: mystery.bin
"""


def word_hex(word: str) -> str:
    counter = 0
    while True:
        text = hashlib.sha256(f"{word}-{counter}".encode()).hexdigest()
        if not _LONG_DIGITS.search(text):
            return text
        counter += 1


PINS = f'''"""Synthetic pins for the tests."""
REPOSITORY = "example/weights"
REVISION = "{word_hex("revision")[:40]}"
WEIGHTS_NAME = "example-weights"
MODEL_FILE = PinnedFile(repository_path="model.onnx", name="model.onnx", sha256="{word_hex("model")}", size=10)
'''


def synthetic_root(folder: Path, stack: str = STACK) -> Path:
    root = folder / "assignment"
    files = {
        "deploy/compose/compose.yaml": stack,
        "deploy/compose/compose.extra.yaml": 'services:\n  desk:\n    ports: !override\n      - "1:2"\n',
        "deploy/compose/compose.small.yaml": 'services:\n  desk:\n    environment:\n      A4_EXTRA: "1"\n',
        "deploy/launch.sh": '#!/bin/sh\nexec python -m "$A4_SERVICE"\n',
        "src/desk/model_routes.json": json.dumps(
            {"primary": {"provider": "claude_api", "model": "m", "timeout_seconds": 9}}
        ),
        "src/desk/templates/page.html": "<p>page</p>\n",
        "src/desk/__pycache__/cached.pyc": "not copied",
        "src/desk/app.py": "VALUE = 1\n",
        "src/servicekit/templates/base.html": "<p>base</p>\n",
        "src/gate/templates/inbox.html": "<p>inbox</p>\n",
        "src/counterparty/model_routes.json": json.dumps({"fallback": {"provider": "gemini_api", "model": "m"}}),
        "src/desk/embedding/pins.py": PINS,
        "db/cases.sql": "CREATE TABLE example (id int);\n",
    }
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def by_id(found: Mapping[str, Any], service: str) -> dict[str, Any]:
    return {entry["id"]: entry for entry in found["services"][service]["dependencies"]}


@dataclass(frozen=True)
class ExtendedSpec(commands.ServiceSpec):
    """A synthetic plan entry with a field the inventory does not know."""

    cache_urls: Mapping[str, str] = field(default_factory=dict)


class RealTreeTests(unittest.TestCase):
    found: dict[str, Any]

    @classmethod
    def setUpClass(cls) -> None:
        cls.found = dependency_inventory.inventory()

    def test_every_dependency_has_a_kind_and_all_seven_kinds_are_listed(self) -> None:
        self.assertEqual(self.found["schema"], "a4-dependency-inventory/1")
        self.assertEqual(self.found["unclassified"], [])
        self.assertTrue(self.found["passed"])
        self.assertEqual(self.found["kinds_missing"], [])
        self.assertEqual(
            set(self.found["kinds_found"]),
            {"database", "model_routes", "peer", "secret", "schema", "weights", "startup_file"},
        )
        self.assertTrue(all(count > 0 for count in self.found["kinds_found"].values()))

    def test_the_gaps_of_the_drill_tables_are_covered_by_the_gate42_tables(self) -> None:
        self.assertEqual(self.found["uncovered"], [])
        for service, dependency in (
            ("desk", "peer:counterparty"),
            ("desk", "secret:A4_VENDOR_TOKEN_FILE"),
            ("counterparty", "secret:A4_VENDOR_TOKEN_FILE"),
            ("counterparty", "model_routes"),
            ("desk", "weights"),
            ("gate", "schema"),
            ("gate", "startup_files"),
        ):
            with self.subTest(service=service, dependency=dependency):
                drills = by_id(self.found, service)[dependency]["drills"]
                self.assertTrue(drills["covered"])
                self.assertEqual(len(drills["by"]), 1)
                self.assertTrue(
                    drills["by"][0].startswith(
                        f"evals/release/gate42_compose.py NEW_DEPENDENCIES[{service}, {dependency}]: T-GATE-36"
                    )
                )
                self.assertNotIn("note", drills)
        sources = {item["path"] for item in self.found["sources"]}
        self.assertIn("evals/release/gate42_compose.py", sources)

    def test_the_drilled_dependencies_are_covered(self) -> None:
        for service, dependency in (
            ("desk", "database"),
            ("desk", "peer:gate"),
            ("desk", "model_routes"),
            ("desk", "secret:A4_SESSION_SECRET"),
            ("gate", "peer:desk"),
            ("gate", "secret:A4_EDGE_SECRET_TICK"),
            ("counterparty", "database"),
            ("counterparty", "secret:A4_DB_PASSWORD"),
        ):
            with self.subTest(service=service, dependency=dependency):
                self.assertTrue(by_id(self.found, service)[dependency]["drills"]["covered"])

    def test_both_topologies_are_read(self) -> None:
        desk = by_id(self.found, "desk")
        places = " ".join(desk["database"]["found_in"])
        self.assertIn("deploy/compose/compose.yaml services.desk.environment.A4_DB_HOST", places)
        self.assertIn("--set-cloudsql-instances", places)
        self.assertIn("src/desk/model_routes.json", desk["model_routes"]["found_in"])
        self.assertTrue(desk["weights"]["detail"]["files"])
        self.assertTrue(any(item["path"] == "deploy/launch.sh" for item in desk["startup_files"]["detail"]["files"]))
        self.assertTrue(desk["schema"]["detail"]["sql_files"])

    def test_digest_lists_hold_path_and_sha256_and_no_value_is_written(self) -> None:
        for item in self.found["sources"]:
            self.assertEqual(set(item), {"path", "sha256"})
        text = json.dumps(self.found)
        for value in ("http://gate:8080", "fixture-clerk-local-only", "${A4_", "/run/secrets/model-keys.env"):
            self.assertNotIn(value, text)
        self.assertTrue(text.isascii())
        self.assertNotIn(str(Path.home()), text)

    def test_an_overlay_outside_the_subset_is_listed_as_unparsed(self) -> None:
        files = {entry["path"]: entry for entry in self.found["compose_files"]}
        self.assertTrue(files["deploy/compose/compose.yaml"]["parsed"])
        self.assertTrue(all(entry["sha256"] for entry in files.values()))


class SyntheticTreeTests(unittest.TestCase):
    def test_the_compose_file_and_the_images_give_each_kind(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            found = dependency_inventory.inventory(synthetic_root(Path(folder)), specs={})
        desk = by_id(found, "desk")
        self.assertEqual(desk["database"]["kind"], "database")
        self.assertEqual(desk["peer:gate"]["kind"], "peer")
        self.assertEqual(desk["peer:counterparty"]["kind"], "peer")
        self.assertEqual(desk["secret:A4_DB_PASSWORD"]["kind"], "secret")
        self.assertEqual(desk["secret:A4_VENDOR_TOKEN_FILE"]["detail"]["files"], ["vendor-tokens.env"])
        self.assertEqual(desk["schema"]["kind"], "schema")
        self.assertEqual(desk["model_routes"]["detail"]["routes"][0]["provider"], "claude_api")
        self.assertEqual(desk["weights"]["detail"]["files"][0]["path"], "model.onnx")
        startup = [item["path"] for item in desk["startup_files"]["detail"]["files"]]
        self.assertIn("src/desk/templates/page.html", startup)
        self.assertNotIn("src/desk/__pycache__/cached.pyc", startup)
        self.assertNotIn("src/desk/app.py", startup)
        self.assertEqual(found["unclassified"], [])
        self.assertIn("peer:desk", by_id(found, "gate"))
        self.assertIn(
            "published port of gate: host port variable A4_GATE_HOST_PORT (deploy/stackenv.py)",
            found["services"]["gate"]["not_dependencies"],
        )
        self.assertIn(
            "A4_SELF_URL: the service's own address, not a dependency", found["services"]["desk"]["not_dependencies"]
        )

    def test_the_vendor_token_file_is_covered_by_the_gate42_table_not_the_drills(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            found = dependency_inventory.inventory(synthetic_root(Path(folder)), specs={})
        drills = by_id(found, "desk")["secret:A4_VENDOR_TOKEN_FILE"]["drills"]
        self.assertTrue(drills["covered"])
        self.assertEqual(
            drills["by"],
            [
                "evals/release/gate42_compose.py NEW_DEPENDENCIES[desk, secret:A4_VENDOR_TOKEN_FILE]:"
                " T-GATE-36 absent/malformed"
            ],
        )
        self.assertNotIn("note", drills)
        self.assertEqual(found["uncovered"], [])

    def test_a_dependency_in_neither_table_is_uncovered(self) -> None:
        stack = STACK.replace(
            "      - source: vendor_db_login\n        target: A4_DB_PASSWORD\n",
            "      - source: vendor_db_login\n        target: A4_DB_PASSWORD\n"
            "      - source: extra_login\n        target: A4_EXTRA_LOGIN\n",
        )
        with tempfile.TemporaryDirectory() as folder:
            found = dependency_inventory.inventory(synthetic_root(Path(folder), stack), specs={})
        self.assertEqual(
            found["uncovered"],
            [
                {
                    "service": "counterparty",
                    "id": "secret:A4_EXTRA_LOGIN",
                    "kind": "secret",
                    "note": "no drill table names it",
                }
            ],
        )
        self.assertTrue(found["passed"])

    def test_an_unknown_mount_has_no_kind_and_fails_the_inventory(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = synthetic_root(Path(folder), STACK + UNKNOWN_MOUNT)
            out = Path(folder) / "inventory.json"
            stderr = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(stderr):
                status = dependency_inventory.main(["--out", str(out), "--root", str(root)])
            found = json.loads(out.read_text(encoding="ascii"))
        self.assertEqual(status, 1)
        self.assertEqual(
            [(item["service"], item["id"]) for item in found["unclassified"]], [("counterparty", "mount:mystery.bin")]
        )
        self.assertIn("mount:mystery.bin", stderr.getvalue())
        self.assertFalse(found["passed"])

    def test_an_unknown_key_host_or_plan_field_has_no_kind(self) -> None:
        stack = STACK.replace(
            "  gate:\n    environment:\n",
            '  gate:\n    volumes:\n      - "data:/data"\n    environment:\n      A4_CACHE_URL: "http://cache:6379"\n',
        )
        spec = ExtendedSpec(
            name=names.GATE,
            image="gate",
            db_role=names.ROLE_GATE,
            secret_env={},
            model_secret_env={},
            edge_callers={},
            peer_url_env={},
            cache_urls={"A4_CACHE_URL": "cache"},
        )
        with tempfile.TemporaryDirectory() as folder:
            found = dependency_inventory.inventory(synthetic_root(Path(folder), stack), specs={names.GATE: spec})
        self.assertEqual(
            sorted(item["id"] for item in found["unclassified"]), ["compose:volumes", "host:cache", "plan:cache_urls"]
        )

    def test_overlays_are_listed_and_one_outside_the_subset_is_unparsed(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            found = dependency_inventory.inventory(synthetic_root(Path(folder)), specs={})
        files = {entry["path"]: entry for entry in found["compose_files"]}
        self.assertFalse(files["deploy/compose/compose.extra.yaml"]["parsed"])
        self.assertIn("!override", files["deploy/compose/compose.extra.yaml"]["reason"])
        self.assertEqual(
            files["deploy/compose/compose.small.yaml"]["adds_to_services"], {"desk": ["environment.A4_EXTRA"]}
        )
        self.assertTrue(found["passed"])

    def test_bad_input_exits_2(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            missing = synthetic_root(Path(folder) / "one", STACK.replace("  counterparty:", "  vendor:"))
            broken = synthetic_root(Path(folder) / "two", "services:\n  desk: [\n")
            fine = synthetic_root(Path(folder) / "three")
            existing = Path(folder) / "exists.json"
            existing.write_text("{}", encoding="ascii")
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                statuses = [
                    dependency_inventory.main(["--out", str(Path(folder) / "a.json"), "--root", str(missing)]),
                    dependency_inventory.main(["--out", str(Path(folder) / "b.json"), "--root", str(broken)]),
                    dependency_inventory.main(["--out", str(existing), "--root", str(fine)]),
                ]
            self.assertEqual(statuses, [2, 2, 2])
            self.assertFalse((Path(folder) / "a.json").exists())

    def test_the_real_plan_adds_the_cloud_secrets_and_the_model_keys(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            found = dependency_inventory.inventory(synthetic_root(Path(folder)))
        desk = by_id(found, "desk")
        self.assertIn("secret:ANTHROPIC_API_KEY", desk)
        self.assertEqual(
            desk["secret:A4_VENDOR_TOKEN_FILE"]["detail"]["mount"], names.SECRET_FILE_PATH[names.SECRET_VENDOR_TOKENS]
        )
        self.assertIn(
            f"deploy/cloud/commands.py SERVICE_SPECS[{names.COUNTERPARTY}].model_secret_env (the model keys)",
            by_id(found, "counterparty")["model_routes"]["found_in"],
        )
        self.assertEqual(found["unclassified"], [])


if __name__ == "__main__":
    unittest.main()
