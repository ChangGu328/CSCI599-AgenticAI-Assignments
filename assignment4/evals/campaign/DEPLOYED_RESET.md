# The full reset on the deployed database: a design

Status: adopted by ADR 0182 (item 9), under the owner's pre-approval of the
agent's recommendations for M11 (prompt record 2026-12-08T033305Z). ADR 0182
changed one point of the proposal: the image carries no copy of a world
package and reads the migrate image's own copy (below). The record of each
cloud step is written when the step runs.

## Why a job

FULL-T and FULL-S run on the deployed release candidate. Test-set
specification 13.4 asks for the same full reset before each of their task
batches and session-1 batches. The Cloud SQL database has no public address:
only Cloud Run reaches it, through the Cloud SQL connector, and only the
migration job holds the migrator's password (`deploy/db_report.py` explains
this). The release-candidate migrate image does not carry `evals/campaign/`,
and changing that image or anything under `src/`, `db/` or `deploy/` after the
release-candidate tag counts as a fix (check T-GATE-56). So the reset runs as
a small Cloud Run job of its own, built from a new Dockerfile outside those
directories.

## The image

It is built on the release-candidate migrate image, by digest. That image
already holds Python, the locked psycopg, `db/` (the schema files and
`db/apply.py`, whose loader the reset calls), `evals/__init__.py`, the launcher
and the world packages it can load, under `/app/src/migrate/worlds/<name>/`.
The Dockerfile, `evals/campaign/reset.Dockerfile`, adds only the reset module:

```dockerfile
ARG MIGRATE_IMAGE
FROM ${MIGRATE_IMAGE}
COPY evals/campaign/__init__.py evals/campaign/reset.py /app/src/evals/campaign/
```

`MIGRATE_IMAGE` is the rc-4 migrate reference with its digest. Its registry
path holds the project id, so it is passed at build time and never written
into a file. The build context is a new directory outside the repository
that holds exactly `reset.Dockerfile`, `cloudbuild.json` (a copy of
`evals/campaign/reset.cloudbuild.json`) and the two Python files at their
paths under `evals/campaign/`. The job names the world with
`--world /app/src/migrate/worlds/<name>`, so no copy of the held-out world
leaves the migrate image. The reset checks every table file against the
digest its manifest pins, and the static tables of the database against the
package, before any change. The base image keeps its user (uid 10001) and its
entry point, which runs the job's arguments.

## Cloud changes, exactly

1. Build and push the image with Cloud Build into the existing Artifact
   Registry repository `csci599-a4`. The build argument needs a build
   configuration, as the deploy's own builds use
   (`deploy/cloud/commands.py` `submit_build`). `CONTEXT_DIR/cloudbuild.json`
   is `evals/campaign/reset.cloudbuild.json`: one docker build step with
   `--build-arg MIGRATE_IMAGE=${_MIGRATE_IMAGE}`, `--file reset.Dockerfile`
   and `--tag ${_IMAGE}`, and the image pushed.

   ```sh
   gcloud builds submit CONTEXT_DIR --config=CONTEXT_DIR/cloudbuild.json \
     --substitutions=_IMAGE=us-central1-docker.pkg.dev/PROJECT/csci599-a4/campaign-reset:BUILD_ID,_MIGRATE_IMAGE=us-central1-docker.pkg.dev/PROJECT/csci599-a4/migrate@sha256:MIGRATE_DIGEST \
     --region=us-central1 --timeout=1200s --project=PROJECT
   ```

   The digest is then read with
   `gcloud artifacts docker images describe us-central1-docker.pkg.dev/PROJECT/csci599-a4/campaign-reset:BUILD_ID --project=PROJECT --format='value(image_summary.fully_qualified_digest)'`.
