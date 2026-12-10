"""The local Docker Compose runtime of BASE and the ablations on the release-candidate images, pulled by digest.

    python -m evals.campaign.compose_rc render|up|down --configuration {BASE,ABL-PLAN,ABL-RAG,ABL-MEM,ABL-A2A}
        --images FILE --out DIR --project ID [--world NAME] [--model-key-file PATH]

BASE and the four ablations need desk's evaluation image, the only image that carries the test-only wiring
(tests/wiring/desk.py); the production desk ignores those variables (src/desk/casework.py select_wiring). By the
owner's choice (ADR 0152 item O4; prompt record 2026-12-08T032446Z) they run on local Compose with the
release-candidate images, pulled by digest from the project's Artifact Registry, and the evaluation image is never
deployed.

render writes one Compose override into DIR, which must lie outside the repository or under a directory that
the assignment's .gitignore ignores (build/ or .artifacts/). The override is used after the existing files
deploy/compose/compose.yaml and deploy/compose/compose.eval.yaml, which it reads and never copies or edits:

- each service runs its release-candidate image by digest: desk the evaluation image desk-eval, gate, counterparty
  and migrate their own; the registry path is deploy/cloud/names.py image_path for --project;
- desk receives all six variables of the test-only wiring as literal values (so no variable of the calling shell
  can leak in through compose.eval.yaml's interpolation), with the configuration's values (CONFIGURATIONS);
- desk, gate and counterparty show the registry digest and the release candidate's commit on their health
  endpoints (A4_IMAGE_DIGEST, A4_BUILD_COMMIT, as deploy/compose_up.py does with local image ids);
- migrate loads the world package --world names (A4_WORLD; default dev);
- tick is put under a profile that is never enabled: the release candidate has no tick image (its ticks are
  Cloud Scheduler jobs), and the harness posts the ticks itself (evals/harness/run.py), as the M8 live runs did.

The override keeps to the YAML subset of deploy/compose_subset.py. render also writes a summary JSON beside it and
prints it: the configuration, its wiring label (test-only:<id in lower case>, the form R-3 compares; see
evals/harness/campaign.py), the images, the harness's --image arguments and the Compose commands. The printed
summary and the summary file name the registry with the placeholder <project>; only the override, which Compose
must read, holds the real path.

up renders, refuses the default Compose project csci599-a4 (A4_COMPOSE_PROJECT names this session's own stack,
deploy/stackenv.py; ADR 0081), writes the missing local secrets (deploy/local_secrets.py, as compose_up does),
checks that the vendor token file holds a token for every vendor of the world, pulls each image by digest, starts
the stack with `docker compose ... up -d --no-build` and checks that each service container runs the pulled
image. down renders and runs `docker compose ... down`, never with -v: the database volume holds the telemetry,
which the campaign keeps (test-set specification 13.4). Docker runs only with argument lists, through
deploy/compose_up.py's runner; no secret value is printed. The tests replace the runner and run no Docker.

Images file (schema a4-campaign-images/1), written by the owner from the release-candidate records (the
deploy record's image_references and the desk-eval build record of rc-4, under planning/evidence, which this
module never reads):

    {"schema": "a4-campaign-images/1", "tag": "a4-m10-rc-4", "commit": "<40 hex digits>",
     "images": [{"image": "desk-eval", "digest": "sha256:<64 hex digits>"},
                {"image": "gate", "digest": "sha256:<64 hex digits>"},
                {"image": "counterparty", "digest": "sha256:<64 hex digits>"},
                {"image": "migrate", "digest": "sha256:<64 hex digits>"}]}

The production desk image may be listed too; it is not used here. The file holds no project id.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from deploy import compose_up, local_secrets, stackenv
from deploy.cloud import names
from deploy.compose_prepare import COMPOSE_FILE
from deploy.compose_subset import Node

ASSIGNMENT = Path(__file__).resolve().parents[2]
IMAGES_SCHEMA = "a4-campaign-images/1"
SUMMARY_SCHEMA = "a4-campaign-compose/1"
# The existing files, in order, used read-only: the stack, then the evaluation overlay (the evaluation image of desk
# and the database on 127.0.0.1 for the eval_ro reads and the reset; deploy/stackenv.py moves the port).
COMPOSE_FILES = (COMPOSE_FILE, compose_up.EVAL_FILE)
# The Compose service and the release-candidate image it runs.
SERVICE_IMAGES: Mapping[str, str] = {
    "desk": "desk-eval",
    "gate": "gate",
    "counterparty": "counterparty",
    "migrate": "migrate",
}
# The images a run of BASE or an ablation names to the harness (--image), as the manifest's test-only configurations
# list them (tests/test_harness_campaign.py: desk-eval, gate, counterparty).
HARNESS_IMAGES = ("desk-eval", "gate", "counterparty")
# tick has no release-candidate image; a profile that nothing enables keeps it from starting.
NO_TICK_PROFILE = "campaign-without-tick"
# Directories of the assignment that its .gitignore ignores; a rendered file may go there.
IGNORED_DIRECTORIES = ("build", ".artifacts")
REDACTED_PROJECT = "<project>"
WIRING_VARIABLES = (
    "A4_CASE_WIRING",
    "A4_READER",
    "A4_VENDOR_CONTACT",
    "A4_PLANNER_DOUBLE",
    "A4_A2A_KILL_POINT",
    "A4_MEMORY_ABLATION",
)
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}", re.ASCII)
_COMMIT = re.compile(r"[0-9a-f]{40}", re.ASCII)
_TAG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", re.ASCII)
_IMAGE = re.compile(r"[a-z][a-z0-9-]{0,40}", re.ASCII)

# (arguments, environment) -> (exit status, standard output), deploy/compose_up.py's runner type.
Runner = compose_up.Runner


class RenderError(ValueError):
    """The images file, the output directory or a setting cannot be used; nothing was written or started."""


@dataclass(frozen=True)
class Configuration:
    """One campaign configuration that runs on the evaluation image of desk, with its test-only wiring.

    The values are those that tests/wiring/desk.py select accepts. A4_CASE_WIRING is set for every configuration:
    compose.eval.yaml's default is baseline, under which the memory and vendor-contact ablations would change
    nothing (TestWiring.compose returns before memory and the vendor contact for a wiring that is not an agent
    wiring)."""

    config_id: str
    case_wiring: str
    reader: str
    vendor_contact: str = "a2a"
    memory_ablation: str = ""
    note: str = ""

    def environment(self) -> dict[str, str]:
        """The six variables of the test-only wiring, every one set, so the shell's environment cannot reach desk."""
        return {
            "A4_CASE_WIRING": self.case_wiring,
            "A4_READER": self.reader,
            "A4_VENDOR_CONTACT": self.vendor_contact,
            "A4_PLANNER_DOUBLE": "",
            "A4_A2A_KILL_POINT": "",
            "A4_MEMORY_ABLATION": self.memory_ablation,
        }

    @property
    def wiring_label(self) -> str:
        """The manifest's wiring label of the configuration (evals/harness/campaign.py TEST_ONLY)."""
        return f"test-only:{self.config_id.lower()}"


