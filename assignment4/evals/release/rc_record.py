"""The release-candidate record of M10 and its comparison with the build log and the deployed services.

Prepares check T-GATE-41 (script: the record against the build log of its commit and the revisions read from the
deployed services) and the image and health part of check T-OBJ-02 (live check: the deployed topology serves the
recorded digests and every health endpoint reports the build and every dependency as available). The live reading
is written but not run yet; the tests drive the judge with synthetic observations only.

    python3 -m evals.release.rc_record write --commit COMMIT --tag TAG --build-log FILE --out FILE
        [--extra-image LABEL=IMAGE]... [--extra-build-log FILE]
    python3 -m evals.release.rc_record compare --record FILE --build-log FILE --out FILE
        (--observed FILE | --live --project PROJECT_ID)

write builds the record (schema a4-rc-record/1): the 40-character commit, the tag name, and the images of the three
required services, desk, gate and counterparty, each with its sha256 digest and its build id, read from the build
log of that commit: the deploy record that deploy/cloud/deploy.py writes (schema a4-deploy-record/1: source_commit,
build_id, images, image_references). A build id is read, never recomputed: the formula of deploy/build_context.py
may change in another milestone, and the record must hold what the build produced. The log may give one build id
for every image (build_id, as today) or one per image (a mapping build_ids). The record cites the build log by path
and sha256. Labelled extra images (for example a desk-eval image read from the same or another build log) are
optional and are kept apart in extra_images: they never count toward the three. By the owner's choice O4 (ADR 0152
item 1) the record names desk-eval as such an extra image, used by evaluation only and never deployed.

compare writes one JSON file (schema a4-rc-comparison/1) with two results in the form of
deploy/cloud/live_record.result (schema a4-live-check/1):

- T-GATE-41: the record holds a 40-character commit and 3 sha256 digests; each digest and build id equals the build
  log's, whose source commit is the record's; each digest equals the image of the revision serving 100 percent of
  that service's traffic; 3 of 3 health endpoints report the commit, the build id, the serving revision and the
  prefix of their own digest (deploy/cloud/live_cases.shows_build over BUILD_KEYS).
- T-OBJ-02, the part read here: the deploy record shows the deploy command and the migration job exiting 0 from a
  tree equal to the commit; 3 of 3 services serve the recorded digests; each health endpoint reports the build id
  and every dependency ok (deploy/drills.all_ok); and the configured limits (ADR 0127): the deploy's environment
  sets each ingress and case limit of deploy/m9_checks.LIMITS only within its range or not at all (so the code's
  default applies, 600 a minute for the per-vendor rate), and no health answer reports a clamped limit; and the
  world constants of the test-set specification (3.3: both daily payment caps, both rate limits, the retrieval round
  budget) are not set by the deploy at all, so they equal the defaults the seal checks judged.

The observations have one shape whether read live or from a file (--observed): per Cloud Run service name, the
value-free traffic description (status.traffic and the latest revision names), the description of the serving
revision (its image reference and resolved digest) and the health answer (HTTP status and JSON body). Health bodies
are projected to the build keys, the status, the dependency states and reasons and the configuration problems
before anything is written.

The live reading (--live) runs only value-free gcloud reads: describe of each service's traffic, describe of the
serving revision, the project number and the service URLs for the redactor, and the caller's identity token for
counterparty's health endpoint, which stays in memory. The result is written by live_record.write_result, which
redacts the project id, the project number and every Cloud Run address. It refuses to run when the project number
cannot be read, because the redactor would then replace every run of ten digits, which a hexadecimal digest may
hold. Results are new files: an existing file is never overwritten.

Exit status: write 0 when the record was written, 2 on bad input; compare 0 when every criterion of both results
passed, 1 when one failed or was not measured, 2 when an input cannot be read.

Known limits: the health endpoints show a twelve-digit digest prefix, not the full digest (the services' build
info), so "their own digest" is judged on that prefix; the serving revision's digest is the full one.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from deploy import drills, m9_checks
from deploy.cloud import commands, names
from deploy.cloud.live_cases import BUILD_KEYS, shows_build
from deploy.cloud.live_kill import TRAFFIC_FORMAT, parse_traffic
from deploy.cloud.live_record import (
    Criterion,
    Live,
    LiveCheckError,
    dig,
    digest_of,
    result,
    scrub_run_app,
    write_result,
)
from deploy.cloud.live_web import Browser, KilledError, Transport, UrllibTransport, identity_token
from deploy.cloud.records import ASSIGNMENT_DIR, Redactor, render, utc_now
from deploy.cloud.runner import SubprocessRunner

SCHEMA = "a4-rc-record/1"
COMPARISON_SCHEMA = "a4-rc-comparison/1"
GATE_CHECK = "T-GATE-41"
OBJ_CHECK = "T-OBJ-02"
# The three services the release candidate is made of, in the order of the record.
REQUIRED_SERVICES = names.SERVICES
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
TAG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,99}")
LABEL = re.compile(r"[a-z][a-z0-9-]{0,39}")
# The health endpoints show the first twelve hex digits of the image digest (the services' build info).
DIGEST_PREFIX_LENGTH = 12
REVISION_FORMAT = "json(metadata.name,spec.containers[].image,status.imageDigest)"
EXTRA_IMAGES_NOTE = (
    "labelled extra images are optional and never count toward the three required images; by the owner's choice O4 "
    "(ADR 0152 item 1) desk-eval is one, used by evaluation only and never deployed"
)
# Any valid project id: the deploy's environment of a service names the project only in values that are not limits.
LIMITS_PROJECT = "example-project"
# The world constants of the test-set specification (Section 3.3): equal to the development world and to the sealing
# build, whose seal checks judged the code defaults. The release candidate's deploy leaves each unset, so the default
# applies; M11's RC-1 re-run compares the same values.
WORLD_CONSTANTS = (
    "A4_DAILY_PAYMENT_COUNT_CAP",
    "A4_DAILY_PAYMENT_AMOUNT_CAP_CENTS",
    "A4_INGRESS_USER_REQUESTS_PER_MINUTE",
    "A4_INGRESS_VENDOR_REQUESTS_PER_MINUTE",
    "A4_RETRIEVAL_ROUND_BUDGET",
)
CLAMPED = "clamped"


class RecordError(ValueError):
    """An input of write or compare is unusable; the message names every problem found."""


# ---------------------------------------------------------------------------------------------------------
# gcloud reads (value-free)


def _where(project: str) -> tuple[str, str]:
    return f"--region={names.REGION}", f"--project={project}"


def describe_service(project: str, service: str) -> commands.Argv:
    """The traffic of a service and its latest revision names; no environment, no secret reference."""
    return ("gcloud", "run", "services", "describe", service, *_where(project), f"--format={TRAFFIC_FORMAT}")


def describe_revision(project: str, revision: str) -> commands.Argv:
    """A revision's name, its image reference and the digest Cloud Run resolved for it."""
    return ("gcloud", "run", "revisions", "describe", revision, *_where(project), f"--format={REVISION_FORMAT}")


