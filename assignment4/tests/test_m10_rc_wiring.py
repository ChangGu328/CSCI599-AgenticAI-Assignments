"""The release-candidate wiring of M10: the deploy's agent-only case wiring, the world the deploy loads with the
sealed world staged into the migrate image, and the split of the Compose evaluation overlay.

Standard library only. No gcloud command runs (a recording fake answers) and nothing is built: the staging runs in
the synthetic tree of tests/test_deploy_images.py with a synthetic sealed world in a temporary directory, never the
repository's own world directories.

- ADR 0116 item 7: the cloud deploy offers the agent wiring alone, since the production image ignores the baseline.
- The migrate image carries the sealed world when the tree holds it (deploy/build_context.py WORLDS), with the same
  files as the dev and demo worlds, and the deploy takes the world as an option (deploy/cloud/names.py WORLD stays
  dev); the vendor tokens follow the world named.
- ADR 0116, Consequences: compose.eval.yaml is the union of compose.eval-image.yaml (the evaluation image of desk,
  no database port) and compose.db-port.yaml (the database on 127.0.0.1, no image or wiring change).

Checks: T-DEP-13, T-SAFE-15
"""

from __future__ import annotations

import contextlib
import io
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

import test_deploy_cloud_plans as cloud_tests
import test_deploy_images as images

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from deploy import build_context  # noqa: E402
from deploy.build_context import StagingError, stage_images  # noqa: E402
from deploy.cloud import commands, deploy, names  # noqa: E402
from deploy.cloud.steps import Command, Context, EnsureSecret, vendor_token_file  # noqa: E402
from deploy.compose_subset import Node, parse  # noqa: E402

PROJECT = cloud_tests.PROJECT
COMPOSE = ASSIGNMENT_ROOT / "deploy" / "compose"
TEST_ONLY_VARIABLES = (
    "A4_CASE_WIRING",
    "A4_READER",
    "A4_VENDOR_CONTACT",
    "A4_PLANNER_DOUBLE",
    "A4_A2A_KILL_POINT",
    "A4_MEMORY_ABLATION",
)


def run_main(*argv: str) -> tuple[int, str, str]:
    """deploy.main with the recording runner (a dry run unless --live), its exit status and printed text."""
    stdout, stderr = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        try:
            status = deploy.main(list(argv), runner=cloud_tests.FakeRunner())
        except SystemExit as stop:
            status = int(stop.code or 0)
    return status, stdout.getvalue(), stderr.getvalue()


def migrate_deploy(plan: list[Any]) -> tuple[str, ...]:
    return next(
        step.argv
        for step in plan
        if isinstance(step, Command) and step.argv[:5] == ("gcloud", "run", "jobs", "deploy", names.MIGRATE)
    )


def vendor_token_step(plan: list[Any]) -> EnsureSecret:
    return next(step for step in plan if isinstance(step, EnsureSecret) and step.secret == names.SECRET_VENDOR_TOKENS)


class AgentOnlyCaseWiringTest(unittest.TestCase):
    """ADR 0116 item 7: the deploy offers the agent wiring alone; the baseline is refused at every entry."""

    def test_the_default_and_the_only_choice_is_the_agent(self) -> None:
        self.assertEqual(commands.CASE_WIRINGS, ("agent",))
        environment = commands.service_environment(PROJECT, names.DESK)
        self.assertEqual((environment["A4_CASE_WIRING"], environment["A4_READER"]), ("agent", "model"))
        desk = next(
            argv
            for argv in cloud_tests.command_argvs(deploy.build_plan(PROJECT))
            if argv[:4] == ("gcloud", "run", "deploy", names.DESK)
        )
        self.assertIn("A4_CASE_WIRING=agent", next(arg for arg in desk if arg.startswith("--set-env-vars=")))

    def test_the_baseline_is_refused_by_the_commands_the_plan_and_the_command_line(self) -> None:
        with self.assertRaises(ValueError):
            commands.deploy_service(PROJECT, names.DESK, case_wiring="baseline")
        with self.assertRaises(ValueError):
            deploy.build_plan(PROJECT, case_wiring="baseline")
        status, _, err = run_main("--project", PROJECT, "--case-wiring", "baseline")
        self.assertEqual(status, 2)
        self.assertIn("invalid choice", err)
        status, out, _ = run_main("--project", PROJECT, "--case-wiring", "agent")
        self.assertEqual(status, 0)
        self.assertIn("A4_CASE_WIRING=agent", out)


