"""Names, labels and identifiers of the Assignment 4 cloud resources of the walking skeleton.

Every resource is named with PREFIX and carries LABELS where its type takes labels (AGENTS.md, Cost
rule). Service accounts and Cloud Scheduler jobs take no labels. The two Cloud Build buckets are
created by `gcloud builds submit`, not by a command of the deploy, and take neither the name nor the
label: the deploy names them in its plan and the teardown deletes them (the M1 deviation that the
owner accepted on 2026-11-24). The project id and number never appear in a file: they come from the
command line or from gcloud at run time and are passed to the functions below.
"""

from __future__ import annotations

import re

PREFIX = "csci599-a4"
REGION = "us-central1"
LABEL_KEY = "app"
LABEL_VALUE = "csci599-a4"
LABELS: dict[str, str] = {LABEL_KEY: LABEL_VALUE}

SQL_INSTANCE = f"{PREFIX}-sql"
DATABASE = "countersign"
REPOSITORY = PREFIX

# Cloud Run services and the images they run. The counterparty service joins in M7.
DESK = f"{PREFIX}-desk"
GATE = f"{PREFIX}-gate"
SERVICES = (DESK, GATE)
IMAGE_OF_SERVICE: dict[str, str] = {DESK: "desk", GATE: "gate"}

# The one-off migration job (a Cloud Run job) and its image.
MIGRATE = f"{PREFIX}-migrate"
JOBS = (MIGRATE,)
IMAGE_OF_JOB: dict[str, str] = {MIGRATE: "migrate"}
IMAGES = ("desk", "gate", "migrate")

# Service accounts: one per service, the scheduler's and the migration job's.
SCHED = f"{PREFIX}-sched"
SERVICE_ACCOUNTS = (DESK, GATE, SCHED, MIGRATE)

# Cloud Scheduler jobs, one per tick endpoint (plan Section 5), each with an OIDC token of SCHED.
TICK_DESK = f"{PREFIX}-tick-desk"
TICK_GATE = f"{PREFIX}-tick-gate"
TICK_TARGET: dict[str, str] = {TICK_DESK: DESK, TICK_GATE: GATE}
SCHEDULER_JOBS = (TICK_DESK, TICK_GATE)
TICK_SCHEDULE = "*/5 * * * *"
TICK_TIME_ZONE = "Etc/UTC"

# Paths of the services (the health endpoint is never /healthz: Cloud Run's front end answers some
# paths that end in z itself, as the M1 spike found).
HEALTH_PATH = "/health"
TICK_PATH = "/internal/tick"
RESUME_PATH = "/internal/resume"

# Database roles (spike A-4 showed them on Cloud SQL). vendor_rw and eval_ro join in later milestones.
ROLE_MIGRATE = "migrate"
ROLE_DESK = "desk_rw"
ROLE_GATE = "gate_rw"

# Secret Manager secrets. The deploy generates the database passwords and the session secrets in
# memory; the two model key secrets are created empty and filled by the owner (never by a script).
SECRET_DB: dict[str, str] = {
    ROLE_MIGRATE: f"{PREFIX}-db-migrate",
    ROLE_DESK: f"{PREFIX}-db-desk-rw",
    ROLE_GATE: f"{PREFIX}-db-gate-rw",
}
SECRET_SESSION: dict[str, str] = {DESK: f"{PREFIX}-session-desk", GATE: f"{PREFIX}-session-gate"}
SECRET_ANTHROPIC = f"{PREFIX}-anthropic-key"
SECRET_GEMINI = f"{PREFIX}-gemini-key"
GENERATED_SECRETS = (*SECRET_DB.values(), *SECRET_SESSION.values())
OWNER_SECRETS = (SECRET_ANTHROPIC, SECRET_GEMINI)
ALL_SECRETS = (*GENERATED_SECRETS, *OWNER_SECRETS)

# The Cloud Build buckets. The staging bucket holds the uploaded source; the regional logs bucket,
# created by a regional build, holds the build logs. The logs bucket's name starts with the project
# number, which is read from gcloud at run time; dry runs show this placeholder for it.
PROJECT_NUMBER_PLACEHOLDER = "{project-number}"

_PROJECT_ID = re.compile(r"[a-z][a-z0-9-]{4,28}[a-z0-9]")


def check_project_id(project: str) -> str:
    """Returns the project id unchanged, or raises ValueError when it cannot be one."""
    if not _PROJECT_ID.fullmatch(project):
        raise ValueError(
            "a project id has 6 to 30 characters (lowercase letters, digits and hyphens), "
            "starts with a letter and does not end with a hyphen"
        )
    return project


def labels_flag() -> str:
    """The labels in the KEY=VALUE form that gcloud --labels takes."""
    return ",".join(f"{key}={value}" for key, value in LABELS.items())


def service_account_email(account: str, project: str) -> str:
    return f"{account}@{project}.iam.gserviceaccount.com"


def instance_connection_name(project: str) -> str:
    return f"{project}:{REGION}:{SQL_INSTANCE}"


def socket_directory(project: str) -> str:
    return f"/cloudsql/{instance_connection_name(project)}"


def image_path(project: str, image: str) -> str:
    """The Artifact Registry path of an image, without tag or digest."""
    return f"{REGION}-docker.pkg.dev/{project}/{REPOSITORY}/{image}"


def staging_bucket(project: str) -> str:
    """The bucket in which `gcloud builds submit` stages the source; it creates it when absent."""
    return f"{project}_cloudbuild"


def logs_bucket(project_number: str = PROJECT_NUMBER_PLACEHOLDER) -> str:
    """The regional bucket in which a regional Cloud Build writes its logs; created when absent.

    The pattern is <project number>-<region>-cloudbuild-logs, as the M1 records show it with the
    number redacted (planning/evidence/m1-cloud-spikes-summary-20261121.json)."""
    return f"{project_number}-{REGION}-cloudbuild-logs"


def build_buckets(project: str, project_number: str = PROJECT_NUMBER_PLACEHOLDER) -> tuple[str, str]:
    return staging_bucket(project), logs_bucket(project_number)
