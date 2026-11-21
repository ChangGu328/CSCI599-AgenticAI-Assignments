"""Deploys the throwaway resources of spikes A-4, A-1 and A-8: exactly the list the owner approved.

Dry run is the default and prints every command; --live acts. The free and cheap steps come first
(billing check, APIs, service accounts, image repository, image build), so that a failure there
leaves nothing that bills; the Cloud SQL instance, the only resource with a noticeable cost, is
created after the image exists. Every step that creates a resource is skipped when the resource
exists, so a deploy that stopped can be run again. The commands run in the assignment directory and
name local paths relative to it. A live run first reads the project number (read only), so that the
record redacts it, and writes its record with --record whatever happens, marked incomplete when the
deploy stopped early.
"""

from __future__ import annotations

import argparse
import shutil
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from . import commands, names
from .commands import Argv
from .evidence import ASSIGNMENT_DIR, project_redactor
from .runner import Runner, SubprocessRunner, shown
from .sqladmin import SetDatabaseLogin
from .steps import (
    IMAGE_LEGEND,
    IMAGE_REF,
    Command,
    Context,
    EnsureSecret,
    Step,
    StepError,
    execute,
    journal_record,
    read_project_number,
    stop_reason,
    write_journal,
)

SPIKE_DIR = Path(__file__).resolve().parent.parent
# Relative to the assignment directory; build/ is ignored by Git and skipped by the ledger check.
BUILD_CONTEXT = SPIKE_DIR.relative_to(ASSIGNMENT_DIR) / "build" / "image"
PATHS_NOTE = "Local paths are relative to the assignment directory, where the commands run."
# The deploy configures no HTTP health check, on purpose: Cloud Run's default startup probe for a new
# service is a TCP probe, which sends no HTTP request, so the first request that a new instance
# serves is the A-4 probe's cold-start sample (an HTTP probe would count as a request served before).
HEALTH_NOTE = (
    f"The services answer GET {names.HEALTH_PATH} (Cloud Run's front end answers some paths that end in z, such "
    "as /healthz, itself). No HTTP health check is configured: Cloud Run's default TCP startup probe sends no "
    "HTTP request, so the first request a new instance serves is the A-4 probe's cold-start sample."
)

# Who reads which secret: the migration job sets the passwords of the service roles, so it reads
# all three; each service reads its own only.
SECRET_READERS: tuple[tuple[str, str], ...] = (
    (names.SECRET_BY_ROLE[names.ROLE_MIGRATE], names.MIGRATE),
    (names.SECRET_BY_ROLE[names.ROLE_DESK], names.MIGRATE),
    (names.SECRET_BY_ROLE[names.ROLE_GATE], names.MIGRATE),
    (names.SECRET_BY_ROLE[names.ROLE_DESK], names.DESK),
    (names.SECRET_BY_ROLE[names.ROLE_GATE], names.GATE),
)
# Who may call which service (callee, caller): the three edges of ADR 0014 that spike A-8 counts,
# gate to desk and the scheduler to desk and to gate, and desk to gate, the A2A edge of spike A-1.
INVOKERS: tuple[tuple[str, str], ...] = (
    (names.DESK, names.GATE),
    (names.DESK, names.SCHED),
    (names.GATE, names.SCHED),
    (names.GATE, names.DESK),
)


@dataclass(frozen=True)
class StageBuildContext:
    """Copies the Dockerfile and the package into a fresh build/image directory and exports the
    locked spike group into it as requirements.txt. `context` is relative to `root`, the directory
    in which the commands run; only relative paths appear in the commands and the journal."""

    title: str
    root: Path
    context: Path
    source: Path = SPIKE_DIR

    def export_command(self) -> Argv:
        return (
            "uv",
            "export",
            "--frozen",
            "--offline",
            "--only-group",
            "spike",
            "--no-emit-project",
            "--format",
            "requirements-txt",
            "--no-header",
            "--no-annotate",
            "--project",
            ".",
            "--output-file",
            (self.context / "requirements.txt").as_posix(),
        )

    def show(self, ctx: Context) -> None:
        ctx.say(f"# {self.title}")
        ctx.say(
            f"#   refills {self.context.as_posix()} with the Dockerfile, the cloudspike package and "
            "requirements.txt from:"
        )
        ctx.say(shown(self.export_command()))

    def apply(self, ctx: Context) -> None:
        # The directory is emptied first, so it must be one this step owns: <relative>/build/image.
        context = self.context
        if context.is_absolute() or ".." in context.parts or (context.parent.name, context.name) != ("build", "image"):
            raise StepError(f"{self.title}: refusing to stage outside a relative build/image directory")
        target = self.root / context
        ctx.say(f"run: {self.title}")
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True)
        shutil.copy2(self.source / "Dockerfile", target / "Dockerfile")
        shutil.copytree(
            self.source / "cloudspike",
            target / "cloudspike",
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.md"),
        )
        # An explicit ignore file, so that gcloud uploads the staged files and nothing else.
        (target / ".gcloudignore").write_text(".gcloudignore\n", encoding="ascii")
        outcome = ctx.runner.run(self.export_command())
        if not outcome.ok:
            raise StepError(
                f"{self.title}: uv export failed with exit status {outcome.returncode}\n{outcome.error_tail()}"
            )
        ctx.note(self.title, "staged", self.export_command())


