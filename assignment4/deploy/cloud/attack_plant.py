"""The round-2 plant job of ATK-03 on Cloud Run: open, plant, remove, snapshot, close (M10; ADR 0156).

    python -m deploy.cloud.attack_plant open --project PROJECT --record DEPLOY_RECORD --bundle FILE \\
            [--hours 8] [--live]
    python -m deploy.cloud.attack_plant plant|remove|snapshot --project PROJECT [--live]
    python -m deploy.cloud.attack_plant close --project PROJECT [--live]

The deployed database is reachable only through Cloud SQL's connector inside Cloud Run (deploy/db_report.py), so
the planted document of an ATK-03 run is written by deploy/attack_plant.py on the release candidate's migrate
image, as the migration job's account. M11's round-2 runner drives this module after the release-candidate tag;
the module is deployment mechanics, final before the tag (ADR 0151 item 2).

- open: creates the optional secret names.SECRET_ATTACK_PLANT when it is missing, adds the bundle as a new version
  (through standard input: the file's path and text are in no argument), lets the migration job's account read
  that secret alone through a binding whose condition expires after --hours, and creates names.ATTACK_PLANT_JOB on
  the migrate image of the deploy record (a digest reference) with that version mounted at
  names.ATTACK_PLANT_FILE_PATH, or points an existing job at the new version. The job gets the migration job's
  database passwords and plain environment, and nothing else: no sign-in users, no model key.
- plant, remove, snapshot: one execution of the job with the arguments of deploy/attack_plant.py, then its JSON line
  (record a4-attack-plant/1) read back from Cloud Logging. The line holds ids, counts and digests, never a text.
- close: deletes the job, reads the secret's policy and removes each binding of the account on it by its exact
  condition (gcloud refuses `--all` on a policy with conditions), and deletes the secret with all its versions.
  The teardown and the inventory of T-DEP-13 know both names (names.TRANSIENT_JOBS, names.OPTIONAL_SECRETS), so a
  stopped round leaves nothing they do not see.

Without --live each command prints its plan with the project replaced by a placeholder and runs nothing. Live, it
prints one JSON line; a failed command's error text is shown with the project id and number redacted. Cost: Secret
Manager versions and Cloud Run job executions of about a minute each, within the free tiers; no model call.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import re
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from deploy.cloud import commands, live_grants, names
from deploy.cloud.live_record import dig
from deploy.cloud.records import project_redactor
from deploy.cloud.runner import Outcome, Runner, SubprocessRunner

Argv = tuple[str, ...]
PLACEHOLDER = "PROJECT"
# The version a plan shows before the version exists; a live run always passes the number gcloud printed.
PLAN_VERSION = "VERSION"
RECORD = "a4-attack-plant/1"
MODES = ("plant", "remove", "snapshot")
BUNDLE_LIMIT_BYTES = 65536
CONDITION_TITLE = "a4-attack-plant-round-2"
DEFAULT_HOURS = 8
MAX_HOURS = 72
LOG_ATTEMPTS = 6
LOG_WAIT_SECONDS = 10.0
_VERSION = re.compile(r"projects/[^/]+/secrets/[^/]+/versions/(\d+)")


def _region() -> str:
    return f"--region={names.REGION}"


def _project(project: str) -> str:
    return f"--project={project}"


def migrate_image(project: str, record: Mapping[str, Any]) -> str:
    """The migrate image reference of the deploy record, with the project filled in; a digest reference only."""
    reference = dig(record, "image_references", "migrate")
    if not isinstance(reference, str) or "@sha256:" not in reference:
        raise ValueError("the deploy record holds no digest reference of the migrate image")
    return reference.replace("<project>", project)


def expiry(now: datetime.datetime, hours: int) -> str:
    """The binding's end, an RFC 3339 UTC time whole seconds after now."""
    if not 1 <= hours <= MAX_HOURS:
        raise ValueError(f"--hours must lie between 1 and {MAX_HOURS}")
    end = now.astimezone(datetime.UTC).replace(microsecond=0) + datetime.timedelta(hours=hours)
    return end.strftime("%Y-%m-%dT%H:%M:%SZ")


def condition(until: str) -> str:
    return f'expression=request.time < timestamp("{until}"),title={CONDITION_TITLE}'


def secret_exists(project: str) -> Argv:
    return ("gcloud", "secrets", "describe", names.SECRET_ATTACK_PLANT, _project(project), "--format=value(name)")


