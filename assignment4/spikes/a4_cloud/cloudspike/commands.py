"""The gcloud commands of the spike as argument lists. Nothing in this module runs a command.

Every command names the project explicitly, so the active gcloud configuration is neither relied on
nor changed. The flags were checked against the help text of gcloud 586.0.0 (the beta component is
needed for one command: only `gcloud beta sql instances create` takes --labels).
"""

from __future__ import annotations

from collections.abc import Mapping

from . import names

Argv = tuple[str, ...]

# The APIs that the approved resources need. Enabling an API costs nothing. Compute Engine is not
# enabled by default: the project already has the Compute Engine default service account, which
# Cloud Build uses. When a build fails because that API is disabled, the error says so (the hint
# below) and the coordinator decides.
APIS: Argv = (
    "artifactregistry.googleapis.com",
    "cloudbuild.googleapis.com",
    "cloudresourcemanager.googleapis.com",
    "iam.googleapis.com",
    "logging.googleapis.com",
    "run.googleapis.com",
    "secretmanager.googleapis.com",
    "sqladmin.googleapis.com",
    "storage.googleapis.com",
)
COMPUTE_API = "compute.googleapis.com"
COMPUTE_API_MARKERS: Argv = (COMPUTE_API, "Compute Engine API")
COMPUTE_API_HINT = (
    f"the build names the Compute Engine API ({COMPUTE_API}), which the deploy does not enable by "
    "default; the coordinator decides whether to enable it, then the deploy is run again"
)

# Cost-relevant settings, spelled out so that no default decides the bill. Without --edition,
# PostgreSQL 17 defaults to Enterprise Plus (about USD 42.50 a week instead of 2.17).
SQL_COST_FLAGS: Argv = (
    "--database-version=POSTGRES_17",
    "--edition=ENTERPRISE",
    "--tier=db-f1-micro",
    "--availability-type=ZONAL",
    "--storage-type=SSD",
    "--storage-size=10",
    "--no-backup",
    "--no-storage-auto-increase",
    "--no-final-backup",
    "--no-retain-backups-on-delete",
)
MAX_INSTANCES = 2
SERVICE_COST_FLAGS: Argv = (
    "--cpu-throttling",  # request-based billing: CPU only while a request is served (the default allocation)
    "--min-instances=0",
    f"--max-instances={MAX_INSTANCES}",
    "--cpu=1",
    "--memory=512Mi",
    "--concurrency=10",
    "--timeout=300",
    "--cpu-boost",
)
JOB_COST_FLAGS: Argv = ("--tasks=1", "--max-retries=0", "--cpu=1", "--memory=512Mi")

# Per service: its role in the image, its database role and its pool ceilings (psycopg pool, task
# store pool). Each instance opens at most 3 connections, as the connection budget of A-4 assumes.
ROLE_OF_SERVICE: dict[str, str] = {names.DESK: "desk", names.GATE: "gate"}
DB_ROLE_OF_SERVICE: dict[str, str] = {names.DESK: names.ROLE_DESK, names.GATE: names.ROLE_GATE}
POOLS_OF_SERVICE: dict[str, tuple[int, int]] = {names.DESK: (3, 0), names.GATE: (1, 2)}

CLOUDSQL_CLIENT = "roles/cloudsql.client"
SECRET_ACCESSOR = "roles/secretmanager.secretAccessor"
RUN_INVOKER = "roles/run.invoker"

SCHED_RECORD = "a8-scheduler-edges"


def _project(project: str) -> str:
    return f"--project={project}"


def _region() -> str:
    return f"--region={names.REGION}"


def _location() -> str:
    return f"--location={names.REGION}"


def _labels() -> str:
    return f"--labels={names.labels_flag()}"


def _member(account: str, project: str) -> str:
    return f"--member=serviceAccount:{names.service_account_email(account, project)}"


def _pairs(values: Mapping[str, str]) -> str:
    return ",".join(f"{key}={value}" for key, value in values.items())


# Project, billing and APIs.


def billing_enabled(project: str) -> Argv:
    return ("gcloud", "billing", "projects", "describe", project, "--format=value(billingEnabled)")


def project_number(project: str) -> Argv:
    return ("gcloud", "projects", "describe", project, "--format=value(projectNumber)")