class WorldOptionTest(unittest.TestCase):
    """The deploy takes the world as an option; dev stays the default and every other world is refused."""

    def test_names_offers_the_worlds_that_the_migrate_image_can_carry(self) -> None:
        self.assertEqual(names.WORLD, "dev")
        self.assertEqual(names.WORLD_CHOICES, build_context.WORLDS)
        self.assertEqual(names.check_world("sealed"), "sealed")
        for bad in ("", "Sealed", "prod", "../dev"):
            with self.subTest(world=bad), self.assertRaises(ValueError):
                names.check_world(bad)

    def test_the_default_plan_loads_dev_as_before(self) -> None:
        plan = deploy.build_plan(PROJECT)
        self.assertIn("--set-env-vars=" + commands.pairs(commands.migrate_environment(PROJECT)), migrate_deploy(plan))
        self.assertEqual(commands.migrate_environment(PROJECT)["A4_WORLD"], "dev")
        self.assertEqual(vendor_token_step(plan).build, vendor_token_file)

    def test_a_plan_for_the_sealed_world_loads_it_and_gives_its_vendors_tokens(self) -> None:
        plan = deploy.build_plan(PROJECT, world="sealed")
        environment = commands.migrate_environment(PROJECT, "sealed")
        self.assertEqual(environment["A4_WORLD"], "sealed")
        self.assertIn("--set-env-vars=" + commands.pairs(environment), migrate_deploy(plan))
        step = vendor_token_step(plan)
        self.assertIn("sealed world", step.title)
        self.assertIn("sealed world", step.content)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            table = root / "evals" / "worlds" / "sealed" / "tables" / "erp.vendors.jsonl"
            table.parent.mkdir(parents=True)
            table.write_text('{"vendor_code": "ZED"}\n{"vendor_code": "ALPHA"}\n', encoding="ascii")
            assert step.build is not None
            lines = step.build(root).splitlines()
        self.assertEqual([line.split("=", 1)[0] for line in lines], ["A4_VENDOR_TOKEN_ALPHA", "A4_VENDOR_TOKEN_ZED"])
        with self.assertRaises(ValueError):
            deploy.build_plan(PROJECT, world="prod")

    def test_the_command_line_takes_the_world_and_the_record_names_it(self) -> None:
        status, out, _ = run_main("--project", PROJECT, "--world", "demo")
        self.assertEqual(status, 0)
        self.assertIn("A4_WORLD=demo", out)
        status, _, err = run_main("--project", PROJECT, "--world", "prod")
        self.assertEqual(status, 2)
        self.assertIn("invalid choice", err)
        ctx = Context(runner=cloud_tests.FakeRunner(), out=io.StringIO(), live=False)
        self.assertEqual(deploy.deploy_record(ctx, 0, "2026-12-05T00:00:00Z", None)["world"], "dev")
        self.assertEqual(deploy.deploy_record(ctx, 0, "2026-12-05T00:00:00Z", None, world="sealed")["world"], "sealed")


