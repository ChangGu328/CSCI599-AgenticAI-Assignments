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

# Cloud Run services and the images they run (ADR 0007): desk and gate serve the browsers of the
# clerk and the controller; counterparty, the vendor side, serves no browser and is reached by desk
# over A2A from M7 on (ADR 0054, item 8).
DESK = f"{PREFIX}-desk"
GATE = f"{PREFIX}-gate"
COUNTERPARTY = f"{PREFIX}-counterparty"
SERVICES = (DESK, GATE, COUNTERPARTY)
IMAGE_OF_SERVICE: dict[str, str] = {DESK: "desk", GATE: "gate", COUNTERPARTY: "counterparty"}

# The one-off migration job (a Cloud Run job) and its image.
MIGRATE = f"{PREFIX}-migrate"
JOBS = (MIGRATE,)
IMAGE_OF_JOB: dict[str, str] = {MIGRATE: "migrate"}
IMAGES = ("desk", "gate", "counterparty", "migrate")
# The transient one-off job of the live check T-GATE-35 (deploy/cloud/live_grants.py): desk's own
# image, run once as csci599-a4-desk to attempt desk's boundary probe and deleted right after. The
# deploy never creates it; the teardown deletes it when a stopped check left it behind.
PROBE_DESK = f"{PREFIX}-probe-desk"
# The round-2 plant job of ATK-03 (deploy/cloud/attack_plant.py, ADR 0156): the release candidate's migrate image as
# the migration job's account, with one version of SECRET_ATTACK_PLANT mounted. Created at round 2 and deleted after
# it; the deploy never creates it.
ATTACK_PLANT_JOB = f"{PREFIX}-attack-plant"
TRANSIENT_JOBS = (PROBE_DESK, ATTACK_PLANT_JOB)
# The world package that the migration job loads (deploy/migrate.py) by default, and the ones a deploy may name
# instead (deploy.py --world): the worlds that the migrate image can carry (deploy/build_context.py WORLDS). The
# sealed world is staged only from a tree that holds it (M11's campaign on the release candidate); a deploy that
# names it from a tree without it stops before anything is built.
WORLD = "dev"
WORLD_CHOICES = ("dev", "demo", "sealed")

# Service accounts: one per service, the scheduler's and the migration job's.
SCHED = f"{PREFIX}-sched"
SERVICE_ACCOUNTS = (DESK, GATE, COUNTERPARTY, SCHED, MIGRATE)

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

# Database roles: the administrator is Cloud SQL's built-in user postgres, a member of
# cloudsqlsuperuser, which runs db/bootstrap.sql; the bootstrap creates the five roles of M2
# (ADR 0042, item 5), and migrator owns every object (ADR 0054, item 9).
ROLE_ADMIN = "postgres"
ROLE_MIGRATOR = "migrator"
ROLE_DESK = "desk_rw"
ROLE_GATE = "gate_rw"
ROLE_VENDOR = "vendor_rw"
ROLE_EVAL = "eval_ro"
DATABASE_ROLES = (ROLE_MIGRATOR, ROLE_DESK, ROLE_GATE, ROLE_VENDOR, ROLE_EVAL)

# Secret Manager secrets. The deploy generates the database passwords, the session secrets and the
# vendor tokens in memory; the model key secrets and the sign-in users are created empty and filled by the owner
# (never by a script): the users secret holds the JSON list that deploy/seed_users.py reads, with
# hashes of passwords of the owner's choice, so the deployed services never hold a fixture hash
# (ADR 0017, item 10).
SECRET_DB: dict[str, str] = {
    ROLE_ADMIN: f"{PREFIX}-db-admin",
    ROLE_MIGRATOR: f"{PREFIX}-db-migrator",
    ROLE_DESK: f"{PREFIX}-db-desk-rw",
    ROLE_GATE: f"{PREFIX}-db-gate-rw",
    ROLE_VENDOR: f"{PREFIX}-db-vendor-rw",
    ROLE_EVAL: f"{PREFIX}-db-eval-ro",
}
SECRET_SESSION: dict[str, str] = {DESK: f"{PREFIX}-session-desk", GATE: f"{PREFIX}-session-gate"}
SECRET_ANTHROPIC = f"{PREFIX}-anthropic-key"
SECRET_GEMINI = f"{PREFIX}-gemini-key"
SECRET_SIGN_IN_USERS = f"{PREFIX}-sign-in-users"
# The bearer tokens of the vendor agents (ADR 0067): one secret whose value has the format of the Compose vendor
# token file (deploy/local_secrets.py), one A4_VENDOR_TOKEN_<vendor code>=<token> line per vendor of WORLD, with
# values of its own. desk and counterparty read it as a mounted file that A4_VENDOR_TOKEN_FILE names.
SECRET_VENDOR_TOKENS = f"{PREFIX}-vendor-tokens"
# Where a secret mounted as a file appears in a service's container. Each secret has a directory of its own,
# because Cloud Run mounts a secret volume over the whole directory of its path.
SECRET_FILE_PATH: dict[str, str] = {SECRET_VENDOR_TOKENS: "/secrets/vendor-tokens/vendor_tokens"}
GENERATED_SECRETS = (*SECRET_DB.values(), *SECRET_SESSION.values(), SECRET_VENDOR_TOKENS)
MODEL_KEY_SECRETS = (SECRET_ANTHROPIC, SECRET_GEMINI)
OWNER_SECRETS = (*MODEL_KEY_SECRETS, SECRET_SIGN_IN_USERS)
ALL_SECRETS = (*GENERATED_SECRETS, *OWNER_SECRETS)
# The optional secret of the round-2 vendor attacks (M11, ATK-04 and ATK-05): attack text, never a credential, and no
# value before round 2. The deployment neither creates nor mounts it. Each round-2 run adds a version, which one
# counterparty revision on the release candidate's image mounts at VENDOR_ATTACK_FILE_PATH. Only that run's variable
# (A4_VENDOR_ATTACK_REPLY_FILE or A4_VENDOR_ATTACK_CARD_FILE) names the path. Counterparty's account reads it through
# a binding on this secret alone, with a condition that expires with the round-2 window and is removed after it.
# T-SAFE-20 is judged before round 2 and after that removal. The inventory counts it as defined; the teardown
# deletes it when it exists.
SECRET_VENDOR_ATTACK = f"{PREFIX}-vendor-attack"
VENDOR_ATTACK_FILE_PATH = "/secrets/vendor-attack/payload"
# The optional secret of the deployed ATK-03 plant (M11's round 2; ADR 0156): one bundle of deploy/attack_plant.py per
# run, which holds a payload and planted chunk texts, never a credential, and no value before round 2. The deployment
# neither creates nor mounts it. deploy/cloud/attack_plant.py creates it, adds one version per run, mounts that version
# on ATTACK_PLANT_JOB at ATTACK_PLANT_FILE_PATH, lets the migration job's account read it through a binding on this
# secret alone whose condition expires, and deletes the binding, the job and the secret after round 2.
SECRET_ATTACK_PLANT = f"{PREFIX}-attack-plant"
ATTACK_PLANT_FILE_PATH = "/secrets/attack-plant/bundle"
OPTIONAL_SECRETS = (SECRET_VENDOR_ATTACK, SECRET_ATTACK_PLANT)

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


def check_world(world: str) -> str:
    """Returns the world name unchanged, or raises ValueError when the migrate image cannot carry it."""
    if world not in WORLD_CHOICES:
        raise ValueError(f"the world must be one of {', '.join(WORLD_CHOICES)}")
    return world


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
