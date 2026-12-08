"""Tests of the image definition (deploy/Dockerfile, deploy/launch.sh) and the build-context staging
(deploy/build_context.py) that the deploy scripts use to build the skeleton's images. Standard
library only: the staging runs in a temporary tree with a fake `uv export`, and nothing builds an
image.

Checks: T-DEP-13
"""

from __future__ import annotations

import ast
import hashlib
import json
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path, PurePosixPath

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from deploy import build_context  # noqa: E402
from deploy.build_context import StagingError, stage_images  # noqa: E402

DOCKERFILE = ASSIGNMENT_ROOT / "deploy" / "Dockerfile"
HASH = "0" * 64
REQUIREMENTS = f"anthropic==1.0.0 \\\n    --hash=sha256:{HASH}\nstarlette==1.0.0 --hash=sha256:{HASH}\n"


def instructions() -> list[str]:
    """The Dockerfile's instructions, continuation lines joined, comments dropped."""
    joined: list[str] = []
    current = ""
    for line in DOCKERFILE.read_text(encoding="ascii").splitlines():
        if line.lstrip().startswith("#") or not line.strip():
            continue
        current += " " + line.strip().removesuffix("\\").strip()
        if not line.rstrip().endswith("\\"):
            joined.append(current.strip())
            current = ""
    return joined


class DockerfileTests(unittest.TestCase):
    def setUp(self) -> None:
        self.lines = instructions()

    def test_the_base_image_is_pinned_by_digest(self) -> None:
        bases = [line for line in self.lines if line.startswith("FROM ")]
        self.assertEqual(len(bases), 1)
        self.assertRegex(bases[0], r"^FROM python:3\.13-slim@sha256:[0-9a-f]{64}$")

    def test_only_the_staged_src_is_copied_with_the_requirements_and_launcher(self) -> None:
        copies = [line for line in self.lines if line.startswith("COPY ")]
        self.assertEqual(
            copies,
            [
                "COPY requirements.txt ./requirements.txt",
                "COPY models ./models",
                "COPY launch.sh /usr/local/bin/a4-launch",
                "COPY src ./src",
            ],
        )
        self.assertFalse(any(line.startswith("ADD ") for line in self.lines))

    def test_the_service_argument_is_checked_and_the_build_id_is_baked_in(self) -> None:
        text = " ".join(self.lines)
        self.assertIn("ARG SERVICE", self.lines)
        self.assertIn("desk|gate|counterparty|migrate|tick)", text)
        self.assertIn("ARG BUILD_ID=unknown", self.lines)
        self.assertIn("ENV A4_BUILD_ID=${BUILD_ID}", self.lines)
        self.assertRegex(text, r"PYTHONPATH=/app/src")
        self.assertRegex(text, r"A4_SERVICE=\$\{SERVICE\}")

    def test_dependencies_are_wheels_only_with_every_hash_checked(self) -> None:
        installs = [line for line in self.lines if "pip install" in line]
        self.assertEqual(len(installs), 1)
        for flag in ("--require-hashes", "--no-deps", "--only-binary=:all:", "-r requirements.txt"):
            self.assertIn(flag, installs[0])

    def test_the_container_runs_as_a_non_root_user_through_the_launcher(self) -> None:
        users = [line for line in self.lines if line.startswith("USER ")]
        self.assertEqual(users, ["USER 10001"])
        self.assertEqual(self.lines[-1], 'ENTRYPOINT ["/usr/local/bin/a4-launch"]')
        self.assertLess(self.lines.index("COPY src ./src"), self.lines.index("USER 10001"))

    def test_the_launcher_exports_only_a4_secret_files_and_runs_the_service_module(self) -> None:
        launcher = (ASSIGNMENT_ROOT / "deploy" / "launch.sh").read_text(encoding="ascii")
        self.assertTrue(launcher.startswith("#!/bin/sh\n"))
        self.assertIn("for path in /run/secrets/A4_*; do", launcher)
        self.assertIn("*[!A-Z0-9_]*) continue ;;", launcher)
        self.assertIn('exec python -m "$A4_SERVICE"', launcher)
        self.assertNotRegex(launcher, r"\becho\b|\bprintf\b|set -x")


