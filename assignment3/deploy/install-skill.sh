#!/bin/sh
# Image build step (ADR 0070 point 1, T-ADV-03): install the custom skill from the public
# tap into a new, empty Hermes home, keep the installed tree at /opt/a3/skills, and keep a
# transcript at /opt/a3/skill-install-transcript.txt with the account part of the tap
# replaced by <owner>. The transcript is also printed into the build log. Any failure fails
# the build: an image without the published skill is not deployed.
#
# Usage: install-skill.sh <owner>/<repository>
set -eu

tap="${1:-}"
if [ -z "$tap" ]; then
  echo "install-skill.sh: the tap (owner/repository) is required" >&2
  exit 2
fi
owner="${tap%%/*}"
hermes=/opt/hermes/.venv/bin/hermes
work=/opt/a3/build-home
raw=/opt/a3/skill-install-raw.txt
out=/opt/a3/skill-install-transcript.txt

rm -rf "$work"
mkdir -p "$work" /opt/a3/skills
HERMES_HOME="$work"
NO_COLOR=1
COLUMNS=200
export HERMES_HOME NO_COLOR COLUMNS

run() {
  echo "\$ $*" | sed "s#$owner/#<owner>/#g"
  "$@"
  echo "[exit $?]"
}

status=0
{
  date -u '+# UTC %Y-%m-%dT%H:%M:%SZ, inside the image build, HERMES_HOME new and empty'
  run "$hermes" --version
  run "$hermes" skills tap list
  run "$hermes" skills tap add "$tap"
  run "$hermes" skills install "$tap/skills/deadline-radar" --yes
  run "$hermes" skills list
} > "$raw" 2>&1 || status=$?

sed "s#$owner/#<owner>/#g; s#$owner\b#<owner>#g" "$raw" > "$out"
rm -f "$raw"
cat "$out"

if [ "$status" -ne 0 ]; then
  echo "install-skill.sh: the install failed (status $status)" >&2
  exit 1
fi
if [ ! -f "$work/skills/deadline-radar/SKILL.md" ]; then
  echo "install-skill.sh: SKILL.md was not installed" >&2
  exit 1
fi
# The hub's download cache of the public skill index is not needed at run time and holds
# third-party catalogue data that nobody reviewed for this image; it is not kept.
rm -rf "$work/skills/.hub/index-cache"
cp -a "$work/skills/." /opt/a3/skills/
rm -rf "$work"
echo "install-skill.sh: installed into /opt/a3/skills"
