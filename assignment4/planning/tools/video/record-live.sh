#!/usr/bin/env bash
# M12 demo video, live path (planning tool; not part of the archive). One storyboard run of the headless demo
# driver on the deployed release candidate (rc-4) with its pinned model, recorded frame by frame, then the MP4.
#
#   bash assignment4/planning/tools/video/record-live.sh [RUN_ID]      (from the repository root or anywhere)
#
# Steps, modeled on the M10 runner of T-GATE-82:
#   1. reads the project id and the three service addresses from the gcloud configuration (never written out);
#   2. asks for the deployed clerk and controller user names and passwords (read without echo, kept only in this
#      shell's unexported variables and handed to the recording command alone; never written anywhere);
#   3. starts the counterparty proxy (evals/release/invoker_proxy.py) on 127.0.0.1:58599, stopped on exit;
#   4. resets the database once: one migration-job execution with A4_WORLD=demo,A4_RECREATE_DATABASE=countersign;
#   5. runs planning/tools/video/record_live.py once: the driver's normal `run` command with the M10 arguments,
#      while a second DevTools client writes full-page frames and their index (no sign-in page is captured);
#   6. builds the MP4 with planning/tools/video/assemble.py (`live`): the frames between each beat's start and
#      end, frames inside a logged cut skipped, the cut labelled on screen ("model wait cut: N.N s").
# Outputs: <A4OUT>/m12-video/live/<RUN_ID>/ (run log, end-of-beat screenshots, frames, logs) and
# <A4OUT>/m12-video/countersign-demo-rc4-<RUN_ID>.mp4 with its .json record and video-timestamps-*.md table.
# Every log line passes through red(): the project id and number and the service addresses are replaced.
# Review the frames before the video is shared: a status page shown during the redeploy cut is reduced to its
# last frame, and its dependency reasons are text the services wrote.
# Environment: A4OUT (default $HOME/Documents/CSCI599-AgenticAI/Assignments/Assignment4), CHROME (the browser),
# A4_VIDEO_ALLOW_FAILED=1 to build the MP4 from a run whose verdict is not pass.
set -euo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
A4=$(cd "$HERE/../../.." && pwd)
cd "$A4"
A4OUT=${A4OUT:-$HOME/Documents/CSCI599-AgenticAI/Assignments/Assignment4}
RUN_ID=${1:-m12-live-$(date -u +%m%d-%H%M%S)}
case "$RUN_ID" in *[!A-Za-z0-9._-]*|"") echo "the run id may hold letters, digits, dot, dash, underscore" >&2; exit 2;; esac
OUT=$A4OUT/m12-video/live/$RUN_ID
NAME=countersign-demo-rc4-$RUN_ID
RC=planning/evidence/m10-rc4-record-20261207.json
CHROME=${CHROME:-/Applications/Google Chrome.app/Contents/MacOS/Google Chrome}
REGION=us-central1
PORT=58599
CP=http://127.0.0.1:$PORT

[ -d "$A4OUT" ] || { echo "A4OUT does not exist: set A4OUT to the folder of inputs outside the repo" >&2; exit 2; }
[ -e "$OUT" ] && { echo "$OUT exists: choose a new run id" >&2; exit 2; }
[ -f "$RC" ] || { echo "the rc-4 record $RC is missing" >&2; exit 2; }
[ -x "$CHROME" ] || { echo "no browser at $CHROME (set CHROME)" >&2; exit 2; }
[ -x .venv/bin/python ] || { echo "the locked environment .venv is missing (uv sync --locked --group world)" >&2; exit 2; }
command -v gcloud >/dev/null || { echo "gcloud is not installed" >&2; exit 2; }

P=$(gcloud config get-value project 2>/dev/null)
[ -n "$P" ] || { echo "no gcloud project is configured" >&2; exit 1; }
url() { gcloud run services describe "$1" --region "$REGION" --project "$P" --format='value(status.url)'; }
D=$(url csci599-a4-desk); G=$(url csci599-a4-gate); C=$(url csci599-a4-counterparty)
N=$(gcloud projects describe "$P" --format='value(projectNumber)')
[ -n "$N" ] && [ -n "$D" ] && [ -n "$G" ] && [ -n "$C" ] || { echo "a cloud value could not be read" >&2; exit 1; }
red() { sed -e "s/$P/PROJECT/g" -e "s/$N/PROJECT_NUMBER/g" -e "s#$D#DESK_URL#g" -e "s#$G#GATE_URL#g" \
  -e "s#$C#COUNTERPARTY_URL#g"; }