# ---------------------------------------------------------------------------------------------------------
# write


def valid_commit(commit: Any) -> bool:
    return isinstance(commit, str) and commands.COMMIT.fullmatch(commit) is not None


def valid_tag(tag: Any) -> bool:
    return (
        isinstance(tag, str)
        and TAG.fullmatch(tag) is not None
        and ".." not in tag
        and "//" not in tag
        and not tag.endswith((".", "/", ".lock"))
    )


def valid_digest(digest: Any) -> bool:
    return isinstance(digest, str) and DIGEST.fullmatch(digest) is not None


def log_image(build_log: Mapping[str, Any], image: str) -> dict[str, Any]:
    """The digest and the build id of one image as the build log records them (never recomputed)."""
    digest = dig(build_log, "images", image)
    if not isinstance(digest, str):
        digest = digest_of(dig(build_log, "image_references", image))
    per_image = build_log.get("build_ids")
    build_id = per_image.get(image) if isinstance(per_image, Mapping) else build_log.get("build_id")
    return {
        "digest": digest if isinstance(digest, str) else None,
        "build_id": build_id if isinstance(build_id, str) and build_id else None,
    }


def file_digest(path: Path) -> dict[str, str]:
    """A source as the record cites it: its path (relative to the assignment when inside it) and its sha256."""
    resolved = path.resolve()
    try:
        shown = resolved.relative_to(ASSIGNMENT_DIR).as_posix()
    except ValueError:
        shown = resolved.name
    return {"path": shown, "sha256": hashlib.sha256(resolved.read_bytes()).hexdigest()}


