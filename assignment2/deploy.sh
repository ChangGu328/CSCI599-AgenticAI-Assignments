#!/usr/bin/env bash
# deploy.sh: build the Assignment 2 image with Cloud Build and deploy it to Cloud Run
# by digest (handout Section 4; ADR 0081). Run it from any directory.
#
#   ./deploy.sh --dry-run            print every gcloud command of a full deploy; run nothing
#   ./deploy.sh --check              read-only preflight: local files, then value-free cloud reads
#   ./deploy.sh --check --local-only the local part only (no cloud API call)
#   ./deploy.sh                      set up (idempotent), build, deploy; asks to confirm
#   ./deploy.sh --yes                the same without the confirmation prompt
#   ./deploy.sh --setup-only         APIs, repository, staging bucket, service accounts, IAM, Firestore
#   ./deploy.sh --skip-setup         build and deploy only
#   ./deploy.sh --image sha256:<64 hex> [--source-commit SHA]
#                                    deploy an image already in the repository (no build)
#   ./deploy.sh --redeploy           a new revision of the image now serving (forces new instances)
#
# Options: --project ID (else GCP_PROJECT_ID, else the gcloud default project),
# --allow-dirty (build although assignment2/ has uncommitted changes),
# --record PATH (a new file: a value-free JSON log of each step, created or found
# existing, written on exit even after a failure).
# Settings come from deploy/service.env; an environment variable of the same name
# overrides one value (for example MEMORY=1Gi ./deploy.sh --dry-run).
#
# Credentials: create the four secrets first with deploy/create_secrets.sh, which the
# project owner runs. This script never reads, prints, or passes a credential value: it
# references Secret Manager versions by name, and it reads only value-free metadata
# (never `gcloud secrets versions access`).

set -euo pipefail

A2_DIR=$(cd "$(dirname "$0")" && pwd)
# Every path below is relative to assignment2/, the build context.
cd "$A2_DIR"
# shellcheck source=deploy/service.env
. deploy/service.env

# No credential value can reach any command below, even by accident.
for _name in $SECRET_ENV_NAMES; do unset "$_name"; done

DRY_RUN=0
CHECK=0
LOCAL_ONLY=0
ASSUME_YES=0
SETUP=1
BUILD=1
DEPLOY=1
REDEPLOY=0
ALLOW_DIRTY=0
IMAGE_DIGEST=""
SOURCE_COMMIT_ARG=""
RECORD=""
PROJECT="${GCP_PROJECT_ID:-}"
RETRY_ATTEMPTS="${RETRY_ATTEMPTS:-5}"
RETRY_DELAY="${RETRY_DELAY:-15}"
FAILURES=0
REQUIRED_APIS="run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com \
firestore.googleapis.com secretmanager.googleapis.com iam.googleapis.com \
cloudresourcemanager.googleapis.com storage.googleapis.com"

say() { printf '%s\n' "$*"; }
step() { printf '\n== %s\n' "$*"; }
die() {
  printf 'deploy.sh: %s\n' "$*" >&2
  exit 2
}
usage() {
  sed -n '2,26p' "$0" | sed 's/^# \{0,1\}//'
}

# Print a command so it can be pasted into a shell: an argument with any character
# outside a safe set is single-quoted. "+" marks a command that changes something;
# "?" marks a read-only query.
show() {
  local mark=$1 arg
  shift
  printf '%s' "$mark"
  for arg in "$@"; do
    case "$arg" in
      "" | *[!A-Za-z0-9@%+=:,./_-]*) printf " '%s'" "${arg//\'/\'\\\'\'}" ;;
      *) printf ' %s' "$arg" ;;
    esac
  done
  printf '\n'
}

# Run a command that changes something; in dry-run mode only print it.
run() {
  local line rc
  line=$(show '+' "$@")
  printf '%s\n' "$line"
  if [ "$DRY_RUN" = 1 ]; then return 0; fi
  if "$@"; then
    log_step command ok "$line"
  else
    rc=$?
    log_step command failed "$line"
    return "$rc"
  fi
}

# Run an idempotent command (an IAM binding, an API enablement) with bounded retries:
# right after an API is enabled, its service agents can take a minute to appear.
run_retry() {
  local line attempt=1
  line=$(show '+' "$@")
  printf '%s\n' "$line"
  if [ "$DRY_RUN" = 1 ]; then return 0; fi
  until "$@"; do
    if [ "$attempt" -ge "$RETRY_ATTEMPTS" ]; then
      log_step command failed "$line"
      return 1
    fi
    say "  attempt $attempt failed; retrying in ${RETRY_DELAY}s"
    sleep "$RETRY_DELAY"
    attempt=$((attempt + 1))
  done
  log_step command ok "$line"
}

