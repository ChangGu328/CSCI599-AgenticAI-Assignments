#!/bin/sh
# Entry point of every Countersign image (deploy/Dockerfile).
#
# Under Docker Compose each secret is mounted as a file under /run/secrets. A secret whose file name
# is an A4_ variable name (the compose file sets it with the long syntax, target: A4_DB_PASSWORD) is
# exported as that variable, so the services read the same variables as on Cloud Run, where Secret
# Manager sets them and /run/secrets does not exist. Any other secret file (the model key file) stays
# a file. No value is ever printed.
#
# Without arguments it runs the image's own program, python -m "$A4_SERVICE"; with arguments it runs
# them instead (a Cloud Run job or a Compose command may override the program).
set -eu

if [ -d /run/secrets ]; then
  for path in /run/secrets/A4_*; do
    [ -f "$path" ] || continue
    name=${path##*/}
    case $name in
      *[!A-Z0-9_]*) continue ;;
    esac
    value=$(cat "$path")
    export "$name=$value"
  done
fi

if [ "$#" -eq 0 ]; then
  exec python -m "$A4_SERVICE"
fi
exec "$@"
