"""Starts the M5 session's own local Docker Compose stack, apart from the stacks of the parallel sessions.

    python3 -m deploy.m5_stack [--build] [--eval] [--double] [--model-key-file PATH]

Why it exists: M4, M5, M6, M7 and M8 run at once in separate sessions on one machine (plan Section 11.3).
deploy/compose_up.py runs every stack as the Compose project csci599-a4 on host ports 8080, 8081, 8082 and
55434, so two sessions would share containers, a volume and ports. This wrapper runs compose_up's own steps
(staging, build, image ids, up, the image check of check T-GATE-92) with two changes made at run time, so
that no shared deploy file changes: the project is csci599-a4-m5, and deploy/compose/compose.m5-local.yaml
comes last in the file list and moves the host ports to desk 8580, gate 8581, counterparty 8582 and the
database 55485. --double adds deploy/compose/compose.double.yaml (desk's Claude SDK pointed at the model
double, which deploy/m3_checks.py starts). A4_CASE_WIRING and A4_READER pass through from the environment
as compose_up passes them, and the override hands desk A4_RETRIEVAL_ROUND_BUDGET (default 5; 1 for the
one-shot ablation of check T-RAG-02). M9 may remove this file and its override once the feature branches are
merged.

Like compose_up it prints no secret value and runs Docker only with argument lists.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from deploy import compose_up

PROJECT = "csci599-a4-m5"
OVERRIDE_FILE = "deploy/compose/compose.m5-local.yaml"
DOUBLE_FILE = "deploy/compose/compose.double.yaml"
DESK_URL = "http://127.0.0.1:8580"
GATE_URL = "http://127.0.0.1:8581"
COUNTERPARTY_URL = "http://127.0.0.1:8582"
DATABASE_PORT = 55485


def with_overrides(files: Sequence[str], *, double: bool) -> list[str]:
    """compose_up's files, then the model-double override when asked, then the M5 port override last."""
    listed = list(files)
    if double:
        listed.append(DOUBLE_FILE)
    listed.append(OVERRIDE_FILE)
    return listed


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--build", action="store_true", help="stage the contexts and build the images first")
    parser.add_argument("--eval", action="store_true", help="add compose.eval.yaml")
    parser.add_argument("--double", action="store_true", help="add compose.double.yaml (the model double)")
    parser.add_argument("--model-key-file", help="the host path of the model key file (A4_MODEL_KEY_FILE_HOST)")
    arguments = parser.parse_args(argv)
    original_files = compose_up.compose_files
    original_project = compose_up.PROJECT

    def m5_files(*, eval_file: bool, drill_file: bool) -> list[str]:
        return with_overrides(original_files(eval_file=eval_file, drill_file=drill_file), double=arguments.double)

    forwarded = [flag for flag, on in (("--build", arguments.build), ("--eval", arguments.eval)) if on]
    if arguments.model_key_file:
        forwarded += ["--model-key-file", arguments.model_key_file]
    compose_up.PROJECT = PROJECT
    compose_up.compose_files = m5_files
    try:
        return compose_up.main(forwarded)
    finally:
        compose_up.compose_files = original_files
        compose_up.PROJECT = original_project


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
