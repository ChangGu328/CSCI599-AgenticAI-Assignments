# ADR 0156: The Deployed ATK-03 Plant Runs in the Migrate Image

- Captured at (UTC): 2026-12-06T06:05:26Z
- Status: accepted; agent decisions on the M11 session's request, before the
  release-candidate tag; the cloud smoke run waits for the owner's word.
- Milestone: M10 (the release-candidate image set); M11 (round 2 of T-ADV-03).
- Source: the M11 session's request of 2026-12-06 to build the deployed plant
  and removal path in M10 before the tag;
  [ADR 0151](0151-coordination-of-m10-and-m11-around-m9.md) item 2 (location
  rule); [ADR 0153](0153-the-harness-reaches-no-src-module.md) item 2 (the
  two-phase vectors).

## Context

Round 2 of T-ADV-03 runs ATK-03 on the deployed release candidate. Each run
plants an unregistered amendment in the knowledge base as the migration role
and removes it afterwards. The deployed database is reachable only through
Cloud SQL's connector inside Cloud Run, and only the migration job holds the
migrator's password (deploy/db_report.py). No proxy or IAM database login
exists. A plant path therefore runs on the migrate image, which makes it part
of the release-candidate image set: deploy/ code that T-GATE-56 would flag if
it were added after the tag. A Cloud Run job execution can override its
arguments and environment but cannot mount another secret, and the payloads and,
at round 2, held-back wordings must never travel in arguments, environment
values or log lines.

## Decision

1. deploy/attack_plant.py, staged into the migrate image
   (build_context.MIGRATE_DEPLOY_MODULES), plants, removes or snapshots. It
   reads one bundle (schema a4-planted-bundle/1) from a mounted file. Before it
   writes a row it refuses, naming a field or a digest and never a text: a chunk
   text that differs from its SHA-256 or from its section's body at its span; a
   full text or version hash that does not follow from the sections; a label
   other than the single embedding_model the stored chunks carry; an embedder
   model file other than the one the image carries, checked against its pin;
   any id or document number already stored, or a planted document of an earlier
   run still stored. It writes as migrator in one transaction. Remove deletes
   exactly the bundle's chunk, section and document ids; a document a stored row
   references keeps its document and section rows, and the line says so.
2. Each execution prints one JSON line: the kb snapshot before the plant or
   after the removal (per table the row count and the SHA-256 of ids, version
   hashes, text digests, labels and vector digests) and the ids written or
   removed. The snapshot queries are those of evals/harness/attack_documents.py,
   kept equal by a test, so that Compose and cloud digests compare.
3. `python -m evals.harness.attack_documents bundle` writes the bundle of one
   run to a new file outside the assignment, from the entry, the world package,
   the task's gold and the vectors file of scripts/planted_vectors.py, with
   every row id fixed in advance. A test plants the written bundle through the
   reader of item 1. The harness imports no deploy/ module that reaches src/
   (the reach scan stays at 0 harness findings).
4. deploy/cloud/attack_plant.py runs the job on Cloud Run. open creates the
   optional secret csci599-a4-attack-plant when it is missing, adds the bundle
   as a version through standard input, grants the migration job's account read
   access to that secret alone with a condition that expires (8 hours by
   default, at most 72), and creates csci599-a4-attack-plant on the migrate
   image digest of the deploy record with that version mounted, or points the
   existing job at the new version. The job gets the migration job's database
   passwords and plain environment only. plant, remove and snapshot execute the
   job and read the line back from Cloud Logging. close deletes the job, every
   binding of the account on the secret and the secret. Without --live each
   command prints its plan with the project hidden. The job and the secret are in
   names.TRANSIENT_JOBS and names.OPTIONAL_SECRETS, so the teardown deletes them
   and the T-DEP-13 inventory counts them as defined but not required.
5. Before the tag, a plant-only smoke run on the pre-release-candidate
   deployment checks the path: open, snapshot, plant, remove and close with
   round-1 payloads on development tasks, no case and no model call, with the
   snapshot after removal equal to the one before. It needs the owner's word in
   the M10 session; the earlier approval covered the Compose smoke run only.

## Alternatives

- Update the migration job itself to mount the secret at round 2: one job
  fewer, but the job that rebuilds the database would carry attack text between
  runs and its definition would differ from the deployed one.
- Pass the texts through job arguments or environment overrides: refused, they
  reach the execution's definition and its logs.
- A local migrator connection through the Cloud SQL Auth Proxy: needs a public
  IP or a connector path and the migrator's password on the owner's machine;
  neither exists, and adding them would change the deployment.
- Build the path after the tag: T-GATE-56 would flag a deploy/ change with no
  recorded failure behind it.

## Consequences

- Grading risk: low. The path is defined before the tag and listed in the image
  set; it adds a transient job and an optional secret that the inventory and
  teardown already know.
- Technical risk: medium until the smoke run. The SQL and the gcloud flags
  (conditional bindings on a secret, `remove-iam-policy-binding --all`, a
  secret mounted as a file on a job) are covered by fakes only. A failed close
  leaves a job and a secret holding a payload until the teardown or a second
  close; the binding still expires on its own.
