"""Starts the local Docker Compose stack with each service's image digest prefix shown (check T-GATE-92).

    python3 -m deploy.compose_up [--build] [--eval] [--drill] [--model-key-file PATH]

The status pages and health endpoints of desk, gate and counterparty show the image digest prefix
from A4_IMAGE_DIGEST, which compose.yaml sets from A4_IMAGE_DIGEST_DESK, A4_IMAGE_DIGEST_GATE and
A4_IMAGE_DIGEST_COUNTERPARTY. On Cloud Run the deploy sets the registry digest of the pushed image.
Local images are never pushed and have no registry digest, so this helper sets each variable to the
local image id that `docker image inspect` reports: the SHA-256 digest of the image's configuration,
which names exactly the image that the container runs. It then checks that each started container
runs that image.

With --build it stages the build contexts and the local secrets first (deploy/compose_prepare.py)
and builds the images with the new build identifier and the compose files of the run: with --eval,
compose.eval.yaml builds desk from its evaluation context (build/deploy-images/desk-eval, which adds
the test-only wiring of tests/wiring), without it every image is the production image (ADR 0008, item
13; check T-SAFE-15). A run with --eval needs images built with --eval: on a production image desk
ignores the test-only wiring, reports it as a configuration problem and shows test_wiring absent on its
health endpoint. Without --build the images must exist, and the build
identifier is read from the desk image (A4_BUILD_ID), so that the compose file's build argument
names the image's own identifier. A4_BUILD_COMMIT is the commit of the checkout when the assignment
tree equals it, and empty otherwise (deploy.build_context.source_commit). --eval adds
compose.eval.yaml (the database on 127.0.0.1:55434 for
the harness) and --drill adds compose.drill.yaml (the drills' override). The model key file defaults
to the compose file's own default; --model-key-file sets A4_MODEL_KEY_FILE_HOST. It never sets
A4_FAULTS, prints no secret value and runs Docker only with argument lists.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from deploy import build_context, local_secrets, stackenv
from deploy.compose_prepare import COMPOSE_FILE, COMPOSE_IMAGES

# The Compose project: csci599-a4 unless A4_COMPOSE_PROJECT names another (deploy/stackenv.py, ADR 0081).
PROJECT = stackenv.project(os.environ)
EVAL_FILE = "deploy/compose/compose.eval.yaml"
DRILL_FILE = "deploy/compose/compose.drill.yaml"
DIGEST_SERVICES = ("desk", "gate", "counterparty")
_IMAGE_ID = re.compile(r"sha256:[0-9a-f]{64}", re.ASCII)
_BUILD_ID = re.compile(r"[A-Za-z0-9._:+-]{1,80}", re.ASCII)

# (arguments) -> (exit status, standard output); standard error is passed through.
Runner = Callable[[Sequence[str], Mapping[str, str]], tuple[int, str]]


def subprocess_runner(arguments: Sequence[str], env: Mapping[str, str]) -> tuple[int, str]:
    completed = subprocess.run(
        list(arguments), env=dict(env), cwd=build_context.ASSIGNMENT_DIR, capture_output=True, text=True, check=False
    )
    if completed.stderr:
        print(completed.stderr.rstrip(), file=sys.stderr)
    return completed.returncode, completed.stdout


def image_name(service: str) -> str:
    """The name Compose gives the image it builds for a service of this project."""
    return f"{PROJECT}-{service}"


def digest_variable(service: str) -> str:
    return f"A4_IMAGE_DIGEST_{service.upper()}"


def parse_image_id(text: str) -> str | None:
    """The image id of `docker image inspect --format {{.Id}}`, or None when the text is not one."""
    value = text.strip()
    return value if _IMAGE_ID.fullmatch(value) else None


def build_id_from_env(lines: Sequence[str]) -> str | None:
    """A4_BUILD_ID from an image's Config.Env list, when it is a safe label."""
    for line in lines:
        name, sep, value = line.partition("=")
        if sep and name == "A4_BUILD_ID" and _BUILD_ID.fullmatch(value):
            return value
    return None


def compose_files(*, eval_file: bool, drill_file: bool) -> list[str]:
    files = [COMPOSE_FILE]
    if eval_file:
        files.append(EVAL_FILE)
    if drill_file:
        files.append(DRILL_FILE)
    return files


def compose_arguments(files: Sequence[str], *arguments: str) -> list[str]:
    command = ["docker", "compose", "-p", PROJECT]
    for path in files:
        command += ["-f", path]
    return [*command, *arguments]