read -r -p "Deployed clerk user name: " CLERK
read -r -s -p "Clerk password: " CLERK_PASSWORD; echo
read -r -p "Deployed controller user name: " CONTROLLER
read -r -s -p "Controller password: " CONTROLLER_PASSWORD; echo
[ -n "$CLERK" ] && [ -n "$CLERK_PASSWORD" ] && [ -n "$CONTROLLER" ] && [ -n "$CONTROLLER_PASSWORD" ] \
  || { echo "all four sign-in values are needed" >&2; exit 2; }

mkdir -p "$OUT/runs" "$OUT/scratch"
LOG=$OUT/record-live.log
note() { echo "== $* $(date -u +%FT%TZ)" | tee -a "$LOG"; }

PROXY=""
cleanup() {
  if [ -n "$PROXY" ]; then kill "$PROXY" 2>/dev/null || true; fi
  unset CLERK_PASSWORD CONTROLLER_PASSWORD
}
trap cleanup EXIT
trap 'exit 130' INT TERM

note "$RUN_ID proxy start"
.venv/bin/python -m evals.release.invoker_proxy --target "$C" --port "$PORT" > /dev/null 2> >(red >> "$OUT/proxy.log") &
PROXY=$!
for _ in $(seq 1 30); do
  curl -s -o /dev/null -w '%{http_code}' "$CP/status" | grep -q 200 && break
  sleep 1
done
curl -s -o /dev/null -w '%{http_code}' "$CP/status" | grep -q 200 \
  || { echo "the counterparty proxy did not answer" | tee -a "$LOG" >&2; exit 1; }

note "$RUN_ID reset"
gcloud run jobs execute csci599-a4-migrate --wait --update-env-vars=A4_WORLD=demo,A4_RECREATE_DATABASE=countersign \
  --region "$REGION" --project "$P" 2>&1 | red | tail -3 | tee -a "$LOG"

note "$RUN_ID run (recorded)"
set +e
A4_HARNESS_CLERK="$CLERK" A4_HARNESS_CLERK_PASSWORD="$CLERK_PASSWORD" \
  A4_HARNESS_CONTROLLER="$CONTROLLER" A4_HARNESS_CONTROLLER_PASSWORD="$CONTROLLER_PASSWORD" \
  A4_DEMO_TARGET=cloud A4_DEMO_PROJECT="$P" A4_DEMO_SCRATCH="$OUT/scratch" \
  uv run --no-sync python planning/tools/video/record_live.py --frames "$OUT/frames" -- \
  --content evals.release.demo_content --out "$OUT/runs" --run-id "$RUN_ID" --rc "$RC" --browser "$CHROME" \
  --service desk="$D" --service gate="$G" --service counterparty="$CP" 2>&1 | red | tail -60 | tee -a "$LOG"
STATUS=${PIPESTATUS[0]}
set -e
unset CLERK_PASSWORD CONTROLLER_PASSWORD
note "$RUN_ID exit=$STATUS"
kill "$PROXY" 2>/dev/null || true
PROXY=""

RUN_LOG=$OUT/runs/$RUN_ID.json
[ -f "$RUN_LOG" ] || { echo "the driver wrote no run log; no video is built" | tee -a "$LOG" >&2; exit 1; }
[ -f "$OUT/frames/summary.json" ] && tee -a "$LOG" < "$OUT/frames/summary.json"
ALLOW=()
if [ "$STATUS" -ne 0 ]; then
  if [ "${A4_VIDEO_ALLOW_FAILED:-0}" = 1 ]; then
    ALLOW=(--allow-failed)
    NAME=$NAME-not-passing
    note "$RUN_ID did not pass; building $NAME because A4_VIDEO_ALLOW_FAILED=1"
  else
    echo "the run did not pass (exit $STATUS); no video is built (A4_VIDEO_ALLOW_FAILED=1 builds one)" \
      | tee -a "$LOG" >&2
    exit "$STATUS"
  fi
fi

note "$RUN_ID assemble $NAME"
uv run --no-sync python planning/tools/video/assemble.py --a4out "$A4OUT" --out "$A4OUT/m12-video" live \
  --run-log "$RUN_LOG" --frames "$OUT/frames" --name "$NAME" ${ALLOW[@]+"${ALLOW[@]}"} --stills 3 120 300 470 2>&1 \
  | red | tee -a "$LOG"
note "$RUN_ID done: $A4OUT/m12-video/$NAME.mp4"
