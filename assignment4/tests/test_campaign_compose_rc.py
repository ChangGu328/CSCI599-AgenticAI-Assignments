"""Tests of evals/campaign/compose_rc.py: the Compose runtime of BASE and the ablations on the release-candidate
images, pulled by digest, with the evaluation image of desk and its test-only wiring.

No Docker command runs: a recording runner answers every command. The images file is synthetic and built here
with placeholder digests (sha256: and 64 zeros, or one repeated hex letter where the tests must tell the images
apart); the commit is made up. The vendor tokens are written for the dev world into a temporary directory. The
wiring values are checked against tests/wiring/desk.py and src/desk/casework.py by reading their source, and, where
the locked environment is installed, by calling the wiring's own select. Standard library only otherwise.

Checks: T-EVAL-02
"""

from __future__ import annotations

import ast
import contextlib
import hashlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
if str(ASSIGNMENT_ROOT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT_ROOT))

from deploy import compose_subset, stackenv  # noqa: E402
from deploy.cloud import names  # noqa: E402
from evals.campaign import compose_rc  # noqa: E402
from evals.harness import campaign  # noqa: E402

PROJECT = "example-proj-123"
COMMIT = "c" * 40
ZEROS = "sha256:" + "0" * 64
DISTINCT = {
    "desk": "sha256:" + "a" * 64,
    "desk-eval": "sha256:" + "b" * 64,
    "gate": "sha256:" + "c" * 64,
    "counterparty": "sha256:" + "d" * 64,
    "migrate": "sha256:" + "e" * 64,
}
LOCAL_ID = "sha256:" + "f" * 64
STACK_PROJECT = "csci599-a4-campaign-test"
STACK = {"PATH": "/usr/bin", "A4_COMPOSE_PROJECT": STACK_PROJECT, "A4_FAULTS_DESK": "db-down"}
EXPECTED = {
    "BASE": ("baseline", "layout", "a2a", ""),
    "ABL-PLAN": ("agent-no-replan", "model", "a2a", ""),
    "ABL-RAG": ("agent-one-round", "model", "a2a", ""),
    "ABL-MEM": ("agent", "model", "a2a", "1"),
    "ABL-A2A": ("agent", "model", "disabled", ""),
}


def images_document(digests: Mapping[str, str] | None = None, **changes: object) -> dict[str, object]:
    """An images file: the example of the module's docstring, with placeholder digests."""
    chosen = digests or dict.fromkeys(DISTINCT, ZEROS)
    document: dict[str, object] = {
        "schema": compose_rc.IMAGES_SCHEMA,
        "tag": "a4-m10-rc-4",
        "commit": COMMIT,
        "images": [{"image": image, "digest": digest} for image, digest in chosen.items()],
    }
    document.update(changes)
    return document


def write_images(folder: Path, document: Mapping[str, object]) -> Path:
    path = folder / "images.json"
    path.write_text(json.dumps(document), encoding="ascii")
    return path


def module_constants(path: Path) -> dict[str, object]:
    """The module-level string and tuple-of-string constants of a source file, names resolved, without importing."""
    found: dict[str, object] = {}
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        target = node.targets[0] if isinstance(node, ast.Assign) and len(node.targets) == 1 else None
        if isinstance(node, ast.AnnAssign):
            target = node.target
        value = node.value if isinstance(node, ast.Assign | ast.AnnAssign) else None
        if not isinstance(target, ast.Name) or value is None:
            continue

        def resolve(item: ast.expr) -> object:
            if isinstance(item, ast.Constant):
                return item.value
            if isinstance(item, ast.Name):
                return found.get(item.id)
            if isinstance(item, ast.Tuple):
                return tuple(resolve(element) for element in item.elts)
            if isinstance(item, ast.Dict):
                return {resolve(key): resolve(val) for key, val in zip(item.keys, item.values, strict=True) if key}
            return None

        found[target.id] = resolve(value)
    return found


def strings(value: object) -> tuple[str, ...]:
    """A constant that module_constants resolved, which must be a tuple of strings."""
    assert isinstance(value, tuple) and all(isinstance(item, str) for item in value), value
    return value