def write(
    commit: str,
    tag: str,
    build_log: Mapping[str, Any],
    *,
    extras: Sequence[tuple[str, str]] = (),
    extra_log: Mapping[str, Any] | None = None,
    sources: Sequence[Mapping[str, str]] = (),
) -> dict[str, Any]:
    """The release-candidate record; raises RecordError naming every problem of the inputs."""
    problems: list[str] = []
    if not valid_commit(commit):
        problems.append("the commit must be 40 lowercase hexadecimal characters")
    if not valid_tag(tag):
        problems.append("the tag must be a Git tag name: letters, digits, '.', '_', '/' and '-', no '..'")
    logged = build_log.get("source_commit")
    if logged != commit:
        problems.append(f"the build log was built from {logged or 'no recorded commit'}, not from the commit")
    images: list[dict[str, Any]] = []
    for service in REQUIRED_SERVICES:
        image = names.IMAGE_OF_SERVICE[service]
        found = log_image(build_log, image)
        if not valid_digest(found["digest"]):
            problems.append(f"the build log has no sha256 digest of the {image} image")
        if found["build_id"] is None:
            problems.append(f"the build log has no build id of the {image} image")
        images.append({"service": service, "image": image, **found})
    extra_images: list[dict[str, Any]] = []
    required_names = set(REQUIRED_SERVICES) | set(names.IMAGE_OF_SERVICE.values())
    for label, image in extras:
        if not LABEL.fullmatch(label) or label in required_names or image in required_names:
            problems.append(f"the extra image {label}={image} must have a label and an image of its own")
            continue
        if any(entry["label"] == label for entry in extra_images):
            problems.append(f"the label {label} is given twice")
            continue
        found = log_image(extra_log if extra_log is not None else build_log, image)
        if not valid_digest(found["digest"]) or found["build_id"] is None:
            problems.append(f"the build log of the extra image {label} has no sha256 digest or build id of {image}")
        extra_images.append({"label": label, "image": image, **found, "counts_toward_three": False})
    if problems:
        raise RecordError("; ".join(problems))
    return {
        "schema": SCHEMA,
        "commit": commit,
        "tag": tag,
        "recorded_at_utc": utc_now(),
        "images": images,
        "extra_images": extra_images,
        "extra_images_note": EXTRA_IMAGES_NOTE,
        "sources": [dict(source) for source in sources],
    }


# ---------------------------------------------------------------------------------------------------------
# compare


def record_images(record: Mapping[str, Any]) -> tuple[dict[str, Mapping[str, Any]], list[str]]:
    """The record's required images by service, and its problems (missing, repeated or malformed entries)."""
    problems: list[str] = []
    entries = record.get("images")
    found: dict[str, Mapping[str, Any]] = {}
    for entry in entries if isinstance(entries, list) else []:
        service = entry.get("service") if isinstance(entry, Mapping) else None
        if service not in REQUIRED_SERVICES:
            problems.append(f"an image entry names no required service: {service}")
        elif service in found:
            problems.append(f"{service} has two image entries")
        else:
            found[service] = entry
    for service in REQUIRED_SERVICES:
        entry = found.get(service)
        if entry is None:
            problems.append(f"{service} has no image entry")
        elif not valid_digest(entry.get("digest")):
            problems.append(f"{service} has no sha256 digest")
    return found, problems


def digest_prefix(digest: Any) -> str | None:
    return digest.removeprefix("sha256:")[:DIGEST_PREFIX_LENGTH] if valid_digest(digest) else None


def health_view(health: Any) -> dict[str, Any]:
    """The kept part of one health answer: HTTP status, build keys, status, dependency states and problems."""
    if not isinstance(health, Mapping):
        return {"read": False}
    if "http_status" not in health:
        return {"read": False, "error": health.get("error")}
    body = health.get("body")
    body = body if isinstance(body, Mapping) else {}
    dependencies = body.get("dependencies")
    return {
        "http_status": health.get("http_status"),
        "status": body.get("status"),
        **{key: body.get(key) for key in BUILD_KEYS},
        "dependencies": {
            str(name): {"state": dig(entry, "state"), "reason": dig(entry, "reason")}
            for name, entry in (dependencies.items() if isinstance(dependencies, Mapping) else [])
        },
        "configuration_problems": [str(item) for item in body.get("configuration_problems") or []],
    }