def enable_apis(project: str) -> Argv:
    return ("gcloud", "services", "enable", *APIS, _project(project))


def project_policy(project: str) -> Argv:
    return ("gcloud", "projects", "get-iam-policy", project, "--format=json")


def grant_project_role(project: str, account: str, role: str) -> Argv:
    return (
        "gcloud",
        "projects",
        "add-iam-policy-binding",
        project,
        _member(account, project),
        f"--role={role}",
        "--condition=None",
        "--format=none",
    )


def revoke_project_role(project: str, member: str, role: str) -> Argv:
    return (
        "gcloud",
        "projects",
        "remove-iam-policy-binding",
        project,
        f"--member={member}",
        f"--role={role}",
        "--condition=None",
        "--format=none",
    )


# Artifact Registry and Cloud Build.


def repository_exists(project: str) -> Argv:
    return (
        "gcloud",
        "artifacts",
        "repositories",
        "describe",
        names.REPOSITORY,
        _location(),
        _project(project),
        "--format=value(name)",
    )


def create_repository(project: str) -> Argv:
    return (
        "gcloud",
        "artifacts",
        "repositories",
        "create",
        names.REPOSITORY,
        "--repository-format=docker",
        _location(),
        _labels(),
        "--description=Throwaway image of the M1 spikes",
        _project(project),
    )


def describe_repository(project: str) -> Argv:
    return (
        "gcloud",
        "artifacts",
        "repositories",
        "describe",
        names.REPOSITORY,
        _location(),
        _project(project),
        "--format=json",
    )


def delete_repository(project: str) -> Argv:
    return (
        "gcloud",
        "artifacts",
        "repositories",
        "delete",
        names.REPOSITORY,
        _location(),
        _project(project),
        "--quiet",
    )


def submit_build(project: str, context_dir: str) -> Argv:
    return (
        "gcloud",
        "builds",
        "submit",
        context_dir,
        f"--tag={names.image_path(project)}:{names.IMAGE_TAG}",
        _region(),
        "--timeout=1200s",
        _project(project),
    )


def image_digest(project: str) -> Argv:
    return (
        "gcloud",
        "artifacts",
        "docker",
        "images",
        "describe",
        f"{names.image_path(project)}:{names.IMAGE_TAG}",
        _project(project),
        "--format=value(image_summary.fully_qualified_digest)",
    )


def build_bucket_exists(project: str) -> Argv:
    return (
        "gcloud",
        "storage",
        "buckets",
        "describe",
        f"gs://{names.build_bucket(project)}",
        _project(project),
        "--format=value(name)",
    )


def delete_build_bucket(project: str) -> Argv:
    return ("gcloud", "storage", "rm", "--recursive", f"gs://{names.build_bucket(project)}", _project(project))


# Service accounts.


def service_account_exists(project: str, account: str) -> Argv:
    return (
        "gcloud",
        "iam",
        "service-accounts",
        "describe",
        names.service_account_email(account, project),
        _project(project),
        "--format=value(email)",
    )


def create_service_account(project: str, account: str) -> Argv:
    return (
        "gcloud",
        "iam",
        "service-accounts",
        "create",
        account,
        f"--display-name={account}",
        "--description=Throwaway identity of the M1 spikes",
        _project(project),
    )


def delete_service_account(project: str, account: str) -> Argv:
    return (
        "gcloud",
        "iam",
        "service-accounts",
        "delete",
        names.service_account_email(account, project),
        _project(project),
        "--quiet",
    )


# Secret Manager. Secret values travel on standard input only, never as arguments.


def secret_exists(project: str, secret: str) -> Argv:
    return ("gcloud", "secrets", "describe", secret, _project(project), "--format=value(name)")


def describe_secret(project: str, secret: str) -> Argv:
    return ("gcloud", "secrets", "describe", secret, _project(project), "--format=json")


def create_secret(project: str, secret: str) -> Argv:
    return (
        "gcloud",
        "secrets",
        "create",
        secret,
        "--data-file=-",
        "--replication-policy=user-managed",
        f"--locations={names.REGION}",
        _labels(),
        _project(project),
    )


def access_secret(project: str, secret: str) -> Argv:
    """Prints the latest value as URL-safe base64, so that the exact bytes survive the output format."""
    return (
        "gcloud",
        "secrets",
        "versions",
        "access",
        "latest",
        f"--secret={secret}",
        _project(project),
        "--format=get(payload.data)",
    )