2. Create the job, named and labelled like every Assignment 4 resource:

   ```sh
   gcloud run jobs deploy csci599-a4-campaign-reset \
     --image=us-central1-docker.pkg.dev/PROJECT/csci599-a4/campaign-reset@sha256:DIGEST \
     --service-account=csci599-a4-migrate@PROJECT.iam.gserviceaccount.com \
     --set-cloudsql-instances=PROJECT:us-central1:csci599-a4-sql \
     --set-secrets=A4_DB_MIGRATOR_PASSWORD=csci599-a4-db-migrator:latest \
     --set-env-vars=A4_DB_INSTANCE=PROJECT:us-central1:csci599-a4-sql,A4_DB_NAME=countersign \
     --args=python,-m,evals.campaign.reset,full,--from-env,--world,/app/src/migrate/worlds/sealed,--skip-counter-wait \
     --tasks=1 --max-retries=0 --cpu=1 --memory=512Mi --task-timeout=600s \
     --labels=app=csci599-a4 --region=us-central1 --project=PROJECT
   ```

3. Service account: none new. The job runs as `csci599-a4-migrate`, which the
   release-candidate deploy already let read `csci599-a4-db-migrator` and
   connect to Cloud SQL (`roles/cloudsql.client`). The person who creates the
   job needs `iam.serviceAccounts.actAs` on that account, which the owner has.
4. Secret: none new. The job reads only the migrator's password, the least of
   the migration job's secrets. It does not read the administrator's password,
   the other roles' passwords or the sign-in users.
5. Connection: `--set-cloudsql-instances` mounts the instance's socket under
   `/cloudsql/`. With `--from-env`, `evals/campaign/reset.py` connects as
   `migrator` to `A4_DB_NAME` over the socket that `A4_DB_INSTANCE` names.
6. Removal after the campaign:
   `gcloud run jobs delete csci599-a4-campaign-reset --region=us-central1 --project=PROJECT --quiet`
   and
   `gcloud artifacts docker images delete us-central1-docker.pkg.dev/PROJECT/csci599-a4/campaign-reset@sha256:DIGEST --project=PROJECT --quiet`.
   The teardown (`deploy/cloud/teardown.py`) does not know the job, and
   adding it there would be a change under `deploy/`. The leftover survey
   lists every remaining `csci599-a4` resource, so a job left behind shows
   up there.

Cost: one build of a few small layers on top of an image the repository
already stores, and per execution a few seconds of one vCPU with 512 MiB,
billed per second. This is an estimate, not a measurement.

## How the harness runs it

Before each FULL-T task batch and each FULL-S session-1 batch:

1. `gcloud run jobs execute csci599-a4-campaign-reset --wait --region=us-central1 --project=PROJECT`.
   The exit status of `--wait` is the job's own: 0 only when the reset
   committed.
2. Read the execution's one JSON line (record `a4-campaign-reset`) with the
   query of `deploy/cloud/live_grants.py` `execution_logs`, and require
   `"ok": true` and telemetry `after` not below `before`. The line holds no
   URL password, secret or row content.
3. Run `python -m evals.campaign.reset counters` locally. It waits out the
   60-second ingress window from the end of the batch and touches nothing.
   The job skips that wait, so a Cloud Run task does not bill a minute of
   sleep.

Before each FULL-S session-2 batch, only step 3 runs.

The Cloud Run services stay up during a reset and are idle between batches.
The Cloud Scheduler ticks keep running. A tick that meets the reset's locks
waits at most the reset's lock timeout (10 s) and then sees the reset state.
One assumption has not been checked: that the services keep no state outside
PostgreSQL that names a removed case. In the dress rehearsal every case of a
batch reached its final state before the next batch started.

## Points to keep in mind

- The reset reads the world from the migrate image, so that image must carry
  it. The deployed database must already hold the same world (static row
  counts are checked first), loaded by the migration job with
  `A4_WORLD=sealed` (ADR 0182 item 8). If the migration job reports the
  world missing, the fallback of ADR 0182 (a copy in the build context) is
  recorded before it is used.
- The reset empties `cases.plan_versions`, `cases.mismatches`, the retrieval
  rounds and the memory tables. Whatever the judges need from them must be
  exported before the next batch's reset. The harness exports each task's
  snapshot at the end of its run. The telemetry and the result files stay.
