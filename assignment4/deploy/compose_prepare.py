"""Prepares the local Docker Compose stack: stages the five build contexts and the local secrets.

It runs `uv export` (offline, from uv.lock) and copies files; it never runs Docker. At the end it
prints the command that builds and starts the stack with the build identifier of the staged
contexts. Usage, from the assignment directory: python3 -m deploy.compose_prepare
"""

from __future__ import annotations

import sys
from collections.abc import Sequence

from deploy import build_context, local_secrets

COMPOSE_FILE = "deploy/compose/compose.yaml"
COMPOSE_IMAGES = ("desk", "gate", "counterparty", "migrate", "tick")


def up_command(build_id: str) -> str:
    return f"A4_BUILD_ID={build_id} docker compose -f {COMPOSE_FILE} up --build"


def main(argv: Sequence[str] | None = None) -> int:
    del argv
    root = build_context.ASSIGNMENT_DIR
    try:
        staged = build_context.stage_images(
            root, COMPOSE_IMAGES, build_context.subprocess_exporter(root), test_wiring=True
        )
        outcomes = [*local_secrets.ensure(), local_secrets.ensure_vendor_tokens()]
    except (build_context.StagingError, OSError) as error:
        print(f"preparation failed: {error}", file=sys.stderr)
        return 1
    for image in staged.images:
        print(f"staged {image.service}: {image.directory.as_posix()} ({len(image.files)} files)")
    for name, outcome in outcomes:
        print(f"{outcome}: deploy/compose/local-secrets/{name}")
    print("Build and start the stack with:")
    print(f"  {up_command(staged.build_id)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