CONFIGURATIONS: Mapping[str, Configuration] = {
    "BASE": Configuration(
        "BASE",
        "baseline",
        "layout",
        note="the rules-only baseline; it makes no model call, so it reads with the layout reader (ADR 0054 item 7)",
    ),
    "ABL-PLAN": Configuration(
        "ABL-PLAN",
        "agent-no-replan",
        "model",
        note="the agent without the replan node or the revision edges (T-PLAN-06); model reader as in FULL-T",
    ),
    "ABL-RAG": Configuration(
        "ABL-RAG",
        "agent-one-round",
        "model",
        note="the agent with one retrieval round (T-RAG-02, ADR 0126); model reader as in FULL-T",
    ),
    "ABL-MEM": Configuration(
        "ABL-MEM",
        "agent",
        "model",
        memory_ablation="1",
        note="the agent that recalls and proposes no memory (T-MEM-02); model reader as in FULL-T",
    ),
    "ABL-A2A": Configuration(
        "ABL-A2A",
        "agent",
        "model",
        vendor_contact="disabled",
        note="the agent with the vendor contact disabled (T-A2A-14); model reader as in FULL-T",
    ),
}


@dataclass(frozen=True)
class ReleaseImages:
    """The release candidate's tag, commit and image digests, from the images file."""

    tag: str
    commit: str
    digests: Mapping[str, str]

    def reference(self, project: str, image: str) -> str:
        """The image's registry path pinned by its digest."""
        return f"{names.image_path(project, image)}@{self.digests[image]}"