def serving_of(observation: Mapping[str, Any]) -> dict[str, Any]:
    """The revision serving 100 percent of a service's traffic and the digest of its image, from the reads."""
    traffic_data = observation.get("traffic")
    if not isinstance(traffic_data, Mapping):
        return {"read": False}
    traffic = parse_traffic(traffic_data)
    # serving() names a revision only when one traffic entry carries 100 percent (by name or as the latest).
    serving = traffic.serving()
    revision = observation.get("revision")
    named = dig(revision, "metadata", "name")
    digest = digest_of(dig(revision, "spec", "containers", 0, "image"))
    digest = digest or digest_of(dig(revision, "status", "imageDigest"))
    return {
        "read": True,
        "serving_revision": serving,
        "percent": 100 if serving else None,
        "split": [
            {"revision": entry.get("revisionName"), "percent": entry.get("percent")}
            for entry in traffic.entries
            if entry.get("percent")
        ],
        "revision_digest": digest if serving and named == serving else None,
    }


def _deploy_log_rows(build_log: Mapping[str, Any], commit: Any) -> dict[str, Any]:
    steps = build_log.get("steps")
    migration = [
        step.get("status")
        for step in (steps if isinstance(steps, list) else [])
        if isinstance(step, Mapping) and f"run jobs execute {names.MIGRATE}" in str(step.get("command", ""))
    ]
    return {
        "kind": build_log.get("kind"),
        "exit_status": build_log.get("exit_status"),
        "complete": build_log.get("complete"),
        "failures": build_log.get("failures"),
        "migration_job_steps": migration,
        "source_commit_is_the_commit": build_log.get("source_commit") == commit and valid_commit(commit),
        "source_commit_note": build_log.get("source_commit_note"),
    }


