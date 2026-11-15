#!/usr/bin/env bash
# Owner-only: put the Assignment 3 secret values into Secret Manager (ADR 0070 point 5).
#
# Run by the project owner, on the owner's machine, from the assignment3 directory:
#
#   bash deploy/owner-secrets.sh
#
# What it does, one secret at a time, each step skippable with an empty answer:
#   - creates the secret (label app=csci599-a3) when it does not exist;
#   - adds a version only when the secret has no enabled version yet, unless
#     --replace NAME is given for that secret;
#   - generates the API server key and the operator key itself (random, never shown);
#   - reads the Telegram production bot token and the Tavily key without echo;
#   - uploads the Google OAuth client file and token file from paths you type;
#   - optionally runs the separate ChatGPT sign-in for the instance in a new,
#     empty Hermes home on this machine, uploads its auth.json, and deletes that home;
#   - stores the non-secret owner settings (numeric Telegram ids, send allowlist) as
#     one JSON secret, so they stay out of the repository and the instance description.
#
# No value is printed, logged, put on a command line or written to a file in the
# repository. Values go to gcloud on standard input or from the file you name.
set -u

PROJECT="${GCP_PROJECT_ID:-$(gcloud config get-value project --quiet 2>/dev/null)}"
LABELS="app=csci599-a3"
REPLACE=""
HERMES_BIN="${A3_HERMES_BIN:-hermes}"

while [ $# -gt 0 ]; do
  case "$1" in
    --project) PROJECT="$2"; shift 2 ;;
    --replace) REPLACE="$REPLACE $2"; shift 2 ;;
    --hermes) HERMES_BIN="$2"; shift 2 ;;
    -h|--help) sed -n '2,24p' "$0"; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done

say() { printf '%s\n' "$*"; }

wants_replace() {
  case " $REPLACE " in *" $1 "*) return 0 ;; *) return 1 ;; esac
}

ensure_secret() {
  # $1 = secret name. Creates it when missing. Returns 0 when it exists afterwards.
  if gcloud secrets describe "$1" --project "$PROJECT" --quiet --format='value(name)' >/dev/null 2>&1; then
    return 0
  fi
  gcloud secrets create "$1" --project "$PROJECT" --replication-policy automatic \
    --labels "$LABELS" --quiet --format none
}

has_version() {
  local count
  count=$(gcloud secrets versions list "$1" --project "$PROJECT" --filter 'state=ENABLED' \
    --quiet --format 'value(name)' 2>/dev/null | wc -l | tr -d ' ')
  [ "${count:-0}" -gt 0 ]
}

needs_value() {
  # $1 = secret name. True when a version should be added now.
  ensure_secret "$1" || { say "  could not create $1; skipped"; return 1; }
  if has_version "$1" && ! wants_replace "$1"; then
    say "  $1 already has a value; kept (use --replace $1 to add a new one)"
    return 1
  fi
  return 0
}

add_from_stdin() {
  # Reads the value from standard input.
  if gcloud secrets versions add "$1" --project "$PROJECT" --data-file=- --quiet --format none; then
    say "  $1: new version added"
  else
    say "  $1: adding the version failed"
  fi
}

add_from_file() {
  if [ ! -s "$2" ]; then
    say "  $1: the file is missing or empty; skipped"
    return
  fi
  if gcloud secrets versions add "$1" --project "$PROJECT" --data-file="$2" --quiet --format none; then
    say "  $1: new version added from the file"
  else
    say "  $1: adding the version failed"
  fi
}

random_hex() {
  # $1 = number of random bytes.
  python3 -c "import secrets, sys; sys.stdout.write(secrets.token_hex(int(sys.argv[1])))" "$1"
}

secret_prompt() {
  # $1 = prompt. Reads one line without echo into REPLY_VALUE.
  REPLY_VALUE=""
  printf '%s' "$1"
  IFS= read -rs REPLY_VALUE
  printf '\n'
}

[ -n "$PROJECT" ] || { echo "no project: set GCP_PROJECT_ID or gcloud config set project" >&2; exit 2; }
say "Project: $PROJECT"
say ""

say "1/8 API server key (grader access; generated here, at least 16 characters)"
if needs_value csci599-a3-api-server-key; then
  random_hex 24 | add_from_stdin csci599-a3-api-server-key
fi

say "2/8 Operator key of the run-now endpoint (generated here, 64 hex characters)"
if needs_value csci599-a3-operator-key; then
  random_hex 32 | add_from_stdin csci599-a3-operator-key
fi

say "3/8 Telegram PRODUCTION bot token (not the local-test bot)"
if needs_value csci599-a3-telegram-bot-token; then
  secret_prompt "  paste the token (input hidden; Enter skips): "
  if [ -n "$REPLY_VALUE" ]; then
    printf '%s' "$REPLY_VALUE" | add_from_stdin csci599-a3-telegram-bot-token
  else
    say "  skipped"
  fi
  REPLY_VALUE=""
