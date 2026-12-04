"""Renders the definitions of the deployment as JSON, from the files of deploy/ alone.

No Git checkout, no gcloud and no network: the rendering reads the Python data of names.py and
commands.py and nothing else, so it works on an extracted archive. Each definition names the
resource, its labels, its settings, the variables and secrets it reads and the exact argument list
that the deploy runs; values known only during a live run (image digests, service URLs, the build
identifier, the project number) stay as the placeholders of commands.py. Without a project id the
rendering uses PROJECT_PLACEHOLDER wherever the id stands.
"""

from __future__ import annotations

from typing import Any

from . import commands, names

SCHEMA = "a4-deploy-definitions/1"
PROJECT_PLACEHOLDER = "PROJECT_ID"


def _service(project: str, service: str, model_keys: bool) -> dict[str, Any]:
    spec = commands.SERVICE_SPECS[service]
    return {
        "kind": "Cloud Run service (an ordinary service, not the instances resource)",
        "name": service,
        "image": commands.image_ref(spec.image),
        "service_account": names.service_account_email(service, project),
        "database_role": spec.db_role,
        "labels": dict(names.LABELS),
        "serves_browsers": spec.serves_browsers,
        "access": list(commands.access_flags(service)),
        "memory": spec.memory,
        "cost_settings": list(commands.service_cost_flags(service)),
        "cloudsql_instance": names.instance_connection_name(project),
        "environment": commands.service_environment(project, service),
        "environment_after_urls_are_known": commands.url_environment(service),
        "secret_environment": commands.service_secret_env(service, model_keys=model_keys),
        "secret_files": commands.service_secret_files(service),
        "invokers": sorted(
            names.service_account_email(caller, project) for callee, caller in commands.INVOKERS if callee == service
        ),
        "health_path": names.HEALTH_PATH,
        "deploy_command": list(commands.deploy_service(project, service, model_keys=model_keys)),
        "url_command": list(commands.set_service_urls(project, service)) if spec.peer_url_env else None,
    }


def definitions(project: str | None = None, *, model_keys: bool = True) -> dict[str, Any]:
    """Every resource the deploy creates or causes, with the commands that create it."""
    p = project or PROJECT_PLACEHOLDER
    secrets = []
    for secret in names.ALL_SECRETS:
        readers = sorted(
            names.service_account_email(account, p) for name, account in commands.SECRET_READERS if name == secret
        )
        owner = secret in names.OWNER_SECRETS
        secrets.append(
            {
                "name": secret,
                "labels": dict(names.LABELS),
                "filled_by": "the owner (created empty by the deploy)" if owner else "the deploy (generated in memory)",
                "readers": readers,
                "create_command": list(
                    commands.create_empty_secret(p, secret) if owner else commands.create_secret(p, secret)
                ),
            }
        )
    return {
        "schema": SCHEMA,
        "project": p,
        "region": names.REGION,
        "prefix": names.PREFIX,
        "labels": dict(names.LABELS),
        "apis": list(commands.APIS),
        "cloud_run_services": [_service(p, service, model_keys) for service in names.SERVICES],
        "cloud_run_jobs": [
            {
                "kind": "Cloud Run job (one-off migration, run once per deploy)",
                "name": names.MIGRATE,
                "image": commands.image_ref("migrate"),
                "service_account": names.service_account_email(names.MIGRATE, p),
                "database_roles": {
                    "bootstrap, role passwords and seal": names.ROLE_ADMIN,
                    "schema files, checkpointer setup, grants, world load and sign-in users": names.ROLE_MIGRATOR,
                },
                "world": names.WORLD,
                "labels": dict(names.LABELS),
                "cost_settings": list(commands.JOB_COST_FLAGS),
                "environment": commands.migrate_environment(p),
                "secret_environment": {key: f"{value}:latest" for key, value in commands.MIGRATE_SECRET_ENV.items()},
                "deploy_command": list(commands.deploy_migrate_job(p)),
            }
        ],
        "scheduler_jobs": [
            {
                "kind": "Cloud Scheduler HTTP job (takes no labels)",
                "name": job,
                "schedule": names.TICK_SCHEDULE,
                "time_zone": names.TICK_TIME_ZONE,
                "target": f"{commands.url_ref(names.TICK_TARGET[job])}{names.TICK_PATH}",
                "oidc_service_account": names.service_account_email(names.SCHED, p),
                "create_command": list(commands.create_scheduler_job(p, job)),
            }
            for job in names.SCHEDULER_JOBS
        ],
        "sql_instance": {
            "kind": "Cloud SQL for PostgreSQL",
            "name": names.SQL_INSTANCE,
            "database": names.DATABASE,
            "connection_name": names.instance_connection_name(p),
            "labels": dict(names.LABELS),
            "cost_settings": list(commands.SQL_COST_FLAGS),
            "administrator": names.ROLE_ADMIN,
            "roles": list(names.DATABASE_ROLES),
            "create_command": list(commands.create_sql_instance(p)),
        },
        "secrets": secrets,
        "service_accounts": [
            {"kind": "service account (takes no labels)", "email": names.service_account_email(account, p)}
            for account in names.SERVICE_ACCOUNTS
        ],
        "artifact_registry_repository": {
            "name": names.REPOSITORY,
            "location": names.REGION,
            "labels": dict(names.LABELS),
            "images": [names.image_path(p, image) for image in names.IMAGES],
            "create_command": list(commands.create_repository(p)),
        },
        "cloud_build_buckets": [
            {
                "name": names.staging_bucket(p),
                "created_by": "gcloud builds submit, which stages the source here when the bucket is absent",
                "labels": "none (not created by a command of the deploy)",
                "removed_by": "the teardown",
            },
            {
                "name": names.logs_bucket(),
                "created_by": "a regional Cloud Build, which writes its logs here when the bucket is absent",
                "labels": "none (not created by a command of the deploy)",
                "removed_by": "the teardown, with the project number read at run time",
            },
        ],
    }
