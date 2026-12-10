# The image of the campaign reset job csci599-a4-campaign-reset (ADR 0182 item 9; DEPLOYED_RESET.md).
#
# It is the release-candidate migrate image, by digest, plus the reset module and nothing else. The base image
# already holds Python, the locked psycopg, src/db (the schema files and db/apply.py, whose world reader and loader
# pieces the reset calls), src/evals/__init__.py and the world packages under /app/src/migrate/worlds/, which the
# job reads with --world. No world package is copied in here. The base image keeps its user (uid 10001), its
# PYTHONPATH (/app/src) and its entry point, which runs the job's arguments.
#
# MIGRATE_IMAGE is the migrate image reference with its digest. Its registry path holds the project id, so it is
# passed at build time (reset.cloudbuild.json) and never written into a file.
ARG MIGRATE_IMAGE
FROM ${MIGRATE_IMAGE}
COPY evals/campaign/__init__.py evals/campaign/reset.py /app/src/evals/campaign/