class Recorder:
    """A runner that records every command and answers as Docker would on success."""

    def __init__(self, failing: Sequence[str] = ()) -> None:
        self.calls: list[tuple[list[str], dict[str, str]]] = []
        self.failing = tuple(failing)

    def __call__(self, arguments: Sequence[str], env: Mapping[str, str]) -> tuple[int, str]:
        self.calls.append((list(arguments), dict(env)))
        if any(word in arguments for word in self.failing):
            return 1, ""
        if list(arguments[:3]) == ["docker", "image", "inspect"] or list(arguments[:2]) == ["docker", "inspect"]:
            return 0, LOCAL_ID + "\n"
        return 0, ""

    def commands(self) -> list[list[str]]:
        return [arguments for arguments, _ in self.calls]


class ConfigurationTest(unittest.TestCase):
    """The wiring of each configuration, against the wiring's own source."""

    def test_the_five_configurations_and_their_values(self) -> None:
        self.assertEqual(tuple(compose_rc.CONFIGURATIONS), ("BASE", "ABL-PLAN", "ABL-RAG", "ABL-MEM", "ABL-A2A"))
        for config_id, (wiring, reader, contact, memory) in EXPECTED.items():
            with self.subTest(config_id):
                env = compose_rc.CONFIGURATIONS[config_id].environment()
                self.assertEqual(
                    env,
                    {
                        "A4_CASE_WIRING": wiring,
                        "A4_READER": reader,
                        "A4_VENDOR_CONTACT": contact,
                        "A4_PLANNER_DOUBLE": "",
                        "A4_A2A_KILL_POINT": "",
                        "A4_MEMORY_ABLATION": memory,
                    },
                )

    def test_every_variable_of_the_test_only_wiring_is_set(self) -> None:
        production = module_constants(ASSIGNMENT_ROOT / "src" / "desk" / "casework.py")["TEST_ONLY_VARIABLES"]
        self.assertIsInstance(production, dict)
        assert isinstance(production, dict)
        self.assertEqual(set(compose_rc.WIRING_VARIABLES), set(production))
        for config in compose_rc.CONFIGURATIONS.values():
            self.assertEqual(set(config.environment()), set(production), config.config_id)

    def test_each_value_is_one_that_the_wiring_selects(self) -> None:
        wiring = module_constants(ASSIGNMENT_ROOT / "tests" / "wiring" / "desk.py")
        agents = {"agent", "agent-no-replan", wiring["ONE_ROUND_WIRING"]}
        for config in compose_rc.CONFIGURATIONS.values():
            env = config.environment()
            with self.subTest(config.config_id):
                self.assertIn(env["A4_CASE_WIRING"], strings(wiring["WIRINGS"]))
                self.assertIn(env["A4_READER"], strings(wiring["READERS"]))
                self.assertIn(env["A4_VENDOR_CONTACT"], strings(wiring["MODES"]))
                self.assertIn(env["A4_MEMORY_ABLATION"], ("", "1"))
                if config.config_id != "BASE":
                    # The memory and vendor ablations act only inside an agent wiring (TestWiring.compose).
                    self.assertIn(env["A4_CASE_WIRING"], agents)

    def test_the_wiring_labels_are_the_manifest_form(self) -> None:
        for config_id, config in compose_rc.CONFIGURATIONS.items():
            self.assertEqual(config.wiring_label, f"test-only:{config_id.lower()}")
            self.assertRegex(config.wiring_label, campaign.TEST_ONLY)

    def test_the_wiring_selects_exactly_this_with_the_locked_environment(self) -> None:
        if importlib.util.find_spec("langgraph") is None:
            self.skipTest("the application's packages are missing; the source checks above still ran")
        tests = str(ASSIGNMENT_ROOT / "tests")
        if tests not in sys.path:
            sys.path.insert(0, tests)
        import app_path  # noqa: F401

        from wiring.desk import select
        from wiring.reader import LayoutReader

        from servicekit.settings import Problems

        for config_id, (wiring, reader, contact, memory) in EXPECTED.items():
            with self.subTest(config_id):
                problems = Problems()
                chosen = select(compose_rc.CONFIGURATIONS[config_id].environment(), problems)
                self.assertEqual(problems.items, [])
                self.assertEqual(chosen.name, wiring)
                self.assertEqual(isinstance(chosen.reader, LayoutReader), reader == "layout")
                self.assertEqual(chosen.vendor_mode, contact)
                self.assertEqual(chosen.memory_ablated, memory == "1")
                self.assertIsNone(chosen.planner_double)
                self.assertIsNone(chosen.kill_point)
                self.assertEqual(chosen.agent, config_id != "BASE")


class ImagesFileTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.folder = Path(self.temporary.name)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_the_example_reads_and_pins_each_image_by_digest(self) -> None:
        images = compose_rc.read_images(write_images(self.folder, images_document()))
        self.assertEqual((images.tag, images.commit), ("a4-m10-rc-4", COMMIT))
        self.assertEqual(images.reference(PROJECT, "desk-eval"), f"{names.image_path(PROJECT, 'desk-eval')}@{ZEROS}")

    def test_a_broken_file_is_refused(self) -> None:
        cases: dict[str, dict[str, object]] = {
            "schema": images_document(schema="a4-rc-record/1"),
            "tag": images_document(tag=""),
            "commit": images_document(commit="b0b9a26d"),
            "no desk-eval": images_document({k: v for k, v in DISTINCT.items() if k != "desk-eval"}),
            "no migrate": images_document({k: v for k, v in DISTINCT.items() if k != "migrate"}),
            "short digest": images_document({**DISTINCT, "gate": "sha256:abc"}),
            "twice": images_document(images=[{"image": "gate", "digest": ZEROS}, {"image": "gate", "digest": ZEROS}]),
        }
        for label, document in cases.items():
            with self.subTest(label), self.assertRaises(compose_rc.RenderError):
                compose_rc.read_images(write_images(self.folder, document))


class RenderTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.folder = Path(self.temporary.name)
        self.images = compose_rc.read_images(write_images(self.folder, images_document(DISTINCT)))

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def render(self, config_id: str, world: str = "dev") -> tuple[Path, dict[str, Any], dict[str, Any]]:
        config = compose_rc.CONFIGURATIONS[config_id]
        override, record = compose_rc.render(config, self.images, self.folder / "out", PROJECT, world, STACK_PROJECT)
        return override, record, compose_subset.parse(override.read_text(encoding="ascii"))

    def test_each_service_runs_its_release_candidate_image_by_digest(self) -> None:
        _, _, document = self.render("BASE")
        services = document["services"]
        assert isinstance(services, dict)
        for service, image in {"desk": "desk-eval", "gate": "gate", "counterparty": "counterparty"}.items():
            block = services[service]
            assert isinstance(block, dict)
            self.assertEqual(block["image"], f"{names.image_path(PROJECT, image)}@{DISTINCT[image]}")
        migrate = services["migrate"]
        assert isinstance(migrate, dict)
        self.assertEqual(migrate["image"], f"{names.image_path(PROJECT, 'migrate')}@{DISTINCT['migrate']}")
        self.assertEqual(migrate["environment"], {"A4_WORLD": "dev"})
        self.assertEqual(services["tick"], {"profiles": [compose_rc.NO_TICK_PROFILE]})
        self.assertNotIn(DISTINCT["desk"], json.dumps(document), "the production desk image is not run here")

    def test_desk_gets_the_configurations_wiring_and_the_digests_reach_the_health_pages(self) -> None:
        for config_id, config in compose_rc.CONFIGURATIONS.items():
            with self.subTest(config_id):
                _, _, document = self.render(config_id)
                services = document["services"]
                assert isinstance(services, dict)
                desk = services["desk"]
                assert isinstance(desk, dict)
                self.assertEqual(
                    desk["environment"],
                    {**config.environment(), "A4_IMAGE_DIGEST": DISTINCT["desk-eval"], "A4_BUILD_COMMIT": COMMIT},
                )
                for service in ("gate", "counterparty"):
                    block = services[service]
                    assert isinstance(block, dict)
                    self.assertEqual(
                        block["environment"], {"A4_IMAGE_DIGEST": DISTINCT[service], "A4_BUILD_COMMIT": COMMIT}
                    )

    def test_the_override_names_only_services_of_the_stack_and_leaves_the_files_alone(self) -> None:
        files = [ASSIGNMENT_ROOT / name for name in compose_rc.COMPOSE_FILES]
        self.assertEqual(compose_rc.COMPOSE_FILES, ("deploy/compose/compose.yaml", "deploy/compose/compose.eval.yaml"))
        before = [hashlib.sha256(path.read_bytes()).hexdigest() for path in files]
        _, _, document = self.render("ABL-MEM")
        after = [hashlib.sha256(path.read_bytes()).hexdigest() for path in files]
        self.assertEqual(before, after)
        stack = compose_subset.parse(files[0].read_text(encoding="ascii"))["services"]
        services = document["services"]
        assert isinstance(stack, dict) and isinstance(services, dict)
        self.assertLessEqual(set(services), set(stack))
        self.assertEqual(set(services), {"desk", "gate", "counterparty", "migrate", "tick"})

    def test_the_summary_holds_no_project_id_and_names_the_harness_images(self) -> None:
        override, record, _ = self.render("ABL-RAG", world="demo")
        text = override.with_suffix(".json").read_text(encoding="ascii")
        self.assertNotIn(PROJECT, text)
        self.assertNotIn(PROJECT, json.dumps(record))
        self.assertIn(PROJECT, override.read_text(encoding="ascii"), "only the override holds the registry path")
        self.assertNotIn(str(self.folder), text)
        self.assertEqual(json.loads(text), record)
        self.assertEqual(record["wiring_label"], "test-only:abl-rag")
        self.assertEqual(record["world"], "demo")
        self.assertEqual(
            record["harness_image_arguments"],
            [
                "--image",
                f"desk-eval={DISTINCT['desk-eval']}",
                "--image",
                f"gate={DISTINCT['gate']}",
                "--image",
                f"counterparty={DISTINCT['counterparty']}",
            ],
        )
        self.assertEqual(record["commands"]["up"][-3:], ["up", "-d", "--no-build"])
        self.assertEqual(record["commands"]["down"][-1], "down")

    def test_the_override_is_ascii_in_the_compose_subset(self) -> None:
        override, _, _ = self.render("ABL-A2A")
        data = override.read_bytes()
        self.assertTrue(data.isascii())
        self.assertTrue(data.decode("ascii").startswith("# Generated by python -m evals.campaign.compose_rc render"))

    def test_a_world_or_project_that_cannot_be_one_is_refused(self) -> None:
        config = compose_rc.CONFIGURATIONS["BASE"]
        with self.assertRaises(ValueError):
            compose_rc.render(config, self.images, self.folder / "out", PROJECT, "nowhere", STACK_PROJECT)
        with self.assertRaises(ValueError):
            compose_rc.render(config, self.images, self.folder / "out", "Bad_Project", "dev", STACK_PROJECT)