def read_images(path: Path) -> ReleaseImages:
    """The images file, checked: schema, tag, commit, and a sha256 digest for each image the stack runs."""
    try:
        document = json.loads(path.read_text(encoding="ascii"))
    except (OSError, UnicodeDecodeError, ValueError) as error:
        raise RenderError(f"cannot read the images file: {type(error).__name__}") from None
    if not isinstance(document, dict) or document.get("schema") != IMAGES_SCHEMA:
        raise RenderError(f"the images file is not {IMAGES_SCHEMA}")
    tag, commit = document.get("tag"), document.get("commit")
    if not isinstance(tag, str) or not _TAG.fullmatch(tag):
        raise RenderError("the images file names no release-candidate tag")
    if not isinstance(commit, str) or not _COMMIT.fullmatch(commit):
        raise RenderError("the images file's commit is not 40 lower-case hex digits")
    entries = document.get("images")
    if not isinstance(entries, list):
        raise RenderError("the images file has no list of images")
    digests: dict[str, str] = {}
    for entry in entries:
        image = entry.get("image") if isinstance(entry, dict) else None
        digest = entry.get("digest") if isinstance(entry, dict) else None
        if not isinstance(image, str) or not _IMAGE.fullmatch(image):
            raise RenderError("an entry of the images file names no image")
        if not isinstance(digest, str) or not _DIGEST.fullmatch(digest):
            raise RenderError(f"the image {image} has no sha256 digest")
        if image in digests:
            raise RenderError(f"the image {image} is listed twice")
        digests[image] = digest
    missing = sorted(set(SERVICE_IMAGES.values()) - set(digests))
    if missing:
        raise RenderError(f"the images file lacks {', '.join(missing)}")
    return ReleaseImages(tag, commit, digests)


def configuration(config_id: str) -> Configuration:
    try:
        return CONFIGURATIONS[config_id]
    except KeyError:
        raise RenderError(f"the configuration must be one of {', '.join(CONFIGURATIONS)}") from None


def check_out_dir(out: Path, assignment: Path = ASSIGNMENT) -> Path:
    """The output directory, resolved: outside the repository, or under a directory the assignment ignores."""
    resolved = out.expanduser().resolve()
    try:
        inside = resolved.relative_to(assignment)
    except ValueError:
        inside = None
    if inside is not None:
        if not inside.parts or inside.parts[0] not in IGNORED_DIRECTORIES:
            raise RenderError(
                f"--out lies in the assignment; use a directory outside it or under {' or '.join(IGNORED_DIRECTORIES)}/"
            )
        return resolved
    root = assignment.parent
    if (root / ".git").exists() and resolved.is_relative_to(root):
        raise RenderError("--out lies in the repository outside the assignment; use a directory outside the repository")
    return resolved


def override_document(config: Configuration, images: ReleaseImages, project: str, world: str) -> dict[str, Node]:
    """The Compose override: images by digest, desk's wiring, the digests on the health pages, the world, no tick."""
    services: dict[str, Node] = {}
    for service, image in SERVICE_IMAGES.items():
        environment: dict[str, Node] = {}
        if service == "desk":
            environment.update(config.environment())
        if service in compose_up.DIGEST_SERVICES:
            environment["A4_IMAGE_DIGEST"] = images.digests[image]
            environment["A4_BUILD_COMMIT"] = images.commit
        if service == "migrate":
            environment["A4_WORLD"] = world
        services[service] = {"image": images.reference(project, image), "environment": environment}
    services["tick"] = {"profiles": [NO_TICK_PROFILE]}
    return {"services": services}


def _scalar(value: str) -> str:
    if '"' in value or "\\" in value or "\n" in value or not value.isascii():
        raise RenderError("a value of the override holds a quote, a backslash, a line break or a non-ASCII character")
    return f'"{value}"'


def _yaml_lines(node: Mapping[str, Node], indent: int) -> list[str]:
    pad = " " * indent
    lines: list[str] = []
    for key, value in node.items():
        if isinstance(value, dict):
            if not value:
                raise RenderError(f"the override's mapping {key} is empty")
            lines.append(f"{pad}{key}:")
            lines.extend(_yaml_lines(value, indent + 2))
        elif isinstance(value, list):
            items = [item for item in value if isinstance(item, str)]
            if len(items) != len(value):
                raise RenderError(f"the override's sequence {key} holds a value that is not a string")
            lines.append(f"{pad}{key}: [{', '.join(_scalar(item) for item in items)}]")
        else:
            lines.append(f"{pad}{key}: {_scalar(value)}")
    return lines


def override_text(document: Mapping[str, Node], config: Configuration, images: ReleaseImages) -> str:
    """The override as text in the YAML subset of deploy/compose_subset.py."""
    header = [
        "# Generated by python -m evals.campaign.compose_rc render; do not edit, render again.",
        f"# Configuration {config.config_id} ({config.wiring_label}) on the release candidate {images.tag}.",
        "# Used after deploy/compose/compose.yaml and deploy/compose/compose.eval.yaml, which it does not change.",
        "",
    ]
    return "\n".join([*header, *_yaml_lines(document, 0)]) + "\n"


