"""Deploys the walking skeleton: three Cloud Run services (desk, gate and counterparty), one migration
job, Cloud SQL, secrets and two Cloud Scheduler jobs, all named csci599-a4 and labelled app=csci599-a4
where the type allows.

Dry run is the default and prints every command; --live acts; --render-only prints the definitions
from the files alone (no Git, no gcloud, no network). The free steps come first (billing check,
APIs, service accounts, repository, the empty model key secrets and the check that the owner has
filled them, the image builds), so that a failure there leaves nothing with a noticeable cost; the
Cloud SQL instance is created after the images exist. Every step that creates a resource is skipped
when it exists, so a deploy that stopped can be run again; the builds, the deploys of the job and
the services and the run of the migration job always run.

Owner-only actions (AGENTS.md): the model key values and the sign-in users (the JSON list of
deploy/seed_users.py, with hashes of the owner's passwords) are entered by the owner, never by a
script; the deploy stops before anything with a cost until the users secret and both model key
secrets hold a version (or runs desk and counterparty without the model keys under --no-model-keys).
The deploy generates the database passwords, the session secrets and the vendor tokens in memory; the
exception of ADR 0035 covered only the M1 spike's three passwords, so a live run is the owner's, or an
agent's only after a new owner decision extends it. Before any live run the cost rule applies: report,
then the owner's go-ahead.

desk runs the agent wiring (--case-wiring offers agent alone: the production image ignores any other, ADR 0116
item 7). --world names the world package that the migration job loads and whose vendors get tokens (default dev);
the migrate image carries dev and demo, and sealed when the tree holds it, which the deploy checks before any step.

With --record a live run writes its journal whatever happens. The record holds the deploy's start
time as billing_window_start_utc (the first live deploy's record holds the start of the billing
window of ADR 0007), the build identifier and the image digests, with the project id, the project
number and the service URLs redacted.
"""

from __future__ import annotations

import argparse
import functools
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from deploy import build_context

from . import commands, names, render
from .records import project_redactor, utc_now
from .runner import Runner, SubprocessRunner, shown
from .sqladmin import SetDatabaseLogin
from .steps import (
    VENDOR_TOKENS_CONTENT,
    Command,
    Context,
    EnsureSecret,
    StageImages,
    Step,
    StepError,
    execute,
    journal_record,
    read_project_number,
    stop_reason,
    vendor_token_file,
    write_journal,
)

PATHS_NOTE = "Local paths are relative to the assignment directory, where the commands run."
BUCKETS_NOTE = (
    "Cloud Build creates two buckets that no command below names and that take neither the csci599-a4 "
    "name nor the label: the staging bucket gs://{staging} (the source upload) and the regional logs "
    "bucket gs://{logs} (the logs of a regional build). The teardown deletes both."
)
COST_NOTE = (
    "Noticeable cost: the Cloud SQL instance (db-f1-micro, Enterprise edition, zonal, 10 GB, no backup), "
    "about USD 2.17 a week by planning/evidence/m0-cloud-sql-facts-20261119.json. Cloud Run bills per "
    "request (min 0, max 2 instances); the rest is free or inside the free tiers. Report and wait for "
    "the owner's go-ahead before a live run (AGENTS.md, Cost rule)."
)
SECRETS_NOTE = (
    "The model key secrets and the sign-in users secret are created empty; the owner adds each value: "
    "{commands}. The users secret holds the JSON list of deploy/seed_users.py (python3 -m deploy.seed_users "
    "hash writes one entry), never the fixture accounts of the compose stack. The database passwords, the "
    "session secrets and the vendor tokens (one secret, mounted as a file on desk and counterparty) are generated "
    "in memory and passed on standard input, never shown."
)
HEALTH_NOTE = (
    f"The services answer GET {names.HEALTH_PATH} (never /healthz, which Cloud Run's front end answers itself). "
    "No HTTP health check is configured; Cloud Run's default startup probe is a TCP probe."
)
MODEL_KEYS_MISSING = (
    "the secret has no enabled version; the owner adds the key with `gcloud secrets versions add "
    "{secret} --data-file=- --project=<project>` and runs the deploy again (or deploys with --no-model-keys)"
)
USERS_MISSING = (
    "the secret has no enabled version; the owner adds the sign-in users (the JSON list of "
    "deploy/seed_users.py) with `gcloud secrets versions add {secret} --data-file=- --project=<project>` "
    "and runs the deploy again"
)


