#!/bin/sh
# Build the M5C image with Cloud Build and deploy it to Cloud Run (ADR 0025).
#
# As in the handout, run from this directory after loading .env into the shell:
#   set -a; . ./.env; set +a
#   GCP_PROJECT_ID=<project-id> ./deploy.sh
#
# Credentials come only from the shell environment and reach Cloud Run through
# --set-env-vars. This script contains no credential and never prints one.
set -eu

: "${GCP_PROJECT_ID:?Set GCP_PROJECT_ID to the target Google Cloud project.}"
: "${OPENAI_API_KEY:?Load .env into this shell so OPENAI_API_KEY is set.}"
: "${TAVILY_API_KEY:?Load .env into this shell so TAVILY_API_KEY is set.}"
REGION="${GCP_REGION:-us-west2}"  # us-west2 is Los Angeles (ADR 0025 revision).
MODEL="${OPENAI_MODEL:-gpt-5.6-sol}"
SERVICE=csci599-a1
REPOSITORY=csci599
RUNTIME_NAME=csci599-a1-runtime
RUNTIME_ACCOUNT="${RUNTIME_NAME}@${GCP_PROJECT_ID}.iam.gserviceaccount.com"
cd "$(dirname "$0")"

case "${GCP_PROJECT_ID}${REGION}${MODEL}" in
*[!A-Za-z0-9._-]*)
    echo "The project, region, or model contains unexpected characters." >&2
    exit 2
    ;;
esac
# --set-env-vars splits on commas; refuse values it cannot pass intact.
for value in "$OPENAI_API_KEY" "$TAVILY_API_KEY"; do
    case "$value" in
    *[!A-Za-z0-9_-]*)
        echo "A credential contains characters that --set-env-vars cannot pass." >&2
        exit 2
        ;;
    esac
done

TAG=$(git rev-parse --short=12 HEAD 2>/dev/null || date -u +%Y%m%d%H%M%S)
IMAGE="${REGION}-docker.pkg.dev/${GCP_PROJECT_ID}/${REPOSITORY}/${SERVICE}"

gcloud services enable run.googleapis.com cloudbuild.googleapis.com \
    artifactregistry.googleapis.com --project "$GCP_PROJECT_ID"

if ! gcloud artifacts repositories describe "$REPOSITORY" --location "$REGION" \
    --project "$GCP_PROJECT_ID" >/dev/null 2>&1; then
    gcloud artifacts repositories create "$REPOSITORY" --repository-format docker \
        --location "$REGION" --project "$GCP_PROJECT_ID" \
        --description "CSCI 599 Assignment 1 images"
fi

# The service calls no Google API, so its identity holds no project role.
if ! gcloud iam service-accounts describe "$RUNTIME_ACCOUNT" \
    --project "$GCP_PROJECT_ID" >/dev/null 2>&1; then
    gcloud iam service-accounts create "$RUNTIME_NAME" --project "$GCP_PROJECT_ID" \
        --display-name "CSCI 599 A1 Cloud Run runtime (no roles)"
fi

gcloud builds submit --project "$GCP_PROJECT_ID" --region "$REGION" \
    --tag "${IMAGE}:${TAG}" .
DIGEST=$(gcloud artifacts docker images describe "${IMAGE}:${TAG}" \
    --project "$GCP_PROJECT_ID" --format 'value(image_summary.digest)')

# Deploy by digest so the revision is pinned to the exact image just built.
gcloud run deploy "$SERVICE" \
    --project "$GCP_PROJECT_ID" \
    --region "$REGION" \
    --platform managed \
    --image "${IMAGE}@${DIGEST}" \
    --service-account "$RUNTIME_ACCOUNT" \
    --allow-unauthenticated \
    --memory 1Gi \
    --cpu 1 \
    --min-instances 0 \
    --max-instances 1 \
    --concurrency 8 \
    --timeout 300 \
    --cpu-boost \
    --execution-environment gen2 \
    --liveness-probe "httpGet.path=/health,httpGet.port=8080,periodSeconds=30,timeoutSeconds=5,failureThreshold=3" \
    --set-env-vars "OPENAI_API_KEY=${OPENAI_API_KEY},TAVILY_API_KEY=${TAVILY_API_KEY},OPENAI_MODEL=${MODEL}"

echo "Image: ${IMAGE}@${DIGEST}"
echo "Service URL: $(gcloud run services describe "$SERVICE" --project "$GCP_PROJECT_ID" \
    --region "$REGION" --format 'value(status.url)')"
