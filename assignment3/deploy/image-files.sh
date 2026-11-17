#!/usr/bin/env bash
# Copy the files of a built image that this assignment adds or writes (/app, /opt/a3,
# /etc/passwd) to /workspace/image-fs, so that the next Cloud Build step can scan
# them for secrets with Gitleaks (T-SEC-10 image layer scan). Run by deploy/cloudbuild.yaml.
#
# Usage: image-files.sh <image>
set -eu
image="${1:?image required}"
rm -rf /workspace/image-fs
mkdir -p /workspace/image-fs
docker create --name a3scan "$image" >/dev/null
docker export a3scan | tar -x -C /workspace/image-fs app opt/a3 etc/passwd
docker rm a3scan >/dev/null
find /workspace/image-fs -type f | wc -l | sed 's/^/image_files_to_scan=/'
