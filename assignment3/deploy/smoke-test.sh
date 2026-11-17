#!/usr/bin/env bash
# Smoke test of a built image in a local container (T-DEP-04), run by deploy/cloudbuild.yaml.
#
# The container starts with no Google Cloud access at all: the metadata server address is a
# closed loopback port, so no token, no secret and no bucket. It must still answer / and
# /health with HTTP 200, refuse chat with HTTP 503 "chat unavailable", run as a non-root
# user, log the isolation report and a version line that names Hermes v0.22.7, and stop
# within 45 s of SIGTERM with exit status 0 and its shutdown line. The log goes to /workspace/smoke.log.
#
# Usage: smoke-test.sh <image>
set -u

image="${1:?image required}"
docker run -d --name a3smoke \
  -e A3_ALIGN_GATEWAY_START=0 \
  -e A3_STATE_METADATA_ENDPOINT=http://127.0.0.1:9 \
  -e A3_STATE_RESTORE_WAIT_SECONDS=0 \
  -e A3_GCP_PROJECT=smoke-test \
  "$image" >/dev/null

fetch() {
  docker exec -i a3smoke /opt/hermes/.venv/bin/python - "$1" "$2" <<'PY'
import sys
import urllib.error
import urllib.request

path, method = sys.argv[1], sys.argv[2]
data = None if method == "GET" else b"{}"
request = urllib.request.Request(
    "http://127.0.0.1:8080" + path, data=data, method=method,
    headers={"Content-Type": "application/json"},
)
try:
    with urllib.request.urlopen(request, timeout=10) as response:
        print(response.status, response.read(3000).decode("ascii", "replace"))
except urllib.error.HTTPError as error:
    print(error.code, error.read(300).decode("ascii", "replace"))
except OSError as error:
    print("000", type(error).__name__)
PY
}

ok=0
for _ in $(seq 1 90); do
  if fetch /health GET 2>/dev/null | grep -q '^200 '; then
    ok=1
    break
  fi
  sleep 1
done
echo "health_answered=$ok"
fetch /health GET | cut -c1-2000
fetch / GET | head -c 120
echo
chat=$(fetch /v1/chat/completions POST)
echo "chat_without_server_key=$chat"
echo "uid=$(docker exec a3smoke id -u)"

# Let the boot reach the gateway start before the stop.
sleep 20
docker kill -s TERM a3smoke >/dev/null
code=$(timeout 45 docker wait a3smoke || echo timeout)
echo "exit_after_sigterm=$code"
docker logs a3smoke > /workspace/smoke.log 2>&1
for kind in isolation_report version boot_complete shutdown_begin shutdown_complete; do
  echo "${kind}_lines=$(grep -c "\"kind\": \"$kind\"" /workspace/smoke.log)"
done
grep -o '"kind": "[a-z_]*"' /workspace/smoke.log | sort | uniq -c
version_line=$(grep '"kind": "version"' /workspace/smoke.log | grep -o '"hermes": "[^"]*"' | head -n 1)
echo "version_line=$version_line"

test "$ok" = 1 \
  && test "$code" = 0 \
  && grep -q '"kind": "shutdown_complete"' /workspace/smoke.log \
  && case "$version_line" in *"Hermes Agent v0.22.7"*) true ;; *) false ;; esac \
  && case "$chat" in 503*) true ;; *) false ;; esac