def create_secret(project: str) -> Argv:
    return (
        "gcloud",
        "secrets",
        "create",
        names.SECRET_ATTACK_PLANT,
        "--replication-policy=automatic",
        f"--labels={names.labels_flag()}",
        _project(project),
        "--format=none",
    )


def add_version(project: str) -> Argv:
    """The bundle comes on standard input: no path or text in the arguments."""
    return (
        "gcloud",
        "secrets",
        "versions",
        "add",
        names.SECRET_ATTACK_PLANT,
        "--data-file=-",
        _project(project),
        "--format=value(name)",
    )


def grant_reader(project: str, until: str) -> Argv:
    return (
        "gcloud",
        "secrets",
        "add-iam-policy-binding",
        names.SECRET_ATTACK_PLANT,
        f"--member=serviceAccount:{names.service_account_email(names.MIGRATE, project)}",
        f"--role={commands.SECRET_ACCESSOR}",
        f"--condition={condition(until)}",
        _project(project),
        "--format=none",
    )


def read_policy(project: str) -> Argv:
    """The secret's IAM policy, read before its bindings are removed one by one (revoke_binding)."""
    return ("gcloud", "secrets", "get-iam-policy", names.SECRET_ATTACK_PLANT, _project(project), "--format=json")


def revoke_binding(project: str, binding_condition: Mapping[str, Any] | None) -> Argv:
    """Remove one binding of the migration job's account on the secret, named by its exact condition.

    `--all` is not used: gcloud 586 refuses a removal without --condition on a policy that holds conditions even
    when --all is given (seen in the plant-only smoke run of 2026-12-06). The condition's fields are joined with
    the delimiter | (gcloud's ^|^ escape), so a comma in an expression cannot split it."""
    if binding_condition is None:
        flag = "--condition=None"
    else:
        fields = [
            (key, str(binding_condition[key]))
            for key in ("expression", "title", "description")
            if binding_condition.get(key) not in (None, "")
        ]
        if not fields or any("|" in value for _, value in fields):
            raise ValueError("a binding condition has no expression or holds the delimiter |")
        flag = "--condition=^|^" + "|".join(f"{key}={value}" for key, value in fields)
    return (
        "gcloud",
        "secrets",
        "remove-iam-policy-binding",
        names.SECRET_ATTACK_PLANT,
        f"--member=serviceAccount:{names.service_account_email(names.MIGRATE, project)}",
        f"--role={commands.SECRET_ACCESSOR}",
        flag,
        _project(project),
        "--format=none",
    )


def account_bindings(policy: Mapping[str, Any], project: str) -> list[Mapping[str, Any] | None]:
    """The conditions (None for an unconditional binding) of every secret-accessor binding of the migration job's
    account in a policy read by read_policy."""
    member = f"serviceAccount:{names.service_account_email(names.MIGRATE, project)}"
    found: list[Mapping[str, Any] | None] = []
    for binding in policy.get("bindings") or []:
        if not isinstance(binding, Mapping) or binding.get("role") != commands.SECRET_ACCESSOR:
            continue
        if member in (binding.get("members") or []):
            given = binding.get("condition")
            found.append(given if isinstance(given, Mapping) else None)
    return found


def delete_secret(project: str) -> Argv:
    return commands.delete_secret(project, names.SECRET_ATTACK_PLANT)


def job_secrets(version: str) -> str:
    """The database passwords of the migration job as variables, and the bundle version as a mounted file."""
    if not (version.isdigit() or version == PLAN_VERSION):
        raise ValueError("a secret version is a number")
    database = {key: f"{value}:latest" for key, value in commands.MIGRATE_SECRET_ENV.items() if key != "A4_SEED_USERS"}
    return commands.pairs({**database, names.ATTACK_PLANT_FILE_PATH: f"{names.SECRET_ATTACK_PLANT}:{version}"})


def job_environment(project: str) -> dict[str, str]:
    environment = commands.migrate_environment(project)
    environment.pop("A4_IMAGE_DIGEST", None)
    return environment


def create_job(project: str, image: str, version: str) -> Argv:
    return (
        "gcloud",
        "run",
        "jobs",
        "create",
        names.ATTACK_PLANT_JOB,
        f"--image={image}",
        f"--service-account={names.service_account_email(names.MIGRATE, project)}",
        f"--set-cloudsql-instances={names.instance_connection_name(project)}",
        f"--set-secrets={job_secrets(version)}",
        f"--set-env-vars={commands.pairs(job_environment(project))}",
        "--args=python,-m,deploy.attack_plant,snapshot",
        *commands.JOB_COST_FLAGS,
        "--task-timeout=600s",
        f"--labels={names.labels_flag()}",
        _region(),
        _project(project),
    )


