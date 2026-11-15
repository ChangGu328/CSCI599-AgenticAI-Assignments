#!/usr/bin/env bash
# Deploy the Assignment 3 Cloud Run INSTANCE (ADR 0070 points 9 and 10). Run from the
# assignment3 directory:
#
#   bash deploy/deploy.sh setup      # identities, staging bucket, labels, IAM (idempotent)
#   bash deploy/deploy.sh build      # Cloud Build: shellcheck, image, smoke test; prints the digest
#   bash deploy/deploy.sh deploy     # build, then deploy the instance by digest, then verify
#   bash deploy/deploy.sh redeploy DIGEST   # deploy an already built digest, then verify
#   bash deploy/deploy.sh verify     # value-free describe and /health of the running instance
#   bash deploy/deploy.sh teardown --yes    # delete what this script created (not the state bucket)
#
# DRY_RUN=1 prints every command instead of running it, with fixed dry-run values, so that
# two dry runs print the same plan. Only `gcloud beta run instances` commands touch Cloud
# Run; never a service. Secrets are never read here: the instance reads them at run time,
# and this script only grants the runtime identity access to them. The values of the
# project are read from gcloud, never written into the repository.
set -u -o pipefail

DRY_RUN="${DRY_RUN:-0}"
REGION="${GCP_REGION:-us-west2}"
INSTANCE="csci599-a3"
REPOSITORY="csci599-a3"
IMAGE_NAME="a3"
LABEL_KEY="app"
LABEL_VALUE="csci599-a3"
RUNTIME_SA_NAME="csci599-a3-runtime"
BUILD_SA_NAME="csci599-a3-build"
VOLUME="a3-evidence"
MOUNT_PATH="/mnt/a3-evidence"
CPU="1"
MEMORY="2Gi"
PORT="8080"
SECRETS="csci599-a3-api-server-key csci599-a3-operator-key csci599-a3-telegram-bot-token csci599-a3-tavily-api-key csci599-a3-google-oauth-client csci599-a3-google-token csci599-a3-chatgpt-auth csci599-a3-tailscale-authkey csci599-a3-owner-settings"
CLOUD_GENERAL_MODEL="gpt-5.6-sol"
CLOUD_REASONING_MODEL="gpt-6.1-sol"
SKILL_EVIDENCE="planning/evidence/m3-skill-publication-20261111.json"

say() { printf '%s\n' "$*"; }
die() { say "deploy.sh: $*" >&2; exit 1; }

run() {
  # Prints the command; runs it unless DRY_RUN=1.
  say "+ $*"
  if [ "$DRY_RUN" = 1 ]; then
    return 0
  fi
  "$@"
}

query() {
  # A read-only gcloud query; empty output under DRY_RUN.
  if [ "$DRY_RUN" = 1 ]; then
    return 0
  fi
  "$@" 2>/dev/null
}

project_facts() {
  if [ "$DRY_RUN" = 1 ]; then
    PROJECT="${GCP_PROJECT_ID:-dry-run-project}"
    PROJECT_NUMBER="000000000000"
  else
    PROJECT="${GCP_PROJECT_ID:-$(gcloud config get-value project --quiet 2>/dev/null)}"
    [ -n "$PROJECT" ] || die "no project: set GCP_PROJECT_ID or gcloud config set project"
    PROJECT_NUMBER=$(gcloud projects describe "$PROJECT" --quiet --format='value(projectNumber)')
    [ -n "$PROJECT_NUMBER" ] || die "could not read the project number"
  fi
  STATE_BUCKET="csci599-a3-state-$PROJECT_NUMBER"
  BUILD_BUCKET="csci599-a3-build-$PROJECT_NUMBER"
  RUNTIME_SA="$RUNTIME_SA_NAME@$PROJECT.iam.gserviceaccount.com"
  BUILD_SA="$BUILD_SA_NAME@$PROJECT.iam.gserviceaccount.com"
  IMAGE_BASE="$REGION-docker.pkg.dev/$PROJECT/$REPOSITORY/$IMAGE_NAME"
}

