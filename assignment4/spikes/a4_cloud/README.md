# Cloud spikes A-4, A-1 and A-8 (M1)

Throwaway code for three assumptions of plan Section 13 that need the cloud:
two small Cloud Run services built from one image, two one-off Cloud Run jobs,
one Cloud SQL instance, and the scripts that deploy, probe and remove them. It
is not part of the application and stays out of the submission archive (ADR
0034).

Status: the live runs took place on 2026-11-21. The first A-4 probe (04:00:39Z
to 04:21:07Z) passed 7 of the 10 conditions of the A-4 gate. Commit 892c584
then moved the health endpoint from `/healthz`, which Cloud Run's front end
answers itself, to `/health` (see [Health endpoint](#health-endpoint)), and
changed the DDL-right condition to measure `desk_rw`'s connections (see
[cloudspike/db_roles/README.md](cloudspike/db_roles/README.md)). After the
redeploy, the A-4 rerun (05:21:41Z to 05:42:08Z) passed all 10 conditions, A-1
passed 7 of its 7 and A-8 3 of its 3, and the teardown ran from 05:45:10Z to
05:47:33Z. The records are kept under `planning/evidence/`. The decision on
what the DDL-right condition counts is a separate decision record. The deploy,
probe and teardown scripts print their commands by default and act only with
`--live`; the live runs are the coordinator's, in the order deploy, A-4, A-1,
A-8, teardown. `run_order.py` reads local files only.

| Spike | Assumption | Check | README |
| --- | --- | --- | --- |
| A-4 | Cloud Run reaches Cloud SQL with per-service roles, and the model's role cannot write payments | T-DEP-01 (T-DEP-02 and T-GATE-30 read its record) | [cloudspike/db_roles/README.md](cloudspike/db_roles/README.md) |
| A-1 | a2a-sdk 1.3.1 serves and calls protocol 1.0 between the two services with default CPU allocation and a database task store | T-GATE-10 | [cloudspike/a2a_link/README.md](cloudspike/a2a_link/README.md) |
| A-8 | Cloud Run identity tokens authenticate the three service edges of ADR 0014 | T-GATE-31 | [cloudspike/edge_identity/README.md](cloudspike/edge_identity/README.md) |

## Layout

| Path | Role |
| --- | --- |
| `deploy.py`, `teardown.py`, `probe.py` | Entry points; each calls the module of the same name in `cloudspike/` |
| `Dockerfile` | The one image of both services and both jobs |
| `cloudspike/names.py` | Resource names, labels and region of the approved list |
| `cloudspike/commands.py` | Every gcloud command, as an argument list, with the cost flags |
| `cloudspike/steps.py`, `deploy.py`, `teardown.py`, `sqladmin.py`, `leftovers.py` | The step model (dry run or live), the deploy and teardown plans, the login of the migration role, the report of what is left |
| `cloudspike/service.py`, `settings.py`, `database.py` | The desk-like and gate-like services (role set by `SPIKE_ROLE`) |
| `cloudspike/db_roles/` | Spike A-4: migration SQL with the connection census function, the migration job, the in-service checks, the hold of the pools, the probe |
| `cloudspike/a2a_link/` | Spike A-1: the A2A server (gate), the client scenarios (desk), the wire capture, the probe |
| `cloudspike/edge_identity/` | Spike A-8: the edge calls, the scheduler stand-in job, the probe |
| `cloudspike/probing.py`, `probe.py`, `evidence.py` | What the three probes share, their command line, and the writer of result files |
| `run_order.py`, `cloudspike/run_order.py` | Check T-DEP-02: compares the ledger's run events with the A-4, A-1 and A-8 records and writes the comparison (local files only) |
| `tests/` | Offline unit tests |

## Resources and cost

Exactly the list the owner approved for M1, all in `us-central1`, each named
`csci599-a4-spike-*` and labelled `app=csci599-a4` and `purpose=m1-spike`
where its type takes labels:

| Resource | Name | Settings that decide the cost |
| --- | --- | --- |
| Cloud SQL for PostgreSQL | `csci599-a4-spike-sql` | `--database-version=POSTGRES_17 --edition=ENTERPRISE --tier=db-f1-micro --availability-type=ZONAL --storage-type=SSD --storage-size=10 --no-backup --no-storage-auto-increase --no-final-backup --no-retain-backups-on-delete` |
| Cloud Run services | `csci599-a4-spike-desk`, `csci599-a4-spike-gate` | `--cpu-throttling` (request-based billing, the default CPU allocation), `--min-instances=0 --max-instances=2 --cpu=1 --memory=512Mi --concurrency=10 --timeout=300 --cpu-boost`, `--no-allow-unauthenticated` |
| Cloud Run jobs | `csci599-a4-spike-migrate`, `csci599-a4-spike-sched` | `--tasks=1 --max-retries=0 --cpu=1 --memory=512Mi` |
| Service accounts | `csci599-a4-spike-desk`, `-gate`, `-sched`, `-migrate` | free |
| Secret Manager secrets | `csci599-a4-spike-db-migrate`, `-db-desk-rw`, `-db-gate-rw` | one version each, inside the free tier |
| Artifact Registry repository | `csci599-a4-spike` | one image of a few hundred MB |
| Cloud Build | builds the image | inside the free tier |

The Cloud SQL instance is the only resource with a noticeable cost: about USD
2.17 a week, by `planning/evidence/m0-cloud-sql-facts-20261119.json`. Without
`--edition`, PostgreSQL 17 would default to Enterprise Plus at about USD 42.50
a week; the deploy sets it explicitly. The approval bounds the lifetime at 48
hours and asks for a stop and a report before USD 5. Only `gcloud beta sql
instances create` takes `--labels`, so that one command needs the beta
component of gcloud.

`gcloud builds submit` stages the source in the bucket
`<project-id>_cloudbuild`, which it creates when absent; the teardown deletes
it. The deploy enables the APIs the resources need (free) and leaves them
enabled. It does not enable the Compute Engine API: the project already has
the Compute Engine default service account, which Cloud Build uses. If the
build fails because that API is disabled, the error says so (a hint names
`compute.googleapis.com`) and the coordinator decides.

## Running

From the assignment directory, with the locked environment. `PROJECT_ID` is
the id of the Assignment 4 project; it is passed on the command line and never
written to a file.

```sh
# Dry runs (the default): print every command, run nothing.
uv run --locked --no-sync python spikes/a4_cloud/deploy.py --project PROJECT_ID
uv run --locked --no-sync python spikes/a4_cloud/probe.py a4 --project PROJECT_ID --out RESULT.json
uv run --locked --no-sync python spikes/a4_cloud/teardown.py --project PROJECT_ID

# Live (the coordinator, after the owner's go-ahead): add --live.
uv run --locked --no-sync python spikes/a4_cloud/deploy.py --project PROJECT_ID --live --record DEPLOY.json
uv run --locked --no-sync python spikes/a4_cloud/probe.py a4 --project PROJECT_ID --out A4.json --live
uv run --locked --no-sync python spikes/a4_cloud/probe.py a1 --project PROJECT_ID --out A1.json --live
uv run --locked --no-sync python spikes/a4_cloud/probe.py a8 --project PROJECT_ID --out A8.json --live
uv run --locked --no-sync python spikes/a4_cloud/teardown.py --project PROJECT_ID --live --record TEARDOWN.json
```

Run each live command through `python3 scripts/workflow.py run --label <label>
-- <command>` so that the ledger holds the order that T-DEP-02 checks (A-4
before A-1 and A-8). Give every `--out` and `--record` a new path; the scripts
refuse to overwrite a file. The deploy runs its commands in the assignment
directory and names local paths relative to it (`spikes/a4_cloud/build/image`),
so no absolute local path enters a command, a printed plan or a record.

After the live runs, this command writes the comparison of check T-DEP-02. It
reads local files only and needs no `--live`:

```sh
uv run --locked --no-sync python spikes/a4_cloud/run_order.py \
  --a4 planning/evidence/m1-a4-result-rerun-20261121.json \
  --a4-first planning/evidence/m1-a4-result-first-run-20261121.json \
  --a1 planning/evidence/m1-a1-result-20261121.json \
  --a8 planning/evidence/m1-a8-result-20261121.json \
  --out COMPARISON.json
```

It reads every event under `planning/events/` (`--events-dir`) and matches each
record to the one run event of its spike (label exactly `m1-a4-probe` or
`m1-a4-probe-2`, `m1-a1-probe`, `m1-a8-probe`; a near miss such as
`m1-a1-probe-2` is ignored) whose window, widened by two seconds on each side
because the records keep whole seconds, holds the record's start and finish;
both ends of the widened window count. The `--a4` record must be the passing
A-4 record: its `gate.passed` is true and the run event matched to it exited
with status 0. Exit status:

- 0: the four conditions pass;
- 3: a condition fails;
- 1: an input cannot be read or is ambiguous (a record that matches no run
  event or more than one, an `--a4` record that is not the passing A-4 record,
  a walk of previous links that meets an id the ledger lacks), and nothing is
  written; a failed write of the comparison also exits with 1;
- 2: a usage error, which argparse reports, such as an `--out` file that
  exists or a `--recorded-at` that is not a UTC timestamp; nothing is written.

`--recorded-at` sets the time written in the file (default: now), so that a
second run on the same inputs writes the same bytes.

The deploy first reads the project number (read only), so that its record can
redact it, and stops before any step when it cannot. It then runs the free and
cheap steps (billing check, APIs, service accounts, repository, image build)
and creates the Cloud SQL instance only after the image exists, so that an
early failure leaves nothing that bills. A step whose resource exists is
skipped, so a stopped deploy can be run again; the deploy stops at the first
failure. The image build, the deploys of the jobs and services and the run of
the migration job have no such check, so a deploy run again after a change of
the code builds a new image, deploys it and runs the migration again (its
statements are idempotent). A transport error of an HTTP call or an
operating-system error ends its step like a failed command and is kept in the
journal.

## Health endpoint

Both services answer `GET /health` (`names.HEALTH_PATH`). Cloud Run's front end
answers some URL paths itself and never passes them to a container: paths that
start with `/_ah/` and some paths that end in `z` (Cloud Run's known issues
advise avoiding every path that ends in `z`). In the first live run the
endpoint was `/healthz`: both cold-start samples and both health reads got the
front end's own 404 page, and the probe took the 404 for a warm sample.

An answer counts only when the service's own container gave it: it carries the
`x-spike-service` header that the container sets on every response, its status
is 200, and its body holds the health endpoint's own fields (`service`, `role`,
`revision`, `process`, `uptime_seconds`, `requests_before`) for that service.
Otherwise a cold-start sample is recorded as not measured (`"measured": false`,
`"cold": null`) with the reason, and a health read is marked the same way;
neither ever counts as a warm or a cold sample. `tests/test_cloud_service.py`
keeps every route of both services off the reserved paths, and in
`tests/test_cloud_probes.py` the probes call the services' own apps through a
fake front end that answers the reserved paths itself.

