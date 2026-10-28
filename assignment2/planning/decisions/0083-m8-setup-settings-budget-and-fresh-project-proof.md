# ADR 0083: M8 Setup Batch A, Service Settings, Live-Run Budget, and Fresh-Project Proof

- Captured at (UTC): 2026-10-28T05:47:15.234673+00:00
- Status: decisions 1 to 4 accepted by explicit owner decisions (2026-10-28T05:45:32Z),
  relayed by the coordinating session. The execution conditions in each decision are
  the coordinator's, recorded as received.
- Relevant milestone: M8. Requirements DEP-04, DEP-11; checks T-DEP-01, T-DEP-02, and
  the live checks.
- Source: [owner decisions](../prompts/2026-10-28T054532Z-m8-setup-settings-budget-approval.md).
- Settles: [ADR 0081](0081-cloud-run-deployment-design.md) section 7, items 1 to 6
  and 8. Item 7 (grading-window monitoring) and the minimum instances for the grading
  window stay open. Builds on [ADR 0082](0082-deploy-right-after-m7-with-secrets-ready.md).

## Decision 1: setup Batch A is approved

- `./deploy.sh --setup-only --project csci599-agenticai-510708`, exactly the actions
  of the dry-run listing at head `4274fdc`: enable `cloudresourcemanager`; label the
  `csci599-a2` repository; create the staging bucket, the runtime account, and the
  build account; grant `roles/datastore.user` (runtime) and `roles/logging.logWriter`
  (build) on the project, `roles/artifactregistry.writer` on the repository and
  `roles/storage.objectViewer` on the bucket (build), `roles/secretmanager.secretAccessor`
  on each of the four secrets (runtime), and `roles/iam.serviceAccountUser` for the
  owner on both accounts.
- Conditions: it runs only after a value-free listing shows all four secrets with an
  enabled version, and stops if one is missing. The owner creates the secrets
  personally. The local preflight's failures (no Dockerfile or index on this branch
  yet) must not abort the setup: with `--setup-only` they are reported and the setup
  continues, because they gate only a build. `--allow-dirty` is not used. Because the
  agent runs it without a terminal, `--yes` stands for the owner's approval given here.
- Evidence: a value-free log of each step (created, exists, or binding added).

## Decision 2: service settings

2 GiB memory; CPU allocated outside requests (`--no-cpu-throttling`) with startup CPU
boost; minimum 0 instances during acceptance; gen2; 300 s request timeout;
`RATE_LIMIT_TURNS_PER_HOUR=120`; `DAILY_SPEND_LIMIT_USD=5.00` per instance. These are
the values already in `deploy/service.env`; only its comments change from "proposal" to
"approved". The minimum for the grading window is asked after acceptance.

## Decision 3: live-run budget, pre-approved, total cap USD 5.30

| Run | Cap (USD) |
| --- | ---: |
| smoke | 0.30 |
| full, with ten concurrent streams | 2.50 |
| durable | 0.15 |
| cold, three samples per entry path | 0.75 |
| live held-out suite B | 1.60 |

- The runs follow the deploy, which waits for the M7 merge and the coordinator's word.
- Each run stops before a turn that could cross its cap (`--max-usd`), and the session
  stops and reports on any failure.
- Suite B runs once and is recorded unchanged. It stays sealed until the coordinator
  hands it over after the M8 freeze.
- The cold cap covers three samples for each of the two entry paths (six turns,
  estimated USD 0.48).

## Decision 4: fresh-project proof by option B

The shared project is used. Every Assignment 2 resource is new there, and the setup log
records which steps created something and which found it existing. The APIs that were
already enabled, the existing `csci599-a2` repository, and the existing Firestore
database prove only that rerunning those steps is safe, not that they work on an empty
project. The T-DEP-01 evidence states this limitation plainly.

## Alternatives not selected

- Asking for each setup command separately.
- The handout's defaults (1 GiB, request-based CPU).
- Asking for each live-run budget after the deploy.
- A throwaway project for the fresh-project proof (a billing link and about an hour).

## Consequences

- After the four secrets exist, the setup runs once; the next cloud steps are the
  build and the deploy after the M7 merge.
- Grading risk of decision 4: T-DEP-01 is weaker than a true empty-project run for the
  already-enabled APIs and the existing database (audit G28, G57: about 1 to 3 of the 15
  deployment points if a TA's run fails at such a step).
