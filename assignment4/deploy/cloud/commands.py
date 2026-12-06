"""The gcloud commands of the deployment as argument lists, with the cost flags. Nothing here runs.

Every command names the project explicitly, so the active gcloud configuration is neither relied on
nor changed. The flags shared with the M1 spike were checked there against the help text of gcloud
586.0.0; `gcloud beta sql instances create` is the one command that takes --labels for Cloud SQL.

Values known only during a live run stand in the commands as placeholders, which the executor fills
and refuses to run without: {image:<name>} (the digest reference of a built image), {digest:<name>}
(its sha256 digest), {url:<service>} (a service URL), {build-id} and {project-number}.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field

from deploy import build_context

from . import names

Argv = tuple[str, ...]

BUILD_ID = "{build-id}"
PROJECT_NUMBER = names.PROJECT_NUMBER_PLACEHOLDER


def image_ref(image: str) -> str:
    return f"{{image:{image}}}"


def digest_ref(image: str) -> str:
    return f"{{digest:{image}}}"


def url_ref(service: str) -> str:
    return f"{{url:{names.IMAGE_OF_SERVICE[service]}}}"


# The APIs that the resources need; enabling an API costs nothing. Compute Engine is not enabled:
# the project already has the Compute Engine default service account, which Cloud Build uses.
APIS: Argv = (
    "artifactregistry.googleapis.com",
    "cloudbuild.googleapis.com",
    "cloudresourcemanager.googleapis.com",
    "cloudscheduler.googleapis.com",
    "iam.googleapis.com",
    "logging.googleapis.com",
    "run.googleapis.com",
    "secretmanager.googleapis.com",
    "sqladmin.googleapis.com",
    "storage.googleapis.com",
)
COMPUTE_API_MARKERS: Argv = ("compute.googleapis.com", "Compute Engine API")
COMPUTE_API_HINT = (
    "the build names the Compute Engine API (compute.googleapis.com), which the deploy does not enable; "
    "the owner decides whether to enable it, then the deploy is run again"
)

# Cost-relevant settings, spelled out so that no default decides the bill. Without --edition,
# PostgreSQL 17 defaults to Enterprise Plus (about USD 42.50 a week instead of about 2.17, by
# planning/evidence/m0-cloud-sql-facts-20261119.json).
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
MIN_INSTANCES = 0
MAX_INSTANCES = 2
SERVICE_COST_FLAGS: Argv = (
    "--cpu-throttling",  # request-based billing: CPU only while a request is served
    f"--min-instances={MIN_INSTANCES}",
    f"--max-instances={MAX_INSTANCES}",
    "--cpu=1",
    "--concurrency=10",
    "--timeout=300",
    "--cpu-boost",
)
# The memory limit is set per service (ServiceSpec.memory, emitted after SERVICE_COST_FLAGS). desk loads the pinned
# ONNX embedder in process for the M8 recall and the M5 search, which peaked at 468 MiB under Docker Compose, so it
# runs with 1 GiB; gate and counterparty keep 512 MiB (ADR 0067).
SERVICE_MEMORY = "512Mi"
DESK_MEMORY = "1Gi"
# The migration job embeds the corpus with the pinned ONNX model (ADR 0056, item 7): the model's bytes, the
# runtime session and a batch need more than 512 MiB (the first run with 512 MiB was stopped by the
# out-of-memory killer). It runs for minutes, billed per second of execution.
JOB_COST_FLAGS: Argv = ("--tasks=1", "--max-retries=0", "--cpu=1", "--memory=2Gi")
# desk and gate serve the browsers of the clerk and the controller, so the platform admits every
# request and each internal endpoint verifies the caller's identity token itself (ADR 0052, item 6).
SERVICE_ACCESS_FLAGS: Argv = ("--allow-unauthenticated", "--ingress=all")
# counterparty serves no browser: the platform admits only callers with the invoker role, which desk's
# service account alone holds, for desk's A2A link to the vendor agents (ADR 0054, item 8; ADR 0067).
PRIVATE_SERVICE_ACCESS_FLAGS: Argv = ("--no-allow-unauthenticated", "--ingress=all")

CLOUDSQL_CLIENT = "roles/cloudsql.client"
SECRET_ACCESSOR = "roles/secretmanager.secretAccessor"
RUN_INVOKER = "roles/run.invoker"
PROJECT_ROLES: tuple[tuple[str, str], ...] = tuple(
    (account, CLOUDSQL_CLIENT) for account in (names.MIGRATE, names.DESK, names.GATE, names.COUNTERPARTY)
)


@dataclass(frozen=True)
class ServiceSpec:
    """What one Cloud Run service runs as and reads (the service contract of M3)."""

    name: str
    image: str
    db_role: str
    secret_env: Mapping[str, str]  # variable -> secret, read at its latest version
    model_secret_env: Mapping[str, str]  # the owner's model keys, omitted with --no-model-keys
    edge_callers: Mapping[str, tuple[str, ...]]  # internal edge -> the service accounts accepted on it
    peer_url_env: Mapping[str, str]  # variable -> the service whose URL it holds
    serves_browsers: bool = True  # False: the platform refuses callers without the invoker role
    memory: str = SERVICE_MEMORY  # the memory limit of one instance
    # variable -> secret mounted as a file at names.SECRET_FILE_PATH[secret], at its latest version; the variable
    # holds the path of the file
    secret_files: Mapping[str, str] = field(default_factory=dict)


# The owner's model keys, read by desk and by the vendor agents on counterparty; both are left out under
# --no-model-keys.
MODEL_SECRET_ENV: dict[str, str] = {"ANTHROPIC_API_KEY": names.SECRET_ANTHROPIC, "GEMINI_API_KEY": names.SECRET_GEMINI}
# The vendor tokens: one generated secret in the format of the Compose token file, mounted as a file on desk and on
# counterparty, which both read it through A4_VENDOR_TOKEN_FILE (ADR 0067).
VENDOR_TOKEN_FILE_ENV: dict[str, str] = {"A4_VENDOR_TOKEN_FILE": names.SECRET_VENDOR_TOKENS}

SERVICE_SPECS: dict[str, ServiceSpec] = {
    names.DESK: ServiceSpec(
        name=names.DESK,
        image="desk",
        db_role=names.ROLE_DESK,
        secret_env={
            "A4_DB_PASSWORD": names.SECRET_DB[names.ROLE_DESK],
            "A4_SESSION_SECRET": names.SECRET_SESSION[names.DESK],
        },
        model_secret_env=MODEL_SECRET_ENV,
        edge_callers={"resume": (names.GATE,), "tick": (names.SCHED,)},
        # A4_VENDOR_BASE_URL: the base of the vendor agents' endpoints; desk accepts a vendor card only when its
        # interface URL is exactly {A4_VENDOR_BASE_URL}/vendors/<code>/a2a (src/desk/vendors/peer.py).
        peer_url_env={"A4_SELF_URL": names.DESK, "A4_GATE_URL": names.GATE, "A4_VENDOR_BASE_URL": names.COUNTERPARTY},
        memory=DESK_MEMORY,
        secret_files=VENDOR_TOKEN_FILE_ENV,
    ),
    names.GATE: ServiceSpec(
        name=names.GATE,
        image="gate",
        db_role=names.ROLE_GATE,
        secret_env={
            "A4_DB_PASSWORD": names.SECRET_DB[names.ROLE_GATE],
            "A4_SESSION_SECRET": names.SECRET_SESSION[names.GATE],
        },
        model_secret_env={},
        edge_callers={"tick": (names.SCHED,)},
        peer_url_env={"A4_SELF_URL": names.GATE, "A4_DESK_URL": names.DESK},
    ),
    names.COUNTERPARTY: ServiceSpec(
        name=names.COUNTERPARTY,
        image="counterparty",
        db_role=names.ROLE_VENDOR,
        secret_env={"A4_DB_PASSWORD": names.SECRET_DB[names.ROLE_VENDOR]},
        model_secret_env=MODEL_SECRET_ENV,  # the voice of the vendor agents (src/counterparty/voice.py)
        edge_callers={},
        # A4_PUBLIC_BASE_URL: the base of the interface URL in the vendor cards (src/counterparty/link.py), set to
        # the same service URL that desk holds as A4_VENDOR_BASE_URL; without it the card would be built from the
        # request's own base URL, whose scheme behind Cloud Run's front end may be http.
        peer_url_env={"A4_PUBLIC_BASE_URL": names.COUNTERPARTY},
        serves_browsers=False,
        secret_files=VENDOR_TOKEN_FILE_ENV,
    ),
}

# The migration job reads the administrator's password, the five roles' passwords, which it sets,
# and the sign-in users that the owner filled (deploy/migrate.py).
MIGRATE_SECRET_ENV: dict[str, str] = {
    "A4_DB_ADMIN_PASSWORD": names.SECRET_DB[names.ROLE_ADMIN],
    **{f"A4_DB_{role.upper()}_PASSWORD": names.SECRET_DB[role] for role in names.DATABASE_ROLES},
    "A4_SEED_USERS": names.SECRET_SIGN_IN_USERS,
}

# Who reads which secret: each service reads its own only (desk and counterparty share the owner's model keys
# and the vendor tokens); the migration job reads the database passwords and the sign-in users.
SECRET_READERS: tuple[tuple[str, str], ...] = (
    *((secret, names.MIGRATE) for secret in MIGRATE_SECRET_ENV.values()),
    *((secret, spec.name) for spec in SERVICE_SPECS.values() for secret in spec.secret_env.values()),
    *((secret, spec.name) for spec in SERVICE_SPECS.values() for secret in spec.model_secret_env.values()),
    *((secret, spec.name) for spec in SERVICE_SPECS.values() for secret in spec.secret_files.values()),
)
# Who may call which service (callee, caller): gate to desk (resume), the scheduler to both (tick),
# desk to gate (the peer health probe) and desk, alone, to counterparty (the A2A link to the vendor agents,
# ADR 0067).
INVOKERS: tuple[tuple[str, str], ...] = (
    (names.DESK, names.GATE),
    (names.DESK, names.SCHED),
    (names.GATE, names.SCHED),
    (names.GATE, names.DESK),
    (names.COUNTERPARTY, names.DESK),
)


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


def pairs(values: Mapping[str, str]) -> str:
    """KEY=VALUE pairs for a gcloud list flag. When a value holds a comma, gcloud's alternate
    delimiter syntax (`gcloud topic escaping`) separates the pairs with | instead."""
    joined = [f"{key}={value}" for key, value in values.items()]
    if any("," in item for item in joined):
        if any("|" in item for item in joined):
            raise ValueError("a value holds both a comma and a vertical bar")
        return "^|^" + "|".join(joined)
    return ",".join(joined)


# The case wiring of desk on Cloud Run: the agent with the production reader, the model (A4_READER model). The
# production image runs no other wiring (ADR 0116, item 7): the rules-only baseline and the layout reader are
# test-only wiring of the evaluation image, which is never deployed, so the deploy offers the agent alone.
CASE_WIRINGS = ("agent",)
COMMIT = build_context.COMMIT


def service_environment(project: str, service: str, *, case_wiring: str = "agent", commit: str = "") -> dict[str, str]:
    """The plain environment of a service at deploy time; the URLs follow once they are known.

    commit is the Git commit the images were built from (40 hexadecimal characters), or empty when
    it is unknown or the working tree differed from it; the services show it beside the build id.
    """
    if case_wiring not in CASE_WIRINGS:
        raise ValueError(f"the case wiring must be one of {', '.join(CASE_WIRINGS)}")
    if commit and not COMMIT.fullmatch(commit):
        raise ValueError("the commit must be 40 lowercase hexadecimal characters")
    spec = SERVICE_SPECS[service]
    environment = {
        "A4_IMAGE_DIGEST": digest_ref(spec.image),
        "A4_DB_USER": spec.db_role,
        "A4_DB_NAME": names.DATABASE,
        "A4_DB_INSTANCE": names.instance_connection_name(project),
    }
    if commit:
        environment["A4_BUILD_COMMIT"] = commit
    for variable, secret in spec.secret_files.items():
        environment[variable] = names.SECRET_FILE_PATH[secret]
    if service == names.DESK:
        environment["A4_CASE_WIRING"] = case_wiring
        environment["A4_READER"] = "model"
    if not spec.serves_browsers:
        return environment
    return {
        **environment,
        "A4_IDENTITY_MODE": "google",
        # One allowed set per internal edge, so that the scheduler cannot call the resume edge.
        **{
            f"A4_ALLOWED_CALLERS_{edge.upper()}": ",".join(
                names.service_account_email(account, project) for account in accounts
            )
            for edge, accounts in spec.edge_callers.items()
        },
        "A4_COOKIE_SECURE": "1",
    }


def service_secret_env(service: str, *, model_keys: bool = True) -> dict[str, str]:
    spec = SERVICE_SPECS[service]
    secrets = {**spec.secret_env, **(spec.model_secret_env if model_keys else {})}
    return {variable: f"{secret}:latest" for variable, secret in secrets.items()}


def service_secret_files(service: str) -> dict[str, str]:
    """The secrets a service reads as files: mount path -> secret at its latest version."""
    return {
        names.SECRET_FILE_PATH[secret]: f"{secret}:latest" for secret in SERVICE_SPECS[service].secret_files.values()
    }


def service_cost_flags(service: str) -> Argv:
    """The cost flags of a service: the shared ones and its own memory limit."""
    return (*SERVICE_COST_FLAGS, f"--memory={SERVICE_SPECS[service].memory}")


def url_environment(service: str) -> dict[str, str]:
    return {variable: url_ref(peer) for variable, peer in SERVICE_SPECS[service].peer_url_env.items()}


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
        "--description=Images of the Countersign walking skeleton",
        _project(project),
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


def submit_build(project: str, image: str, context_dir: str) -> Argv:
    """A regional build of one staged context. gcloud stages the source in the staging bucket and a
    regional build writes its logs to the regional logs bucket; it creates either when absent."""
    return (
        "gcloud",
        "builds",
        "submit",
        context_dir,
        f"--config={context_dir}/cloudbuild.json",
        f"--substitutions=_IMAGE={names.image_path(project, image)}:{BUILD_ID}",
        _region(),
        "--timeout=1200s",
        _project(project),
    )


def image_digest(project: str, image: str) -> Argv:
    return (
        "gcloud",
        "artifacts",
        "docker",
        "images",
        "describe",
        f"{names.image_path(project, image)}:{BUILD_ID}",
        _project(project),
        "--format=value(image_summary.fully_qualified_digest)",
    )


def bucket_exists(project: str, bucket: str) -> Argv:
    return ("gcloud", "storage", "buckets", "describe", f"gs://{bucket}", _project(project), "--format=value(name)")


def delete_bucket(project: str, bucket: str) -> Argv:
    return ("gcloud", "storage", "rm", "--recursive", f"gs://{bucket}", _project(project))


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
        "--description=Identity of a Countersign component",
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


def create_secret(project: str, secret: str) -> Argv:
    """Creates a secret with its first version read from standard input."""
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


def create_empty_secret(project: str, secret: str) -> Argv:
    """Creates a secret with no version, for the owner to fill."""
    return (
        "gcloud",
        "secrets",
        "create",
        secret,
        "--replication-policy=user-managed",
        f"--locations={names.REGION}",
        _labels(),
        _project(project),
    )


def secret_enabled_version(project: str, secret: str) -> Argv:
    """Prints the name of an enabled version, or nothing; it never reads a value."""
    return (
        "gcloud",
        "secrets",
        "versions",
        "list",
        secret,
        "--filter=state:ENABLED",
        "--limit=1",
        "--format=value(name)",
        _project(project),
    )


def owner_adds_version(project: str, secret: str) -> Argv:
    """The owner's command that adds a value typed on standard input. Printed, never run here."""
    return ("gcloud", "secrets", "versions", "add", secret, "--data-file=-", _project(project))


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


