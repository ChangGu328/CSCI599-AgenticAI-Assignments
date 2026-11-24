"""Removes every resource the deploy creates, then lists what is left of each resource type.

Dry run is the default and prints every command; --live acts. The Cloud SQL instance, the only
resource with a noticeable cost, is deleted first. Every deletion is tried even after another one
failed. Each is skipped only when gcloud answers its check that the resource does not exist, so the
teardown can be run again; a check that did not run (gcloud missing, for example) is a failure of
its own. Every failure is reported at the end. After a live run the script lists each resource type
by name prefix and by label and exits with status 1 when a deletion failed, anything is left or a
listing failed. With --record it writes the journal and the leftover report whatever happens, with
the project number redacted (read first; when it cannot be read, the teardown still runs and every
long run of digits is redacted instead). The enabled APIs stay enabled: they cost nothing and the
project is the one of Assignment 4.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import commands, leftovers, names
from .evidence import project_redactor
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


def spike_bindings(policy: Mapping[str, Any]) -> list[tuple[str, str]]:
    """The (member, role) pairs of the project policy whose member is a spike service account."""
    pairs = []
    for binding in policy.get("bindings", []):
        if not isinstance(binding, Mapping) or binding.get("condition"):
            continue  # the deploy grants no conditional binding; the listing still reports one
        for member in binding.get("members", []):
            if names.PREFIX in str(member):
                pairs.append((str(member), str(binding.get("role", ""))))
    return pairs


@dataclass(frozen=True)
class RevokeProjectBindings:
    """Removes the project-level bindings that the deploy granted to the spike service accounts.
    Every binding found is tried; the step fails at the end when any removal failed."""

    title: str
    project: str

    def show(self, ctx: Context) -> None:
        ctx.say(f"# {self.title}")
        ctx.say(f"#   reads the policy: {shown(commands.project_policy(self.project))}")
        ctx.say("#   then, for each binding whose member is a spike service account:")
        ctx.say(shown(commands.revoke_project_role(self.project, "<member>", "<role>")))

    def apply(self, ctx: Context) -> None:
        outcome = ctx.runner.run(commands.project_policy(self.project))
        if not outcome.ok:
            raise StepError(f"{self.title}: the policy could not be read (exit status {outcome.returncode})")
        try:
            policy = json.loads(outcome.stdout)
        except ValueError as error:
            raise StepError(f"{self.title}: the policy is not JSON") from error
        pairs = spike_bindings(policy if isinstance(policy, Mapping) else {})
        ctx.say(f"run: {self.title} ({len(pairs)} found)")
        failed = []
        for member, role in pairs:
            argv = commands.revoke_project_role(self.project, member, role)
            removed = ctx.runner.run(argv)
            if removed.ok:
                ctx.note(self.title, "removed", argv)
            else:
                ctx.note(self.title, f"failed with exit status {removed.returncode}", argv)
                failed.append(f"{role} {member}: exit status {removed.returncode}\n{removed.error_tail()}")
        if not pairs:
            ctx.note(self.title, "none found")
        if failed:
            raise StepError(f"{self.title}: {len(failed)} of {len(pairs)} removals failed\n" + "\n".join(failed))


def build_plan(project: str) -> list[Step]:
    """The ordered steps of the teardown. Raises ValueError for a malformed project id."""
    p = names.check_project_id(project)
    steps: list[Step] = [
        Delete(
            "Delete the Cloud SQL instance first, the only resource with a noticeable cost "
            "(no final backup: the deploy disabled it)",
            commands.delete_sql_instance(p),
            present=commands.sql_instance_exists(p),
        )
    ]
    steps += [
        Delete(f"Delete the job {job}", commands.delete_job(p, job), present=commands.job_exists(p, job))
        for job in names.JOBS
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
        for secret in names.SECRET_BY_ROLE.values()
    ]
    steps.append(RevokeProjectBindings("Remove the project-level bindings of the spike service accounts", p))
    steps += [
        Delete(
            f"Delete the service account {account}",
            commands.delete_service_account(p, account),
            present=commands.service_account_exists(p, account),
        )
        for account in names.SERVICE_ACCOUNTS
    ]
    steps += [
        Delete(
            "Delete the Artifact Registry repository with its images",
            commands.delete_repository(p),
            present=commands.repository_exists(p),
        ),
        Delete(
            "Delete the bucket in which Cloud Build staged the source (gcloud builds submit created it)",
            commands.delete_build_bucket(p),
            present=commands.build_bucket_exists(p),
        ),
    ]
    return steps


def main(argv: Sequence[str] | None = None, *, runner: Runner | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Remove the throwaway resources of spikes A-4, A-1 and A-8, then list what is left. "
        "Dry run unless --live."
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
    active = runner or SubprocessRunner()
    ctx = Context(runner=active, out=sys.stdout, live=args.live)
    if not args.live:
        status = execute(steps, ctx)
        ctx.say("# then the listings below run, and the report names what is left by prefix and by label:")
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
        except StepError as failure:  # the deletions matter more than the redaction by literal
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