# ensure WHAT DESCRIBE... -- CREATE...: create a resource only if DESCRIBE fails. A
# failed create is retried after describing again, so a create that succeeded but
# reported an error is not repeated.
ensure() {
  local what=$1
  shift
  local describe=() create=() part=describe
  while [ $# -gt 0 ]; do
    if [ "$part" = describe ] && [ "$1" = "--" ]; then
      part=create
    elif [ "$part" = describe ]; then
      describe+=("$1")
    else
      create+=("$1")
    fi
    shift
  done
  if [ "$DRY_RUN" = 1 ]; then
    show '?' "${describe[@]}"
    say "  # only if missing:"
    show '+' "${create[@]}"
    return 0
  fi
  local attempt=1
  while :; do
    if "${describe[@]}" >/dev/null 2>&1; then
      say "  exists: $what"
      log_step resource exists "$what"
      return 0
    fi
    show '+' "${create[@]}"
    if "${create[@]}"; then
      say "  created: $what"
      log_step resource created "$what"
      return 0
    fi
    if [ "$attempt" -ge "$RETRY_ATTEMPTS" ]; then
      log_step resource failed "$what"
      die "could not create $what"
    fi
    say "  attempt $attempt failed; retrying in ${RETRY_DELAY}s"
    sleep "$RETRY_DELAY"
    attempt=$((attempt + 1))
  done
}

# A read-only query whose output is used. In dry-run mode it prints the query (on
# stderr, because callers capture stdout) and yields nothing.
query() {
  if [ "$DRY_RUN" = 1 ]; then
    show '?' "$@" >&2
    return 0
  fi
  "$@" 2>/dev/null
}

pass() { say "PASS $1"; }
fail() {
  say "FAIL $1"
  if [ $# -gt 1 ]; then say "     fix: $2"; fi
  FAILURES=$((FAILURES + 1))
}
info() { say "INFO $1"; }

secret_id() {
  printf '%s-%s' "$SECRET_PREFIX" "$(printf '%s' "$1" | tr 'A-Z_' 'a-z-')"
}

# A value-free log of what the run changed or found (--record): one line per step, kind,
# result, and the step's text. Written as JSON on exit, also after a failure.
STEP_LOG=""
STARTED_AT=""
SOURCE_COMMIT=unknown
DIRTY=unknown
REC_URL=""
REC_REVISION=""
REC_IMAGE=""
log_step() {
  if [ -n "$STEP_LOG" ]; then printf '%s\t%s\t%s\n' "$1" "$2" "$3" >>"$STEP_LOG"; fi
}
write_record() {
  local code=$1
  [ -n "$STEP_LOG" ] || return 0
  RECORD_PATH=$RECORD STEP_LOG=$STEP_LOG EXIT_CODE=$code STARTED_AT=$STARTED_AT MODE=$RUN_MODE \
    PROJECT=$PROJECT REGION=$GCP_REGION SERVICE=$CLOUD_RUN_SERVICE COMMIT=$SOURCE_COMMIT \
    DIRTY=$DIRTY URL=$REC_URL REVISION=$REC_REVISION IMAGE=$REC_IMAGE python3 -c '
import json, os, re
from datetime import UTC, datetime
steps = []
with open(os.environ["STEP_LOG"], encoding="utf-8") as log:
    for line in log:
        kind, result, text = line.rstrip("\n").split("\t", 2)
        # The deployer account is personal data: keep its kind, never its address.
        text = re.sub(r"(user|serviceAccount):[^ ]+@(?!" + re.escape(os.environ["PROJECT"])
                      + r"\.iam\.gserviceaccount\.com)[^ ]+", r"\1:<deployer account>", text)
        steps.append({"kind": kind, "result": result, "step": text})
record = {
    "schema": "a2-m8-deploy-record/2",
    "mode": os.environ["MODE"],
    "started_at": os.environ["STARTED_AT"],
    "finished_at": datetime.now(UTC).isoformat(timespec="seconds"),
    "exit_code": int(os.environ["EXIT_CODE"]),
    "project": os.environ["PROJECT"],
    "region": os.environ["REGION"],
    "service": os.environ["SERVICE"],
    "source_commit": os.environ["COMMIT"],
    "source_dirty": os.environ["DIRTY"],
    "steps": steps,
    "counts": {r: sum(1 for s in steps if s["result"] == r) for r in sorted({s["result"] for s in steps})},
    "deploy": {k.lower(): os.environ[k] for k in ("URL", "REVISION", "IMAGE") if os.environ[k]},
    "value_free": "No credential value is ever read; IAM policies are written with --format none.",
}
with open(os.environ["RECORD_PATH"], "x", encoding="ascii") as handle:
    json.dump(record, handle, indent=2)
    handle.write("\n")
' && say "  record: $RECORD"
  rm -f "$STEP_LOG"
}

# ------------------------------------------------------------------- arguments

while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) DRY_RUN=1 ;;
    --check) CHECK=1 ;;
    --local-only) LOCAL_ONLY=1 ;;
    --yes) ASSUME_YES=1 ;;
    --setup-only) BUILD=0 DEPLOY=0 ;;
    --skip-setup) SETUP=0 ;;
    --allow-dirty) ALLOW_DIRTY=1 ;;
    --redeploy) REDEPLOY=1 SETUP=0 BUILD=0 ;;
    --image)
      [ $# -ge 2 ] || die "--image needs a digest"
      IMAGE_DIGEST=$2
      BUILD=0
      shift
      ;;
    --source-commit)
      [ $# -ge 2 ] || die "--source-commit needs a commit"
      SOURCE_COMMIT_ARG=$2
      shift
      ;;
    --project)
      [ $# -ge 2 ] || die "--project needs a project ID"
      PROJECT=$2
      shift
      ;;
    --record)
      [ $# -ge 2 ] || die "--record needs a path"
      RECORD=$2
      shift
      ;;
    -h | --help)
      usage
      exit 0
      ;;
    *) die "unknown argument: $1 (see --help)" ;;
  esac
  shift
done