def generated_secret(project: str, secret: str, world: str = names.WORLD) -> EnsureSecret:
    """The step that creates a generated secret: one random value, or for the vendor tokens one random token per
    vendor of the world in the format of the Compose token file (ADR 0067)."""
    if secret == names.SECRET_VENDOR_TOKENS:
        if world == names.WORLD:
            return EnsureSecret(
                f"Create the secret {secret} with generated vendor tokens",
                project,
                secret,
                build=vendor_token_file,
                content=VENDOR_TOKENS_CONTENT,
            )
        # Another world's vendors: an existing secret is kept as it is, so it must already name that world's vendors.
        return EnsureSecret(
            f"Create the secret {secret} with generated vendor tokens of the {world} world (an existing one is kept)",
            project,
            secret,
            build=functools.partial(vendor_token_file, world=world),
            content=f"one A4_VENDOR_TOKEN_<vendor code>=<random token> line per vendor of the {world} world",
        )
    return EnsureSecret(
        f"Create the secret {secret} with a generated value",
        project,
        secret,
        keep_as=names.ROLE_ADMIN if secret == names.SECRET_DB[names.ROLE_ADMIN] else None,
    )


def build_plan(
    project: str,
    *,
    model_keys: bool = True,
    case_wiring: str = "agent",
    commit: str = "",
    recreate_database: bool = False,
    world: str = names.WORLD,
) -> list[Step]:
    """The ordered steps of the deploy. Raises ValueError for a malformed project id, case wiring or world."""
    p = names.check_project_id(project)
    names.check_world(world)
    if case_wiring not in commands.CASE_WIRINGS:
        raise ValueError(f"the case wiring must be one of {', '.join(commands.CASE_WIRINGS)}")
    steps: list[Step] = [
        Command(
            "Stop unless billing is enabled on the project (reads only)", commands.billing_enabled(p), expect="True"
        ),
        Command("Enable the APIs that the resources need (free)", commands.enable_apis(p)),
    ]
    steps += [
        Command(
            f"Create the service account {account}",
            commands.create_service_account(p, account),
            exists=commands.service_account_exists(p, account),
        )
        for account in names.SERVICE_ACCOUNTS
    ]
    steps.append(
        Command(
            "Create the Artifact Registry repository",
            commands.create_repository(p),
            exists=commands.repository_exists(p),
        )
    )
    steps += [
        Command(
            f"Create the secret {secret} empty, for the owner to fill",
            commands.create_empty_secret(p, secret),
            exists=commands.secret_exists(p, secret),
        )
        for secret in names.OWNER_SECRETS
    ]
    steps += [
        Command(
            f"Stop unless the owner has added a value to {secret} (lists versions; reads no value)",
            commands.secret_enabled_version(p, secret),
            require_output=(USERS_MISSING if secret == names.SECRET_SIGN_IN_USERS else MODEL_KEYS_MISSING).format(
                secret=secret
            ),
        )
        for secret in names.OWNER_SECRETS
        if model_keys or secret not in names.MODEL_KEY_SECRETS
    ]
    steps.append(StageImages("Stage the build contexts and export the locked runtime dependencies", names.IMAGES))
    steps += [
        Command(
            f"Build the {image} image with Cloud Build (creates the staging and the regional logs bucket when absent)",
            commands.submit_build(p, image, (build_context.BUILD_ROOT / image).as_posix()),
            hint_markers=commands.COMPUTE_API_MARKERS,
            hint=commands.COMPUTE_API_HINT,
        )
        for image in names.IMAGES
    ]
    steps += [
        Command(
            f"Read the digest reference of the {image} image",
            commands.image_digest(p, image),
            capture=f"image:{image}",
        )
        for image in names.IMAGES
    ]
    steps += [generated_secret(p, secret, world) for secret in names.GENERATED_SECRETS]
    steps += [
        Command(f"Let {account} read the secret {secret}", commands.grant_secret_access(p, secret, account))
        for secret, account in commands.SECRET_READERS
        if model_keys or secret not in names.MODEL_KEY_SECRETS
    ]
    steps += [
        Command(
            "Create the Cloud SQL instance (the only resource with a noticeable cost; takes several minutes)",
            commands.create_sql_instance(p),
            exists=commands.sql_instance_exists(p),
        ),
        SetDatabaseLogin(
            "Set the password of the database administrator (Cloud SQL's built-in user) from its secret",
            p,
            names.ROLE_ADMIN,
            secret_key=names.ROLE_ADMIN,
        ),
    ]
    steps += [
        Command(f"Let {account} connect to Cloud SQL", commands.grant_project_role(p, account, role))
        for account, role in commands.PROJECT_ROLES
    ]
    steps += [
        Command(f"Deploy the migration job (it loads the {world} world)", commands.deploy_migrate_job(p, world)),
        Command(
            "Run the migration job once and wait for it"
            + (" (it drops and rebuilds the database first: --recreate-database)" if recreate_database else ""),
            commands.execute_job(
                p, names.MIGRATE, env={"A4_RECREATE_DATABASE": names.DATABASE} if recreate_database else None
            ),
        ),
    ]
    steps += [
        Command(
            f"Deploy the service {service}",
            commands.deploy_service(p, service, model_keys=model_keys, case_wiring=case_wiring, commit=commit),
        )
        for service in names.SERVICES
    ]
    steps += [
        Command(
            f"Read the URL of {service}",
            commands.service_url(p, service),
            capture=f"url:{names.IMAGE_OF_SERVICE[service]}",
        )
        for service in names.SERVICES
    ]
    steps += [
        Command(
            f"Give {service} the service URLs it reads, its own and its peers' (a new revision)",
            commands.set_service_urls(p, service),
        )
        for service in names.SERVICES
        if commands.SERVICE_SPECS[service].peer_url_env
    ]
    steps += [
        Command(f"Let {caller} call {service}", commands.grant_invoker(p, service, caller))
        for service, caller in commands.INVOKERS
    ]
    steps += [
        Command(
            f"Create the Cloud Scheduler job {job} (POST {names.TICK_PATH} with an OIDC token of {names.SCHED})",
            commands.create_scheduler_job(p, job),
            exists=commands.scheduler_job_exists(p, job),
        )
        for job in names.SCHEDULER_JOBS
    ]
    return steps