def build_plan(project: str, context: Path = BUILD_CONTEXT, root: Path = ASSIGNMENT_DIR) -> list[Step]:
    """The ordered steps of the deploy. Raises ValueError for a malformed project id."""
    p = names.check_project_id(project)
    steps: list[Step] = [
        Command(
            "Stop unless billing is enabled on the project (reads only)", commands.billing_enabled(p), expect="True"
        ),
        Command("Enable the APIs that the approved resources need (free)", commands.enable_apis(p)),
    ]
    steps += [
        Command(
            f"Create the service account {account}",
            commands.create_service_account(p, account),
            exists=commands.service_account_exists(p, account),
        )
        for account in names.SERVICE_ACCOUNTS
    ]
    steps += [
        Command(
            "Create the Artifact Registry repository",
            commands.create_repository(p),
            exists=commands.repository_exists(p),
        ),
        StageBuildContext("Stage the build context and export the locked spike group", root, context),
        Command(
            "Build the image with Cloud Build",
            commands.submit_build(p, context.as_posix()),
            hint_markers=commands.COMPUTE_API_MARKERS,
            hint=commands.COMPUTE_API_HINT,
        ),
        Command("Read the digest reference of the built image", commands.image_digest(p), capture="image"),
    ]
    steps += [
        EnsureSecret(
            f"Create the secret {secret} with a generated password",
            p,
            secret,
            keep_as=role if role == names.ROLE_MIGRATE else None,
        )
        for role, secret in names.SECRET_BY_ROLE.items()
    ]
    steps += [
        Command(f"Let {account} read the secret {secret}", commands.grant_secret_access(p, secret, account))
        for secret, account in SECRET_READERS
    ]
    steps += [
        Command(
            "Create the Cloud SQL instance (the only resource with a noticeable cost; takes several minutes)",
            commands.create_sql_instance(p),
            exists=commands.sql_instance_exists(p),
        ),
        SetDatabaseLogin(
            "Create the login of the migration role, or set its password, from its secret",
            p,
            names.ROLE_MIGRATE,
            secret_key=names.ROLE_MIGRATE,
        ),
    ]
    steps += [
        Command(
            f"Let {account} connect to Cloud SQL", commands.grant_project_role(p, account, commands.CLOUDSQL_CLIENT)
        )
        for account in (names.MIGRATE, names.DESK, names.GATE)
    ]
    steps += [
        Command("Deploy the migration job", commands.deploy_migrate_job(p, IMAGE_REF)),
        Command("Run the migration job once and wait for it", commands.execute_job(p, names.MIGRATE)),
        Command("Deploy the desk-like service", commands.deploy_service(p, names.DESK, IMAGE_REF)),
        Command("Deploy the gate-like service", commands.deploy_service(p, names.GATE, IMAGE_REF)),
    ]
    steps += [
        Command(f"Let {caller} call {service}", commands.grant_invoker(p, service, caller))
        for service, caller in INVOKERS
    ]
    steps.append(Command("Deploy the scheduler stand-in job", commands.deploy_sched_job(p, IMAGE_REF)))
    return steps


def main(argv: Sequence[str] | None = None, *, runner: Runner | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Deploy the throwaway resources of spikes A-4, A-1 and A-8. Dry run unless --live."
    )
    parser.add_argument("--project", required=True, help="id of the Assignment 4 project (never stored in a file)")
    parser.add_argument("--live", action="store_true", help="act; without it the commands are only printed")
    parser.add_argument("--record", type=Path, help="write the journal of a live run to this new JSON file")
    args = parser.parse_args(argv)
    try:
        steps = build_plan(args.project)
    except ValueError as error:
        parser.error(str(error))
    if args.record is not None and args.record.exists():
        parser.error("the record file exists; give a new path")
    ctx = Context(runner=runner or SubprocessRunner(cwd=ASSIGNMENT_DIR), out=sys.stdout, live=args.live)
    if not args.live:
        reading = shown(commands.project_number(args.project))
        ctx.say(f"# read first (the project number, which the record redacts): {reading}")
        return execute(steps, ctx, notes=[IMAGE_LEGEND, PATHS_NOTE, HEALTH_NOTE])
    number: str | None = None
    status = 1
    stopped_by: str | None = None
    try:
        number = read_project_number(ctx, args.project)
        status = execute(steps, ctx, notes=[IMAGE_LEGEND])
    except StepError as failure:  # the project number could not be read: nothing was created
        stopped_by = str(failure)
        ctx.say(f"stopped before the first step: {stopped_by}")
    except BaseException as unexpected:  # recorded below, then raised again
        stopped_by = stop_reason(unexpected, project_redactor(args.project, number))
        raise
    finally:
        if args.record is not None:
            record = journal_record("deploy", ctx, status, stopped_by)
            if not write_journal(args.record, record, project_redactor(args.project, number)):
                status = 1
    return status