class SealedWorldStagingTest(unittest.TestCase):
    """The migrate image carries the sealed world when the tree holds it, with the files of every world."""

    def setUp(self) -> None:
        self.tree = images.FakeTree()
        self.addCleanup(self.tree.close)

    def stage(self) -> build_context.StagedImage:
        (image,) = stage_images(self.tree.root, ("migrate",), self.tree.exporter, weights=self.tree.weights).images
        return image

    def worlds(self, image: build_context.StagedImage) -> list[str]:
        return [name for name in image.files if name.startswith("src/migrate/worlds/")]

    def add_sealed(self) -> None:
        self.tree.write("evals/worlds/sealed/manifest.json", "{}\n")
        self.tree.write("evals/worlds/sealed/tables/erp.vendors.jsonl", "{}\n")
        self.tree.write("evals/worlds/sealed/tables/erp.items.jsonl", "{}\n")
        self.tree.write("evals/worlds/sealed/invoices/INV-1.pdf", "not needed by the loader\n")
        self.tree.write("evals/worlds/sealed/gold/task-1.json", "{}\n")

    def test_a_tree_without_the_sealed_world_stages_dev_and_demo_as_before(self) -> None:
        self.assertEqual(
            self.worlds(self.stage()),
            [
                "src/migrate/worlds/demo/manifest.json",
                "src/migrate/worlds/demo/tables/erp.vendors.jsonl",
                "src/migrate/worlds/dev/manifest.json",
                "src/migrate/worlds/dev/tables/erp.vendors.jsonl",
            ],
        )
        self.assertIsNotNone(build_context.world_problem(self.tree.root, "sealed"))
        self.assertIsNone(build_context.world_problem(self.tree.root, "dev"))

    def test_a_tree_with_the_sealed_world_stages_its_manifest_and_tables_only(self) -> None:
        without = self.stage()
        self.add_sealed()
        staged = self.stage()
        self.assertEqual(
            self.worlds(staged),
            [
                "src/migrate/worlds/demo/manifest.json",
                "src/migrate/worlds/demo/tables/erp.vendors.jsonl",
                "src/migrate/worlds/dev/manifest.json",
                "src/migrate/worlds/dev/tables/erp.vendors.jsonl",
                "src/migrate/worlds/sealed/manifest.json",
                "src/migrate/worlds/sealed/tables/erp.items.jsonl",
                "src/migrate/worlds/sealed/tables/erp.vendors.jsonl",
            ],
        )
        self.assertEqual(
            [name for name in staged.files if "/worlds/sealed/" not in name],
            list(without.files),
            "every other staged file stays as it was",
        )
        self.assertNotEqual(staged.digest, without.digest)
        self.assertIsNone(build_context.world_problem(self.tree.root, "sealed"))

    def test_a_sealed_world_without_its_tables_stops_the_staging(self) -> None:
        self.add_sealed()
        shutil.rmtree(self.tree.root / "evals" / "worlds" / "sealed" / "tables")
        with self.assertRaisesRegex(StagingError, "evals/worlds/sealed"):
            self.stage()
        self.assertIn("evals/worlds/sealed", build_context.world_problem(self.tree.root, "sealed") or "")
        self.assertIsNotNone(build_context.world_problem(self.tree.root, "prod"))

    def test_only_the_migrate_image_carries_a_world(self) -> None:
        self.add_sealed()
        staged = stage_images(
            self.tree.root, ("desk", "gate", "counterparty"), self.tree.exporter, weights=self.tree.weights
        )
        for image in staged.images:
            with self.subTest(image=image.service):
                self.assertEqual([name for name in image.files if "worlds" in name], [])


def services(name: str) -> dict[str, Node]:
    found = parse((COMPOSE / name).read_text(encoding="utf-8"))["services"]
    assert isinstance(found, dict)
    return found


def merged(first: Node, second: Node) -> Node:
    """Two overrides merged as Compose merges mappings; the halves share no list, so lists are not merged here."""
    if isinstance(first, dict) and isinstance(second, dict):
        out = dict(first)
        for key, value in second.items():
            out[key] = merged(out[key], value) if key in out else value
        return out
    return second


class EvaluationOverlaySplitTest(unittest.TestCase):
    """ADR 0116, Consequences: the database port publishing is apart from the evaluation build."""

    def test_the_evaluation_overlay_is_the_union_of_its_two_halves(self) -> None:
        image, port = services("compose.eval-image.yaml"), services("compose.db-port.yaml")
        self.assertEqual(set(image) & set(port), set(), "the halves override different services")
        self.assertEqual(services("compose.eval.yaml"), merged(image, port))

    def test_the_image_half_builds_desk_eval_and_publishes_no_port(self) -> None:
        image = services("compose.eval-image.yaml")
        self.assertEqual(sorted(image), ["desk"])
        desk = image["desk"]
        assert isinstance(desk, dict)
        self.assertEqual(desk["build"], {"context": "../../build/deploy-images/desk-eval"})
        environment = desk["environment"]
        assert isinstance(environment, dict)
        self.assertEqual(sorted(environment), sorted(TEST_ONLY_VARIABLES))
        self.assertNotIn("ports", desk)
        self.assertNotIn(
            "5432", (COMPOSE / "compose.eval-image.yaml").read_text(encoding="utf-8").split("services:")[1]
        )

    def test_the_port_half_publishes_the_database_on_the_loopback_address_alone(self) -> None:
        port = services("compose.db-port.yaml")
        self.assertEqual(port, {"db": {"ports": ["127.0.0.1:${A4_EVAL_DB_HOST_PORT:-55434}:5432"]}})
        text = (COMPOSE / "compose.db-port.yaml").read_text(encoding="utf-8")
        self.assertNotIn("desk-eval", text.split("services:")[1])
        self.assertEqual([name for name in TEST_ONLY_VARIABLES if name in text], [])

    def test_the_existing_commands_keep_the_whole_overlay(self) -> None:
        from deploy import compose_up

        self.assertEqual(compose_up.EVAL_FILE, "deploy/compose/compose.eval.yaml")
        self.assertEqual(
            compose_up.compose_files(eval_file=True, drill_file=False),
            ["deploy/compose/compose.yaml", "deploy/compose/compose.eval.yaml"],
        )


if __name__ == "__main__":
    unittest.main()