def dry_run_notes(project: str) -> list[str]:
    staging, logs = names.build_buckets(project)
    owner_commands = "; ".join(shown(commands.owner_adds_version(project, secret)) for secret in names.OWNER_SECRETS)
    return [
        PATHS_NOTE,
        BUCKETS_NOTE.format(staging=staging, logs=logs),
        COST_NOTE,
        SECRETS_NOTE.format(commands=owner_commands),
        HEALTH_NOTE,
    ]


def deploy_record(
    ctx: Context,
    status: int,
    started: str,
    error: str | None,
    commit: tuple[str, str] = ("", "not read"),
    world: str = names.WORLD,
) -> dict[str, object]:
    project_number = ctx.values.get("project-number", names.PROJECT_NUMBER_PLACEHOLDER)
    return {
        **journal_record("deploy", ctx, status, error),
        "source_commit": commit[0] or None,
        "source_commit_note": commit[1],
        "billing_window_start_utc": started,
        "billing_window_note": (
            "the start of this live deploy; the first live deploy's record holds the start of the billing window"
        ),
        "build_id": ctx.values.get("build-id"),
        "world": world,
        "images": {image: ctx.values.get(f"digest:{image}") for image in names.IMAGES},
        "image_references": {image: ctx.values.get(f"image:{image}") for image in names.IMAGES},
        "build_buckets": [names.staging_bucket("<project>"), names.logs_bucket(project_number)],
    }