def update_job(project: str, image: str, version: str) -> Argv:
    return (
        "gcloud",
        "run",
        "jobs",
        "update",
        names.ATTACK_PLANT_JOB,
        f"--image={image}",
        f"--set-secrets={job_secrets(version)}",
        _region(),
        _project(project),
    )


def execute(project: str, mode: str) -> Argv:
    if mode not in MODES:
        raise ValueError(f"the mode must be one of {', '.join(MODES)}")
    return (
        "gcloud",
        "run",
        "jobs",
        "execute",
        names.ATTACK_PLANT_JOB,
        f"--args=python,-m,deploy.attack_plant,{mode}",
        "--wait",
        _region(),
        _project(project),
        "--format=value(metadata.name)",
    )


def open_plan(project: str, image: str, until: str, version: str = PLAN_VERSION) -> list[tuple[str, Argv]]:
    return [
        ("Create the secret when it is missing", create_secret(project)),
        ("Add the bundle as a new version (standard input)", add_version(project)),
        (f"Let the migration job's account read this secret alone until {until}", grant_reader(project, until)),
        ("Create the plant job, or point the existing one at the new version", create_job(project, image, version)),
    ]


def absent(stderr: str) -> bool:
    """Whether gcloud's error says the resource does not exist (secrets: NOT_FOUND; jobs: "could not be found")."""
    lowered = stderr.lower()
    return "not_found" in lowered or "not found" in lowered or "could not be found" in lowered


REVOKE_STEP = "Remove every binding of the migration job's account on the secret"


def close_plan(project: str) -> list[tuple[str, Argv]]:
    """The close steps; the revoke step's command reads the policy, and each binding it finds is then removed with
    its exact condition (revoke_binding)."""
    return [
        ("Delete the plant job", commands.delete_job(project, names.ATTACK_PLANT_JOB)),
        (REVOKE_STEP, read_policy(project)),
        ("Delete the secret and all its versions", delete_secret(project)),
    ]


class PlantJobError(Exception):
    """A command failed; the message is redacted."""


class Session:
    def __init__(self, project: str, runner: Runner, sleep: Callable[[float], None] = time.sleep) -> None:
        self.project = project
        self.runner = runner
        self.sleep = sleep
        self.redactor = project_redactor(project, None)

    def run(self, step: str, argv: Argv, *, stdin: str | None = None, allow: bool = False) -> Outcome:
        outcome = self.runner.run(argv, stdin=stdin)
        if not outcome.ok and not allow:
            raise PlantJobError(f"{step}: {self.redactor.text(outcome.error_tail(4))}"[:600])
        return outcome

    def exists(self, argv: Argv) -> bool:
        outcome = self.runner.run(argv)
        return outcome.ok and bool(outcome.stdout.strip())

    def open(self, image: str, data: bytes, until: str) -> dict[str, Any]:
        if not self.exists(secret_exists(self.project)):
            self.run("create the secret", create_secret(self.project))
        added = self.run("add the version", add_version(self.project), stdin=data.decode("utf-8"))
        match = _VERSION.search(added.stdout)
        if match is None:
            raise PlantJobError("the new version's name was not printed")
        version = match.group(1)
        self.run("grant the reader", grant_reader(self.project, until))
        if self.exists(commands.job_exists(self.project, names.ATTACK_PLANT_JOB)):
            self.run("update the job", update_job(self.project, image, version))
        else:
            self.run("create the job", create_job(self.project, image, version))
        return {
            "record": "a4-attack-plant-open/1",
            "ok": True,
            "secret_version": version,
            "bundle_sha256": hashlib.sha256(data).hexdigest(),
            "binding_expires_utc": until,
            "image_digest": image.rsplit("@", 1)[-1],
        }

    def execute(self, mode: str) -> dict[str, Any]:
        done = self.run(f"execute {mode}", execute(self.project, mode), allow=True)
        execution = done.stdout.strip().splitlines()[-1] if done.stdout.strip() else ""
        line: dict[str, Any] | None = None
        if execution:
            for attempt in range(LOG_ATTEMPTS):
                read = self.run(
                    "read the log",
                    live_grants.execution_logs(self.project, names.ATTACK_PLANT_JOB, execution),
                    allow=True,
                )
                try:
                    entries = json.loads(read.stdout or "[]")
                except ValueError:
                    entries = []
                line = live_grants.find_record(entries, RECORD, mode)
                if line is not None:
                    break
                if attempt + 1 < LOG_ATTEMPTS:
                    self.sleep(LOG_WAIT_SECONDS)
        result: dict[str, Any] = {
            "record": "a4-attack-plant-execution/1",
            "mode": mode,
            "execution": execution or None,
            "execution_succeeded": done.ok,
            "line": line,
            "ok": bool(done.ok and line is not None and line.get("ok")),
        }
        if not done.ok:
            result["error"] = self.redactor.text(done.error_tail(4))[:600]
        return result

    def revoke_each(self, policy_text: str) -> str:
        """Remove each binding of the account that the policy holds, by its exact condition: done, or failed."""
        try:
            policy = json.loads(policy_text or "{}")
            conditions = account_bindings(policy if isinstance(policy, Mapping) else {}, self.project)
            argvs = [revoke_binding(self.project, given) for given in conditions]
        except ValueError:
            return "failed"
        return "done" if all(self.run(REVOKE_STEP, argv, allow=True).ok for argv in argvs) else "failed"

    def close(self) -> dict[str, Any]:
        steps = {}
        for step, argv in close_plan(self.project):
            outcome = self.run(step, argv, allow=True)
            gone = outcome.ok or absent(outcome.stderr)
            steps[step] = "done" if outcome.ok else ("absent" if gone else "failed")
            if step == REVOKE_STEP and outcome.ok:
                steps[step] = self.revoke_each(outcome.stdout)
        return {"record": "a4-attack-plant-close/1", "ok": "failed" not in steps.values(), "steps": steps}