The deploy configures no HTTP health check, on purpose: Cloud Run's default
startup probe for a new service is a TCP probe, which sends no HTTP request, so
the first request that a new instance serves is the A-4 probe's cold-start
sample (`requests_before` 0); an HTTP probe would be served before it. The
scheduler stand-in calls only the tick endpoints.

The teardown deletes the Cloud SQL instance first, the only resource with a
noticeable cost, then the jobs, services, secrets, project-level bindings,
service accounts, repository and staging bucket. Every deletion is tried even
after another one failed. A deletion is skipped only when gcloud itself answers
its read-only `describe` check that the resource does not exist: gcloud's error
line for that very command (such as `ERROR: (gcloud.run.jobs.describe) Cannot
find job [...]`) gives a not-found answer and no refusal. A check that fails
for another reason (a permission or transient error) does not count as
absence, so the deletion is tried. A check that did not run at all (gcloud not
found, not executable or stopped by the time limit, which the runner reports
with exit status 127, 126 or 124 and its own message) is reported as a failure
of its step, whatever the deletion then does. At the end it reports every
failure, lists each resource type by name prefix and by the label
`purpose=m1-spike`, and exits with status 1 when a deletion failed, anything is
left or a listing failed. When the project number cannot be read, the teardown
still runs and its record replaces every run of 10 or more digits instead,
also one glued to a letter, such as the number in the Cloud SQL service
agent's address `p<number>-<id>@gcp-sa-cloud-sql.iam.gserviceaccount.com`.