def render_main(project: str | None, out: Path | None, model_keys: bool) -> int:
    text = json.dumps(render.definitions(project, model_keys=model_keys), indent=2, sort_keys=True) + "\n"
    if out is None:
        sys.stdout.write(text)
        return 0
    try:
        with out.open("x", encoding="ascii") as handle:
            handle.write(text)
    except OSError as error:
        print(f"the definitions could not be written: {type(error).__name__}", file=sys.stderr)
        return 1
    return 0


def main(argv: Sequence[str] | None = None, *, runner: Runner | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Deploy the Countersign walking skeleton. Dry run unless --live; --render-only prints definitions."
    )
    parser.add_argument("--project", help="id of the Assignment 4 project (never stored in a file)")
    parser.add_argument("--live", action="store_true", help="act; without it the commands are only printed")
    parser.add_argument("--record", type=Path, help="write the journal of a live run to this new JSON file")
    parser.add_argument("--render-only", action="store_true", help="print the definitions from the files alone")
    parser.add_argument("--out", type=Path, help="with --render-only: write the definitions to this new file")
    parser.add_argument("--no-model-keys", action="store_true", help="deploy desk without the model key secrets")
    parser.add_argument(
        "--case-wiring", choices=commands.CASE_WIRINGS, default="agent", help="desk's case wiring (agent only)"
    )
    parser.add_argument("--world", choices=names.WORLD_CHOICES, default=names.WORLD, help="the world to load")
    parser.add_argument(
        "--recreate-database",
        action="store_true",
        help="drop and rebuild the deployed database in this run's migration (the owner's decision only)",
    )
    args = parser.parse_args(argv)
    model_keys = not args.no_model_keys
    if args.render_only:
        if args.live or args.record is not None:
            parser.error("--render-only takes neither --live nor --record")
        if args.project is not None:
            try:
                names.check_project_id(args.project)
            except ValueError as error:
                parser.error(str(error))
        return render_main(args.project, args.out, model_keys)
    if args.project is None:
        parser.error("--project is required unless --render-only is given")
    if args.out is not None:
        parser.error("--out belongs to --render-only")
    # The commit is read from Git only for a real run; an injected runner (a test) deploys without one.
    commit, commit_note = (
        build_context.source_commit(build_context.ASSIGNMENT_DIR) if runner is None else ("", "not read")
    )
    if args.world != names.WORLD and runner is None:
        problem = build_context.world_problem(build_context.ASSIGNMENT_DIR, args.world)
        if problem is not None:
            parser.error(problem)
    try:
        steps = build_plan(
            args.project,
            model_keys=model_keys,
            case_wiring=args.case_wiring,
            commit=commit,
            recreate_database=args.recreate_database,
            world=args.world,
        )
    except ValueError as error:
        parser.error(str(error))
    if args.record is not None and args.record.exists():
        parser.error("the record file exists; give a new path")
    active = runner or SubprocessRunner(cwd=build_context.ASSIGNMENT_DIR)
    ctx = Context(runner=active, out=sys.stdout, live=args.live)
    ctx.say(f"# source commit shown by the services: {commit or 'none'} ({commit_note})")
    if not args.live:
        reading = shown(commands.project_number(args.project))
        ctx.say(f"# read first (the project number, which the record redacts): {reading}")
        return execute(steps, ctx, notes=dry_run_notes(args.project))
    started = utc_now()
    number: str | None = None
    status = 1
    stopped_by: str | None = None
    try:
        number = read_project_number(ctx, args.project)
        status = execute(steps, ctx)
    except StepError as failure:  # the project number could not be read: nothing was created
        stopped_by = str(failure)
        ctx.say(f"stopped before the first step: {stopped_by}")
    except BaseException as unexpected:  # recorded below, then raised again
        stopped_by = stop_reason(unexpected, project_redactor(args.project, number))
        raise
    finally:
        if args.record is not None:
            urls = {key.removeprefix("url:"): value for key, value in ctx.values.items() if key.startswith("url:")}
            redactor = project_redactor(args.project, number, urls)
            record = deploy_record(ctx, status, started, stopped_by, (commit, commit_note), args.world)
            if not write_journal(args.record, record, redactor):
                status = 1
    return status


if __name__ == "__main__":
    sys.exit(main())