source_facts() {
  if [ "$DRY_RUN" = 1 ]; then
    SOURCE_COMMIT="0000000000000000000000000000000000000000"
    TAG="dryrun"
    SKILL_TAP="dry-run-owner/deadline-radar"
    return
  fi
  SOURCE_COMMIT=$(git rev-parse HEAD 2>/dev/null || echo unknown)
  if [ -n "$(git status --porcelain -- . 2>/dev/null)" ] && [ "${ALLOW_DIRTY:-0}" != 1 ]; then
    die "the assignment directory has uncommitted changes; commit them or set ALLOW_DIRTY=1"
  fi
  TAG="${SOURCE_COMMIT:0:12}-$(date -u +%Y%m%dt%H%M%Sz)"
  SKILL_TAP=$(python3 -c "
import json, sys
loc = json.load(open(sys.argv[1]))['public_repository']['location']
print(loc.rstrip('/').split('github.com/', 1)[1])
" "$SKILL_EVIDENCE") || die "could not read the public skill address from $SKILL_EVIDENCE"
}

ensure_sa() {
  # $1 = account name, $2 = display name
  if [ "$DRY_RUN" != 1 ] && gcloud iam service-accounts describe "$1@$PROJECT.iam.gserviceaccount.com" \
      --project "$PROJECT" --quiet --format='value(email)' >/dev/null 2>&1; then
    say "  service account $1 exists"
    return
  fi
  run gcloud iam service-accounts create "$1" --project "$PROJECT" --display-name "$2" --quiet
}

setup() {
  say "== setup (project facts from gcloud; idempotent)"
  ensure_sa "$RUNTIME_SA_NAME" "CSCI 599 A3 instance runtime"
  ensure_sa "$BUILD_SA_NAME" "CSCI 599 A3 Cloud Build"
  if [ "$DRY_RUN" = 1 ] || ! gcloud storage buckets describe "gs://$BUILD_BUCKET" --quiet \
      --format='value(name)' >/dev/null 2>&1; then
    run gcloud storage buckets create "gs://$BUILD_BUCKET" --project "$PROJECT" --location "$REGION" \
      --uniform-bucket-level-access --public-access-prevention --quiet
  fi
  # Uploaded sources are deleted after 7 days.
  run gcloud storage buckets update "gs://$BUILD_BUCKET" --lifecycle-file deploy/build-bucket-lifecycle.json \
    --update-labels "$LABEL_KEY=$LABEL_VALUE" --quiet
  run gcloud storage buckets update "gs://$STATE_BUCKET" --update-labels "$LABEL_KEY=$LABEL_VALUE" --quiet
  run gcloud artifacts repositories update "$REPOSITORY" --location "$REGION" --project "$PROJECT" \
    --update-labels "$LABEL_KEY=$LABEL_VALUE" --quiet
  # Runtime identity: the state bucket, its own secrets, logs. Nothing else.
  run gcloud storage buckets add-iam-policy-binding "gs://$STATE_BUCKET" \
    --member "serviceAccount:$RUNTIME_SA" --role roles/storage.objectUser --quiet --format none
  run gcloud projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$RUNTIME_SA" \
    --role roles/logging.logWriter --condition None --quiet --format none
  local secret
  for secret in $SECRETS; do
    if [ "$DRY_RUN" != 1 ] && ! gcloud secrets describe "$secret" --project "$PROJECT" --quiet \
        --format='value(name)' >/dev/null 2>&1; then
      run gcloud secrets create "$secret" --project "$PROJECT" --replication-policy automatic \
        --labels "$LABEL_KEY=$LABEL_VALUE" --quiet --format none
    fi
    run gcloud secrets add-iam-policy-binding "$secret" --project "$PROJECT" \
      --member "serviceAccount:$RUNTIME_SA" --role roles/secretmanager.secretAccessor \
      --condition None --quiet --format none
  done
  # Build identity: write the image, read the uploaded source, write logs. Nothing else.
  run gcloud artifacts repositories add-iam-policy-binding "$REPOSITORY" --location "$REGION" \
    --project "$PROJECT" --member "serviceAccount:$BUILD_SA" --role roles/artifactregistry.writer \
    --quiet --format none
  run gcloud storage buckets add-iam-policy-binding "gs://$BUILD_BUCKET" \
    --member "serviceAccount:$BUILD_SA" --role roles/storage.objectViewer --quiet --format none
  run gcloud projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$BUILD_SA" \
    --role roles/logging.logWriter --condition None --quiet --format none
}

build() {
  say "== build ${SOURCE_COMMIT:0:12}"
  run gcloud builds submit . --project "$PROJECT" --region "$REGION" \
    --ignore-file .gcloudignore --config deploy/cloudbuild.yaml \
    --substitutions "_IMAGE=$IMAGE_BASE:$TAG,_SOURCE_COMMIT=$SOURCE_COMMIT,_SKILL_TAP=$SKILL_TAP" \
    --service-account "projects/$PROJECT/serviceAccounts/$BUILD_SA" \
    --gcs-source-staging-dir "gs://$BUILD_BUCKET/source" --quiet
  if [ "$DRY_RUN" = 1 ]; then
    DIGEST="sha256:dryrun"
  else
    DIGEST=$(gcloud artifacts docker images describe "$IMAGE_BASE:$TAG" --project "$PROJECT" \
      --quiet --format='value(image_summary.digest)')
  fi
  case "$DIGEST" in sha256:*) ;; *) die "could not read the digest of $IMAGE_BASE:$TAG" ;; esac
  say "image: $IMAGE_BASE@$DIGEST"
}