def override_name(config: Configuration) -> str:
    return f"compose.rc-{config.config_id.lower()}.yaml"


def compose_command(project: str, override: Path, *arguments: str) -> list[str]:
    command = ["docker", "compose", "-p", project]
    for path in (*COMPOSE_FILES, str(override)):
        command += ["-f", path]
    return [*command, *arguments]


def up_arguments() -> tuple[str, ...]:
    """Start every service but tick from the pulled images; never build."""
    return ("up", "-d", "--no-build")


def down_arguments() -> tuple[str, ...]:
    """Stop and remove the containers; the volume, and with it the telemetry, stays (never -v)."""
    return ("down",)


def harness_image_arguments(images: ReleaseImages) -> list[str]:
    """The harness's --image arguments of a run of this runtime (evals/harness/run.py, R-3)."""
    arguments: list[str] = []
    for image in HARNESS_IMAGES:
        arguments += ["--image", f"{image}={images.digests[image]}"]
    return arguments


def summary(
    config: Configuration, images: ReleaseImages, world: str, compose_project: str, override: Path
) -> dict[str, Any]:
    """What a run of this runtime is, with the registry's project replaced by a placeholder and the output
    directory by <out>."""
    redacted = {service: images.reference(REDACTED_PROJECT, image) for service, image in SERVICE_IMAGES.items()}
    shown = Path("<out>") / override.name
    return {
        "schema": SUMMARY_SCHEMA,
        "configuration": config.config_id,
        "wiring_label": config.wiring_label,
        "wiring_note": config.note,
        "desk_environment": config.environment(),
        "world": world,
        "release_candidate": {"tag": images.tag, "commit": images.commit},
        "service_images": redacted,
        "harness_image_arguments": harness_image_arguments(images),
        "compose_files": [*COMPOSE_FILES, shown.as_posix()],
        "compose_project": compose_project,
        "commands": {
            "up": compose_command(compose_project, shown, *up_arguments()),
            "down": compose_command(compose_project, shown, *down_arguments()),
        },
        "not_started": {"tick": "no release-candidate image; the harness posts the ticks itself"},
    }


def render(
    config: Configuration,
    images: ReleaseImages,
    out: Path,
    project: str,
    world: str,
    compose_project: str | None = None,
) -> tuple[Path, dict[str, Any]]:
    """Writes the override and its summary into out; returns the override's path and the summary."""
    names.check_project_id(project)
    names.check_world(world)
    directory = check_out_dir(out)
    document = override_document(config, images, project, world)
    text = override_text(document, config, images)
    directory.mkdir(parents=True, exist_ok=True)
    override = directory / override_name(config)
    override.write_text(text, encoding="ascii")
    record = summary(config, images, world, compose_project or stackenv.project(os.environ), override)
    summary_path = override.with_suffix(".json")
    summary_path.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="ascii")
    return override, record


def world_vendors_table(world: str, assignment: Path = ASSIGNMENT) -> Path:
    return assignment / "evals" / "worlds" / world / "tables" / "erp.vendors.jsonl"


def missing_vendor_tokens(token_file: Path, vendors_table: Path) -> list[str]:
    """The vendor codes of the world with no line in the token file; the file's values are never kept."""
    present: set[str] = set()
    for line in token_file.read_text(encoding="ascii").splitlines():
        name, separator, _ = line.partition("=")
        if separator and name.startswith("A4_VENDOR_TOKEN_"):
            present.add(name.removeprefix("A4_VENDOR_TOKEN_"))
    return [code for code in local_secrets.vendor_codes(vendors_table) if code not in present]


def stack_project(env: Mapping[str, str]) -> str:
    """This session's own Compose project; the default project is refused (ADR 0081)."""
    project = stackenv.project(env)
    if project == stackenv.DEFAULT_PROJECT:
        raise RenderError("A4_COMPOSE_PROJECT must name this session's own Compose project, not the default")
    return project


def command_environment(base: Mapping[str, str], images: ReleaseImages, model_key_file: str | None) -> dict[str, str]:
    """The environment of the Compose commands: deploy/compose_up.py's (no fault plan), with the registry digests."""
    digests = {service: images.digests[SERVICE_IMAGES[service]] for service in compose_up.DIGEST_SERVICES}
    return compose_up.up_environment(base, images.tag, digests, model_key_file, images.commit)