class OutputDirectoryTest(unittest.TestCase):
    def test_inside_the_assignment_only_ignored_directories(self) -> None:
        with self.assertRaises(compose_rc.RenderError):
            compose_rc.check_out_dir(ASSIGNMENT_ROOT / "evals" / "campaign" / "out")
        with self.assertRaises(compose_rc.RenderError):
            compose_rc.check_out_dir(ASSIGNMENT_ROOT)
        for ignored in compose_rc.IGNORED_DIRECTORIES:
            self.assertEqual(
                compose_rc.check_out_dir(ASSIGNMENT_ROOT / ignored / "campaign"),
                (ASSIGNMENT_ROOT / ignored / "campaign").resolve(),
            )

    def test_never_in_the_repository_outside_the_assignment(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            root = Path(name).resolve()
            (root / "repo" / ".git").mkdir(parents=True)
            assignment = root / "repo" / "assignment4"
            assignment.mkdir()
            with self.assertRaises(compose_rc.RenderError):
                compose_rc.check_out_dir(root / "repo" / "elsewhere", assignment)
            self.assertEqual(compose_rc.check_out_dir(root / "outside", assignment), root / "outside")


class UpDownTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.folder = Path(self.temporary.name)
        self.images = compose_rc.read_images(write_images(self.folder, images_document(DISTINCT)))
        self.tokens = self.folder / "local-secrets"

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def up(self, runner: Recorder, base: Mapping[str, str] = STACK, config_id: str = "ABL-PLAN") -> int:
        with contextlib.redirect_stdout(io.StringIO()):
            return compose_rc.up(
                compose_rc.CONFIGURATIONS[config_id],
                self.images,
                self.folder / "out",
                PROJECT,
                "dev",
                model_key_file="/keys/model-keys.env",
                run=runner,
                base=base,
                token_directory=self.tokens,
            )

    def test_up_pulls_by_digest_starts_without_building_and_checks_the_containers(self) -> None:
        runner = Recorder()
        self.assertEqual(self.up(runner), 0)
        commands = runner.commands()
        pulls = [command[2] for command in commands if command[:2] == ["docker", "pull"]]
        expected = [
            f"{names.image_path(PROJECT, image)}@{DISTINCT[image]}" for image in compose_rc.SERVICE_IMAGES.values()
        ]
        self.assertEqual(pulls, expected)
        compose = [command for command in commands if command[:2] == ["docker", "compose"]]
        self.assertEqual(len(compose), 1)
        override = str(self.folder.resolve() / "out" / "compose.rc-abl-plan.yaml")
        self.assertEqual(
            compose[0],
            [
                "docker", "compose", "-p", STACK_PROJECT,
                "-f", "deploy/compose/compose.yaml", "-f", "deploy/compose/compose.eval.yaml", "-f", override,
                "up", "-d", "--no-build",
            ],
        )  # fmt: skip
        pull_positions = [index for index, command in enumerate(commands) if command[:2] == ["docker", "pull"]]
        self.assertLess(max(pull_positions), commands.index(compose[0]))
        inspected = [command[-1] for command in commands if command[:2] == ["docker", "inspect"]]
        containers = [stackenv.container(STACK, service) for service in ("desk", "gate", "counterparty")]
        self.assertEqual(inspected, containers)
        for _, env in runner.calls:
            self.assertFalse(any(name.startswith("A4_FAULTS") for name in env))
            self.assertEqual(env["A4_MODEL_KEY_FILE_HOST"], "/keys/model-keys.env")
            self.assertEqual(env["A4_IMAGE_DIGEST_DESK"], DISTINCT["desk-eval"])
            self.assertEqual(env["A4_BUILD_COMMIT"], COMMIT)

    def test_up_writes_a_token_for_every_vendor_of_the_world(self) -> None:
        self.assertEqual(self.up(Recorder()), 0)
        table = compose_rc.world_vendors_table("dev")
        self.assertEqual(compose_rc.missing_vendor_tokens(self.tokens / "vendor_tokens", table), [])

    def test_up_refuses_a_token_file_of_another_world(self) -> None:
        self.tokens.mkdir()
        (self.tokens / "vendor_tokens").write_text("A4_VENDOR_TOKEN_NOBODY=placeholder-value\n", encoding="ascii")
        runner = Recorder()
        with self.assertRaises(compose_rc.RenderError):
            self.up(runner)
        self.assertEqual(runner.calls, [])

    def test_up_refuses_the_default_project_before_anything_runs(self) -> None:
        runner = Recorder()
        with self.assertRaises(compose_rc.RenderError):
            self.up(runner, base={"PATH": "/usr/bin"})
        self.assertEqual(runner.calls, [])
        self.assertFalse((self.folder / "out").exists())

    def test_a_failed_pull_starts_nothing(self) -> None:
        runner = Recorder(failing=("pull",))
        self.assertEqual(self.up(runner), 1)
        self.assertFalse(any(command[:2] == ["docker", "compose"] for command in runner.commands()))

    def test_containers_on_other_images_fail_the_run(self) -> None:
        class Other(Recorder):
            def __call__(self, arguments: Sequence[str], env: Mapping[str, str]) -> tuple[int, str]:
                status, output = super().__call__(arguments, env)
                if list(arguments[:2]) == ["docker", "inspect"]:
                    return status, "sha256:" + "9" * 64
                return status, output

        self.assertEqual(self.up(Other()), 1)

    def test_down_keeps_the_volume(self) -> None:
        runner = Recorder()
        with contextlib.redirect_stdout(io.StringIO()):
            status = compose_rc.down(
                compose_rc.CONFIGURATIONS["BASE"], self.images, self.folder / "out", PROJECT, "dev", run=runner,
                base=STACK,
            )  # fmt: skip
        self.assertEqual(status, 0)
        (command,) = runner.commands()
        self.assertEqual(command[-1], "down")
        self.assertFalse({"-v", "--volumes"} & set(command))
        self.assertNotIn("-v", compose_rc.down_arguments())


class MainTest(unittest.TestCase):
    def test_render_prints_the_summary_without_the_project(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            images = write_images(Path(name), images_document())
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                status = compose_rc.main(
                    ["render", "--configuration", "BASE", "--images", str(images), "--out", f"{name}/out",
                     "--project", PROJECT],
                    run=Recorder(),
                )  # fmt: skip
            self.assertEqual(status, 0)
            self.assertNotIn(PROJECT, out.getvalue())
            self.assertEqual(json.loads(out.getvalue())["desk_environment"]["A4_CASE_WIRING"], "baseline")

    def test_a_bad_images_file_exits_2(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            images = write_images(Path(name), images_document(commit="short"))
            with contextlib.redirect_stderr(io.StringIO()):
                status = compose_rc.main(
                    ["render", "--configuration", "BASE", "--images", str(images), "--out", f"{name}/out",
                     "--project", PROJECT],
                )  # fmt: skip
            self.assertEqual(status, 2)
            self.assertFalse((Path(name) / "out").exists())


if __name__ == "__main__":
    unittest.main()