if [ "$CHECK" = 1 ] && [ "$DRY_RUN" = 1 ]; then die "use either --check or --dry-run"; fi
if [ "$LOCAL_ONLY" = 1 ] && [ "$CHECK" = 0 ]; then die "--local-only goes with --check"; fi
if [ -n "$IMAGE_DIGEST" ] && [ "$REDEPLOY" = 1 ]; then die "use either --image or --redeploy"; fi
if [ -n "$IMAGE_DIGEST" ] && ! printf '%s' "$IMAGE_DIGEST" | grep -Eq '^sha256:[0-9a-f]{64}$'; then
  die "--image must be sha256:<64 lowercase hex characters>"
fi
if [ -n "$RECORD" ] && [ -e "$RECORD" ]; then die "--record path exists; use a fresh path"; fi
if [ -n "$RECORD" ] && { [ "$DRY_RUN" = 1 ] || [ "$CHECK" = 1 ]; }; then
  die "--record goes with a run that changes something (not --dry-run or --check)"
fi
RUN_MODE=deploy
if [ "$DEPLOY" = 0 ]; then RUN_MODE=setup-only; fi
if [ "$REDEPLOY" = 1 ]; then RUN_MODE=redeploy; fi
if [ -n "$IMAGE_DIGEST" ]; then RUN_MODE=image; fi
if [ -n "$RECORD" ]; then
  STEP_LOG=$(mktemp)
  STARTED_AT=$(date -u +%Y-%m-%dT%H:%M:%S+00:00)
  trap 'write_record $?' EXIT
fi

# ------------------------------------------------------------- guards and names

# ADR 0010: never touch Assignment 1 resources.
for _value in "$CLOUD_RUN_SERVICE" "$AR_REPOSITORY" "$RUNTIME_SA_NAME" "$BUILD_SA_NAME" \
  "$IMAGE_NAME" "$SECRET_PREFIX" "$LABEL_APP"; do
  case "$_value" in
    csci599 | csci599-a1 | csci599-a1-*) die "refusing the Assignment 1 name '$_value' (ADR 0010)" ;;
  esac
done
case "$STATE_BACKEND" in
  firestore) ;;
  *) die "STATE_BACKEND must be firestore on Cloud Run (audit G74); it is '$STATE_BACKEND'" ;;
esac
case "$CPU_THROTTLING" in true | false) ;; *) die "CPU_THROTTLING must be true or false" ;; esac
case "$CPU_BOOST" in true | false) ;; *) die "CPU_BOOST must be true or false" ;; esac
if [ $((STARTUP_PROBE_FAILURE_THRESHOLD * STARTUP_PROBE_PERIOD_SECONDS)) -gt 600 ]; then
  die "startup probe window (failure threshold x period) must be at most 600 s"
fi
if [ "$STARTUP_PROBE_TIMEOUT_SECONDS" -gt "$STARTUP_PROBE_PERIOD_SECONDS" ]; then
  die "startup probe timeout must not exceed its period"
fi

if [ -z "$PROJECT" ]; then
  if [ "$DRY_RUN" = 1 ]; then
    PROJECT=YOUR_PROJECT_ID
  elif command -v gcloud >/dev/null 2>&1; then
    PROJECT=$(gcloud config get-value project --quiet 2>/dev/null || true)
  fi
fi
[ -n "$PROJECT" ] || die "set GCP_PROJECT_ID or pass --project"
if [ "$PROJECT" != YOUR_PROJECT_ID ] &&
  ! printf '%s' "$PROJECT" | grep -Eq '^[a-z][a-z0-9-]{4,28}[a-z0-9]$'; then
  die "'$PROJECT' is not a valid project ID"
fi

RUNTIME_SA="$RUNTIME_SA_NAME@$PROJECT.iam.gserviceaccount.com"
BUILD_SA="$BUILD_SA_NAME@$PROJECT.iam.gserviceaccount.com"
STAGING_BUCKET="${STAGING_BUCKET:-$PROJECT-$LABEL_APP-build}"
IMAGE_BASE="$GCP_REGION-docker.pkg.dev/$PROJECT/$AR_REPOSITORY/$IMAGE_NAME"

SOURCE_COMMIT=unknown
DIRTY=unknown
if command -v git >/dev/null 2>&1 && git rev-parse --git-dir >/dev/null 2>&1; then
  SOURCE_COMMIT=$(git rev-parse HEAD)
  if [ -n "$(git status --porcelain -- . 2>/dev/null)" ]; then DIRTY=yes; else DIRTY=no; fi
fi
if [ -n "$SOURCE_COMMIT_ARG" ]; then
  printf '%s' "$SOURCE_COMMIT_ARG" | grep -Eq '^[0-9a-f]{7,40}$' || die "--source-commit must be hex"
  SOURCE_COMMIT=$SOURCE_COMMIT_ARG
elif [ "$BUILD" = 0 ] && [ "$REDEPLOY" = 0 ] && [ "$DEPLOY" = 1 ]; then
  SOURCE_COMMIT=unknown # an existing image: the current checkout says nothing about it
fi

# ------------------------------------------------------------- local preflight