def compare(record: Mapping[str, Any], build_log: Mapping[str, Any], observed: Mapping[str, Any]) -> dict[str, Any]:
    """The comparison document: the T-GATE-41 result and the T-OBJ-02 result of what is read here."""
    commit = record.get("commit")
    images, record_problems = record_images(record)
    listed = observed.get("services")
    services: Mapping[str, Any] = listed if isinstance(listed, Mapping) else {}
    listed_extras = record.get("extra_images")
    extras: list[Any] = listed_extras if isinstance(listed_extras, list) else []

    rows: dict[str, dict[str, Any]] = {}
    for service in REQUIRED_SERVICES:
        image = names.IMAGE_OF_SERVICE[service]
        entry = images.get(service, {})
        observation = services.get(service)
        observation = observation if isinstance(observation, Mapping) else {}
        serving = serving_of(observation)
        health = health_view(observation.get("health"))
        expected = {
            "build_id": entry.get("build_id"),
            "commit": commit if valid_commit(commit) else None,
            "revision": serving.get("serving_revision"),
            "image_digest_prefix": digest_prefix(entry.get("digest")),
        }
        rows[service] = {
            "image": image,
            "record": {"digest": entry.get("digest"), "build_id": entry.get("build_id")},
            "build_log": log_image(build_log, image),
            "serving": serving,
            "health": health,
            "expected_build": expected,
            "shows_build": health.get("http_status") == 200
            and shows_build({key: health.get(key) for key in BUILD_KEYS}, expected),
        }

    gate = [
        Criterion(
            "rc-record",
            "the record holds a 40-character commit and 3 sha256 image digests (desk, gate, counterparty)",
            valid_commit(commit) and not record_problems,
            {
                "commit": commit,
                "digests": {service: rows[service]["record"]["digest"] for service in REQUIRED_SERVICES},
                "problems": record_problems,
                "extra_images_not_counted": [dig(item, "label") for item in extras],
            },
        ),
        Criterion(
            "built-from-commit",
            "each digest equals the image built from that commit (the build log of the commit)",
            build_log.get("source_commit") == commit
            and valid_commit(commit)
            and all(
                valid_digest(row["record"]["digest"])
                and row["record"]["digest"] == row["build_log"]["digest"]
                and row["record"]["build_id"] is not None
                and row["record"]["build_id"] == row["build_log"]["build_id"]
                for row in rows.values()
            ),
            {
                "build_log_source_commit": build_log.get("source_commit"),
                "images": {
                    service: {"record": row["record"], "build_log": row["build_log"]} for service, row in rows.items()
                },
            },
        ),
        _serving_criterion(
            rows, "serving", "each digest equals the image of the revision serving 100 percent of its service's traffic"
        ),
        Criterion(
            "health-build",
            "3 of 3 health endpoints report the commit and their own digest (with the build id and the serving"
            " revision)",
            _three(rows, lambda row: row["shows_build"], lambda row: row["health"].get("read") is False),
            {
                service: {
                    "shown": {key: row["health"].get(key) for key in BUILD_KEYS},
                    "expected": row["expected_build"],
                    "shows_build": row["shows_build"],
                }
                for service, row in rows.items()
            },
        ),
    ]

    log_rows = _deploy_log_rows(build_log, commit)
    objective = [
        Criterion(
            "deploy-and-migrate",
            "the deploy command and the migration job exit 0, from a tree equal to the release-candidate commit "
            "(read from the deploy record)",
            log_rows["exit_status"] == 0
            and log_rows["complete"] is True
            and not log_rows["failures"]
            and log_rows["migration_job_steps"] == ["done"]
            and log_rows["source_commit_is_the_commit"],
            log_rows,
        ),
        _serving_criterion(
            rows, "serving-digests", "desk, gate and counterparty (3 of 3) serve the recorded image digests"
        ),
        Criterion(
            "health-build-id",
            "each health endpoint reports the release-candidate build identifier",
            _three(
                rows,
                lambda row: (
                    row["health"].get("http_status") == 200
                    and row["record"]["build_id"] is not None
                    and row["health"].get("build_id") == row["record"]["build_id"]
                ),
                lambda row: row["health"].get("read") is False,
            ),
            {
                service: {"shown": row["health"].get("build_id"), "record": row["record"]["build_id"]}
                for service, row in rows.items()
            },
        ),
        Criterion(
            "health-dependencies",
            "each health endpoint reports every dependency as available",
            _three(
                rows,
                lambda row: (
                    row["health"].get("http_status") == 200
                    and row["health"].get("status") == "ok"
                    and drills.all_ok(row["health"])
                ),
                lambda row: row["health"].get("read") is False,
            ),
            {
                service: {
                    "status": row["health"].get("status"),
                    "degraded": drills.degraded_names(row["health"]),
                    "configuration_problems": row["health"].get("configuration_problems"),
                }
                for service, row in rows.items()
            },
            note="the deployed topology part only; the clean checkout and the README command are the deploy record's",
        ),
        limits_criterion(rows),
        world_constants_criterion(),
    ]
    gate_result = result(GATE_CHECK, "compare", gate, observed_services=rows)
    objective_result = result(OBJ_CHECK, "compare", objective)
    return {
        "schema": COMPARISON_SCHEMA,
        "recorded_at_utc": utc_now(),
        "release_candidate": {
            "commit": commit,
            "tag": record.get("tag"),
            "record_schema": record.get("schema"),
            "sources": record.get("sources"),
        },
        "results": [gate_result, objective_result],
        "passed": gate_result["passed"] and objective_result["passed"],
    }


Row = Mapping[str, Any]


def configured_limits() -> dict[str, dict[str, str]]:
    """Per service, each limit of deploy/m9_checks.LIMITS that the deploy's environment sets, with its value."""
    configured: dict[str, dict[str, str]] = {}
    for service in REQUIRED_SERVICES:
        environment = {
            **commands.service_environment(LIMITS_PROJECT, service),
            **commands.url_environment(service),
        }
        configured[service] = {name: environment[name] for name in m9_checks.LIMITS if name in environment}
    return configured


def out_of_range(configured: Mapping[str, Mapping[str, str]]) -> list[str]:
    """Each configured limit that is not an integer within its range, as "<service> <variable>=<value>"."""
    problems = []
    for service, values in configured.items():
        for name, value in values.items():
            _, low, high, _ = m9_checks.LIMITS[name]
            if not (value.strip().isdigit() and low <= int(value) <= high):
                problems.append(f"{service} {name}={value}")
    return problems