With `--record`, the deploy and the teardown write their journal whatever
happens, also when a step fails, an unexpected error escapes or the run is
interrupted. The record states `complete` (the executor reached the end of the
plan), the steps attempted, every failure with its error, and for the teardown
the leftover report. The probes write their record the same way: always, with
`complete` false and the reason when they stopped early.

## Secrets and identity

- The deploy generates the three database passwords in memory and passes each
  to `gcloud secrets create --data-file=-` on standard input; no password is
  printed, written to disk or passed as an argument. When a secret already
  exists (a rerun), the migration role's value is read back into memory.
- The migration role is a Cloud SQL built-in user. Its password goes to the
  Cloud SQL Admin API in a request body, because gcloud keeps the arguments of
  a command in its local log. A built-in user is a member of
  `cloudsqlsuperuser`, which the bootstrap needs (`CREATE EXTENSION vector`,
  `CREATE ROLE`); the approved list holds no fourth secret for a separate
  bootstrap login.
- `desk_rw` and `gate_rw` are created in SQL by the migration job, with
  `LOGIN` and no other attribute. Each service reads only its own secret.
- The probes call the services with the identity token of the person who runs
  them (`gcloud auth print-identity-token`), held in memory only.
- `cloudspike/evidence.py` writes every result file, the deploy and teardown
  journals included, with one redactor (`project_redactor`): it replaces the
  project id, the project number, the service URLs and hosts, and any personal
  account address with placeholders, writes local paths relative to the
  assignment directory (a path under the home directory becomes `<home>/...`,
  any other absolute local path `<local-path>`), refuses a record that holds
  anything shaped like a token, refuses to overwrite a file and writes ASCII
  only. Records are built field by field; no raw describe output is kept.
  Error text that a record keeps only in part (why a run or a probe stopped,
  the text of an answer that is not JSON, the error of an A2A scenario, the
  message and detail of a database connection attempt) is redacted first and
  cut to its length after, so that a cut never leaves part of an identifier;
  desk sends the error of a scenario and the text of a connection attempt
  whole, because only the local probe knows every identifier.

## The image

`deploy.py` stages `build/image/` (ignored by Git): the `Dockerfile`, the
`cloudspike` package and `requirements.txt`, which `uv export --frozen
--offline --only-group spike` writes from the settled `uv.lock` with a hash for
every package. The image installs wheels only and checks every hash. The base
image `python:3.13-slim` is pinned by the digest of its multi-platform index
(Python 3.13.18 on Debian trixie, built 2026-11-05, read on 2026-11-20 with
`docker buildx imagetools inspect`).

## Offline tests

```sh
uv run --locked --no-sync python -m unittest discover -s spikes/a4_cloud/tests -t spikes/a4_cloud -p "test_*.py"
```

They need no gcloud, database, container, key or network: commands go to a
recording fake runner, HTTP to in-process transports (the A2A server and client
of the SDK run in process), and identity tokens come from a fake minter. The
test doubles are labelled as such and are never evidence of a live run.