upload_list_check() {
  local listing
  if ! listing=$(gcloud meta list-files-for-upload . 2>/dev/null); then
    fail "upload list" "gcloud meta list-files-for-upload failed; check the gcloud installation"
    return
  fi
  local missing="" required
  # deploy/cloudbuild.yaml is read locally by gcloud (--config), so it is not uploaded.
  for required in Dockerfile .dockerignore requirements.txt main.py \
    chroma_index/chroma.sqlite3 data/generated/peps.sqlite data/generated/index_manifest.json; do
    printf '%s\n' "$listing" | grep -Fxq "$required" || missing="$missing $required"
  done
  if [ -n "$missing" ]; then
    fail "upload includes the build inputs and the generated index:$missing would not be uploaded" \
      "make .gcloudignore keep these paths (a .gcloudignore that includes .gitignore drops the index)"
  else
    pass "upload includes the build inputs and the generated index"
  fi
  local leaked
  leaked=$(printf '%s\n' "$listing" | grep -E \
    '(^|/)\.env($|\.)|(^|/)\.envrc|(^|/)\.venv/|(^|/)\.git/|\.pem$|\.key$|(^|/)credentials|service[-_]account.*\.json$' |
    grep -Ev '(^|/)\.env\.example$' || true)
  if [ -n "$leaked" ]; then
    fail "upload excludes local credentials and environments: $(printf '%s' "$leaked" | tr '\n' ' ')" \
      "exclude these paths in .gcloudignore before any build"
  else
    pass "upload excludes .env, .venv, .git, and key files"
  fi
}

check_local() {
  step "Local preflight (assignment2/)"
  local path
  for path in Dockerfile .dockerignore .gcloudignore requirements.txt main.py deploy/cloudbuild.yaml; do
    if [ -f "$path" ]; then pass "file $path"; else fail "file $path is missing" "M7 delivers the container files"; fi
  done
  for path in chroma_index/chroma.sqlite3 data/generated/peps.sqlite data/generated/index_manifest.json; do
    if [ -f "$path" ]; then
      pass "generated $path"
    else
      fail "generated $path is missing" \
        "build the index first: uv run --frozen python -m src.rag.ingest build --report <fresh path> (paid embeddings)"
    fi
  done
  # Free pages in the SQLite files can keep fragments of deleted rows that no scan of
  # live values sees, and they enlarge the image (M7 J1). A build compacts them first:
  # VACUUM INTO a copy, verify every row, replace (deploy/compact_sqlite.py).
  local sqlite_present=0
  if [ -f chroma_index/chroma.sqlite3 ] && [ -f data/generated/peps.sqlite ]; then sqlite_present=1; fi
  if [ "$BUILD" = 1 ] && [ "$CHECK" = 0 ] && [ "$DEPLOY" = 1 ] &&
    { [ "$DRY_RUN" = 1 ] || [ "$sqlite_present" = 1 ]; }; then
    run python3 deploy/compact_sqlite.py || fail "the SQLite compaction refused a file" \
      "close anything that has the index open, then rerun"
  fi
  if [ "$sqlite_present" = 1 ] && [ "$DRY_RUN" = 0 ]; then
    if ! command -v python3 >/dev/null 2>&1; then
      fail "python3 is not installed" "install Python 3 (it compacts and checks the SQLite files)"
    elif python3 deploy/compact_sqlite.py --check >/dev/null 2>&1; then
      pass "the generated SQLite files have no free pages"
    else
      fail "a generated SQLite file has free pages (they can keep deleted rows; M7 J1)" \
        "python3 deploy/compact_sqlite.py (a build runs it before the upload)"
    fi
  fi
  case "$DIRTY" in
    no) pass "assignment2/ is clean at ${SOURCE_COMMIT:0:12}" ;;
    yes) fail "assignment2/ has uncommitted changes, so an image would not match ${SOURCE_COMMIT:0:12}" \
      "commit them, or pass --allow-dirty to build anyway (the revision is labeled source_dirty=true)" ;;
    *) info "not a Git checkout: the image is labeled source_commit=unknown" ;;
  esac
  if [ "$DRY_RUN" = 1 ]; then
    show '?' gcloud meta list-files-for-upload .
  elif command -v gcloud >/dev/null 2>&1; then
    upload_list_check
  else
    fail "gcloud is not installed" "install the Google Cloud CLI: https://cloud.google.com/sdk/docs/install"
  fi
}

# --------------------------------------------------- cloud checks (read-only)

has_binding() { # has_binding <get-iam-policy command...> -- MEMBER ROLE
  local cmd=() member role
  while [ "$1" != "--" ]; do
    cmd+=("$1")
    shift
  done
  member=$2
  role=$3
  # No --filter: `gcloud storage buckets get-iam-policy` does not take one. Each line is
  # "role<TAB>member", matched exactly.
  "${cmd[@]}" --quiet --flatten='bindings[].members' \
    --format='value(bindings.role,bindings.members)' 2>/dev/null |
    awk -F '\t' -v role="$role" -v member="$member" \
      '$1 == role && $2 == member { found = 1 } END { exit found ? 0 : 1 }'
}

