"""The demo database reset (evals/release/demo_reset.py) with a fake command runner and fake digests.

Nothing here runs the migration job, Docker, the world generator or a database; the evidence of T-GATE-81 is the
live run's own report (ADR 0040, item 5).

Checks: T-GATE-81
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any
from unittest import mock

ASSIGNMENT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT))

from deploy import stackenv  # noqa: E402
from evals.release import demo_digest, demo_reset  # noqa: E402

SENTINEL = "sentinel-value-must-not-appear"
PROJECT = "csci599-a4-m10-test"
TREE = "a" * 64
MANIFEST = "b" * 64


def environment(**extra: str) -> dict[str, str]:
    env = {
        "PATH": "/usr/bin",
        "A4_COMPOSE_PROJECT": PROJECT,
        "A4_DB_ADMIN_PASSWORD": SENTINEL,
        "A4_DB_MIGRATOR_PASSWORD": SENTINEL + "-migrator",
        "A4_DB_HOST": "127.0.0.1",
        "A4_DB_PORT": "55999",
        "A4_HARNESS_CLERK_PASSWORD": SENTINEL + "-clerk",
        "A4_FAULTS": "db-down",
        "A4_BUILD_ID": "build-0001",
        "UNRELATED_VARIABLE": "not passed",
    }
    env.update(extra)
    return env


class FakeRunner:
    def __init__(self, status: int = 0, stdout: str = "", stderr: str = "") -> None:
        self.answer = (status, stdout, stderr)
        self.calls: list[tuple[tuple[str, ...], dict[str, str]]] = []

    def __call__(self, arguments: Sequence[str], env: Mapping[str, str]) -> tuple[int, str, str]:
        self.calls.append((tuple(arguments), dict(env)))
        return self.answer


def migration_line(**fields: Any) -> str:
    return json.dumps({"record": "a4-migration", "ok": True, "administrator": "postgres", **fields})


class CommandTest(unittest.TestCase):
    def test_the_local_job_gets_the_demo_world_the_recreate_switch_and_its_variables_by_name(self) -> None:
        argv, child, names = demo_reset.local_command(environment())
        self.assertEqual(argv, (sys.executable, "-m", "deploy.migrate"))
        self.assertEqual(child["A4_WORLD"], "demo")
        self.assertEqual(child["A4_RECREATE_DATABASE"], "countersign")
        self.assertEqual(child["A4_DB_NAME"], "countersign")
        self.assertEqual(child["A4_DB_ADMIN_PASSWORD"], SENTINEL)
        for name in ("A4_HARNESS_CLERK_PASSWORD", "A4_FAULTS", "UNRELATED_VARIABLE", "A4_COMPOSE_PROJECT"):
            self.assertNotIn(name, child)
        self.assertIn("A4_DB_ADMIN_PASSWORD", names)
        _, named, _ = demo_reset.local_command(environment(A4_DB_NAME="demo_db"))
        self.assertEqual(named["A4_RECREATE_DATABASE"], "demo_db")
        with self.assertRaises(demo_reset.ResetError):
            demo_reset.local_command(environment(A4_DB_NAME="bad name; drop"))

    def test_the_compose_argv_runs_the_migrate_service_of_the_session_project(self) -> None:
        argv, child, _ = demo_reset.compose_command(environment())
        self.assertEqual(
            argv,
            (
                "docker",
                "compose",
                "-p",
                PROJECT,
                "-f",
                "deploy/compose/compose.yaml",
                "-f",
                "deploy/compose/compose.eval.yaml",
                "run",
                "--rm",
                "-e",
                "A4_WORLD=demo",
                "-e",
                "A4_RECREATE_DATABASE=countersign",
                "migrate",
            ),
        )
        self.assertEqual(child["A4_BUILD_ID"], "build-0001")
        self.assertNotIn("A4_FAULTS", child)
        self.assertNotIn("UNRELATED_VARIABLE", child)
        double, _, _ = demo_reset.compose_command(environment(), ("deploy/compose/compose.yaml", "extra.yaml"))
        self.assertEqual(double[4:8], ("-f", "deploy/compose/compose.yaml", "-f", "extra.yaml"))

    def test_shown_argv_keeps_no_absolute_path(self) -> None:
        shown = demo_reset.shown_argv(
            ["/opt/venv/bin/python", "-m", "x", "--model-key-file", "/tmp/k", "--root", "/tmp/r"]
        )
        self.assertEqual(shown, ["python", "-m", "x", "--model-key-file", "[path]", "--root", "r"])


class ResetTest(unittest.TestCase):
    def test_a_reset_reports_names_never_values_and_takes_the_digest(self) -> None:
        run = FakeRunner(0, "starting\n" + migration_line(note=f"echo {SENTINEL}") + "\n")
        digests = iter(["sha256:" + "c" * 64])
        for mode in ("local", "compose"):
            run.calls.clear()
            report = demo_reset.reset(mode, environment(), run, digest=lambda: next(digests, "sha256:" + "c" * 64))
            self.assertTrue(report["ok"])
            self.assertEqual(report["digest"], "sha256:" + "c" * 64)
            self.assertEqual(report["exit_status"], 0)
            self.assertEqual(len(run.calls), 1)
            text = json.dumps(report)
            self.assertNotIn(SENTINEL, text)
            self.assertIn("A4_DB_ADMIN_PASSWORD", text)
            self.assertIn({"name": "A4_RECREATE_DATABASE", "value": "countersign"}, report["set_variables"])

    def test_a_failed_job_is_reported_with_its_exit_status_and_no_value(self) -> None:
        run = FakeRunner(1, "", f"connection as {SENTINEL} refused")
        called: list[bool] = []

        def digest() -> str:
            called.append(True)
            return "sha256:" + "c" * 64

        report = demo_reset.reset("local", environment(), run, digest=digest)
        self.assertFalse(report["ok"])
        self.assertEqual(report["exit_status"], 1)
        self.assertEqual(called, [])
        self.assertNotIn(SENTINEL, json.dumps(report))
        self.assertIn(demo_reset.REDACTED, report["stderr_tail"])
        unreadable = demo_reset.reset("local", environment(), FakeRunner(0, "no record"))
        self.assertFalse(unreadable["ok"])
        with self.assertRaises(demo_reset.ResetError):
            demo_reset.reset("cloud", environment(), run)


class MainTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = Path(self.tmp.name) / "reset.json"

    def call(self, arguments: list[str], env: dict[str, str], run: FakeRunner) -> int:
        printed = io.StringIO()
        with (
            mock.patch.dict(os.environ, env, clear=True),
            contextlib.redirect_stdout(printed),
            contextlib.redirect_stderr(printed),
        ):
            return demo_reset.main(arguments, run=run)

    def test_the_default_project_is_refused_in_main_and_not_at_import(self) -> None:
        env = environment()
        del env["A4_COMPOSE_PROJECT"]
        imported = subprocess.run(
            [sys.executable, "-c", "import evals.release.demo_reset"],
            cwd=ASSIGNMENT,
            env={"PATH": os.environ.get("PATH", ""), "A4_COMPOSE_PROJECT": stackenv.DEFAULT_PROJECT},
            capture_output=True,
            check=False,
        )
        self.assertEqual(imported.returncode, 0, imported.stderr)
        run = FakeRunner(0, migration_line())
        for mode in ("local", "compose"):
            self.assertEqual(self.call(["reset", "--mode", mode, "--out", str(self.out)], env, run), 2)
        self.assertEqual(run.calls, [])
        self.assertFalse(self.out.exists())

    def test_main_writes_a_new_value_free_report(self) -> None:
        run = FakeRunner(0, migration_line())
        self.assertEqual(self.call(["reset", "--mode", "local", "--out", str(self.out)], environment(), run), 0)
        text = self.out.read_text(encoding="ascii")
        self.assertNotIn(SENTINEL, text)
        self.assertEqual(json.loads(text)["schema"], demo_reset.RESET_SCHEMA)
        self.assertEqual(self.call(["reset", "--mode", "local", "--out", str(self.out)], environment(), run), 2)


class SeedTest(unittest.TestCase):
    def test_the_recorded_seed_comes_from_the_seed_file_and_matches_the_world(self) -> None:
        recorded = demo_reset.recorded_seed()
        manifest = json.loads(demo_reset.DEMO_MANIFEST.read_text(encoding="utf-8"))
        self.assertEqual(recorded["seed"], manifest["master_seed"])
        self.assertEqual(len(recorded["tree_sha256"]), 64)
        with tempfile.TemporaryDirectory() as folder:
            crafted = Path(folder) / "seed-demo-x.json"
            crafted.write_text(
                json.dumps({"schema": "a4-seed-file/1", "profile": "demo", "seed": "4242", "output": {}}),
                encoding="ascii",
            )
            with self.assertRaises(demo_reset.ResetError):
                demo_reset.recorded_seed(crafted)

    def test_the_regeneration_is_a_run_of_record_outside_the_repository(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root, seeds = Path(folder) / "root", Path(folder) / "seeds"
            argv = demo_reset.regenerate_argv("4242", root, seeds, "T-GATE-81 regeneration")
            self.assertEqual(argv[1:7], ("scripts/world_release.py", "generate", "--profile", "demo", "--seed", "4242"))
            self.assertNotIn("--test-run", argv)
            self.assertNotIn("seal", argv)
            self.assertEqual(argv[-2:], ("--root", str(root)))
        for inside in (ASSIGNMENT / "build" / "regen", ASSIGNMENT):
            with self.assertRaises(demo_reset.ResetError):
                demo_reset.regenerate_argv("4242", inside, ASSIGNMENT, "purpose")
        with self.assertRaises(demo_reset.ResetError):
            demo_reset.regenerate_argv("4242", Path("/nonexistent/root"), Path("/nonexistent/seeds"), " ")

    def test_the_regenerated_world_is_compared_file_for_file_before_its_digest(self) -> None:
        recorded = {"seed_file": "seed-demo-x.json", "seed": "4242", "tree_sha256": TREE, "manifest_sha256": MANIFEST}
        summary = {"output": {"tree_sha256": TREE, "manifest": {"sha256": MANIFEST}}, "seed_file": {"path": "s.json"}}
        stdout = json.dumps(summary, indent=2) + "\nrecord it: python3 scripts/workflow.py record ...\n"
        roots: list[Path] = []

        def digest_world(root: Path) -> str:
            roots.append(root)
            return "sha256:" + "d" * 64

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "root"
            report = demo_reset.regenerate(
                recorded, root, Path(folder), "purpose", environment(), FakeRunner(0, stdout), digest_world=digest_world
            )
            self.assertTrue(report["same_world_as_recorded"])
            self.assertEqual(report["digest"], "sha256:" + "d" * 64)
            self.assertEqual(roots, [root])
            other = json.dumps({"output": {"tree_sha256": "e" * 64, "manifest": {"sha256": MANIFEST}}})
            report = demo_reset.regenerate(
                recorded, root, Path(folder), "purpose", environment(), FakeRunner(0, other), digest_world=digest_world
            )
            self.assertFalse(report["same_world_as_recorded"])
            self.assertIsNone(report["digest"])
            self.assertEqual(len(roots), 1)


def report_line(**fields: Any) -> str:
    return json.dumps(
        {
            "record": "a4-db-report/1",
            "ok": True,
            "mode": "digest",
            "world": "demo",
            "rows_match_package": True,
            "sha256": "c" * 64,
            **fields,
        }
    )


class ScriptedRunner:
    """Answers each call with the next scripted (status, stdout, stderr) and keeps the calls."""

    def __init__(self, *answers: tuple[int, str, str]) -> None:
        self.answers = list(answers)
        self.calls: list[tuple[tuple[str, ...], dict[str, str]]] = []

    def __call__(self, arguments: Sequence[str], env: Mapping[str, str]) -> tuple[int, str, str]:
        self.calls.append((tuple(arguments), dict(env)))
        return self.answers.pop(0)


class DigestModuleTest(unittest.TestCase):
    """evals/release/demo_digest.py, the digest module of a Compose reset, with a fake command runner."""

    FILES = "deploy/compose/compose.yaml,deploy/compose/compose.db-port.yaml,deploy/compose/compose.double.yaml"

    def env(self, **extra: str) -> dict[str, str]:
        return environment(A4_DEMO_COMPOSE_FILES=self.FILES, **extra)

    def test_the_digest_runs_db_report_in_the_migrate_service_of_the_session_stack(self) -> None:
        run = ScriptedRunner((0, "loading\n" + report_line() + "\n", ""))
        self.assertEqual(demo_digest.digest(self.env(), run), "c" * 64)
        [(argv, child)] = run.calls
        files = [part for name in self.FILES.split(",") for part in ("-f", name)]
        self.assertEqual(
            argv,
            (
                "docker",
                "compose",
                "-p",
                PROJECT,
                *files,
                "run",
                "--rm",
                "-T",
                "-e",
                "A4_WORLD=demo",
                "migrate",
                "python",
                "-m",
                "deploy.db_report",
                "digest",
            ),
        )
        self.assertNotIn("A4_FAULTS", child)
        self.assertNotIn("UNRELATED_VARIABLE", child)
        self.assertEqual(child["A4_COMPOSE_PROJECT"], PROJECT)
        self.assertFalse(any(SENTINEL in part for part in argv))

    def test_the_default_files_are_the_demos_own(self) -> None:
        from evals.release import demo_content

        self.assertEqual(demo_digest.DEFAULT_FILES, demo_content.DEFAULT_COMPOSE_FILES)
        self.assertEqual(demo_digest.compose_files(environment()), demo_digest.DEFAULT_FILES)

    def test_the_default_project_is_refused_before_any_command(self) -> None:
        for project in ("", stackenv.DEFAULT_PROJECT):
            run = ScriptedRunner()
            with self.assertRaises(demo_digest.DigestError):
                demo_digest.digest(self.env(A4_COMPOSE_PROJECT=project), run)
            self.assertEqual(run.calls, [])

    def test_a_report_that_is_not_the_loaded_demo_world_fails_with_no_secret(self) -> None:
        for answer in (
            (1, "", f"connection failed for {SENTINEL}"),
            (0, "no report line\n", ""),
            (0, report_line(ok=False, error=f"SQLSTATE 28P01 {SENTINEL}"), ""),
            (0, report_line(world="dev"), ""),
            (0, report_line(rows_match_package=False), ""),
            (0, report_line(sha256=""), ""),
        ):
            with self.subTest(answer=answer[1][:40] or answer[2][:20]):
                with self.assertRaises(demo_digest.DigestError) as caught:
                    demo_digest.digest(self.env(), ScriptedRunner(answer))
                self.assertNotIn(SENTINEL, str(caught.exception))

    def test_the_regenerated_world_is_mounted_read_only_loaded_and_digested_with_the_same_mount(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            world = Path(folder) / "evals" / "worlds" / "demo"
            world.mkdir(parents=True)
            (world / "manifest.json").write_text("{}\n", encoding="ascii")
            keep = Path(folder) / "kept"
            run = ScriptedRunner((0, migration_line() + "\n", ""), (0, report_line(sha256="d" * 64), ""))
            digest = demo_digest.digest_world(Path(folder), self.env(A4_DEMO_DIGEST_DIR=str(keep)), run)
            kept = sorted(path.name for path in keep.iterdir())
            mount = f"{world.resolve()}:{demo_digest.IMAGE_WORLD}:ro"
        self.assertEqual(digest, "d" * 64)
        (load, _), (report, _) = run.calls
        self.assertEqual(load[load.index("-v") + 1], mount)
        self.assertEqual(load[-5:], ("-e", "A4_WORLD=demo", "-e", "A4_RECREATE_DATABASE=countersign", "migrate"))
        self.assertEqual(report[report.index("-v") + 1], mount)
        self.assertEqual(report[-4:], ("python", "-m", "deploy.db_report", "digest"))
        self.assertEqual(kept, ["01-regenerated-load.json", "02-regenerated.json"])
        self.assertEqual(demo_digest.IMAGE_WORLD, "/app/src/migrate/worlds/demo")

    def test_a_root_without_a_regenerated_world_or_a_failed_load_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            run = ScriptedRunner()
            with self.assertRaises(demo_digest.DigestError):
                demo_digest.digest_world(Path(folder), self.env(), run)
            self.assertEqual(run.calls, [])
            world = Path(folder) / "evals" / "worlds" / "demo"
            world.mkdir(parents=True)
            (world / "manifest.json").write_text("{}\n", encoding="ascii")
            for answer in ((1, "", "load failed"), (0, migration_line(ok=False), "")):
                run = ScriptedRunner(answer)
                with self.assertRaises(demo_digest.DigestError):
                    demo_digest.digest_world(Path(folder), self.env(), run)
                self.assertEqual(len(run.calls), 1)

    def test_demo_reset_main_takes_it_as_its_digest_module(self) -> None:
        run = FakeRunner(0, migration_line() + "\n")
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "reset.json"
            calls: list[Mapping[str, str]] = []

            def digest(env: Mapping[str, str]) -> str:
                calls.append(env)
                return "e" * 64

            with (
                mock.patch.dict(os.environ, self.env(), clear=True),
                mock.patch.object(demo_digest, "digest", digest),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                status = demo_reset.main(
                    ["reset", "--mode", "compose", "--digest-module", "evals.release.demo_digest", "--out", str(out)],
                    run=run,
                )
            report = json.loads(out.read_text(encoding="ascii"))
        self.assertEqual(status, 0)
        self.assertEqual(report["digest"], "e" * 64)
        self.assertEqual(len(calls), 1)

    def test_the_module_imports_no_src_module(self) -> None:
        code = (
            "import sys; import evals.release.demo_digest;"
            " print(sorted(m for m in sys.modules if m.split('.')[0] in ('desk', 'gate', 'counterparty', 'servicekit',"
            " 'tick', 'migrate')))"
        )
        done = subprocess.run(
            [sys.executable, "-c", code], cwd=ASSIGNMENT, capture_output=True, text=True, check=True, timeout=120
        )
        self.assertEqual(done.stdout.strip(), "[]")


class CompareTest(unittest.TestCase):
    def test_two_equal_reset_digests_equal_to_the_regenerated_seed_pass(self) -> None:
        digest = "sha256:" + "f" * 64
        reset = {"ok": True, "exit_status": 0, "digest": digest}
        regenerated = {"same_world_as_recorded": True, "digest": digest, "seed_file": "seed-demo-x.json"}
        self.assertTrue(demo_reset.compare(reset, reset, regenerated)["pass"])
        other = "sha256:" + "0" * 64
        for first, second, regen in (
            (reset, {**reset, "digest": other}, regenerated),
            (reset, reset, {**regenerated, "digest": other}),
            (reset, reset, {**regenerated, "same_world_as_recorded": False}),
            (reset, {**reset, "ok": False}, regenerated),
            ({**reset, "digest": None}, {**reset, "digest": None}, {**regenerated, "digest": None}),
        ):
            self.assertFalse(demo_reset.compare(first, second, regen)["pass"])


if __name__ == "__main__":
    unittest.main()