def access_flags(service: str) -> Argv:
    return SERVICE_ACCESS_FLAGS if SERVICE_SPECS[service].serves_browsers else PRIVATE_SERVICE_ACCESS_FLAGS


def deploy_service(
    project: str, service: str, *, model_keys: bool = True, case_wiring: str = "agent", commit: str = ""
) -> Argv:
    spec = SERVICE_SPECS[service]
    # One flag sets both kinds: KEY=secret:latest for a variable, /path=secret:latest for a mounted file.
    secrets = {**service_secret_env(service, model_keys=model_keys), **service_secret_files(service)}
    return (
        "gcloud",
        "run",
        "deploy",
        service,
        f"--image={image_ref(spec.image)}",
        f"--service-account={names.service_account_email(service, project)}",
        *access_flags(service),
        *service_cost_flags(service),
        f"--set-cloudsql-instances={names.instance_connection_name(project)}",
        f"--set-secrets={pairs(secrets)}",
        f"--set-env-vars={pairs(service_environment(project, service, case_wiring=case_wiring, commit=commit))}",
        _labels(),
        _region(),
        _project(project),
    )


def set_service_urls(project: str, service: str) -> Argv:
    """Adds the service URLs the service reads (its own and its peers'), known only once the services
    exist; the update makes a new revision."""
    return (
        "gcloud",
        "run",
        "services",
        "update",
        service,
        f"--update-env-vars={pairs(url_environment(service))}",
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


def delete_service(project: str, service: str) -> Argv:
    return ("gcloud", "run", "services", "delete", service, _region(), _project(project), "--quiet")


# Cloud Run jobs.


def migrate_environment(project: str, world: str = names.WORLD) -> dict[str, str]:
    """The migration job's plain environment; world is the world package it loads (names.WORLD_CHOICES)."""
    return {
        "A4_IMAGE_DIGEST": digest_ref("migrate"),
        "A4_DB_ADMIN_USER": names.ROLE_ADMIN,
        "A4_DB_NAME": names.DATABASE,
        "A4_DB_INSTANCE": names.instance_connection_name(project),
        "A4_WORLD": names.check_world(world),
    }


def deploy_migrate_job(project: str, world: str = names.WORLD) -> Argv:
    """The image's entry point runs python -m migrate (deploy/migrate.py), which loads the world package named."""
    return (
        "gcloud",
        "run",
        "jobs",
        "deploy",
        names.MIGRATE,
        f"--image={image_ref('migrate')}",
        f"--service-account={names.service_account_email(names.MIGRATE, project)}",
        f"--set-cloudsql-instances={names.instance_connection_name(project)}",
        f"--set-secrets={pairs({key: f'{value}:latest' for key, value in MIGRATE_SECRET_ENV.items()})}",
        f"--set-env-vars={pairs(migrate_environment(project, world))}",
        *JOB_COST_FLAGS,
        "--task-timeout=900s",
        _labels(),
        _region(),
        _project(project),
    )


def execute_job(project: str, job: str, *, env: Mapping[str, str] | None = None) -> Argv:
    """Executes a job and waits; env overrides variables for this execution only."""
    overrides = (f"--update-env-vars={pairs(env)}",) if env else ()
    return ("gcloud", "run", "jobs", "execute", job, "--wait", *overrides, _region(), _project(project))


def job_exists(project: str, job: str) -> Argv:
    return ("gcloud", "run", "jobs", "describe", job, _region(), _project(project), "--format=value(metadata.name)")


def delete_job(project: str, job: str) -> Argv:
    return ("gcloud", "run", "jobs", "delete", job, _region(), _project(project), "--quiet")


# Cloud Scheduler (its jobs take no labels).


def scheduler_job_exists(project: str, job: str) -> Argv:
    return ("gcloud", "scheduler", "jobs", "describe", job, _location(), _project(project), "--format=value(name)")


def create_scheduler_job(project: str, job: str) -> Argv:
    """POST to the tick endpoint with an OIDC token of the scheduler's account, audience the URL."""
    target = url_ref(names.TICK_TARGET[job])
    return (
        "gcloud",
        "scheduler",
        "jobs",
        "create",
        "http",
        job,
        _location(),
        f"--schedule={names.TICK_SCHEDULE}",
        f"--time-zone={names.TICK_TIME_ZONE}",
        f"--uri={target}{names.TICK_PATH}",
        "--http-method=POST",
        f"--oidc-service-account-email={names.service_account_email(names.SCHED, project)}",
        f"--oidc-token-audience={target}",
        "--attempt-deadline=300s",
        f"--description=Tick of {names.TICK_TARGET[job]}",
        _project(project),
    )


def delete_scheduler_job(project: str, job: str) -> Argv:
    return ("gcloud", "scheduler", "jobs", "delete", job, _location(), _project(project), "--quiet")


# Identity of the person who runs the deploy; the output is a credential, kept in memory only.


def access_token() -> Argv:
    return ("gcloud", "auth", "print-access-token")


# Listings for the leftover survey.


def list_services(project: str) -> Argv:
    return ("gcloud", "run", "services", "list", _region(), _project(project), "--format=json")


def list_jobs(project: str) -> Argv:
    return ("gcloud", "run", "jobs", "list", _region(), _project(project), "--format=json")


def list_scheduler_jobs(project: str) -> Argv:
    return ("gcloud", "scheduler", "jobs", "list", _location(), _project(project), "--format=json")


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


# A redeploy with an explicit revision suffix (prepared in M10 for checks T-DEP-07 and T-MEM-14; run by
# deploy/cloud/redeploy.py): a new revision of a service from the image and the configuration that it serves,
# named <service>-<suffix>, so that a drill or the memory beat tells the new revision from the old one by its name.
# No image is built, so the image digests stay those of the release-candidate record. Traffic follows the new
# revision, as after every update of a service that routes to its latest revision.
REVISION_NAME_LIMIT = 63
_REVISION_SUFFIX = re.compile(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", re.ASCII)


def check_revision_suffix(service: str, suffix: str) -> str:
    """The suffix, when <service>-<suffix> is a valid revision name; ValueError otherwise."""
    if not _REVISION_SUFFIX.fullmatch(suffix):
        raise ValueError(
            "a revision suffix holds lowercase letters, digits and inner hyphens only, "
            "and starts and ends with a letter or a digit"
        )
    if len(revision_name(service, suffix)) > REVISION_NAME_LIMIT:
        raise ValueError(f"the revision name of {service} with this suffix is longer than {REVISION_NAME_LIMIT}")
    return suffix


def revision_name(service: str, suffix: str) -> str:
    return f"{service}-{suffix}"


def redeploy_service(project: str, service: str, suffix: str) -> Argv:
    """A new revision of the service named <service>-<suffix>, with the image and configuration it serves."""
    check_revision_suffix(service, suffix)
    return (
        "gcloud",
        "run",
        "services",
        "update",
        service,
        f"--revision-suffix={suffix}",
        _region(),
        _project(project),
    )
