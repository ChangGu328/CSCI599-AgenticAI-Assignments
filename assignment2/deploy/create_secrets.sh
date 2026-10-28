#!/usr/bin/env bash
set +x # never trace: a traced line could show a value
# deploy/create_secrets.sh: FOR THE PROJECT OWNER (or a TA in their own project) TO RUN.
# An agent never runs this script and never handles the values (ADR 0081).
#
# Creates the four Assignment 2 secrets in Secret Manager when they are missing, then
# adds one new version to each from a value typed at a hidden prompt or read from a
# .env file. deploy.sh pins the newest enabled version of each secret at deploy time.
#
#   deploy/create_secrets.sh --project ID                       hidden prompt per key
#   deploy/create_secrets.sh --project ID --from-env-file .env  read the keys from a file
#   deploy/create_secrets.sh --project ID --only TAVILY_API_KEY one key only
#   deploy/create_secrets.sh --project ID --dry-run             print the commands; read nothing
#
# Each value is written with `printf '%s'`, never `echo`, so no trailing newline is
# stored (audit G36: a key ending in a newline breaks every provider and Tavily call).
# Surrounding spaces and a Windows line ending are removed; a value with spaces or
# quotes inside, or a placeholder, is refused. No value is printed, logged, or passed
# as a command-line argument. Run it with plain bash, never `bash -x`.

set -euo pipefail

A2_DIR=$(cd "$(dirname "$0")/.." && pwd)
cd "$A2_DIR"
# shellcheck source=service.env
. deploy/service.env

PROJECT="${GCP_PROJECT_ID:-}"
ENV_FILE=""
ONLY=""
DRY_RUN=0

die() {
  printf 'create_secrets.sh: %s\n' "$*" >&2
  exit 2
}

while [ $# -gt 0 ]; do
  case "$1" in
    --project)
      [ $# -ge 2 ] || die "--project needs a project ID"
      PROJECT=$2
      shift
      ;;
    --from-env-file)
      [ $# -ge 2 ] || die "--from-env-file needs a path"
      ENV_FILE=$2
      shift
      ;;
    --only)
      [ $# -ge 2 ] || die "--only needs a variable name"
      ONLY=$2
      shift
      ;;
    --dry-run) DRY_RUN=1 ;;
    -h | --help)
      sed -n '3,20p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *) die "unknown argument: $1" ;;
  esac
  shift
done

[ -n "$PROJECT" ] || die "pass --project (or set GCP_PROJECT_ID)"
printf '%s' "$PROJECT" | grep -Eq '^[a-z][a-z0-9-]{4,28}[a-z0-9]$' || die "'$PROJECT' is not a valid project ID"
case "$SECRET_PREFIX" in csci599 | csci599-a1 | csci599-a1-*) die "refusing an Assignment 1 prefix" ;; esac
if [ -n "$ENV_FILE" ] && [ ! -r "$ENV_FILE" ]; then die "cannot read $ENV_FILE"; fi
if [ -n "$ONLY" ]; then
  case " $SECRET_ENV_NAMES " in *" $ONLY "*) ;; *) die "--only must be one of: $SECRET_ENV_NAMES" ;; esac
fi

secret_id() {
  printf '%s-%s' "$SECRET_PREFIX" "$(printf '%s' "$1" | tr 'A-Z_' 'a-z-')"
}

# The last NAME=value line of the env file, without quotes or surrounding space.
from_env_file() {
  local line
  line=$(grep -E "^[[:space:]]*(export[[:space:]]+)?$1=" "$ENV_FILE" | tail -n 1 || true)
  line=${line#*=}
  line=$(printf '%s' "$line" | tr -d '\r' | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//')
  case "$line" in
    \"*\") line=${line#\"} && line=${line%\"} ;;
    \'*\') line=${line#\'} && line=${line%\'} ;;
  esac
  printf '%s' "$line"
}

checked() { # checked NAME VALUE: refuse values that cannot be a key
  case "$2" in
    *[[:space:]]* | *\"* | *\'*) die "$1 contains spaces or quotes; it is not stored" ;;
    *'<'* | *'>'* | *your* | *YOUR* | *placeholder* | *...*) die "$1 looks like a placeholder; it is not stored" ;;
  esac
}

for name in $SECRET_ENV_NAMES; do
  if [ -n "$ONLY" ] && [ "$name" != "$ONLY" ]; then continue; fi
  sid=$(secret_id "$name")
  if [ "$DRY_RUN" = 1 ]; then
    printf '? gcloud secrets describe %s --project %s --quiet\n' "$sid" "$PROJECT"
    printf '+ gcloud secrets create %s --project %s --replication-policy=user-managed --locations=%s --labels=app=%s  # only if missing\n' \
      "$sid" "$PROJECT" "$GCP_REGION" "$LABEL_APP"
    printf "+ printf '%%s' \"\$%s\" | gcloud secrets versions add %s --project %s --data-file=-\n" "$name" "$sid" "$PROJECT"
    continue
  fi
  if [ -n "$ENV_FILE" ]; then
    value=$(from_env_file "$name")
  else
    printf '%s (input hidden, Enter to skip): ' "$name" >&2
    IFS= read -rs value || value=""
    printf '\n' >&2
    value=$(printf '%s' "$value" | tr -d '\r' | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//')
  fi
  if [ -z "$value" ]; then
    printf 'skipped %s: no value given (the service degrades without it)\n' "$name"
    continue
  fi
  checked "$name" "$value"
  if ! gcloud secrets describe "$sid" --project "$PROJECT" --quiet --format='value(name)' >/dev/null 2>&1; then
    gcloud secrets create "$sid" --project "$PROJECT" --replication-policy=user-managed \
      --locations="$GCP_REGION" --labels="app=$LABEL_APP" --quiet
  fi
  printf '%s' "$value" | gcloud secrets versions add "$sid" --project "$PROJECT" --data-file=- \
    --format='value(name.basename())' >/dev/null
  value=""
  version=$(gcloud secrets versions describe latest --secret "$sid" --project "$PROJECT" --quiet \
    --format='value(name.basename())')
  printf 'stored %s as %s version %s\n' "$name" "$sid" "$version"
done
unset value
printf 'Done. Older versions stay enabled for rollback; deploy.sh pins the newest one.\n'