check_cloud() {
  step "Cloud preflight (read-only, value-free) in $PROJECT / $GCP_REGION"
  if [ -z "$(gcloud projects describe "$PROJECT" --quiet --format='value(projectId)' 2>/dev/null)" ]; then
    fail "project $PROJECT is not readable" "gcloud auth login; check the project ID and billing"
    return
  fi
  pass "project $PROJECT"
  local enabled api
  enabled=$(gcloud services list --enabled --project "$PROJECT" --quiet --format='value(config.name)' 2>/dev/null || true)
  for api in $REQUIRED_APIS; do
    if printf '%s\n' "$enabled" | grep -Fxq "$api"; then pass "API $api"; else fail "API $api is not enabled" "./deploy.sh --setup-only"; fi
  done
  if gcloud artifacts repositories describe "$AR_REPOSITORY" --location "$GCP_REGION" --project "$PROJECT" \
    --quiet --format='value(name)' >/dev/null 2>&1; then
    pass "Artifact Registry repository $AR_REPOSITORY"
    if has_binding gcloud artifacts repositories get-iam-policy "$AR_REPOSITORY" --location "$GCP_REGION" \
      --project "$PROJECT" -- "serviceAccount:$BUILD_SA" roles/artifactregistry.writer; then
      pass "build account can push to $AR_REPOSITORY"
    else
      fail "build account cannot push to $AR_REPOSITORY" "./deploy.sh --setup-only"
    fi
  else
    fail "Artifact Registry repository $AR_REPOSITORY is missing" "./deploy.sh --setup-only"
  fi
  if gcloud storage buckets describe "gs://$STAGING_BUCKET" --quiet --format='value(name)' >/dev/null 2>&1; then
    pass "staging bucket gs://$STAGING_BUCKET"
    if has_binding gcloud storage buckets get-iam-policy "gs://$STAGING_BUCKET" -- \
      "serviceAccount:$BUILD_SA" roles/storage.objectViewer; then
      pass "build account can read the staged source"
    else
      fail "build account cannot read gs://$STAGING_BUCKET" "./deploy.sh --setup-only"
    fi
  else
    fail "staging bucket gs://$STAGING_BUCKET is missing" "./deploy.sh --setup-only"
  fi
  local account
  for account in "$RUNTIME_SA" "$BUILD_SA"; do
    if gcloud iam service-accounts describe "$account" --project "$PROJECT" --quiet \
      --format='value(email)' >/dev/null 2>&1; then
      pass "service account $account"
    else
      fail "service account $account is missing" "./deploy.sh --setup-only"
    fi
  done
  if has_binding gcloud projects get-iam-policy "$PROJECT" -- "serviceAccount:$RUNTIME_SA" roles/datastore.user; then
    pass "runtime account has roles/datastore.user"
  else
    fail "runtime account lacks roles/datastore.user" "./deploy.sh --setup-only"
  fi
  if has_binding gcloud projects get-iam-policy "$PROJECT" -- "serviceAccount:$BUILD_SA" roles/logging.logWriter; then
    pass "build account has roles/logging.logWriter"
  else
    fail "build account lacks roles/logging.logWriter" "./deploy.sh --setup-only"
  fi
  local database
  database=$(gcloud firestore databases describe --database="$FIRESTORE_DATABASE" --project "$PROJECT" \
    --quiet --format='value(type,locationId)' 2>/dev/null || true)
  case "$database" in
    FIRESTORE_NATIVE*) pass "Firestore database $FIRESTORE_DATABASE (native mode, $(printf '%s' "$database" | cut -f2))" ;;
    "") fail "Firestore database $FIRESTORE_DATABASE is missing" "./deploy.sh --setup-only (its location is permanent)" ;;
    *) fail "Firestore database $FIRESTORE_DATABASE is not in native mode" \
      "set FIRESTORE_DATABASE=$LABEL_APP to create and use a named native database" ;;
  esac
  local name sid state
  for name in $SECRET_ENV_NAMES; do
    sid=$(secret_id "$name")
    state=$(gcloud secrets versions describe latest --secret "$sid" --project "$PROJECT" --quiet \
      --format='value(state)' 2>/dev/null || true)
    if [ "$state" = ENABLED ]; then
      pass "secret $sid has an enabled latest version"
    else
      fail "secret $sid has no enabled version" "the project owner runs deploy/create_secrets.sh"
      continue
    fi
    if has_binding gcloud secrets get-iam-policy "$sid" --project "$PROJECT" -- \
      "serviceAccount:$RUNTIME_SA" roles/secretmanager.secretAccessor; then
      pass "runtime account can read $sid"
    else
      fail "runtime account cannot read $sid" "./deploy.sh --setup-only"
    fi
  done
  local url
  url=$(gcloud run services describe "$CLOUD_RUN_SERVICE" --region "$GCP_REGION" --project "$PROJECT" \
    --quiet --format='value(status.url)' 2>/dev/null || true)
  if [ -z "$url" ]; then
    info "service $CLOUD_RUN_SERVICE is not deployed yet"
  else
    pass "service $CLOUD_RUN_SERVICE at $url"
    if has_binding gcloud run services get-iam-policy "$CLOUD_RUN_SERVICE" --region "$GCP_REGION" \
      --project "$PROJECT" -- allUsers roles/run.invoker; then
      pass "public access (allUsers has roles/run.invoker)"
    else
      fail "the service is not public" "redeploy with ./deploy.sh (it passes --allow-unauthenticated)"
    fi
    info "full settings check (T-DEP-02): uv run --frozen python scripts/verify_live.py --live $url --only T-DEP-02 --project $PROJECT"
  fi
}

# ------------------------------------------------------------------ setup