def up_environment(
    base: Mapping[str, str],
    build_id: str,
    digests: Mapping[str, str],
    model_key_file: str | None,
    commit: str = "",
) -> dict[str, str]:
    """The environment of the compose command: the build identifier, the commit, the digests and the key file's
    path."""
    env = {name: value for name, value in base.items() if not name.startswith("A4_FAULTS")}
    env["A4_BUILD_ID"] = build_id
    env["A4_BUILD_COMMIT"] = commit
    for service, image_id in digests.items():
        env[digest_variable(service)] = image_id
    if model_key_file is not None:
        env["A4_MODEL_KEY_FILE_HOST"] = model_key_file
    return env


def image_ids(run: Runner, env: Mapping[str, str]) -> dict[str, str]:
    """The local image id of each service image; a missing image is an error."""
    found: dict[str, str] = {}
    for service in DIGEST_SERVICES:
        status, output = run(["docker", "image", "inspect", "--format", "{{.Id}}", image_name(service)], env)
        image_id = parse_image_id(output) if status == 0 else None
        if image_id is None:
            raise LookupError(f"no local image {image_name(service)}; build it first (--build)")
        found[service] = image_id
    return found


def image_build_id(run: Runner, env: Mapping[str, str]) -> str:
    status, output = run(["docker", "image", "inspect", "--format", "{{json .Config.Env}}", image_name("desk")], env)
    lines = json.loads(output) if status == 0 and output.strip() else []
    build_id = build_id_from_env([str(line) for line in lines]) if isinstance(lines, list) else None
    if build_id is None:
        raise LookupError(f"the image {image_name('desk')} carries no A4_BUILD_ID")
    return build_id


def container_images(run: Runner, env: Mapping[str, str]) -> dict[str, str | None]:
    """The image id that each service's running container was created from."""
    images: dict[str, str | None] = {}
    for service in DIGEST_SERVICES:
        status, output = run(["docker", "inspect", "--format", "{{.Image}}", f"{PROJECT}-{service}-1"], env)
        images[service] = parse_image_id(output) if status == 0 else None
    return images


def stage(root: Path) -> str:
    """Stages the build contexts (the production contexts and the evaluation context of desk) and the local
    secrets, as compose_prepare does; returns the build identifier."""
    staged = build_context.stage_images(root, COMPOSE_IMAGES, build_context.subprocess_exporter(root), test_wiring=True)
    local_secrets.ensure()
    local_secrets.ensure_vendor_tokens()
    return staged.build_id


def main(argv: Sequence[str] | None = None, run: Runner = subprocess_runner) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--build", action="store_true", help="stage the contexts and build the images first")
    parser.add_argument("--eval", action="store_true", help="add compose.eval.yaml")
    parser.add_argument("--drill", action="store_true", help="add compose.drill.yaml")
    parser.add_argument("--model-key-file", help="the host path of the model key file (A4_MODEL_KEY_FILE_HOST)")
    arguments = parser.parse_args(argv)
    files = compose_files(eval_file=arguments.eval, drill_file=arguments.drill)
    base = dict(os.environ)
    commit, commit_note = build_context.source_commit(build_context.ASSIGNMENT_DIR)
    try:
        if arguments.build:
            build_id = stage(build_context.ASSIGNMENT_DIR)
            env = up_environment(base, build_id, {}, arguments.model_key_file)
            status, _ = run(compose_arguments(files, "build"), env)
            if status != 0:
                print("the image build failed", file=sys.stderr)
                return 1
        else:
            build_id = image_build_id(run, base)
        digests = image_ids(run, base)
    except (LookupError, ValueError, OSError, build_context.StagingError) as error:
        print(f"compose_up: {error}", file=sys.stderr)
        return 1
    env = up_environment(base, build_id, digests, arguments.model_key_file, commit)
    status, _ = run(compose_arguments(files, "up", "-d", "--no-build"), env)
    running = container_images(run, base)
    matches = {service: running[service] == digests[service] for service in DIGEST_SERVICES}
    summary = {
        "build_id": build_id,
        "commit": commit or None,
        "commit_note": commit_note,
        "compose_files": files,
        "image_ids": digests,
        "containers_run_those_images": matches,
        "note": "the image id is the digest of the local image's configuration; local images have no registry digest",
    }
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0 if status == 0 and all(matches.values()) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