deploy_instance() {
  say "== deploy $INSTANCE ($IMAGE_BASE@$DIGEST)"
  local volume_flags=(--add-volume "name=$VOLUME,type=cloud-storage,bucket=$STATE_BUCKET,readonly=true"
    --add-volume-mount "volume=$VOLUME,mount-path=$MOUNT_PATH")
  local exists=""
  exists=$(query gcloud beta run instances describe "$INSTANCE" --region "$REGION" --project "$PROJECT" \
    --quiet --format='value(metadata.name)')
  if [ -n "$exists" ] || [ "$DRY_RUN" = 1 ]; then
    # Re-declare the volume so that a second deploy adds 0 entries (DEP-47).
    volume_flags=(--clear-volumes --clear-volume-mounts "${volume_flags[@]}")
  fi
  local env_vars
  env_vars="A3_STATE_BUCKET=$STATE_BUCKET,A3_BUILD_ID=${SOURCE_COMMIT:0:12},A3_IMAGE_DIGEST=$DIGEST"
  env_vars="$env_vars,A3_CLOUD_GENERAL_MODEL=$CLOUD_GENERAL_MODEL,A3_CLOUD_REASONING_MODEL=$CLOUD_REASONING_MODEL"
  env_vars="$env_vars,A3_HERMES_MODEL=$CLOUD_GENERAL_MODEL,A3_STATE_SHUTDOWN_TIMEOUT_SECONDS=15"
  run gcloud beta run instances deploy "$INSTANCE" --project "$PROJECT" --region "$REGION" \
    --image "$IMAGE_BASE@$DIGEST" --cpu "$CPU" --memory "$MEMORY" --port "$PORT" \
    --service-account "$RUNTIME_SA" --restart-policy always --public --ingress all \
    --startup-probe "httpGet.path=/health,httpGet.port=$PORT,periodSeconds=10,timeoutSeconds=5,failureThreshold=36" \
    "${volume_flags[@]}" \
    --set-env-vars "$env_vars" \
    --labels "$LABEL_KEY=$LABEL_VALUE" --quiet
}

verify() {
  say "== verify (value-free)"
  run gcloud beta run instances describe "$INSTANCE" --region "$REGION" --project "$PROJECT" --quiet \
    --format 'yaml(kind,metadata.name,metadata.labels,status.conditions[].type,status.conditions[].status)'
  run gcloud beta run instances describe "$INSTANCE" --region "$REGION" --project "$PROJECT" --quiet \
    --format 'value(spec.containers[0].image,spec.containers[0].resources.limits,spec.containers[0].ports[0].containerPort,spec.serviceAccountName,spec.restartPolicy,spec.volumes.len())'
  local url
  url=$(query gcloud beta run instances describe "$INSTANCE" --region "$REGION" --project "$PROJECT" \
    --quiet --format='value(status.url)')
  if [ -n "$url" ]; then
    run curl -sS -m 15 -o /dev/null -w '%{http_code} /\n' "$url/"
    run curl -sS -m 15 "$url/health"
    echo
    run curl -sS -m 15 -o /dev/null -w '%{http_code} chat without a key\n' -X POST \
      -H 'Content-Type: application/json' -d '{}' "$url/v1/chat/completions"
  fi
}

teardown() {
  [ "${1:-}" = "--yes" ] || [ "$DRY_RUN" = 1 ] || die "teardown deletes resources; pass --yes"
  say "== teardown (the state bucket $STATE_BUCKET is kept; it holds the evidence)"
  run gcloud beta run instances delete "$INSTANCE" --region "$REGION" --project "$PROJECT" --quiet
  run gcloud artifacts docker images delete "$IMAGE_BASE" --delete-tags --project "$PROJECT" --quiet
  run gcloud storage rm --recursive "gs://$BUILD_BUCKET" --quiet
  local secret
  for secret in $SECRETS; do
    run gcloud secrets delete "$secret" --project "$PROJECT" --quiet
  done
  run gcloud iam service-accounts delete "$BUILD_SA" --project "$PROJECT" --quiet
  run gcloud iam service-accounts delete "$RUNTIME_SA" --project "$PROJECT" --quiet
}

main() {
  local action="${1:-}"
  [ -n "$action" ] || { sed -n '2,16p' "$0"; exit 2; }
  project_facts
  case "$action" in
    setup) setup ;;
    build) source_facts; build ;;
    deploy) source_facts; build; deploy_instance; verify ;;
    redeploy)
      DIGEST="${2:-}"
      case "$DIGEST" in sha256:*) ;; *) die "redeploy needs a digest (sha256:...)" ;; esac
      SOURCE_COMMIT=$(git rev-parse HEAD 2>/dev/null || echo unknown)
      [ "$DRY_RUN" = 1 ] && SOURCE_COMMIT="0000000000000000000000000000000000000000"
      deploy_instance
      verify
      ;;
    verify) verify ;;
    teardown) teardown "${2:-}" ;;
    *) die "unknown action: $action" ;;
  esac
}

main "$@"