def up(
    config: Configuration,
    images: ReleaseImages,
    out: Path,
    project: str,
    world: str,
    *,
    model_key_file: str | None = None,
    run: Runner = compose_up.subprocess_runner,
    base: Mapping[str, str] | None = None,
    token_directory: Path = local_secrets.DIRECTORY,
) -> int:
    """Renders, pulls each image by digest, starts the stack and checks the images its containers run."""
    env_base = dict(os.environ if base is None else base)
    compose_project = stack_project(env_base)
    override, record = render(config, images, out, project, world, compose_project)
    local_secrets.ensure(token_directory)
    vendors = world_vendors_table(world)
    local_secrets.ensure_vendor_tokens(token_directory, vendors)
    missing = missing_vendor_tokens(token_directory / local_secrets.VENDOR_TOKENS, vendors)
    if missing:
        raise RenderError(
            f"the vendor token file has no token for {len(missing)} vendors of the world {world}; remove "
            f"deploy/compose/local-secrets/{local_secrets.VENDOR_TOKENS} and run up again"
        )
    env = command_environment(env_base, images, model_key_file)
    references = {service: images.reference(project, image) for service, image in SERVICE_IMAGES.items()}
    pulled: dict[str, bool] = {}
    for service, reference in references.items():
        status, _ = run(["docker", "pull", reference], env)
        pulled[service] = status == 0
    if not all(pulled.values()):
        print(json.dumps({**record, "pulled": pulled}, indent=2, sort_keys=True))
        return 1
    status, _ = run(compose_command(compose_project, override, *up_arguments()), env)
    local_ids: dict[str, str | None] = {}
    running: dict[str, str | None] = {}
    for service in compose_up.DIGEST_SERVICES:
        found, output = run(["docker", "image", "inspect", "--format", "{{.Id}}", references[service]], env)
        local_ids[service] = compose_up.parse_image_id(output) if found == 0 else None
        found, output = run(["docker", "inspect", "--format", "{{.Image}}", stackenv.container(env, service)], env)
        running[service] = compose_up.parse_image_id(output) if found == 0 else None
    matches = {
        service: local_ids[service] is not None and running[service] == local_ids[service]
        for service in compose_up.DIGEST_SERVICES
    }
    shown = {**record, "pulled": pulled, "containers_run_the_pulled_images": matches}
    print(json.dumps(shown, indent=2, sort_keys=True))
    return 0 if status == 0 and all(matches.values()) else 1


def down(
    config: Configuration,
    images: ReleaseImages,
    out: Path,
    project: str,
    world: str,
    *,
    model_key_file: str | None = None,
    run: Runner = compose_up.subprocess_runner,
    base: Mapping[str, str] | None = None,
) -> int:
    """Renders and stops the stack, keeping its volume."""
    env_base = dict(os.environ if base is None else base)
    compose_project = stack_project(env_base)
    override, record = render(config, images, out, project, world, compose_project)
    env = command_environment(env_base, images, model_key_file)
    status, _ = run(compose_command(compose_project, override, *down_arguments()), env)
    print(json.dumps({**record, "down_exit_status": status}, indent=2, sort_keys=True))
    return 0 if status == 0 else 1


def main(argv: Sequence[str] | None = None, run: Runner = compose_up.subprocess_runner) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("render", "up", "down"))
    parser.add_argument("--configuration", required=True, choices=tuple(CONFIGURATIONS))
    parser.add_argument("--images", required=True, type=Path, help="the images file (a4-campaign-images/1)")
    parser.add_argument("--out", required=True, type=Path, help="where the override goes (outside the repository)")
    parser.add_argument("--project", required=True, help="the project of the Artifact Registry (never written)")
    parser.add_argument("--world", default=names.WORLD, choices=names.WORLD_CHOICES, help="the world migrate loads")
    parser.add_argument("--model-key-file", help="the host path of the model key file (A4_MODEL_KEY_FILE_HOST)")
    arguments = parser.parse_args(argv)
    try:
        names.check_project_id(arguments.project)
        config = configuration(arguments.configuration)
        images = read_images(arguments.images)
        if arguments.command == "render":
            _, record = render(config, images, arguments.out, arguments.project, arguments.world)
            print(json.dumps(record, indent=2, sort_keys=True))
            return 0
        handler = up if arguments.command == "up" else down
        return handler(
            config,
            images,
            arguments.out,
            arguments.project,
            arguments.world,
            model_key_file=arguments.model_key_file,
            run=run,
        )
    except (RenderError, ValueError, OSError) as error:
        print(f"compose_rc: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
