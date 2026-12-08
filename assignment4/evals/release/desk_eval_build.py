"""Builds the evaluation image of desk (desk-eval) for the release candidate and writes its build log.

Prepares the desk-eval entry of the release-candidate record (ADR 0152 item 1, the owner's choice O4: the record
names the four production images and desk-eval, labelled as used by evaluation only and never deployed) and so the
image side of checks T-GATE-41 and T-OBJ-02, which count only the three deployed services.

    python3 -m evals.release.desk_eval_build --commit COMMIT (--project PROJECT_ID | --local) [--live --out FILE]

How desk-eval is built today: `python3 -m deploy.compose_up --build --eval` stages the contexts with
deploy/build_context.py stage_images(test_wiring=True), which adds build/deploy-images/desk-eval (the production
desk files plus the test-tree package tests/wiring as src/wiring and the M2 layout extractor), and Compose builds desk
from it through compose.eval.yaml. The cloud deploy (deploy/cloud) never stages it: test wiring stays out of
deploy/cloud and out of the production images. This tool builds the same context, outside deploy/cloud:

1. it checks that the assignment tree equals COMMIT (deploy/build_context.py source_commit: a clean checkout of that
   commit), so desk-eval is built from the release candidate's own commit;
2. it stages desk and desk-eval under build/rc-desk-eval/ (stage_images with test_wiring=True and that build root,
   so the deploy's contexts under build/deploy-images/ are left alone); the build id is the one the staging gives
   the pair and is passed to the image as BUILD_ID by the staged cloudbuild.json;
3. --project: `gcloud builds submit` of build/rc-desk-eval/desk-eval with its cloudbuild.json into the Artifact
   Registry repository of the deploy as the image desk-eval:<build id> (deploy/cloud/commands.py submit_build), then
   the digest read of that tag (commands.image_digest); --local: `docker build` with the arguments of the staged
   cloudbuild.json (SERVICE=desk, BUILD_ID=<build id>), tagged csci599-a4-desk-eval:<build id>, then `docker image
   inspect` of its id, the digest of the image's configuration (local images have no registry digest);
4. it writes the build log (schema a4-desk-eval-build/1) to a new file: source_commit, build_id and build_ids
   {"desk-eval": id}, images {"desk-eval": "sha256:..."}, for --project image_references {"desk-eval": the
   reference with the project id redacted}, the builder and the kind of digest, the staged context (its file count
   and content digest, and whether it carries the test-only wiring), every command with its exit status, and the
   note that the image is never deployed.

The release-candidate record reads that log as the build log of an extra image:

    python3 -m evals.release.rc_record write --commit COMMIT --tag TAG --build-log DEPLOY_RECORD --out FILE \\
        --extra-image desk-eval=desk-eval --extra-build-log DESK_EVAL_BUILD_LOG

Without --live the plan is printed and nothing is staged or run. Inputs: the commit, the project id (never stored:
the log redacts it and the project number, which is read first, so that no long digit run inside a digest is taken
for it) or --local. Output: the build log. Exit status: 0 when the log was written with a sha256 digest and a build
id; 1 when a step failed or the digest could not be read (the log is still written, marked incomplete); 2 on bad
input (a malformed commit or project id, a tree that differs from the commit, an existing or missing --out file).

Known limits: the live parts (Cloud Build, Docker) are not run yet: the tests drive the tool with a fake runner and a
synthetic tree. A Cloud Build push adds a fifth image, desk-eval, to the deploy's repository, which the live inventory
of T-DEP-13 counts as not defined by deploy/ (deploy/cloud/live_inventory.py compares the images with
deploy/cloud/names.py IMAGES): build with --local, or delete the pushed image after the record and before an
inventory, unless the owner decides otherwise. A local image id is not a registry digest and names the image on that
machine only.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

ASSIGNMENT = Path(__file__).resolve().parents[2]
if str(ASSIGNMENT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT))

from deploy import build_context  # noqa: E402
from deploy.cloud import commands, names  # noqa: E402
from deploy.cloud.live_record import digest_of  # noqa: E402
from deploy.cloud.records import (  # noqa: E402
    CredentialShapeError,
    Redactor,
    project_redactor,
    utc_now,
    write_record,
)
from deploy.cloud.runner import Runner, SubprocessRunner, shown  # noqa: E402

SCHEMA = "a4-desk-eval-build/1"
IMAGE = build_context.EVALUATION_DIRECTORY
BUILD_ROOT = PurePosixPath("build/rc-desk-eval")
CLOUD = "cloud-build"
LOCAL = "local-docker"
LOCAL_REPOSITORY = f"{names.PREFIX}-{IMAGE}"
WIRING_MARKER = f"{build_context.TEST_WIRING_TARGET}/__init__.py"
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
ERROR_TAIL_LINES = 4
NEVER_DEPLOYED = (
    "desk-eval is used by evaluation only and never deployed (ADR 0152 item 1); it carries the test-only wiring of "
    "tests/wiring, which no production image carries (ADR 0116)"
)
DIGEST_KINDS = {
    CLOUD: "registry digest of the pushed image (Artifact Registry)",
    LOCAL: "local image id: the digest of the image's configuration; local images have no registry digest",
}

# (assignment directory, build root, exporter) -> (build id, the staged desk-eval context)
Stager = Callable[[Path, PurePosixPath, build_context.Exporter], tuple[str, build_context.StagedImage]]
# directory -> (commit, note), as deploy/build_context.py source_commit
CommitReader = Callable[[Path], tuple[str, str]]


def stage_desk_eval(
    root: Path,
    build_root: PurePosixPath,
    exporter: build_context.Exporter,
    weights: build_context.WeightsSource | None = None,
) -> tuple[str, build_context.StagedImage]:
    """Stages desk with its evaluation image under build_root and returns the build id and the desk-eval context."""
    staged = build_context.stage_images(
        root, (build_context.EVALUATION_SERVICE,), exporter, build_root, test_wiring=True, weights=weights
    )
    evaluation = [image for image in staged.images if image.evaluation]
    if len(evaluation) != 1:
        raise build_context.StagingError("the staging gave no evaluation context of desk")
    return staged.build_id, evaluation[0]


@dataclass(frozen=True)
class Target:
    """Where desk-eval is built: Cloud Build in the project, or the local Docker engine."""

    builder: str
    project: str | None = None
    build_root: PurePosixPath = BUILD_ROOT

    @property
    def context(self) -> str:
        return (self.build_root / IMAGE).as_posix()

    def local_tag(self, build_id: str) -> str:
        return f"{LOCAL_REPOSITORY}:{build_id}"

    def build_argv(self, build_id: str) -> commands.Argv:
        if self.builder == CLOUD:
            assert self.project is not None
            return fill(commands.submit_build(self.project, IMAGE, self.context), build_id)
        steps = build_context.cloudbuild_config(build_context.EVALUATION_SERVICE, build_id)["steps"]
        assert isinstance(steps, list)
        arguments = [str(part) for part in steps[0]["args"]]
        replaced = {"${_IMAGE}": self.local_tag(build_id), ".": self.context}
        return ("docker", *(replaced.get(part, part) for part in arguments))

    def digest_argv(self, build_id: str) -> commands.Argv:
        if self.builder == CLOUD:
            assert self.project is not None
            return fill(commands.image_digest(self.project, IMAGE), build_id)
        return ("docker", "image", "inspect", "--format", "{{.Id}}", self.local_tag(build_id))

    def parse_digest(self, printed: str) -> tuple[str | None, str | None]:
        """The sha256 digest and, for Cloud Build, the image reference that the digest read printed."""
        text = printed.strip()
        if self.builder == CLOUD:
            digest = digest_of(text)
            return digest, text if digest is not None else None
        return (text if DIGEST.fullmatch(text) else None), None


def fill(argv: commands.Argv, build_id: str) -> commands.Argv:
    """The command with the deploy's {build-id} placeholder replaced by the staged build id."""
    return tuple(part.replace(commands.BUILD_ID, build_id) for part in argv)