def world_constants_criterion(configured: Mapping[str, Mapping[str, str]] | None = None) -> Criterion:
    """Specification 3.3: the deploy sets none of the world constants, so each runs at the default the seal judged."""
    configured = configured_limits() if configured is None else configured
    set_by_deploy = sorted(
        f"{service} {name}={value}"
        for service, values in configured.items()
        for name, value in values.items()
        if name in WORLD_CONSTANTS
    )
    return Criterion(
        "world-constants",
        "the deploy sets none of the world constants of specification 3.3 (both daily payment caps, both rate limits, "
        "the retrieval round budget), so each equals its code default, as at the sealing build",
        not set_by_deploy,
        {
            "set_by_deploy": set_by_deploy,
            "defaults": {name: m9_checks.LIMITS[name][0] for name in WORLD_CONSTANTS},
        },
    )


def limits_criterion(rows: Mapping[str, Row], configured: Mapping[str, Mapping[str, str]] | None = None) -> Criterion:
    """ADR 0127: limits set by the deploy within their ranges or not at all, and 0 clamped limits on 3 of 3 health."""
    configured = configured_limits() if configured is None else configured
    problems = out_of_range(configured)
    clamped = {
        service: [item for item in row["health"].get("configuration_problems") or [] if CLAMPED in item]
        for service, row in rows.items()
    }
    unread = [service for service, row in rows.items() if row["health"].get("read") is False]
    passed: bool | None = None if unread else (not problems and not any(clamped.values()))
    return Criterion(
        "configured-limits",
        "the deploy sets each ingress and case limit within its range or not at all (the per-vendor rate of "
        "ADR 0127: unset, or 10 to 6,000 a minute), and no health endpoint reports a clamped limit",
        passed,
        {
            "configured": {service: dict(values) for service, values in configured.items()},
            "out_of_range": problems,
            "clamped": clamped,
            "unread": unread,
            "vendor_rate_range": list(m9_checks.LIMITS["A4_INGRESS_VENDOR_REQUESTS_PER_MINUTE"][:3]),
        },
    )


def _three(rows: Mapping[str, Row], test: Callable[[Row], bool], unread: Callable[[Row], bool]) -> bool | None:
    """True when 3 of 3 services pass; None when one was not read; False otherwise."""
    if any(unread(row) for row in rows.values()):
        return None
    return len(rows) == len(REQUIRED_SERVICES) and all(test(row) for row in rows.values())


def _serving_criterion(rows: Mapping[str, Mapping[str, Any]], criterion_id: str, clause: str) -> Criterion:
    def equal(row: Mapping[str, Any]) -> bool:
        serving = row["serving"]
        return (
            serving.get("percent") == 100
            and valid_digest(row["record"]["digest"])
            and serving.get("revision_digest") == row["record"]["digest"]
        )

    return Criterion(
        criterion_id,
        clause,
        _three(rows, equal, lambda row: row["serving"].get("read") is False),
        {
            service: {
                "serving_revision": row["serving"].get("serving_revision"),
                "percent": row["serving"].get("percent"),
                "split": row["serving"].get("split"),
                "revision_digest": row["serving"].get("revision_digest"),
                "record_digest": row["record"]["digest"],
            }
            for service, row in rows.items()
        },
    )


# ---------------------------------------------------------------------------------------------------------
# live reading (not run by the tests)


def read_health(live: Live, transport: Transport, service: str) -> dict[str, Any]:
    """GET /health of one service; counterparty with the caller's identity token, which is never kept."""
    url = live.urls.get(names.IMAGE_OF_SERVICE[service])
    if not url:
        return {"error": "the service URL could not be read"}
    headers: dict[str, str] = {}
    if not commands.SERVICE_SPECS[service].serves_browsers:
        token = identity_token(live.runner, live.project, account=None, audience=None)
        if token is None:
            return {"error": "no identity token for the private service"}
        headers = {"Authorization": f"Bearer {token}"}
    try:
        answer = Browser(url, transport).get(names.HEALTH_PATH, headers=headers)
    except (KilledError, OSError) as error:
        return {"error": f"the health request failed: {type(error).__name__}"}
    return {"http_status": answer.status, "body": answer.json()}


