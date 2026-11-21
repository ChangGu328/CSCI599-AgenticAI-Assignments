"""Names, labels and identifiers of the throwaway resources the owner approved for M1.

Every resource is named with PREFIX and carries LABELS where its type takes labels. The project id
never appears in a file: it comes from the command line and is passed to the functions below.
"""

from __future__ import annotations

import re

PREFIX = "csci599-a4-spike"
REGION = "us-central1"
LABELS: dict[str, str] = {"app": "csci599-a4", "purpose": "m1-spike"}

SQL_INSTANCE = f"{PREFIX}-sql"
DESK = f"{PREFIX}-desk"
GATE = f"{PREFIX}-gate"
SCHED = f"{PREFIX}-sched"
MIGRATE = f"{PREFIX}-migrate"
REPOSITORY = PREFIX
IMAGE = "spike"
IMAGE_TAG = "m1"

SERVICES = (DESK, GATE)
JOBS = (MIGRATE, SCHED)
# The health endpoint of both services. Cloud Run's front end answers some URL paths itself and
# never passes them to a container: paths that start with /_ah/ and some paths that end in z (its
# known issues advise avoiding every path that ends in z). In the first live run of spike A-4
# (2026-11-21) the front end answered both cold-start samples and both health reads of /healthz
# with its own 404 page, so the endpoint is /health.
HEALTH_PATH = "/health"
# Each service runs as a service account of its own name; the jobs run as SCHED and MIGRATE.
SERVICE_ACCOUNTS = (DESK, GATE, SCHED, MIGRATE)

DATABASE = "spike"
# The A2A task store's table, in the vendor schema. It keeps the SDK's default name: for another
# name the SDK declares a second mapped class, which SQLAlchemy warns about and refuses to repeat.
TASK_TABLE = "tasks"
ROLE_MIGRATE = "migrate"
ROLE_DESK = "desk_rw"
ROLE_GATE = "gate_rw"

# One Secret Manager secret per database role, holding its password.
SECRET_BY_ROLE: dict[str, str] = {
    ROLE_MIGRATE: f"{PREFIX}-db-migrate",
    ROLE_DESK: f"{PREFIX}-db-desk-rw",
    ROLE_GATE: f"{PREFIX}-db-gate-rw",
}

# Linux limits a Unix socket path to 108 characters. The built-in Cloud SQL connection of Cloud
# Run serves /cloudsql/<connection name>/.s.PGSQL.5432.
SOCKET_PATH_LIMIT = 108
SOCKET_FILE = ".s.PGSQL.5432"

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
    """The labels in the KEY=VALUE,KEY=VALUE form that gcloud --labels takes."""
    return ",".join(f"{key}={value}" for key, value in LABELS.items())


def service_account_email(account: str, project: str) -> str:
    return f"{account}@{project}.iam.gserviceaccount.com"


def instance_connection_name(project: str) -> str:
    return f"{project}:{REGION}:{SQL_INSTANCE}"


def socket_directory(connection_name: str) -> str:
    return f"/cloudsql/{connection_name}"


def image_path(project: str) -> str:
    """The Artifact Registry path of the spike image, without tag or digest."""
    return f"{REGION}-docker.pkg.dev/{project}/{REPOSITORY}/{IMAGE}"


def build_bucket(project: str) -> str:
    """The bucket in which `gcloud builds submit` stages the source; it creates it when absent."""
    return f"{project}_cloudbuild"