def plan_lines(target: Target, commit: str, tree_commit: str, tree_note: str) -> list[str]:
    """The dry run: what a live run would stage and run."""
    placeholder = commands.BUILD_ID
    matches = "equals" if tree_commit == commit else "does NOT equal"
    return [
        f"# desk-eval for the release candidate {commit} ({target.builder}); nothing runs without --live",
        f"# the assignment tree {matches} the commit ({tree_note}); a live run refuses a tree that differs",
        f"# stage desk and desk-eval under {target.build_root.as_posix()} (test_wiring=True); "
        f"the build id becomes {placeholder}; the requirements come from:",
        shown(build_context.export_command(target.build_root / build_context.REQUIREMENTS)),
        "# build the evaluation context:",
        shown(target.build_argv(placeholder)),
        "# read its digest:",
        shown(target.digest_argv(placeholder)),
        "# then: python3 -m evals.release.rc_record write ... --extra-image desk-eval=desk-eval "
        "--extra-build-log <this build log>",
    ]


def _step(title: str, argv: commands.Argv, outcome: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {"title": title, "command": shown(argv), "exit_status": outcome.returncode}
    if not outcome.ok:
        entry["error"] = "\n".join(outcome.error_tail(ERROR_TAIL_LINES).splitlines()[-ERROR_TAIL_LINES:])
    return entry


def build(
    target: Target,
    runner: Runner,
    root: Path,
    commit: tuple[str, str],
    stager: Stager = stage_desk_eval,
) -> dict[str, Any]:
    """Stages and builds desk-eval and reads its digest; returns the build log (complete only when every step
    passed and a digest was read)."""
    log: dict[str, Any] = {
        "schema": SCHEMA,
        "kind": "desk-eval-build",
        "image": IMAGE,
        "builder": target.builder,
        "digest_kind": DIGEST_KINDS[target.builder],
        "source_commit": commit[0] or None,
        "source_commit_note": commit[1],
        "started_utc": utc_now(),
        "deployed": False,
        "note": NEVER_DEPLOYED,
        "steps": [],
        "complete": False,
        "exit_status": 1,
    }
    steps: list[dict[str, Any]] = log["steps"]

    def export(argv: tuple[str, ...]) -> None:
        outcome = runner.run(argv)
        steps.append(_step("Export the locked runtime requirements", argv, outcome))
        if not outcome.ok:
            raise build_context.StagingError(f"uv export failed with exit status {outcome.returncode}")

    try:
        build_id, staged = stager(root, target.build_root, export)
    except (build_context.StagingError, OSError) as error:
        log["failure"] = f"staging: {error}"
        return _ended(log)
    log["build_id"] = build_id
    log["build_ids"] = {IMAGE: build_id}
    log["context"] = {
        "directory": staged.directory.as_posix(),
        "files": len(staged.files),
        "content_sha256": staged.digest,
        "test_wiring": "present: evaluation image" if WIRING_MARKER in staged.files else "absent",
    }
    for title, argv in (
        ("Build the desk-eval image", target.build_argv(build_id)),
        ("Read the digest of the desk-eval image", target.digest_argv(build_id)),
    ):
        outcome = runner.run(argv)
        steps.append(_step(title, argv, outcome))
        if not outcome.ok:
            log["failure"] = f"{title}: exit status {outcome.returncode}"
            return _ended(log)
    digest, reference = target.parse_digest(outcome.stdout)
    if digest is None:
        log["failure"] = "the digest read printed no sha256 digest"
        return _ended(log)
    log["images"] = {IMAGE: digest}
    if reference is not None:
        log["image_references"] = {IMAGE: reference}
    if log["context"]["test_wiring"] != "present: evaluation image":
        log["failure"] = "the staged context carries no test-only wiring: it is not the evaluation image"
        return _ended(log)
    log["complete"] = True
    log["exit_status"] = 0
    return _ended(log)


def _ended(log: dict[str, Any]) -> dict[str, Any]:
    log["ended_utc"] = utc_now()
    return log


def main(
    argv: Sequence[str] | None = None,
    *,
    runner: Runner | None = None,
    stager: Stager = stage_desk_eval,
    commit_reader: CommitReader = build_context.source_commit,
    root: Path = ASSIGNMENT,
) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 -m evals.release.desk_eval_build", description=(__doc__ or "").splitlines()[0]
    )
    parser.add_argument("--commit", required=True, help="the release candidate's commit (40 hexadecimal characters)")
    where = parser.add_mutually_exclusive_group(required=True)
    where.add_argument("--project", help="build with Cloud Build in this project (never stored)")
    where.add_argument("--local", action="store_true", help="build with the local Docker engine")
    parser.add_argument("--live", action="store_true", help="stage and build; without it the plan is printed")
    parser.add_argument("--out", type=Path, help="with --live: the new JSON file of the build log")
    args = parser.parse_args(argv)
    if not commands.COMMIT.fullmatch(args.commit):
        parser.error("the commit must be 40 lowercase hexadecimal characters")
    if args.project is not None:
        try:
            names.check_project_id(args.project)
        except ValueError as error:
            parser.error(str(error))
    target = Target(CLOUD if args.project is not None else LOCAL, args.project)
    tree_commit, tree_note = commit_reader(root)
    if not args.live:
        if args.out is not None:
            parser.error("--out belongs to --live")
        print("\n".join(plan_lines(target, args.commit, tree_commit, tree_note)))
        return 0
    if args.out is None or args.out.exists():
        parser.error("a live run needs a new --out file")
    if tree_commit != args.commit:
        parser.error(f"the assignment tree is not the commit {args.commit}: {tree_note}")
    active = runner or SubprocessRunner(cwd=root)
    redactor = Redactor({})
    if target.project is not None:
        number_outcome = active.run(commands.project_number(target.project))
        number = number_outcome.stdout.strip()
        if not number_outcome.ok or not number.isdigit():
            print("the project number could not be read; nothing was built", file=sys.stderr)
            return 1
        redactor = project_redactor(target.project, number)
    log = build(target, active, root, (tree_commit, tree_note), stager)
    try:
        write_record(args.out, log, redactor)
    except (CredentialShapeError, OSError) as error:
        print(f"the build log could not be written: {type(error).__name__}", file=sys.stderr)
        return 1
    status = int(log["exit_status"])
    print(f"desk-eval build {'complete' if status == 0 else 'incomplete'}: {args.out}")
    return status


if __name__ == "__main__":
    sys.exit(main())
