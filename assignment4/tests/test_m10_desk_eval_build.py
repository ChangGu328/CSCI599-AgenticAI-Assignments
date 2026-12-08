"""Tests of evals/release/desk_eval_build.py: the desk-eval build of the release candidate and its build log, offline.

Standard library only. The staging runs in a synthetic assignment tree (the FakeTree of tests/test_deploy_images.py
with the test-only wiring added) with a fake `uv export`; no image is built: a fake runner answers the gcloud and
docker commands with synthetic digests (the SHA-256 of a word, with no run of ten digits). The build log is then read
by evals/release/rc_record.py as the build log of the extra image desk-eval. The live build stays a live step of M10.

Checks: T-GATE-41, T-OBJ-02
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path, PurePosixPath
from typing import Any

import app_path  # noqa: F401

import test_deploy_images as images
import test_m10_rc_record as rc_tests

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from deploy import build_context  # noqa: E402
from deploy.cloud import commands  # noqa: E402
from deploy.cloud.runner import Outcome  # noqa: E402
from evals.release import desk_eval_build as tool  # noqa: E402
from evals.release import rc_record  # noqa: E402

PROJECT = "example-project"
NUMBER = "424242"
COMMIT = rc_tests.COMMIT
EVAL_DIGEST = rc_tests.digest("desk-eval-build")
NOTE = "the working tree equals its commit"


def evaluation_tree() -> images.FakeTree:
    """The synthetic tree with the files that the evaluation context of desk adds."""
    tree = images.FakeTree()
    for relative in build_context.TEST_WIRING_FILES:
        tree.write(relative, f'"""Synthetic {relative}."""\n')
    tree.write("tests/wiring/__init__.py", '"""Synthetic test-only wiring."""\n')
    tree.write("tests/wiring/desk.py", '"""Synthetic selection."""\n')
    return tree


class FakeRunner:
    """Answers the commands of a build; records every command. uv export writes the requirements file."""

    def __init__(self, root: Path, *, fail: str | None = None, number: str = NUMBER, printed: str | None = None):
        self.root = root
        self.fail = fail
        self.number = number
        self.printed = printed
        self.argvs: list[tuple[str, ...]] = []

    def run(self, argv: Sequence[str], *, stdin: str | None = None) -> Outcome:
        command = tuple(argv)
        self.argvs.append(command)
        if self.fail is not None and self.fail in command:
            return Outcome(1, "", "synthetic failure")
        if command[:2] == ("uv", "export"):
            target = self.root / command[-1]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(images.REQUIREMENTS, encoding="ascii")
            return Outcome(0, "", "")
        if command[:3] == ("gcloud", "projects", "describe"):
            return Outcome(0, self.number + "\n", "")
        if command[:4] == ("gcloud", "artifacts", "docker", "images"):
            reference = f"us-central1-docker.pkg.dev/{PROJECT}/csci599-a4/desk-eval@{EVAL_DIGEST}"
            return Outcome(0, (self.printed if self.printed is not None else reference) + "\n", "")
        if command[:3] == ("docker", "image", "inspect"):
            return Outcome(0, (self.printed if self.printed is not None else EVAL_DIGEST) + "\n", "")
        return Outcome(0, "", "")


class StagingTests(unittest.TestCase):
    """The desk-eval context is staged as Compose stages it, under its own build root."""

    def setUp(self) -> None:
        self.tree = evaluation_tree()
        self.addCleanup(self.tree.close)

    def test_the_evaluation_context_carries_the_wiring_beside_the_production_desk(self) -> None:
        build_id, staged = tool.stage_desk_eval(self.tree.root, tool.BUILD_ROOT, self.tree.exporter, self.tree.weights)
        self.assertTrue(staged.evaluation)
        self.assertEqual(staged.directory, PurePosixPath("build/rc-desk-eval/desk-eval"))
        self.assertIn("src/wiring/__init__.py", staged.files)
        self.assertIn("src/evals/render/extract.py", staged.files)
        self.assertRegex(build_id, r"^build-[0-9a-f]{12}$")
        self.assertFalse((self.tree.root / "build" / "deploy-images").exists(), "the deploy's contexts stay alone")
        config = json.loads((self.tree.root / staged.directory / "cloudbuild.json").read_text(encoding="ascii"))
        self.assertIn(f"BUILD_ID={build_id}", config["steps"][0]["args"])
        self.assertIn("SERVICE=desk", config["steps"][0]["args"])
        production = self.tree.root / "build" / "rc-desk-eval" / "desk"
        self.assertFalse((production / "src" / "wiring").exists(), "the production desk beside it has no wiring")


class CommandTests(unittest.TestCase):
    def test_the_cloud_build_submits_the_evaluation_context_as_its_own_image(self) -> None:
        target = tool.Target(tool.CLOUD, PROJECT)
        build = target.build_argv("build-abc")
        self.assertEqual(build[:4], ("gcloud", "builds", "submit", "build/rc-desk-eval/desk-eval"))
        self.assertIn("--config=build/rc-desk-eval/desk-eval/cloudbuild.json", build)
        self.assertIn(
            f"--substitutions=_IMAGE=us-central1-docker.pkg.dev/{PROJECT}/csci599-a4/desk-eval:build-abc", build
        )
        digest = target.digest_argv("build-abc")
        self.assertIn(f"us-central1-docker.pkg.dev/{PROJECT}/csci599-a4/desk-eval:build-abc", digest)
        self.assertIn("--format=value(image_summary.fully_qualified_digest)", digest)
        for argv in (build, digest):
            self.assertFalse(any(commands.BUILD_ID in part for part in argv))

    def test_the_local_build_uses_the_arguments_of_the_staged_cloud_build_config(self) -> None:
        target = tool.Target(tool.LOCAL)
        self.assertEqual(
            target.build_argv("build-abc"),
            (
                "docker",
                "build",
                "--build-arg",
                "SERVICE=desk",
                "--build-arg",
                "BUILD_ID=build-abc",
                "--tag",
                "csci599-a4-desk-eval:build-abc",
                "build/rc-desk-eval/desk-eval",
            ),
        )
        self.assertEqual(
            target.digest_argv("build-abc"),
            ("docker", "image", "inspect", "--format", "{{.Id}}", "csci599-a4-desk-eval:build-abc"),
        )

    def test_only_a_sha256_digest_is_taken(self) -> None:
        cloud, local = tool.Target(tool.CLOUD, PROJECT), tool.Target(tool.LOCAL)
        self.assertEqual(
            cloud.parse_digest(f"path/desk-eval@{EVAL_DIGEST}\n"), (EVAL_DIGEST, f"path/desk-eval@{EVAL_DIGEST}")
        )
        self.assertEqual(cloud.parse_digest("path/desk-eval:latest"), (None, None))
        self.assertEqual(local.parse_digest(EVAL_DIGEST), (EVAL_DIGEST, None))
        self.assertEqual(local.parse_digest("sha256:" + "g" * 64), (None, None))


class MainTests(unittest.TestCase):
    """The command line: the dry run, a live build with a fake runner, and its refusals."""

    def setUp(self) -> None:
        self.tree = evaluation_tree()
        self.addCleanup(self.tree.close)
        self.out_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.out_dir.cleanup)
        self.out = Path(self.out_dir.name) / "desk-eval-build.json"
        self.staged: list[PurePosixPath] = []

    def stager(self, root: Path, build_root: PurePosixPath, exporter: Any) -> tuple[str, build_context.StagedImage]:
        self.staged.append(build_root)
        return tool.stage_desk_eval(root, build_root, exporter, self.tree.weights)

    def main(self, *arguments: str, runner: FakeRunner | None = None, commit: str = COMMIT) -> tuple[int, str, str]:
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            try:
                status = tool.main(
                    list(arguments),
                    runner=runner,
                    stager=self.stager,
                    commit_reader=lambda root: (commit, NOTE),
                    root=self.tree.root,
                )
            except SystemExit as stop:
                status = int(stop.code or 0)
        return status, stdout.getvalue(), stderr.getvalue()

    def test_the_dry_run_prints_the_plan_and_stages_nothing(self) -> None:
        status, out, _ = self.main("--commit", COMMIT, "--project", PROJECT)
        self.assertEqual(status, 0)
        self.assertIn("gcloud builds submit build/rc-desk-eval/desk-eval", out)
        self.assertIn("--extra-image desk-eval=desk-eval", out)
        self.assertEqual(self.staged, [])
        self.assertFalse(self.out.exists())

    def test_a_cloud_build_writes_a_log_that_the_release_candidate_record_reads(self) -> None:
        runner = FakeRunner(self.tree.root)
        status, out, _ = self.main(
            "--commit", COMMIT, "--project", PROJECT, "--live", "--out", str(self.out), runner=runner
        )
        self.assertEqual(status, 0, out)
        text = self.out.read_text(encoding="ascii")
        self.assertNotIn(PROJECT, text)
        self.assertNotIn(str(self.tree.root), text)
        log = json.loads(text)
        self.assertEqual(log["schema"], tool.SCHEMA)
        self.assertTrue(log["complete"])
        self.assertFalse(log["deployed"])
        self.assertEqual(log["source_commit"], COMMIT)
        self.assertEqual(log["images"], {"desk-eval": EVAL_DIGEST})
        self.assertEqual(
            log["image_references"],
            {"desk-eval": f"us-central1-docker.pkg.dev/<project>/csci599-a4/desk-eval@{EVAL_DIGEST}"},
        )
        self.assertEqual(log["build_ids"], {"desk-eval": log["build_id"]})
        self.assertEqual(log["context"]["test_wiring"], "present: evaluation image")
        self.assertEqual([step["exit_status"] for step in log["steps"]], [0, 0, 0])
        self.assertEqual(self.staged, [tool.BUILD_ROOT])
        record = rc_record.write(
            COMMIT, rc_tests.TAG, rc_tests.build_log(), extras=[("desk-eval", "desk-eval")], extra_log=log
        )
        (extra,) = record["extra_images"]
        self.assertEqual((extra["digest"], extra["build_id"]), (EVAL_DIGEST, log["build_id"]))
        self.assertFalse(extra["counts_toward_three"])
        self.assertEqual(len(record["images"]), 3)

    def test_a_local_build_records_the_local_image_id(self) -> None:
        runner = FakeRunner(self.tree.root)
        status, _, _ = self.main("--commit", COMMIT, "--local", "--live", "--out", str(self.out), runner=runner)
        self.assertEqual(status, 0)
        log = json.loads(self.out.read_text(encoding="ascii"))
        self.assertEqual(log["builder"], tool.LOCAL)
        self.assertIn("local image id", log["digest_kind"])
        self.assertEqual(log["images"], {"desk-eval": EVAL_DIGEST})
        self.assertNotIn("image_references", log)
        self.assertFalse(any(argv[0] == "gcloud" for argv in runner.argvs))

    def test_a_failed_build_still_writes_an_incomplete_log(self) -> None:
        runner = FakeRunner(self.tree.root, fail="submit")
        status, _, _ = self.main(
            "--commit", COMMIT, "--project", PROJECT, "--live", "--out", str(self.out), runner=runner
        )
        self.assertEqual(status, 1)
        log = json.loads(self.out.read_text(encoding="ascii"))
        self.assertFalse(log["complete"])
        self.assertNotIn("images", log)
        self.assertIn("Build the desk-eval image", log["failure"])

    def test_a_digest_read_without_a_digest_is_incomplete(self) -> None:
        runner = FakeRunner(self.tree.root, printed="csci599-a4-desk-eval:latest")
        status, _, _ = self.main("--commit", COMMIT, "--local", "--live", "--out", str(self.out), runner=runner)
        self.assertEqual(status, 1)
        self.assertEqual(
            json.loads(self.out.read_text(encoding="ascii"))["failure"], "the digest read printed no sha256 digest"
        )

    def test_the_refusals(self) -> None:
        runner = FakeRunner(self.tree.root)
        live = ("--live", "--out", str(self.out))
        cases = {
            "a malformed commit": (("--commit", COMMIT[:12], "--local", *live), COMMIT),
            "a tree that differs from the commit": (("--commit", COMMIT, "--local", *live), ""),
            "a live run without --out": (("--commit", COMMIT, "--local", "--live"), COMMIT),
            "both builders": (("--commit", COMMIT, "--local", "--project", PROJECT, *live), COMMIT),
            "a malformed project id": (("--commit", COMMIT, "--project", "Bad_Project", *live), COMMIT),
            "--out without --live": (("--commit", COMMIT, "--local", "--out", str(self.out)), COMMIT),
        }
        for name, (arguments, commit) in cases.items():
            with self.subTest(name):
                status, _, _ = self.main(*arguments, runner=runner, commit=commit)
                self.assertEqual(status, 2)
                self.assertFalse(self.out.exists())
        self.assertEqual(self.staged, [])
        self.out.write_text("{}\n", encoding="ascii")
        status, _, _ = self.main("--commit", COMMIT, "--local", *live, runner=runner)
        self.assertEqual((status, self.out.read_text(encoding="ascii")), (2, "{}\n"), "an existing file is kept")

    def test_a_cloud_build_stops_before_staging_without_the_project_number(self) -> None:
        runner = FakeRunner(self.tree.root, number="")
        status, _, err = self.main(
            "--commit", COMMIT, "--project", PROJECT, "--live", "--out", str(self.out), runner=runner
        )
        self.assertEqual(status, 1)
        self.assertIn("project number", err)
        self.assertFalse(self.out.exists())
        self.assertEqual(self.staged, [])


if __name__ == "__main__":
    unittest.main()