def grant_secret_access(project: str, secret: str, account: str) -> Argv:
    return (
        "gcloud",
        "secrets",
        "add-iam-policy-binding",
        secret,
        _member(account, project),
        f"--role={SECRET_ACCESSOR}",
        "--condition=None",
        _project(project),
        "--format=none",
    )


def delete_secret(project: str, secret: str) -> Argv:
    return ("gcloud", "secrets", "delete", secret, _project(project), "--quiet")


# Cloud SQL.


def sql_instance_exists(project: str) -> Argv:
    return ("gcloud", "sql", "instances", "describe", names.SQL_INSTANCE, _project(project), "--format=value(name)")


def describe_sql_instance(project: str) -> Argv:
    return ("gcloud", "sql", "instances", "describe", names.SQL_INSTANCE, _project(project), "--format=json")


def create_sql_instance(project: str) -> Argv:
    return (
        "gcloud",
        "beta",
        "sql",
        "instances",
        "create",
        names.SQL_INSTANCE,
        *SQL_COST_FLAGS,
        _region(),
        _labels(),
        _project(project),
    )


def delete_sql_instance(project: str) -> Argv:
    return ("gcloud", "sql", "instances", "delete", names.SQL_INSTANCE, _project(project), "--quiet")


# Cloud Run services.


def deploy_service(project: str, service: str, image: str) -> Argv:
    connection = names.instance_connection_name(project)
    psycopg_pool, task_store_pool = POOLS_OF_SERVICE[service]
    environment = {
        "SPIKE_ROLE": ROLE_OF_SERVICE[service],
        "SPIKE_DB_INSTANCE": connection,
        "SPIKE_DB_USER": DB_ROLE_OF_SERVICE[service],
        "SPIKE_DB_NAME": names.DATABASE,
        "SPIKE_POOL_MAX": str(psycopg_pool),
        "SPIKE_TASK_STORE_POOL": str(task_store_pool),
    }
    secret = names.SECRET_BY_ROLE[DB_ROLE_OF_SERVICE[service]]
    return (
        "gcloud",
        "run",
        "deploy",
        service,
        f"--image={image}",
        f"--service-account={names.service_account_email(service, project)}",
        "--no-allow-unauthenticated",
        "--invoker-iam-check",
        "--ingress=all",
        *SERVICE_COST_FLAGS,
        f"--set-cloudsql-instances={connection}",
        f"--set-secrets=SPIKE_DB_PASSWORD={secret}:latest",
        f"--set-env-vars={_pairs(environment)}",
        _labels(),
        _region(),
        _project(project),
    )


def service_exists(project: str, service: str) -> Argv:
    return (
        "gcloud",
        "run",
        "services",
        "describe",
        service,
        _region(),
        _project(project),
        "--format=value(metadata.name)",
    )


def describe_service(project: str, service: str) -> Argv:
    return ("gcloud", "run", "services", "describe", service, _region(), _project(project), "--format=json")


def service_url(project: str, service: str) -> Argv:
    return (
        "gcloud",
        "run",
        "services",
        "describe",
        service,
        _region(),
        _project(project),
        "--format=value(status.url)",
    )


def grant_invoker(project: str, service: str, account: str) -> Argv:
    return (
        "gcloud",
        "run",
        "services",
        "add-iam-policy-binding",
        service,
        _member(account, project),
        f"--role={RUN_INVOKER}",
        _region(),
        _project(project),
        "--format=none",
    )


def force_new_revision(project: str, service: str, mark: str) -> Argv:
    """Changes one environment variable, which makes Cloud Run deploy a new revision."""
    return (
        "gcloud",
        "run",
        "services",
        "update",
        service,
        f"--update-env-vars=SPIKE_REVISION_MARK={mark}",
        _region(),
        _project(project),
    )


def delete_service(project: str, service: str) -> Argv:
    return ("gcloud", "run", "services", "delete", service, _region(), _project(project), "--quiet")


# Cloud Run jobs.