confirm() {
  if [ "$DRY_RUN" = 1 ] || [ "$ASSUME_YES" = 1 ]; then return 0; fi
  if [ ! -t 0 ]; then die "not a terminal: pass --yes to confirm $1"; fi
  local answer
  printf '%s\nType the project ID (%s) to continue: ' "$1" "$PROJECT"
  read -r answer
  [ "$answer" = "$PROJECT" ] || die "not confirmed"
}

setup() {
  step "Setup (idempotent) in $PROJECT / $GCP_REGION"
  # shellcheck disable=SC2086 # the API list is a word list
  run_retry gcloud services enable $REQUIRED_APIS --project "$PROJECT"
  ensure "Artifact Registry repository $AR_REPOSITORY" \
    gcloud artifacts repositories describe "$AR_REPOSITORY" --location "$GCP_REGION" --project "$PROJECT" --quiet \
    -- gcloud artifacts repositories create "$AR_REPOSITORY" --repository-format=docker \
    --location "$GCP_REGION" --project "$PROJECT" --labels "app=$LABEL_APP" \
    --description "CSCI 599 Assignment 2 images"
  run gcloud artifacts repositories update "$AR_REPOSITORY" --location "$GCP_REGION" --project "$PROJECT" \
    --update-labels "app=$LABEL_APP"
  ensure "staging bucket gs://$STAGING_BUCKET" \
    gcloud storage buckets describe "gs://$STAGING_BUCKET" --quiet \
    -- gcloud storage buckets create "gs://$STAGING_BUCKET" --project "$PROJECT" --location "$GCP_REGION" \
    --uniform-bucket-level-access --public-access-prevention
  run gcloud storage buckets update "gs://$STAGING_BUCKET" --update-labels "app=$LABEL_APP"
  ensure "runtime service account $RUNTIME_SA" \
    gcloud iam service-accounts describe "$RUNTIME_SA" --project "$PROJECT" --quiet \
    -- gcloud iam service-accounts create "$RUNTIME_SA_NAME" --project "$PROJECT" \
    --display-name "CSCI 599 A2 Cloud Run runtime" \
    --description "Runs the csci599-a2 service: Firestore and its own secrets only"
  ensure "build service account $BUILD_SA" \
    gcloud iam service-accounts describe "$BUILD_SA" --project "$PROJECT" --quiet \
    -- gcloud iam service-accounts create "$BUILD_SA_NAME" --project "$PROJECT" \
    --display-name "CSCI 599 A2 Cloud Build" \
    --description "Builds and pushes csci599-a2 images"

  run_retry gcloud projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$RUNTIME_SA" \
    --role roles/datastore.user --condition None --format none
  run_retry gcloud projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$BUILD_SA" \
    --role roles/logging.logWriter --condition None --format none
  run_retry gcloud artifacts repositories add-iam-policy-binding "$AR_REPOSITORY" --location "$GCP_REGION" \
    --project "$PROJECT" --member "serviceAccount:$BUILD_SA" --role roles/artifactregistry.writer \
    --condition None --format none
  run_retry gcloud storage buckets add-iam-policy-binding "gs://$STAGING_BUCKET" \
    --member "serviceAccount:$BUILD_SA" --role roles/storage.objectViewer --format none

  # The person deploying acts as both accounts (iam.serviceAccounts.actAs).
  local account member
  if [ "$DRY_RUN" = 1 ]; then
    show '?' gcloud config get-value account --quiet
    account=YOUR_ACCOUNT
  else
    account=$(gcloud config get-value account --quiet 2>/dev/null || true)
  fi
  if [ -n "$account" ]; then
    case "$account" in
      *.gserviceaccount.com) member="serviceAccount:$account" ;;
      *) member="user:$account" ;;
    esac
    for sa in "$RUNTIME_SA" "$BUILD_SA"; do
      run_retry gcloud iam service-accounts add-iam-policy-binding "$sa" --project "$PROJECT" \
        --member "$member" --role roles/iam.serviceAccountUser --condition None --format none
    done
  fi

  local database
  database=$(query gcloud firestore databases describe --database="$FIRESTORE_DATABASE" --project "$PROJECT" \
    --quiet --format='value(type)' || true)
  if [ "$DRY_RUN" = 1 ]; then
    say "  # only if missing (the location is permanent):"
    show '+' gcloud firestore databases create --database="$FIRESTORE_DATABASE" --location="$GCP_REGION" \
      --type=firestore-native --project "$PROJECT"
  elif [ -z "$database" ]; then
    confirm "Create Firestore database $FIRESTORE_DATABASE in $GCP_REGION? Its location cannot be changed later."
    run_retry gcloud firestore databases create --database="$FIRESTORE_DATABASE" --location="$GCP_REGION" \
      --type=firestore-native --project "$PROJECT"
    log_step resource created "Firestore database $FIRESTORE_DATABASE"
  elif [ "$database" != FIRESTORE_NATIVE ]; then
    log_step resource failed "Firestore database $FIRESTORE_DATABASE is not in native mode"
    die "Firestore database $FIRESTORE_DATABASE is not in native mode; set FIRESTORE_DATABASE=$LABEL_APP"
  else
    say "  exists: Firestore database $FIRESTORE_DATABASE (native mode)"
    log_step resource exists "Firestore database $FIRESTORE_DATABASE (native mode)"
  fi

  local name sid
  for name in $SECRET_ENV_NAMES; do
    sid=$(secret_id "$name")
    if [ "$DRY_RUN" = 0 ] && ! gcloud secrets describe "$sid" --project "$PROJECT" --quiet \
      --format='value(name)' >/dev/null 2>&1; then
      log_step check failed "secret $sid is missing"
      die "secret $sid is missing: the project owner runs deploy/create_secrets.sh first"
    fi
    log_step check ok "secret $sid exists"
    run_retry gcloud secrets add-iam-policy-binding "$sid" --project "$PROJECT" \
      --member "serviceAccount:$RUNTIME_SA" --role roles/secretmanager.secretAccessor \
      --condition None --format none
  done
}