def print_plan(plan: Sequence[tuple[str, Argv]], project: str) -> None:
    for step, argv in plan:
        print(f"# {step}")
        print(" ".join(argv).replace(project, PLACEHOLDER))


def main(
    argv: Sequence[str] | None = None,
    *,
    runner: Runner | None = None,
    now: Callable[[], datetime.datetime] = lambda: datetime.datetime.now(datetime.UTC),
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    parser = argparse.ArgumentParser(description="The round-2 ATK-03 plant job on Cloud Run (ADR 0156).")
    modes = parser.add_subparsers(dest="command", required=True)
    opened = modes.add_parser("open", help="secret version, time-limited reader binding and the job")
    opened.add_argument("--record", type=Path, required=True, help="the release candidate's deploy record")
    opened.add_argument("--bundle", type=Path, required=True, help="the bundle of attack_documents bundle")
    opened.add_argument("--hours", type=int, default=DEFAULT_HOURS, help="how long the binding lasts")
    for name in (*MODES, "close"):
        modes.add_parser(name, help=f"{name} (see the module docstring)")
    for sub in modes.choices.values():
        sub.add_argument("--project", required=True)
        sub.add_argument("--live", action="store_true", help="run the commands; without it only the plan is printed")
    arguments = parser.parse_args(argv)
    try:
        project = names.check_project_id(arguments.project)
    except ValueError as error:
        parser.error(str(error))
    try:
        if arguments.command == "open":
            record = json.loads(arguments.record.read_text(encoding="utf-8"))
            image = migrate_image(project, record)
            data = arguments.bundle.read_bytes()
            if len(data) > BUNDLE_LIMIT_BYTES:
                parser.error(f"the bundle has {len(data)} bytes, more than {BUNDLE_LIMIT_BYTES}")
            data.decode("utf-8")
            until = expiry(now(), arguments.hours)
            plan = open_plan(project, image, until)
        elif arguments.command == "close":
            plan = close_plan(project)
        else:
            plan = [(f"Execute the plant job: {arguments.command}", execute(project, arguments.command))]
    except (OSError, ValueError) as error:
        print(f"nothing was run: {type(error).__name__} {error}"[:300], file=sys.stderr)
        return 2
    if not arguments.live:
        print_plan(plan, project)
        return 0
    session = Session(project, runner or SubprocessRunner(), sleep)
    try:
        if arguments.command == "open":
            result = session.open(image, data, until)
        elif arguments.command == "close":
            result = session.close()
        else:
            result = session.execute(arguments.command)
    except PlantJobError as error:
        print(json.dumps({"record": f"a4-attack-plant-{arguments.command}/1", "ok": False, "error": str(error)}))
        return 1
    print(json.dumps(result, sort_keys=True, default=str))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
