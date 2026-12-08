"""The inventory of the deployed project compared with deploy/ and the deploy record (check T-DEP-13).

Every read is a value-free listing: Cloud Run services and jobs projected to names, labels, service
accounts, image references, times and the serving revision; Cloud Scheduler jobs; the Cloud SQL
instance's name, labels, tier and time; secret metadata (name, labels, time; never a version's
value); the Artifact Registry repository and its image digests; service accounts; Cloud Storage
buckets; and the Admin Activity audit log entries that created the service accounts and the
scheduler jobs, whose listings carry no creation time. The comparison happens here, so it is tested
offline.

Criteria, in the words of the pass condition: 3 Cloud Run services (the services resource, not the
instances resource) with 3 distinct service accounts; 1 Cloud SQL instance; the secrets; the
scheduler jobs; every resource named csci599-a4 and labelled app=csci599-a4 where the type takes
labels; 0 resources that deploy/ does not define; the running image digests equal the deploy
record's; and billing_window_start, the earliest creation time of the deployed resources.

The two Cloud Build buckets are named by deploy/cloud/names.py (build_buckets) but take neither the
prefix nor the label: gcloud builds submit creates them, which the owner accepted on 2026-11-24 (the
M1 deviation that names.py records). They count as defined in deploy/ and are listed apart, as that
accepted deviation, from the naming criterion. Google-created service accounts (the Compute Engine
default account) are listed apart as well: no command of deploy/ creates them.

The uptime checks and alert policies are listed too (value-free formats of deploy/cloud/monitoring.py: no host,
no channel). Those that deploy/monitoring/ defines count as defined; any other counts as not defined; they join the
naming criterion (display name csci599-a4-..., label app=csci599-a4). When the Monitoring API is not enabled, none
of them can exist: that answer counts as an empty listing and the inventory says so (monitoring_api_enabled).
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

from . import monitoring, names
from .commands import Argv
from .live_record import (
    DEPLOY_RECORD,
    Criterion,
    Live,
    account_id,
    dig,
    digest_of,
    iso,
    items,
    labels_of,
    last_segment,
    load_deploy_record,
    parse_time,
    result,
)

CHECK = "T-DEP-13"
SERVICE_FORMAT = (
    "json(metadata.name,metadata.labels,metadata.creationTimestamp,spec.template.spec.serviceAccountName,"
    "spec.template.spec.containers[].image,spec.template.spec.timeoutSeconds,status.latestReadyRevisionName)"
)
JOB_FORMAT = (
    "json(metadata.name,metadata.labels,metadata.creationTimestamp,"
    "spec.template.spec.template.spec.serviceAccountName,spec.template.spec.template.spec.containers[].image)"
)
SCHEDULER_FORMAT = (
    "json(name,schedule,timeZone,state,httpTarget.uri,httpTarget.httpMethod,"
    "httpTarget.oidcToken.serviceAccountEmail,httpTarget.oidcToken.audience)"
)
SQL_FORMAT = (
    "json(name,createTime,databaseVersion,region,state,settings.userLabels,settings.tier,settings.edition,"
    "settings.availabilityType)"
)
SECRET_FORMAT = "json(name,labels,createTime)"
REPOSITORY_FORMAT = "json(name,labels,createTime,format)"
IMAGE_FORMAT = "json(package,version,tags,createTime)"
ACCOUNT_FORMAT = "json(email,disabled)"
BUCKET_FORMAT = "json(name,labels,creation_time)"
AUDIT_FORMAT = "json(timestamp,protoPayload.methodName,protoPayload.response.email,protoPayload.response.name)"
CREATE_ACCOUNT = "google.iam.admin.v1.CreateServiceAccount"
CREATE_SCHEDULER_JOB = "google.cloud.scheduler.v1.CloudScheduler.CreateJob"
OPERATION_SECONDS = 120
GOOGLE_ACCOUNT_SUFFIXES = (
    "@developer.gserviceaccount.com",
    "@appspot.gserviceaccount.com",
    "@cloudservices.gserviceaccount.com",
    "@cloudbuild.gserviceaccount.com",
)
BUCKET_DEVIATION = (
    "the two Cloud Build buckets, created by gcloud builds submit: named by deploy/cloud/names.py "
    "build_buckets, without the csci599-a4 prefix and the label (the M1 deviation the owner accepted on 2026-11-24)"
)


def _project(project: str) -> str:
    return f"--project={project}"


def services_listing(project: str) -> Argv:
    return (
        "gcloud",
        "run",
        "services",
        "list",
        f"--region={names.REGION}",
        _project(project),
        f"--format={SERVICE_FORMAT}",
    )


def jobs_listing(project: str) -> Argv:
    return ("gcloud", "run", "jobs", "list", f"--region={names.REGION}", _project(project), f"--format={JOB_FORMAT}")


def scheduler_listing(project: str) -> Argv:
    return (
        "gcloud",
        "scheduler",
        "jobs",
        "list",
        f"--location={names.REGION}",
        _project(project),
        f"--format={SCHEDULER_FORMAT}",
    )


def sql_listing(project: str) -> Argv:
    return ("gcloud", "sql", "instances", "list", _project(project), f"--format={SQL_FORMAT}")


def secrets_listing(project: str) -> Argv:
    return ("gcloud", "secrets", "list", _project(project), f"--format={SECRET_FORMAT}")


def repositories_listing(project: str) -> Argv:
    return (
        "gcloud",
        "artifacts",
        "repositories",
        "list",
        f"--location={names.REGION}",
        _project(project),
        f"--format={REPOSITORY_FORMAT}",
    )


def images_listing(project: str) -> Argv:
    return (
        "gcloud",
        "artifacts",
        "docker",
        "images",
        "list",
        f"{names.REGION}-docker.pkg.dev/{project}/{names.REPOSITORY}",
        "--include-tags",
        _project(project),
        f"--format={IMAGE_FORMAT}",
    )


def accounts_listing(project: str) -> Argv:
    return ("gcloud", "iam", "service-accounts", "list", _project(project), f"--format={ACCOUNT_FORMAT}")


def buckets_listing(project: str) -> Argv:
    return ("gcloud", "storage", "buckets", "list", _project(project), f"--format={BUCKET_FORMAT}")


def creation_audit(project: str) -> Argv:
    """The Admin Activity entries that created service accounts and scheduler jobs (free; kept 400 days)."""
    log = f"projects/{project}/logs/cloudaudit.googleapis.com%2Factivity"
    query = (
        f'logName="{log}" AND (protoPayload.methodName="{CREATE_ACCOUNT}" '
        f'OR protoPayload.methodName="{CREATE_SCHEDULER_JOB}")'
    )
    return (
        "gcloud",
        "logging",
        "read",
        query,
        _project(project),
        "--freshness=60d",
        "--limit=200",
        f"--format={AUDIT_FORMAT}",
    )


LISTINGS = {
    "services": services_listing,
    "jobs": jobs_listing,
    "scheduler_jobs": scheduler_listing,
    "sql_instances": sql_listing,
    "secrets": secrets_listing,
    "repositories": repositories_listing,
    "images": images_listing,
    "service_accounts": accounts_listing,
    "buckets": buckets_listing,
    "uptime_checks": monitoring.list_uptime_checks,
    "alert_policies": monitoring.list_alert_policies,
    "creation_audit": creation_audit,
}
MONITORING_LISTINGS = ("uptime_checks", "alert_policies")


def collect(live: Live) -> tuple[dict[str, Any], dict[str, str]]:
    """Runs every listing; returns the parsed listings and the reason for each that failed."""
    data: dict[str, Any] = {}
    errors: dict[str, str] = {}
    data["monitoring_api_enabled"] = True
    for key, build in LISTINGS.items():
        if key in MONITORING_LISTINGS:
            found, error, disabled = monitoring.parse_listing(live.run(build(live.project)))
            data["monitoring_api_enabled"] = data["monitoring_api_enabled"] and not disabled
            if error is not None:
                errors[key] = error
            data[key] = found
            continue
        parsed, error = live.json(build(live.project))
        if error is not None:
            errors[key] = error
        data[key] = parsed
    return data, errors


def defined_monitoring() -> tuple[frozenset[str], frozenset[str], str | None]:
    """The display names of the uptime check and alert policy that deploy/monitoring/ defines, and any reason
    the definitions could not be read (then nothing counts as defined)."""
    try:
        check = monitoring.load_uptime_check()
        policy = monitoring.load_alert_policy(check=check)
    except monitoring.DefinitionError as error:
        return frozenset(), frozenset(), str(error)
    return frozenset({str(check["display_name"])}), frozenset({str(policy["displayName"])}), None


def _monitoring_rows(data: Any, view: Any) -> list[dict[str, Any]]:
    rows = []
    for item in items(data):
        shown_item = view(item)
        rows.append(
            {
                "name": str(item.get("displayName") or ""),
                "id": shown_item.get("check_id") or shown_item.get("policy_id"),
                "labels": labels_of(item.get("userLabels")),
                "view": shown_item,
            }
        )
    return rows


def google_created(email: str) -> bool:
    return email.endswith(GOOGLE_ACCOUNT_SUFFIXES) or "@gcp-sa-" in email


def _service_rows(data: Any) -> list[dict[str, Any]]:
    rows = []
    for item in items(data):
        image = dig(item, "spec", "template", "spec", "containers", 0, "image")
        account = dig(item, "spec", "template", "spec", "serviceAccountName")
        rows.append(
            {
                "name": str(dig(item, "metadata", "name") or ""),
                "service_account": account_id(str(account)) if account else None,
                "labels": labels_of(dig(item, "metadata", "labels")),
                "created": dig(item, "metadata", "creationTimestamp"),
                "image_digest": digest_of(image),
                "revision": dig(item, "status", "latestReadyRevisionName"),
                "timeout_seconds": dig(item, "spec", "template", "spec", "timeoutSeconds"),
            }
        )
    return rows


def _job_rows(data: Any) -> list[dict[str, Any]]:
    rows = []
    for item in items(data):
        spec = dig(item, "spec", "template", "spec", "template", "spec")
        account = dig(spec, "serviceAccountName")
        rows.append(
            {
                "name": str(dig(item, "metadata", "name") or ""),
                "service_account": account_id(str(account)) if account else None,
                "labels": labels_of(dig(item, "metadata", "labels")),
                "created": dig(item, "metadata", "creationTimestamp"),
                "image_digest": digest_of(dig(spec, "containers", 0, "image")),
            }
        )
    return rows


def _scheduler_rows(data: Any, urls: Mapping[str, str]) -> list[dict[str, Any]]:
    rows = []
    for item in items(data):
        name = last_segment(str(item.get("name", "")))
        target = names.TICK_TARGET.get(name)
        url = urls.get(names.IMAGE_OF_SERVICE[target]) if target else None
        uri = dig(item, "httpTarget", "uri")
        rows.append(
            {
                "name": name,
                "schedule": item.get("schedule"),
                "time_zone": item.get("timeZone"),
                "state": item.get("state"),
                "method": dig(item, "httpTarget", "httpMethod"),
                "oidc_account": account_id(str(dig(item, "httpTarget", "oidcToken", "serviceAccountEmail") or "")),
                "target_is_tick_of": target if url and uri == f"{url}{names.TICK_PATH}" else None,
                "audience_is_target_url": bool(url) and dig(item, "httpTarget", "oidcToken", "audience") == url,
            }
        )
    return rows


def _sql_rows(data: Any) -> list[dict[str, Any]]:
    return [
        {
            "name": str(item.get("name", "")),
            "labels": labels_of(dig(item, "settings", "userLabels")),
            "created": item.get("createTime"),
            "tier": dig(item, "settings", "tier"),
            "edition": dig(item, "settings", "edition"),
            "availability": dig(item, "settings", "availabilityType"),
            "database_version": item.get("databaseVersion"),
            "state": item.get("state"),
        }
        for item in items(data)
    ]


def _named_rows(data: Any) -> list[dict[str, Any]]:
    """Secrets and repositories: the last segment of the resource name, labels and creation time."""
    return [
        {
            "name": last_segment(str(item.get("name", ""))),
            "labels": labels_of(item.get("labels")),
            "created": item.get("createTime"),
        }
        for item in items(data)
    ]


def _image_rows(data: Any) -> list[dict[str, Any]]:
    return [
        {
            "image": last_segment(str(item.get("package", ""))),
            "digest": item.get("version"),
            "tags": [str(tag) for tag in item.get("tags") or [] if isinstance(tag, str)],
            "created": item.get("createTime"),
        }
        for item in items(data)
    ]


def _account_rows(data: Any) -> list[dict[str, Any]]:
    return [
        {"email": str(item.get("email", "")), "disabled": bool(item.get("disabled"))}
        for item in items(data)
        if item.get("email")
    ]


def _bucket_rows(data: Any) -> list[dict[str, Any]]:
    return [
        {
            "name": str(item.get("name", "")),
            "labels": labels_of(item.get("labels")),
            "created": item.get("creation_time"),
        }
        for item in items(data)
    ]


def _audit_times(data: Any, present: frozenset[str]) -> dict[str, str]:
    """The creation time of each present service account (account id) and scheduler job (job id).

    The project also logged the creation of resources that no longer exist (the M1 spike's accounts)
    and of Google's own accounts; only the names given count. A name created more than once counts
    from its latest creation, the one that made the present resource: the earliest entry of that
    operation (a scheduler job logs the start and the end of its creation seconds apart)."""
    moments: dict[str, list[datetime]] = {}
    for entry in items(data):
        method = dig(entry, "protoPayload", "methodName")
        if method == CREATE_ACCOUNT:
            key = account_id(str(dig(entry, "protoPayload", "response", "email") or ""))
        elif method == CREATE_SCHEDULER_JOB:
            key = last_segment(str(dig(entry, "protoPayload", "response", "name") or ""))
        else:
            continue
        moment = parse_time(entry.get("timestamp"))
        if key in present and moment is not None:
            moments.setdefault(key, []).append(moment)
    found = {}
    for key, times in moments.items():
        latest = max(times)
        found[key] = iso(min(moment for moment in times if (latest - moment).total_seconds() <= OPERATION_SECONDS))
    return found


def _labelled(labels: Mapping[str, str]) -> bool:
    return labels.get(names.LABEL_KEY) == names.LABEL_VALUE


def evaluate(
    data: Mapping[str, Any],
    errors: Mapping[str, str],
    *,
    project: str,
    number: str | None,
    urls: Mapping[str, str],
    record: Mapping[str, Any],
) -> tuple[list[Criterion], dict[str, Any]]:
    """The criteria of T-DEP-13 from the listings, and the inventory as it is written to the result."""
    services = _service_rows(data.get("services"))
    jobs = _job_rows(data.get("jobs"))
    scheduler = _scheduler_rows(data.get("scheduler_jobs"), urls)
    sql = _sql_rows(data.get("sql_instances"))
    secrets = _named_rows(data.get("secrets"))
    repositories = _named_rows(data.get("repositories"))
    images = _image_rows(data.get("images"))
    accounts = _account_rows(data.get("service_accounts"))
    buckets = _bucket_rows(data.get("buckets"))
    uptime = _monitoring_rows(data.get("uptime_checks"), monitoring.uptime_view)
    policies = _monitoring_rows(data.get("alert_policies"), monitoring.policy_view)
    defined_checks, defined_policies, definition_error = defined_monitoring()
    present = frozenset(
        [account_id(row["email"]) for row in accounts if account_id(row["email"]) in names.SERVICE_ACCOUNTS]
        + [row["name"] for row in scheduler if row["name"] in names.SCHEDULER_JOBS]
    )
    audit = _audit_times(data.get("creation_audit"), present)

    def listed(*keys: str) -> bool:
        return not any(key in errors for key in keys)

    criteria: list[Criterion] = []
    service_names = sorted(row["name"] for row in services)
    service_accounts = {row["name"]: row["service_account"] for row in services}
    wanted_accounts = {service: service for service in names.SERVICES}
    criteria.append(
        Criterion(
            "services",
            "3 Cloud Run services (not the instances resource) with 3 distinct service accounts",
            (
                service_names == sorted(names.SERVICES)
                and service_accounts == wanted_accounts
                and len(set(service_accounts.values())) == 3
            )
            if listed("services")
            else None,
            {"services": service_names, "service_accounts": service_accounts},
            None if listed("services") else errors["services"],
        )
    )
    criteria.append(
        Criterion(
            "sql_instance",
            "1 Cloud SQL instance",
            [row["name"] for row in sql] == [names.SQL_INSTANCE] if listed("sql_instances") else None,
            {"instances": [row["name"] for row in sql]},
            None if listed("sql_instances") else errors["sql_instances"],
        )
    )
    secret_names = sorted(row["name"] for row in secrets)
    criteria.append(
        Criterion(
            "secrets",
            "the secrets of deploy/ exist",
            set(names.ALL_SECRETS) <= set(secret_names) if listed("secrets") else None,
            {"expected": sorted(names.ALL_SECRETS), "found": secret_names},
            None if listed("secrets") else errors["secrets"],
        )
    )
    scheduler_ok = sorted(row["name"] for row in scheduler) == sorted(names.SCHEDULER_JOBS) and all(
        row["target_is_tick_of"] == names.TICK_TARGET[row["name"]]
        and row["audience_is_target_url"]
        and row["oidc_account"] == names.SCHED
        and row["schedule"] == names.TICK_SCHEDULE
        for row in scheduler
    )
    criteria.append(
        Criterion(
            "scheduler_jobs",
            "the scheduler jobs exist, each a POST to its service's tick with an OIDC token of the scheduler",
            scheduler_ok if listed("scheduler_jobs") and len(urls) >= 2 else None,
            {"jobs": scheduler},
            None
            if listed("scheduler_jobs") and len(urls) >= 2
            else "the listing or the service URLs could not be read",
        )
    )

    # Naming and labels: the types that take labels must carry app=csci599-a4.
    unnamed: list[str] = []
    unlabelled: list[str] = []
    labelled_types = (
        ("Cloud Run service", services),
        ("Cloud Run job", jobs),
        ("Cloud SQL instance", sql),
        ("secret", secrets),
        ("Artifact Registry repository", repositories),
    )
    for kind, rows in labelled_types:
        for row in rows:
            if not row["name"].startswith(names.PREFIX):
                unnamed.append(f"{kind} {row['name']}")
            if not _labelled(row["labels"]):
                unlabelled.append(f"{kind} {row['name']}")
    a4_accounts = [row for row in accounts if not google_created(row["email"])]
    unnamed += [
        f"service account {account_id(row['email'])}"
        for row in a4_accounts
        if not account_id(row["email"]).startswith(names.PREFIX)
    ]
    unnamed += [f"scheduler job {row['name']}" for row in scheduler if not row["name"].startswith(names.PREFIX)]
    for kind, rows in (("uptime check", uptime), ("alert policy", policies)):
        for row in rows:
            if not row["name"].startswith(names.PREFIX):
                unnamed.append(f"{kind} {row['name'] or row['id']}")
            if not _labelled(row["labels"]):
                unlabelled.append(f"{kind} {row['name'] or row['id']}")
    naming_listed = listed(
        "services", "jobs", "sql_instances", "secrets", "repositories", "service_accounts", *MONITORING_LISTINGS
    )
    criteria.append(
        Criterion(
            "named_and_labelled",
            "all named csci599-a4 and labelled app=csci599-a4 where allowed",
            not unnamed and not unlabelled if naming_listed and listed("scheduler_jobs") else None,
            {
                "not_named": unnamed,
                "not_labelled": unlabelled,
                "types_without_labels": ["service account", "Cloud Scheduler job"],
                "accepted_deviation": {"what": BUCKET_DEVIATION, "buckets": [row["name"] for row in buckets]},
            },
            None if naming_listed else "a listing failed",
        )
    )

    # Nothing that deploy/ does not define.
    defined_buckets = set(names.build_buckets(project, number or names.PROJECT_NUMBER_PLACEHOLDER))
    undefined = (
        [f"Cloud Run service {name}" for name in service_names if name not in names.SERVICES]
        + [f"Cloud Run job {row['name']}" for row in jobs if row["name"] not in (*names.JOBS, *names.TRANSIENT_JOBS)]
        + [f"scheduler job {row['name']}" for row in scheduler if row["name"] not in names.SCHEDULER_JOBS]
        + [f"Cloud SQL instance {row['name']}" for row in sql if row["name"] != names.SQL_INSTANCE]
        + [f"secret {name}" for name in secret_names if name not in (*names.ALL_SECRETS, *names.OPTIONAL_SECRETS)]
        + [f"repository {row['name']}" for row in repositories if row["name"] != names.REPOSITORY]
        + [f"image {row['image']}" for row in images if row["image"] not in names.IMAGES]
        + [
            f"service account {account_id(row['email'])}"
            for row in a4_accounts
            if account_id(row["email"]) not in names.SERVICE_ACCOUNTS
        ]
        + [f"bucket {row['name']}" for row in buckets if row["name"] not in defined_buckets]
        + [f"uptime check {row['name'] or row['id']}" for row in uptime if row["name"] not in defined_checks]
        + [f"alert policy {row['name'] or row['id']}" for row in policies if row["name"] not in defined_policies]
    )
    every_listing = listed(*(key for key in LISTINGS if key != "creation_audit"))
    criteria.append(
        Criterion(
            "nothing_undefined",
            "0 resources not defined in deploy/",
            not undefined and number is not None if every_listing else None,
            {
                "not_defined": undefined,
                "monitoring_definitions_error": definition_error,
                "google_created_service_accounts": [
                    "<project-number>-compute (Compute Engine default)"
                    if row["email"].endswith("@developer.gserviceaccount.com")
                    else account_id(row["email"])
                    for row in accounts
                    if google_created(row["email"])
                ],
            },
            None
            if every_listing and number is not None
            else "a listing failed or the project number (which names the logs bucket) is unknown",
        )
    )

    # The running digests against the deploy record.
    recorded_images = record.get("images")
    recorded: Mapping[str, Any] = recorded_images if isinstance(recorded_images, Mapping) else {}
    running = {
        names.IMAGE_OF_SERVICE[row["name"]]: row["image_digest"] for row in services if row["name"] in names.SERVICES
    }
    running.update({names.IMAGE_OF_JOB[row["name"]]: row["image_digest"] for row in jobs if row["name"] in names.JOBS})
    in_repository = {(row["image"], row["digest"]) for row in images}
    digest_rows = {
        image: {
            "record": recorded.get(image),
            "running": running.get(image),
            "in_repository": (image, recorded.get(image)) in in_repository,
        }
        for image in names.IMAGES
    }
    criteria.append(
        Criterion(
            "digests",
            "the running image digests equal the deploy record",
            all(
                row["record"] and row["record"] == row["running"] and row["in_repository"]
                for row in digest_rows.values()
            )
            if listed("services", "jobs", "images")
            else None,
            {"images": digest_rows, "build_id": record.get("build_id")},
        )
    )

    # The billing window: the earliest creation time of the deployed resources.
    created: dict[str, str] = {}
    for kind, rows in (*labelled_types, ("bucket", buckets)):
        for row in rows:
            moment = parse_time(row.get("created"))
            if moment is not None:
                created[f"{kind} {row['name']}"] = iso(moment)
    for key, moment_text in audit.items():
        kind = "scheduler job" if key in names.SCHEDULER_JOBS else "service account"
        created[f"{kind} {key}"] = moment_text
    earliest = min(created.items(), key=lambda pair: pair[1]) if created else None
    missing_times = [f"service account {account}" for account in names.SERVICE_ACCOUNTS if account not in audit] + [
        f"scheduler job {job}" for job in names.SCHEDULER_JOBS if job not in audit
    ]
    criteria.append(
        Criterion(
            "billing_window_start",
            "the first creation time is stored as billing_window_start",
            earliest is not None and not missing_times if every_listing else None,
            {
                "billing_window_start": earliest[1] if earliest else None,
                "first_resource": earliest[0] if earliest else None,
                "creation_times": dict(sorted(created.items(), key=lambda pair: pair[1])),
                "without_a_creation_time": missing_times,
                "deploy_record_billing_window_start_utc": record.get("billing_window_start_utc"),
            },
            None
            if not missing_times
            else "the audit log gave no creation time for these, so the earliest may be earlier than shown",
        )
    )
    inventory = {
        "services": services,
        "jobs": jobs,
        "scheduler_jobs": scheduler,
        "sql_instances": sql,
        "secrets": secrets,
        "repositories": repositories,
        "images": images,
        "service_accounts": [
            {
                "account": "<project-number>-compute (Compute Engine default)"
                if row["email"].endswith("@developer.gserviceaccount.com")
                else account_id(row["email"]),
                "disabled": row["disabled"],
                "google_created": google_created(row["email"]),
            }
            for row in accounts
        ],
        "buckets": buckets,
        "uptime_checks": [row["view"] for row in uptime],
        "alert_policies": [row["view"] for row in policies],
        "monitoring_api_enabled": data.get("monitoring_api_enabled"),
        "listing_errors": dict(errors),
    }
    return criteria, inventory


def run(live: Live, record_path: Path = DEPLOY_RECORD) -> dict[str, Any]:
    """Reads the project and returns the result record of T-DEP-13."""
    live.read_number()
    live.read_urls()
    record = load_deploy_record(record_path)
    data, errors = collect(live)
    criteria, inventory = evaluate(
        data, errors, project=live.project, number=live.number, urls=live.urls, record=record
    )
    billing: Any = next((c.measured for c in criteria if c.id == "billing_window_start"), {})
    return result(
        CHECK,
        "inventory",
        criteria,
        method="live check: value-free gcloud listings of the project compared with deploy/ and the deploy record",
        deploy_record=record_path.as_posix(),
        billing_window_start=billing.get("billing_window_start") if isinstance(billing, Mapping) else None,
        inventory=inventory,
        reads=live.reads,
    )