fi

say "4/8 Tavily search key"
if needs_value csci599-a3-tavily-api-key; then
  secret_prompt "  paste the key (input hidden; Enter skips): "
  if [ -n "$REPLY_VALUE" ]; then
    printf '%s' "$REPLY_VALUE" | add_from_stdin csci599-a3-tavily-api-key
  else
    say "  skipped"
  fi
  REPLY_VALUE=""
fi

say "5/8 Google OAuth client file and token file (the files the M4 broker used)"
if needs_value csci599-a3-google-oauth-client; then
  printf '  path of the client JSON file (Enter skips): '
  IFS= read -r client_path
  [ -n "$client_path" ] && add_from_file csci599-a3-google-oauth-client "$client_path"
fi
if needs_value csci599-a3-google-token; then
  printf '  path of the token JSON file (Enter skips): '
  IFS= read -r token_path
  [ -n "$token_path" ] && add_from_file csci599-a3-google-token "$token_path"
fi

say "6/8 ChatGPT sign-in for the cloud instance (a separate sign-in, not the laptop's)"
if needs_value csci599-a3-chatgpt-auth; then
  printf '  run "hermes auth add openai-codex --browser" in a new empty home now? [y/N] '
  IFS= read -r answer
  if [ "$answer" = "y" ] || [ "$answer" = "Y" ]; then
    tmp_home=$(mktemp -d)
    chmod 700 "$tmp_home"
    if HERMES_HOME="$tmp_home" "$HERMES_BIN" auth add openai-codex --browser; then
      add_from_file csci599-a3-chatgpt-auth "$tmp_home/auth.json"
    else
      say "  the sign-in did not finish; nothing uploaded"
    fi
    rm -rf "$tmp_home"
    say "  the temporary home was deleted"
  else
    say "  skipped"
  fi
fi

say "7/8 Tailscale auth key (reusable, non-ephemeral, tagged)"
if needs_value csci599-a3-tailscale-authkey; then
  printf '  copy the value of the M1 secret a3-tailscale-authkey? [Y/n] (n: paste a new key) '
  IFS= read -r answer
  if [ "$answer" = "n" ] || [ "$answer" = "N" ]; then
    secret_prompt "  paste the key (input hidden; Enter skips): "
    if [ -n "$REPLY_VALUE" ]; then
      printf '%s' "$REPLY_VALUE" | add_from_stdin csci599-a3-tailscale-authkey
    else
      say "  skipped"
    fi
    REPLY_VALUE=""
  else
    gcloud secrets versions access latest --secret a3-tailscale-authkey --project "$PROJECT" \
      --quiet 2>/dev/null | add_from_stdin csci599-a3-tailscale-authkey
  fi
fi

say "8/8 Owner settings (not secret, but personal: laptop tailnet address, Telegram ids, allowlist)"
if needs_value csci599-a3-owner-settings; then
  printf '  your numeric Telegram user id (Enter skips this step): '
  IFS= read -r tg_user
  if [ -n "$tg_user" ]; then
    printf '  chat id for deliveries and approvals (Enter = the same as the user id): '
    IFS= read -r tg_chat
    [ -z "$tg_chat" ] && tg_chat="$tg_user"
    printf '  send allowlist: addresses or @domain entries, comma separated (Enter = none): '
    IFS= read -r allowlist
    laptop_ip=$(tailscale ip -4 2>/dev/null | head -n 1)
    printf '  laptop tailnet IPv4 address for Ollama (Enter = %s): ' "${laptop_ip:-none found}"
    IFS= read -r laptop_answer
    [ -n "$laptop_answer" ] && laptop_ip="$laptop_answer"
    python3 - "$tg_user" "$tg_chat" "$allowlist" "$laptop_ip" <<'PY' | add_from_stdin csci599-a3-owner-settings
import json, sys
user, chat, allow, laptop = sys.argv[1:5]
settings = {
    "TELEGRAM_ALLOWED_USERS": user,
    "A3_OWNER_TELEGRAM_USER_ID": user,
    "A3_OWNER_TELEGRAM_CHAT_ID": chat,
    "TELEGRAM_HOME_CHANNEL": chat,
    "A3_SEND_ALLOWLIST": allow,
}
if laptop:
    settings["A3_LOCAL_BASE_URL"] = "http://" + laptop + ":11434"
sys.stdout.write(json.dumps(settings))
PY
  else
    say "  skipped"
  fi
fi

say ""
say "Done. Secret names (no values):"
gcloud secrets list --project "$PROJECT" --filter 'labels.app=csci599-a3' \
  --quiet --format 'table(name.basename(),createTime.date("%Y-%m-%d %H:%M"))'