# ------------------------------------------------------------- build, deploy

DIGEST=""
SECRETS_ARG=""

build_image() {
  step "Build (Cloud Build, linux/amd64) from ${SOURCE_COMMIT:0:12}"
  if [ "$DIRTY" = yes ] && [ "$ALLOW_DIRTY" = 0 ] && [ "$DRY_RUN" = 0 ]; then
    die "assignment2/ has uncommitted changes; commit them or pass --allow-dirty"
  fi
  local tag
  tag="${SOURCE_COMMIT:0:12}-$(date -u +%Y%m%dt%H%M%Sz)"
  # The allowlist in .gcloudignore keeps the index and drops .env; passing it
  # explicitly protects the upload even where gcloudignore is turned off (M7 J11).
  run gcloud builds submit . --project "$PROJECT" --region "$GCP_REGION" \
    --ignore-file=.gcloudignore --config deploy/cloudbuild.yaml \
    --substitutions "_IMAGE=$IMAGE_BASE:$tag,_SOURCE_COMMIT=$SOURCE_COMMIT" \
    --service-account "projects/$PROJECT/serviceAccounts/$BUILD_SA" \
    --gcs-source-staging-dir "gs://$STAGING_BUCKET/source"
  DIGEST=$(query gcloud artifacts docker images describe "$IMAGE_BASE:$tag" --project "$PROJECT" --quiet \
    --format='value(image_summary.digest)' || true)
  if [ "$DRY_RUN" = 1 ]; then DIGEST="sha256:DIGEST_OF_THE_BUILD"; fi
  printf '%s' "$DIGEST" | grep -Eq '^sha256:' || die "could not read the digest of $IMAGE_BASE:$tag"
  say "  image: $IMAGE_BASE@$DIGEST"
}

current_image() {
  step "Redeploy: read the image now serving $CLOUD_RUN_SERVICE"
  local image label
  image=$(query gcloud run services describe "$CLOUD_RUN_SERVICE" --region "$GCP_REGION" --project "$PROJECT" \
    --quiet --format='value(spec.template.spec.containers[0].image)' || true)
  label=$(query gcloud run services describe "$CLOUD_RUN_SERVICE" --region "$GCP_REGION" --project "$PROJECT" \
    --quiet --format='value(metadata.labels.source_commit)' || true)
  if [ "$DRY_RUN" = 1 ]; then
    DIGEST="sha256:DIGEST_NOW_SERVING"
    return
  fi
  case "$image" in
    "$IMAGE_BASE@sha256:"*) DIGEST=${image#"$IMAGE_BASE@"} ;;
    *) die "the serving image is not $IMAGE_BASE@sha256:...; deploy with --image instead" ;;
  esac
  if [ -z "$SOURCE_COMMIT_ARG" ]; then SOURCE_COMMIT=${label:-unknown}; fi
  say "  image: $IMAGE_BASE@$DIGEST (source_commit=$SOURCE_COMMIT)"
}

resolve_secrets() {
  step "Secret versions (pinned; values are never read)"
  local name sid line version state
  for name in $SECRET_ENV_NAMES; do
    sid=$(secret_id "$name")
    line=$(query gcloud secrets versions describe latest --secret "$sid" --project "$PROJECT" --quiet \
      --format='value(name.basename(),state)' || true)
    if [ "$DRY_RUN" = 1 ]; then
      version=VERSION
    else
      version=$(printf '%s' "$line" | cut -f1)
      state=$(printf '%s' "$line" | cut -f2)
      [ "$state" = ENABLED ] || die "secret $sid has no enabled latest version: run deploy/create_secrets.sh"
      printf '%s' "$version" | grep -Eq '^[0-9]+$' || die "could not read the version of $sid"
    fi
    SECRETS_ARG="$SECRETS_ARG${SECRETS_ARG:+,}$name=$sid:$version"
    say "  $name -> $sid:$version"
  done
}

