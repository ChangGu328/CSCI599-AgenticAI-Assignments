"""Removes every resource the deploy creates or causes, then lists what is left of each type.

Dry run is the default and prints every command; --live acts. The alert policies and uptime checks
of deploy/monitoring/ go first (seconds, and so that taking the services down raises no alert; when
the Monitoring API is not enabled there are none), then the Cloud SQL instance, the only resource
with a noticeable cost, then the scheduler jobs (so nothing calls the services
any more), the migration job, the services, the secrets, the project-level bindings, the service
accounts, the repository and both Cloud Build buckets: the staging bucket <project>_cloudbuild and
the regional logs bucket <project number>-us-central1-cloudbuild-logs, whose name is built from the
project number that the teardown reads first. Every deletion is tried even after another failed;
each is skipped only when gcloud answers its check that the resource does not exist. After a live
run the survey lists each resource type (buckets of any name) and the script exits with status 1
when a deletion failed, anything is left or a listing failed. With --record it writes the journal
and the survey whatever happens, redacted. The enabled APIs stay enabled: they cost nothing.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from deploy import build_context

from . import commands, leftovers, monitoring, names
from .records import project_redactor
from .runner import Runner, SubprocessRunner, shown
from .steps import (
    Context,
    Delete,
    Step,
    StepError,
    execute,
    journal_record,
    read_project_number,
    stop_reason,
    write_journal,
)


def prefixed_bindings(policy: Mapping[str, Any]) -> list[tuple[str, str]]:
    """The (member, role) pairs of the project policy whose member is a csci599-a4 service account."""
    pairs = []
    for binding in policy.get("bindings", []):
        if not isinstance(binding, Mapping) or binding.get("condition"):
            continue  # the deploy grants no conditional binding; the survey still reports one
        for member in binding.get("members", []):
            if str(member).startswith(f"serviceAccount:{names.PREFIX}-"):
                pairs.append((str(member), str(binding.get("role", ""))))
    return pairs


@dataclass(frozen=True)
class RevokeProjectBindings:
    """Removes the project-level bindings of the csci599-a4 service accounts; every one is tried."""

    title: str
    project: str

    def show(self, ctx: Context) -> None:
        ctx.say(f"# {self.title}")
        ctx.say(f"#   reads the policy: {shown(commands.project_policy(self.project))}")
        ctx.say("#   then, for each binding whose member is a csci599-a4 service account:")
        ctx.say(shown(commands.revoke_project_role(self.project, "<member>", "<role>")))

    def apply(self, ctx: Context) -> None:
        outcome = ctx.runner.run(commands.project_policy(self.project))
        if not outcome.ok:
            raise StepError(f"{self.title}: the policy could not be read (exit status {outcome.returncode})")
        try:
            policy = json.loads(outcome.stdout)
        except ValueError as error:
            raise StepError(f"{self.title}: the policy is not JSON") from error
        pairs = prefixed_bindings(policy if isinstance(policy, Mapping) else {})
        ctx.say(f"run: {self.title} ({len(pairs)} found)")
        failed = []
        for member, role in pairs:
            argv = commands.revoke_project_role(self.project, member, role)
            removed = ctx.runner.run(argv)
            ctx.note(self.title, "removed" if removed.ok else f"failed with exit status {removed.returncode}", argv)
            if not removed.ok:
                failed.append(f"{role} {member}: exit status {removed.returncode}\n{removed.error_tail()}")
        if not pairs:
            ctx.note(self.title, "none found")
        if failed:
            raise StepError(f"{self.title}: {len(failed)} of {len(pairs)} removals failed\n" + "\n".join(failed))


@dataclass(frozen=True)
class DeleteMonitoring:
    """Deletes the alert policies, then the uptime checks, of the deployment; every deletion is tried."""

    title: str
    project: str

    def show(self, ctx: Context) -> None:
        ctx.say(f"# {self.title}")
        for kind, listing, delete, _key in monitoring.DELETION_ORDER:
            ctx.say(f"#   reads each {kind}: {shown(listing(self.project))}")
            ctx.say(
                f"#   then, for each {kind} named {names.PREFIX}-* or labelled {names.LABEL_KEY}={names.LABEL_VALUE}:"
            )
            ctx.say(shown(delete(self.project, f"<{kind.replace(' ', '-')}-id>")))

    def apply(self, ctx: Context) -> None:
        failed = []
        for kind, listing, delete, _key in monitoring.DELETION_ORDER:
            found, error, disabled = monitoring.read_listing(ctx.runner, listing(self.project))
            if disabled:
                ctx.note(self.title, f"no {kind}: the Monitoring API is not enabled")
                continue
            if error is not None:
                failed.append(f"{kind}: {error}")
                continue
            targets = [monitoring.last_segment(item.get("name")) for item in found if monitoring.ours(item)]
            ctx.say(f"run: {self.title}: {kind} ({len(targets)} found)")
            for target in targets:
                argv = delete(self.project, target)
                removed = ctx.runner.run(argv)
                ctx.note(self.title, "deleted" if removed.ok else f"failed with exit status {removed.returncode}", argv)
                if not removed.ok:
                    failed.append(f"{kind} {target}: exit status {removed.returncode}\n{removed.error_tail()}")
            if not targets:
                ctx.note(self.title, f"no {kind} found")
        if failed:
            raise StepError(f"{self.title}: {len(failed)} failed\n" + "\n".join(failed))


def build_plan(project: str) -> list[Step]:
    """The ordered steps of the teardown. Raises ValueError for a malformed project id."""
    p = names.check_project_id(project)
    steps: list[Step] = [
        DeleteMonitoring("Delete the alert policies and uptime checks of deploy/monitoring/ first", p),
        Delete(
            "Delete the Cloud SQL instance first, the only resource with a noticeable cost (no final backup)",
            commands.delete_sql_instance(p),
            present=commands.sql_instance_exists(p),
        ),
    ]
    steps += [
        Delete(
            f"Delete the Cloud Scheduler job {job}",
            commands.delete_scheduler_job(p, job),
            present=commands.scheduler_job_exists(p, job),
        )
        for job in names.SCHEDULER_JOBS
    ]
    steps += [
        Delete(f"Delete the job {job}", commands.delete_job(p, job), present=commands.job_exists(p, job))
        for job in (*names.JOBS, *names.TRANSIENT_JOBS)
    ]
    steps += [
        Delete(
            f"Delete the service {service}",
            commands.delete_service(p, service),
            present=commands.service_exists(p, service),
        )
        for service in names.SERVICES
    ]
    steps += [
        Delete(
            f"Delete the secret {secret}", commands.delete_secret(p, secret), present=commands.secret_exists(p, secret)
        )
        for secret in (*names.ALL_SECRETS, *names.OPTIONAL_SECRETS)
    ]
    steps.append(RevokeProjectBindings("Remove the project-level bindings of the csci599-a4 service accounts", p))
    steps += [
        Delete(
            f"Delete the service account {account}",
            commands.delete_service_account(p, account),
            present=commands.service_account_exists(p, account),
        )
        for account in names.SERVICE_ACCOUNTS
    ]
    staging, logs = names.build_buckets(p)
    steps += [
        Delete(
            "Delete the Artifact Registry repository with its images",
            commands.delete_repository(p),
            present=commands.repository_exists(p),
        ),
        Delete(
            f"Delete the Cloud Build staging bucket gs://{staging} (gcloud builds submit created it)",
            commands.delete_bucket(p, staging),
            present=commands.bucket_exists(p, staging),
        ),
        Delete(
            f"Delete the regional Cloud Build logs bucket gs://{logs} (a regional build created it)",
            commands.delete_bucket(p, logs),
            present=commands.bucket_exists(p, logs),
        ),
    ]
    return steps


def main(argv: Sequence[str] | None = None, *, runner: Runner | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Remove the Countersign walking skeleton, then list what is left. Dry run unless --live."
    )
    parser.add_argument("--project", required=True, help="id of the Assignment 4 project (never stored in a file)")
    parser.add_argument("--live", action="store_true", help="act; without it the commands are only printed")
    parser.add_argument("--record", type=Path, help="write the journal and the leftover report to this new JSON file")
    args = parser.parse_args(argv)
    try:
        steps = build_plan(args.project)
    except ValueError as error:
        parser.error(str(error))
    if args.record is not None and args.record.exists():
        parser.error("the record file exists; give a new path")
    active = runner or SubprocessRunner(cwd=build_context.ASSIGNMENT_DIR)
    ctx = Context(runner=active, out=sys.stdout, live=args.live)
    if not args.live:
        reading = shown(commands.project_number(args.project))
        ctx.say(f"# read first (the project number, which names the logs bucket): {reading}")
        status = execute(steps, ctx)
        ctx.say("# then the listings below run; the survey names what is left by prefix and label, and every bucket:")
        for listing in leftovers.listings(args.project):
            ctx.say(shown(listing.argv))
        return status
    number: str | None = None
    status = 1
    stopped_by: str | None = None
    report: dict[str, Any] | None = None
    try:
        try:
            number = read_project_number(ctx, args.project)
        except StepError as failure:  # the deletions matter more; the logs bucket step then fails
            ctx.say(f"warning: {failure}; the record redacts every long run of digits instead")
        status = execute(steps, ctx, keep_going=True)
        report = leftovers.survey(args.project, active)
        for line in leftovers.describe(report):
            ctx.say(line)
        if not report["nothing_left"]:
            status = 1
    except BaseException as unexpected:  # recorded below, then raised again
        stopped_by = stop_reason(unexpected, project_redactor(args.project, number))
        raise
    finally:
        if args.record is not None:
            record: dict[str, object] = {**journal_record("teardown", ctx, status, stopped_by), "leftovers": report}
            if report is None:
                record["complete"] = False
            if not write_journal(args.record, record, project_redactor(args.project, number)):
                status = 1
    return status


if __name__ == "__main__":
    sys.exit(main())