def deploy_migrate_job(project: str, image: str) -> Argv:
    connection = names.instance_connection_name(project)
    secrets = {
        "SPIKE_DB_PASSWORD": f"{names.SECRET_BY_ROLE[names.ROLE_MIGRATE]}:latest",
        "SPIKE_DB_DESK_PASSWORD": f"{names.SECRET_BY_ROLE[names.ROLE_DESK]}:latest",
        "SPIKE_DB_GATE_PASSWORD": f"{names.SECRET_BY_ROLE[names.ROLE_GATE]}:latest",
    }
    environment = {
        "SPIKE_DB_INSTANCE": connection,
        "SPIKE_DB_USER": names.ROLE_MIGRATE,
        "SPIKE_DB_NAME": names.DATABASE,
    }
    return (
        "gcloud",
        "run",
        "jobs",
        "deploy",
        names.MIGRATE,
        f"--image={image}",
        f"--service-account={names.service_account_email(names.MIGRATE, project)}",
        f"--set-cloudsql-instances={connection}",
        f"--set-secrets={_pairs(secrets)}",
        f"--set-env-vars={_pairs(environment)}",
        "--command=python",
        "--args=-m,cloudspike.db_roles.migrate",
        *JOB_COST_FLAGS,
        "--task-timeout=900s",
        _labels(),
        _region(),
        _project(project),
    )


def deploy_sched_job(project: str, image: str) -> Argv:
    return (
        "gcloud",
        "run",
        "jobs",
        "deploy",
        names.SCHED,
        f"--image={image}",
        f"--service-account={names.service_account_email(names.SCHED, project)}",
        "--command=python",
        "--args=-m,cloudspike.edge_identity.sched",
        *JOB_COST_FLAGS,
        "--task-timeout=300s",
        _labels(),
        _region(),
        _project(project),
    )


def execute_job(project: str, job: str, environment: Mapping[str, str] | None = None) -> Argv:
    overrides: Argv = (f"--update-env-vars={_pairs(environment)}",) if environment else ()
    return ("gcloud", "run", "jobs", "execute", job, "--wait", *overrides, _region(), _project(project))


def job_exists(project: str, job: str) -> Argv:
    return ("gcloud", "run", "jobs", "describe", job, _region(), _project(project), "--format=value(metadata.name)")


def describe_job(project: str, job: str) -> Argv:
    return ("gcloud", "run", "jobs", "describe", job, _region(), _project(project), "--format=json")


def job_executions(project: str, job: str) -> Argv:
    return (
        "gcloud",
        "run",
        "jobs",
        "executions",
        "list",
        f"--job={job}",
        _region(),
        _project(project),
        "--format=json",
    )


def delete_job(project: str, job: str) -> Argv:
    return ("gcloud", "run", "jobs", "delete", job, _region(), _project(project), "--quiet")


def read_sched_record(project: str, run_id: str) -> Argv:
    """Reads the JSON line that one execution of the scheduler stand-in printed."""
    log_filter = (
        'resource.type="cloud_run_job" '
        f'AND resource.labels.job_name="{names.SCHED}" '
        f'AND jsonPayload.spike_record="{SCHED_RECORD}" '
        f'AND jsonPayload.run_id="{run_id}"'
    )
    return ("gcloud", "logging", "read", log_filter, _project(project), "--freshness=1h", "--limit=5", "--format=json")


# Identity of the person who runs the probes; the output is a credential, kept in memory only.


def identity_token() -> Argv:
    return ("gcloud", "auth", "print-identity-token")


def access_token() -> Argv:
    return ("gcloud", "auth", "print-access-token")


# Listings for the teardown's report of what is left.


def list_services(project: str) -> Argv:
    return ("gcloud", "run", "services", "list", _region(), _project(project), "--format=json")


def list_jobs(project: str) -> Argv:
    return ("gcloud", "run", "jobs", "list", _region(), _project(project), "--format=json")


def list_sql_instances(project: str) -> Argv:
    return ("gcloud", "sql", "instances", "list", _project(project), "--format=json")


def list_secrets(project: str) -> Argv:
    return ("gcloud", "secrets", "list", _project(project), "--format=json")


def list_repositories(project: str) -> Argv:
    return ("gcloud", "artifacts", "repositories", "list", _location(), _project(project), "--format=json")


def list_service_accounts(project: str) -> Argv:
    return ("gcloud", "iam", "service-accounts", "list", _project(project), "--format=json")


def list_buckets(project: str) -> Argv:
    return ("gcloud", "storage", "buckets", "list", _project(project), "--format=json", "--raw")