deploy_service() {
  step "Deploy $CLOUD_RUN_SERVICE by digest"
  local short labels env_vars throttle boost probe value
  short=${SOURCE_COMMIT:0:12}
  labels="app=$LABEL_APP,source_commit=$short"
  if [ "$DIRTY" = yes ] && [ "$BUILD" = 1 ]; then labels="$labels,source_dirty=true"; fi
  env_vars="STATE_BACKEND=$STATE_BACKEND,FIRESTORE_DATABASE=$FIRESTORE_DATABASE"
  env_vars="$env_vars,FIRESTORE_PROJECT_ID=$PROJECT,GCP_PROJECT_ID=$PROJECT,GCP_REGION=$GCP_REGION"
  env_vars="$env_vars,CLOUD_RUN_SERVICE=$CLOUD_RUN_SERVICE,SOURCE_COMMIT=$SOURCE_COMMIT"
  env_vars="$env_vars,RATE_LIMIT_TURNS_PER_HOUR=$RATE_LIMIT_TURNS_PER_HOUR"
  env_vars="$env_vars,DAILY_SPEND_LIMIT_USD=$DAILY_SPEND_LIMIT_USD"
  for value in $FIRESTORE_DATABASE $GCP_REGION $CLOUD_RUN_SERVICE $RATE_LIMIT_TURNS_PER_HOUR $DAILY_SPEND_LIMIT_USD; do
    case "$value" in *,* | *=*) die "a setting contains ',' or '=': $value" ;; esac
  done
  if [ "$CPU_THROTTLING" = false ]; then throttle=--no-cpu-throttling; else throttle=--cpu-throttling; fi
  if [ "$CPU_BOOST" = true ]; then boost=--cpu-boost; else boost=--no-cpu-boost; fi
  probe="httpGet.path=$STARTUP_PROBE_PATH,httpGet.port=$CONTAINER_PORT,initialDelaySeconds=0"
  probe="$probe,periodSeconds=$STARTUP_PROBE_PERIOD_SECONDS,timeoutSeconds=$STARTUP_PROBE_TIMEOUT_SECONDS"
  probe="$probe,failureThreshold=$STARTUP_PROBE_FAILURE_THRESHOLD"
  run gcloud run deploy "$CLOUD_RUN_SERVICE" --project "$PROJECT" --region "$GCP_REGION" --platform managed \
    --image "$IMAGE_BASE@$DIGEST" --service-account "$RUNTIME_SA" \
    --allow-unauthenticated --ingress all --port "$CONTAINER_PORT" \
    --memory "$MEMORY" --cpu "$CPU" --concurrency "$CONCURRENCY" --timeout "$TIMEOUT_SECONDS" \
    --min-instances "$MIN_INSTANCES" --max-instances "$MAX_INSTANCES" \
    "$throttle" "$boost" --execution-environment "$EXECUTION_ENVIRONMENT" \
    --startup-probe "$probe" --set-env-vars "$env_vars" --set-secrets "$SECRETS_ARG" \
    --labels "$labels"
}

report_service() {
  step "Deployed service (value-free)"
  local url revision
  url=$(query gcloud run services describe "$CLOUD_RUN_SERVICE" --region "$GCP_REGION" --project "$PROJECT" \
    --quiet --format='value(status.url)' || true)
  revision=$(query gcloud run services describe "$CLOUD_RUN_SERVICE" --region "$GCP_REGION" --project "$PROJECT" \
    --quiet --format='value(status.latestReadyRevisionName)' || true)
  if [ "$DRY_RUN" = 1 ]; then
    url=https://SERVICE_URL
    revision=REVISION
  fi
  say "  url: $url"
  say "  revision: $revision"
  say "  image: $IMAGE_BASE@$DIGEST"
  say "  source_commit: $SOURCE_COMMIT"
  if [ "$DRY_RUN" = 0 ] && command -v curl >/dev/null 2>&1 && command -v python3 >/dev/null 2>&1; then
    curl -sS -m 30 "$url/health" 2>/dev/null | python3 -c '
import json, sys
try:
    health = json.load(sys.stdin)
except ValueError:
    print("  /health: no JSON answer yet")
    raise SystemExit(0)
memory = health.get("components", {}).get("conversation_memory", {})
print("  /health:", health.get("status"), "| memory backend:", memory.get("backend"),
      "| durable:", memory.get("durable"))
' || true
  fi
  REC_URL=$url
  REC_REVISION=$revision
  REC_IMAGE="$IMAGE_BASE@$DIGEST"
  say ""
  say "Next: uv run --frozen python scripts/verify_live.py --live $url --project $PROJECT --plan"
}

# ------------------------------------------------------------------- main

say "Assignment 2 deploy: project=$PROJECT region=$GCP_REGION service=$CLOUD_RUN_SERVICE"
say "  repository=$AR_REPOSITORY runtime=$RUNTIME_SA build=$BUILD_SA"
say "  memory=$MEMORY cpu=$CPU concurrency=$CONCURRENCY timeout=${TIMEOUT_SECONDS}s"
say "  instances=$MIN_INSTANCES..$MAX_INSTANCES cpu_throttling=$CPU_THROTTLING cpu_boost=$CPU_BOOST"
if [ "$DRY_RUN" = 1 ]; then say "DRY RUN: nothing below is executed."; fi

if [ "$CHECK" = 1 ]; then
  check_local
  if [ "$LOCAL_ONLY" = 0 ]; then check_cloud; fi
  step "Result"
  if [ "$FAILURES" -gt 0 ]; then
    say "$FAILURES check(s) failed."
    exit 1
  fi
  say "All checks passed."
  exit 0
fi

check_local
if [ "$FAILURES" -gt 0 ] && [ "$DRY_RUN" = 0 ] && [ "$BUILD" = 1 ]; then
  die "the local preflight failed ($FAILURES); fix it before building"
fi
confirm "This changes cloud resources in $PROJECT (setup=$SETUP build=$BUILD deploy=$DEPLOY)."
if [ "$SETUP" = 1 ]; then setup; fi
if [ "$DEPLOY" = 0 ]; then
  step "Setup finished"
  exit 0
fi
if [ "$BUILD" = 1 ]; then
  build_image
elif [ "$REDEPLOY" = 1 ]; then
  current_image
else
  DIGEST=$IMAGE_DIGEST
fi
resolve_secrets
deploy_service
report_service