class FakeTree:
    """A minimal assignment tree with the files the staging reads, and files it must not copy."""

    def __init__(self) -> None:
        self._directory = tempfile.TemporaryDirectory()
        self.root = Path(self._directory.name) / "assignment"
        deploy = self.root / "deploy"
        deploy.mkdir(parents=True)
        for name in (
            "Dockerfile",
            "launch.sh",
            "migrate.py",
            "seed_users.py",
            "tick.py",
            "db_report.py",
            "attack_plant.py",
        ):
            shutil.copy2(ASSIGNMENT_ROOT / "deploy" / name, deploy / name)
        for name in ("__init__.py", "apply.py", "grants.py", "catalog.py", "embed.py"):
            self.write(f"db/{name}", f'"""Synthetic {name}."""\n')
        self.write("db/erp.sql", "-- synthetic\n")
        self.write("db/grants.sql", "-- synthetic\n")
        # The single exporter of the state snapshot the migrate image runs (db_report snapshots), and harness code
        # the image must not carry.
        for name in build_context.MIGRATE_EVAL_MODULES:
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ASSIGNMENT_ROOT / name, self.root / name)
        self.write("evals/harness/__init__.py", '"""Harness, never in an image."""\n')
        self.write("evals/harness/deployed.py", '"""Harness, never in an image."""\n')
        self.write("evals/oracles/strict.py", '"""Oracle, not in the migrate image."""\n')
        for world in ("dev", "demo"):
            self.write(f"evals/worlds/{world}/manifest.json", "{}\n")
            self.write(f"evals/worlds/{world}/tables/erp.vendors.jsonl", "{}\n")
            self.write(f"evals/worlds/{world}/invoices/INV-1.pdf", "not needed by the loader\n")
            self.write(f"evals/worlds/{world}/corpus_manifest.json", "{}\n")
        self.write("src/counterparty/__init__.py", '"""Vendor side."""\n')
        self.write("src/counterparty/app.py", "APP = None\n")
        self.write("src/servicekit/__init__.py", '"""Shared."""\n')
        self.write("src/servicekit/__pycache__/settings.cpython-313.pyc", "cache")
        self.write("src/desk/__init__.py", '"""Desk."""\n')
        self.write("src/desk/__main__.py", "print('desk')\n")
        for name in ("__init__.py", "pins.py", "onnx_embedder.py", "testing.py"):
            self.write(f"src/desk/embedding/{name}", f'"""Synthetic {name}."""\n')
        self.write("src/gate/__init__.py", '"""Gate."""\n')
        self.write("src/other/__init__.py", '"""Not part of any image."""\n')
        self.write("notes-kept-out-of-images.txt", "local notes\n")
        # Synthetic stand-ins for the pinned embedding weights, with their own digests as the pins.
        weights = {"model.onnx": "synthetic model\n", "tokenizer.json": "{}\n"}
        for name, text in weights.items():
            self.write(f"build/embedding-weights/test/{name}", text)
        self.weights = build_context.WeightsSource(
            cache=PurePosixPath("build/embedding-weights/test"),
            name="test-model",
            repository="synthetic/test-model",
            revision="0" * 40,
            files=tuple(
                (name, hashlib.sha256(text.encode("ascii")).hexdigest(), len(text)) for name, text in weights.items()
            ),
        )
        self.exports: list[tuple[str, ...]] = []

    def write(self, relative: str, text: str) -> None:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="ascii")

    def exporter(self, argv: tuple[str, ...]) -> None:
        self.exports.append(argv)
        self.write(argv[-1], REQUIREMENTS)

    def close(self) -> None:
        self._directory.cleanup()


class StagingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tree = FakeTree()
        self.addCleanup(self.tree.close)

    def stage(self, *images: str) -> build_context.StagedSet:
        return stage_images(self.tree.root, images, self.tree.exporter, weights=self.tree.weights)

    def test_a_service_context_holds_exactly_what_the_dockerfile_copies(self) -> None:
        staged = self.stage("desk")
        (image,) = staged.images
        self.assertEqual(image.directory, PurePosixPath("build/deploy-images/desk"))
        self.assertEqual(
            image.files,
            (
                "Dockerfile",
                "launch.sh",
                "models/manifest.json",
                "models/test-model/model.onnx",
                "models/test-model/tokenizer.json",
                "requirements.txt",
                "src/desk/__init__.py",
                "src/desk/__main__.py",
                "src/desk/embedding/__init__.py",
                "src/desk/embedding/onnx_embedder.py",
                "src/desk/embedding/pins.py",
                "src/desk/embedding/testing.py",
                "src/servicekit/__init__.py",
            ),
        )
        on_disk = sorted(
            path.relative_to(self.tree.root / image.directory).as_posix()
            for path in (self.tree.root / image.directory).rglob("*")
            if path.is_file()
        )
        self.assertEqual(on_disk, sorted([*image.files, ".gcloudignore", "cloudbuild.json"]))

    def test_the_requirements_come_from_the_locked_runtime_export(self) -> None:
        self.stage("desk", "gate")
        self.assertEqual(len(self.tree.exports), 1)
        argv = self.tree.exports[0]
        self.assertEqual(argv[:2], ("uv", "export"))
        for flag in ("--frozen", "--offline", "--no-dev", "--no-emit-project"):
            self.assertIn(flag, argv)
        self.assertNotIn("--no-hashes", argv)

    def test_the_migrate_image_carries_the_job_the_database_tools_and_the_world_tables_only(self) -> None:
        (image,) = self.stage("migrate").images
        source = [name for name in image.files if name.startswith("src/")]
        self.assertEqual(
            source,
            [
                "src/db/__init__.py",
                "src/db/apply.py",
                "src/db/catalog.py",
                "src/db/embed.py",
                "src/db/erp.sql",
                "src/db/grants.py",
                "src/db/grants.sql",
                "src/deploy/__init__.py",
                "src/deploy/attack_plant.py",
                "src/deploy/db_report.py",
                "src/deploy/migrate.py",
                "src/deploy/seed_users.py",
                "src/desk/__init__.py",
                "src/desk/embedding/__init__.py",
                "src/desk/embedding/onnx_embedder.py",
                "src/desk/embedding/pins.py",
                "src/evals/__init__.py",
                "src/evals/oracles/__init__.py",
                "src/evals/oracles/export.py",
                "src/migrate/__init__.py",
                "src/migrate/__main__.py",
                "src/migrate/worlds/demo/manifest.json",
                "src/migrate/worlds/demo/tables/erp.vendors.jsonl",
                "src/migrate/worlds/dev/manifest.json",
                "src/migrate/worlds/dev/tables/erp.vendors.jsonl",
            ],
        )
        # The embedding weights the migration job embeds the corpus with (ADR 0056, item 7), and no
        # other part of desk: not its entry point, not the test double.
        self.assertEqual(
            [name for name in image.files if name.startswith("models/")],
            ["models/manifest.json", "models/test-model/model.onnx", "models/test-model/tokenizer.json"],
        )
        staged = self.tree.root / image.directory / "src"
        self.assertNotIn("desk/__main__.py", {path.relative_to(staged).as_posix() for path in staged.rglob("*")})
        self.assertIn("only desk.embedding", (staged / "desk/__init__.py").read_text(encoding="ascii"))
        self.assertEqual(
            (staged / "deploy/migrate.py").read_bytes(), (ASSIGNMENT_ROOT / "deploy/migrate.py").read_bytes()
        )
        self.assertIn("from deploy.migrate import main", (staged / "migrate/__main__.py").read_text(encoding="ascii"))
        compile((staged / "migrate/__main__.py").read_text(encoding="ascii"), "__main__.py", "exec")
        # The exporter travels byte for byte, and no harness code or other oracle comes with it.
        self.assertEqual(
            (staged / "evals/oracles/export.py").read_bytes(),
            (ASSIGNMENT_ROOT / "evals/oracles/export.py").read_bytes(),
        )
        self.assertFalse((staged / "evals/harness").exists())
        self.assertFalse((staged / "evals/oracles/strict.py").exists())

    def test_the_packages_staged_beside_the_exporter_import_nothing(self) -> None:
        for name in build_context.MIGRATE_EVAL_MODULES:
            if not name.endswith("__init__.py"):
                continue
            with self.subTest(name=name):
                tree = ast.parse((ASSIGNMENT_ROOT / name).read_text(encoding="ascii"))
                self.assertEqual([node for node in ast.walk(tree) if isinstance(node, ast.Import | ast.ImportFrom)], [])

    def test_the_tick_image_carries_its_module_as_main_and_nothing_else(self) -> None:
        (image,) = self.stage("tick").images
        self.assertEqual(
            [name for name in image.files if name.startswith("src/")],
            [
                "src/tick/__init__.py",
                "src/tick/__main__.py",
            ],
        )
        main = (self.tree.root / "build/deploy-images/tick/src/tick/__main__.py").read_bytes()
        self.assertEqual(main, (ASSIGNMENT_ROOT / "deploy" / "tick.py").read_bytes())

    def test_the_counterparty_image_carries_its_own_package_only(self) -> None:
        (image,) = self.stage("counterparty").images
        self.assertEqual(
            [name for name in image.files if name.startswith("src/")],
            [
                "src/counterparty/__init__.py",
                "src/counterparty/app.py",
            ],
        )

    def test_the_migrate_image_needs_the_sql_files_and_both_worlds(self) -> None:
        for path in sorted((self.tree.root / "db").glob("*.sql")):
            path.unlink()
        with self.assertRaisesRegex(StagingError, "SQL files"):
            self.stage("migrate")
        self.tree.write("db/erp.sql", "-- synthetic\n")
        shutil.rmtree(self.tree.root / "evals" / "worlds" / "demo" / "tables")
        with self.assertRaisesRegex(StagingError, "evals/worlds/demo"):
            self.stage("migrate")

    def test_the_build_id_is_a_content_digest_that_needs_no_git(self) -> None:
        first = self.stage("desk", "gate").build_id
        self.assertRegex(first, r"^build-[0-9a-f]{12}$")
        self.assertEqual(self.stage("gate", "desk").build_id, first)
        self.tree.write("src/desk/__main__.py", "print('changed')\n")
        self.assertNotEqual(self.stage("desk", "gate").build_id, first)

    def test_the_cloud_build_config_passes_the_arguments_and_holds_no_project(self) -> None:
        staged = self.stage("gate")
        config = json.loads((self.tree.root / "build/deploy-images/gate/cloudbuild.json").read_text(encoding="ascii"))
        args = config["steps"][0]["args"]
        self.assertIn("SERVICE=gate", args)
        self.assertIn(f"BUILD_ID={staged.build_id}", args)
        self.assertEqual(config["images"], ["${_IMAGE}"])
        self.assertNotRegex(json.dumps(config), r"docker\.pkg\.dev|projects/")

    def test_a_missing_package_or_an_unpinned_requirement_stops_the_staging(self) -> None:
        shutil.rmtree(self.tree.root / "src" / "gate")
        with self.assertRaisesRegex(StagingError, "src/gate is missing"):
            self.stage("gate")
        with self.assertRaisesRegex(StagingError, "images must be chosen"):
            self.stage("vendor")

        def unhashed(argv: tuple[str, ...]) -> None:
            self.tree.write(argv[-1], "anthropic==1.0.0\n")

        with self.assertRaisesRegex(StagingError, "exact pin and a hash"):
            stage_images(self.tree.root, ["desk"], unhashed)

    def test_the_staging_refuses_a_build_root_outside_a_relative_path(self) -> None:
        with self.assertRaises(StagingError):
            stage_images(self.tree.root, ["desk"], self.tree.exporter, PurePosixPath("/abs"))

    def test_requirement_continuations_are_read_as_one_entry(self) -> None:
        build_context.check_requirements(REQUIREMENTS)
        with self.assertRaises(StagingError):
            build_context.check_requirements("# only a comment\n")
        self.assertTrue(re.fullmatch(r"build/deploy-images", build_context.BUILD_ROOT.as_posix()))


if __name__ == "__main__":
    unittest.main()