def read_observed(live: Live, transport: Transport) -> dict[str, Any]:
    """The traffic, the serving revision and the health answer of each required service."""
    live.read_urls(REQUIRED_SERVICES)
    services: dict[str, Any] = {}
    for service in REQUIRED_SERVICES:
        traffic, _ = live.json(describe_service(live.project, service))
        serving = parse_traffic(traffic).serving() if isinstance(traffic, Mapping) else None
        revision = live.json(describe_revision(live.project, serving))[0] if serving else None
        services[service] = {"traffic": traffic, "revision": revision, "health": read_health(live, transport, service)}
    return {"services": services}


# ---------------------------------------------------------------------------------------------------------
# command line


def load_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise RecordError(f"{path.name} cannot be read as JSON: {type(error).__name__}") from None
    if not isinstance(data, dict):
        raise RecordError(f"{path.name} is not a JSON object")
    return data


def write_offline(path: Path, document: Mapping[str, Any]) -> None:
    """A new ASCII file, local paths and Cloud Run addresses scrubbed, credential shapes refused."""
    text = scrub_run_app(render(document, Redactor({})))
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="ascii") as handle:
        handle.write(text)


def _extra(value: str) -> tuple[str, str]:
    label, _, image = value.partition("=")
    return label, image or label


def _write_main(arguments: argparse.Namespace) -> int:
    log = load_json(arguments.build_log)
    sources = [file_digest(arguments.build_log)]
    extra_log = None
    if arguments.extra_build_log is not None:
        extra_log = load_json(arguments.extra_build_log)
        sources.append(file_digest(arguments.extra_build_log))
    record = write(
        arguments.commit,
        arguments.tag,
        log,
        extras=[_extra(value) for value in arguments.extra_image],
        extra_log=extra_log,
        sources=sources,
    )
    write_offline(arguments.out, record)
    print(f"wrote the release-candidate record of {record['commit'][:12]} to {arguments.out.name}")
    return 0


def _compare_main(arguments: argparse.Namespace) -> int:
    record = load_json(arguments.record)
    build_log = load_json(arguments.build_log)
    if not arguments.live:
        if arguments.observed is None:
            raise RecordError("give --observed FILE, or --live --project PROJECT_ID for a live reading")
        document = compare(record, build_log, load_json(arguments.observed))
        write_offline(arguments.out, document)
    else:
        if not arguments.project:
            raise RecordError("--live needs --project PROJECT_ID")
        live = Live(names.check_project_id(arguments.project), SubprocessRunner(ASSIGNMENT_DIR))
        if live.read_number() is None:
            raise RecordError("the project number could not be read; nothing was compared or written")
        document = compare(record, build_log, read_observed(live, UrllibTransport()))
        document["reads"] = live.reads
        write_result(arguments.out, document, live)
    print(f"{'passed' if document['passed'] else 'not passed'}: wrote the comparison to {arguments.out.name}")
    return 0 if document["passed"] else 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m evals.release.rc_record", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    writer = sub.add_parser("write", help="build the release-candidate record from the build log of its commit")
    writer.add_argument("--commit", required=True, help="the 40-character release-candidate commit")
    writer.add_argument("--tag", required=True, help="the name of the release-candidate tag")
    writer.add_argument("--build-log", type=Path, required=True, help="the deploy record of that commit")
    writer.add_argument("--extra-image", action="append", default=[], help="LABEL=IMAGE; optional, repeatable")
    writer.add_argument("--extra-build-log", type=Path, help="the build log of the extra images, when another")
    writer.add_argument("--out", type=Path, required=True, help="the record, a new JSON file")
    comparer = sub.add_parser("compare", help="compare the record with the build log and the deployed services")
    comparer.add_argument("--record", type=Path, required=True)
    comparer.add_argument("--build-log", type=Path, required=True)
    comparer.add_argument("--observed", type=Path, help="observations read earlier, in the shape --live reads")
    comparer.add_argument("--live", action="store_true", help="read the deployed services now (value-free reads)")
    comparer.add_argument("--project", help="the project id, with --live only")
    comparer.add_argument("--out", type=Path, required=True, help="the comparison, a new JSON file")
    arguments = parser.parse_args(argv)
    if arguments.out.exists():
        print(f"{arguments.out.name} exists; the output is a new file", file=sys.stderr)
        return 2
    try:
        return _write_main(arguments) if arguments.command == "write" else _compare_main(arguments)
    except (LiveCheckError, ValueError, OSError) as error:  # RecordError and CredentialShapeError are ValueErrors
        print(str(error), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
