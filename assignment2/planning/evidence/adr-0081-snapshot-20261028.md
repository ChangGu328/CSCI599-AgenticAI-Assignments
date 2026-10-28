# ADR 0081: Cloud Run Deployment Design and Live Verification Tooling (M8 Preparation)

- Captured at (UTC): 2026-10-28T05:19:47.791060+00:00
- Status: agent design within the authorized M8 preparation scope (ADR 0080).
  Sections 1 to 6 are implemented and tested offline only. Section 4 marks the values
  that are proposals pending the owner, and sections 7 to 9 are proposals that need
  the owner or the coordinator; logging them grants no permission to act on them.
  Nothing has been built, deployed, granted, or created in the cloud.
- Relevant milestone: M8. Requirements DEP-01 to DEP-04, DEP-09, DEP-11, DEP-12,
  UI-07, ORCH-10, ROUTE-07, MCP-04, MCP-05, SUB-01; audit items G15, G28, G32, G33,
  G34, G36, G37, G38, G40, G42, G43, G50, G52, G56, G57, G61, G72, G74, G75, G80, G84.
- Sources: [coordinator brief](../prompts/2026-10-28T041453Z-start-m8-preparation.md),
  [owner decisions](../prompts/2026-10-28T040808Z-delivery-priority-review-depth-m8.md),
  ADR 0010 (project isolation), the GCP preparation and D8 spike record (coordinator,
  2026-10-27), and the coordinator's rubric gap audit of `d528e58`.
- Inputs checked: handout Section 4; `gcloud` 586.0.0 help for every command used;
  the official Cloud Run pages on secrets, billing settings (CPU allocation),
  health checks, startup CPU boost, minimum instances, execution environments, and the
  container runtime contract; and the Cloud Build pages on user-specified service
  accounts and the 2024 default service account change (read 2026-10-28). One read-only
  call confirmed the digest field: `gcloud artifacts docker images describe` on the
  Assignment 2 spike image (`value(image_summary.digest)`).

## 1. Files

New: `deploy.sh`, `deploy/service.env`, `deploy/cloudbuild.yaml`,
`deploy/create_secrets.sh`, `scripts/verify_live.py`,
`evaluation/m8/live_checks_v1.json`, `docs/sections/deployment.md`, and the tests
`tests/app/test_deploy_script.py` and `tests/app/test_verify_live.py`. No change to
`src/`, the container files (M7), or the plan files.

## 2. Build: Cloud Build as a dedicated account, deploy by digest

- `gcloud builds submit .` uploads `assignment2/` (filtered by M7's `.gcloudignore`)
  to an Assignment 2 staging bucket and builds `deploy/cloudbuild.yaml`:
  `docker build --platform=linux/amd64` with BuildKit, the labels `app=csci599-a2` and
  `org.opencontainers.image.revision`, and a push to
  `us-west2-docker.pkg.dev/<project>/csci599-a2/csci599-a2:<commit>-<UTC>`. Cloud Run
  runs linux/amd64; the image is rebuilt in the cloud and re-verified live, not copied
  from M7's local build (M7 review's M8 note).
- The build runs as `csci599-a2-build`, which holds only `roles/logging.logWriter`
  (project), `roles/artifactregistry.writer` (the repository), and
  `roles/storage.objectViewer` (the staging bucket). A user-specified build account
  must log to Cloud Logging only, so the config sets `CLOUD_LOGGING_ONLY`. This makes a
  fresh project work whatever its default build account is: since mid-2024 new projects
  build as the Compute Engine default account, which an organization policy may leave
  without the Editor role (audit G28, G50, G57).
- The digest is read back (`gcloud artifacts docker images describe`) and the service
  deploys `<image>@sha256:<digest>`, never a tag.
- `deploy.sh` refuses to build from an `assignment2/` tree with uncommitted changes
  unless `--allow-dirty` (then the revision is labeled `source_dirty=true`), so the
  `source_commit` label names the code that was built (G61). Outside a Git checkout
  (for example the source ZIP) the label is `unknown`.
- Before a build, a local preflight checks the container files, the generated index and
  metadata database, and `gcloud meta list-files-for-upload` (a local command): the
  upload must include the index and the build inputs and exclude `.env`, `.venv`,
  `.git`, and key files (audit G30).

## 3. Runtime identity, IAM, and setup

- The service runs as `csci599-a2-runtime` with `roles/datastore.user` (project) and
  `roles/secretmanager.secretAccessor` on each of the four Assignment 2 secrets.
- The deployer gets `roles/iam.serviceAccountUser` on both accounts, which a non-Owner
  needs to deploy or build as them.
- `--setup-only` enables eight APIs, then creates (if missing) the repository, the
  staging bucket, both accounts, and the Firestore database, and adds the IAM bindings.
  Every create is described first; bindings use `--condition None`, so no prompt can
  choose for us. Creates and bindings retry a bounded number of times, because service
  agents can lag a fresh API enablement. Creating the database asks for confirmation:
  its location is permanent.
- Read-only queries run with `--quiet`; commands that change something pass every
  choice as a flag.

## 4. Service settings

`deploy/service.env` is the single source; `deploy.sh` sources it and
`verify_live.py` parses it, and a test asserts both read the same values.

| Setting | Value | Status |
| --- | --- | --- |
| `--timeout` | 300 s, at least deadline 240 + grace 20 + cancel wait 5 + cold start 30 = 295 s (G38) | plan 3.9 |
| `--concurrency` | 10 | plan 3.9, unless the owner decides otherwise |
| `--min-instances`, `--max-instances` | 0, 3 | plan 3.9; minimum during grading is decision 7.3 |
| `--memory` | 2Gi | **proposal** (7.1); 1Gi is the floor |
| `--cpu` | 1 | plan 3.9 |
| CPU allocation | `--no-cpu-throttling` (instance-based billing) | **proposal** (7.2) |
| `--cpu-boost` | on | default for new services; set explicitly |
| `--execution-environment` | gen2 | **proposal** (7.4) |
| `--startup-probe` | `httpGet.path=/health`, period 5 s, timeout 5 s, 24 failures | plan 3.9 |
| `--ingress`, access | all; `--allow-unauthenticated` | handout 4.5 |
| Environment | `STATE_BACKEND=firestore`, `FIRESTORE_DATABASE`, `FIRESTORE_PROJECT_ID`, `GCP_PROJECT_ID`, `GCP_REGION`, `CLOUD_RUN_SERVICE`, `SOURCE_COMMIT`, `RATE_LIMIT_TURNS_PER_HOUR` (120, **proposal** 7.5), `DAILY_SPEND_LIMIT_USD` (5.00, **proposal** 7.5) | G74 |
| Secrets | `NAME=csci599-a2-<name>:<pinned version>` for the four keys | D6 |

`--set-env-vars` and `--set-secrets` replace the whole lists on every deploy, so a
revision's configuration is exactly these values plus code defaults; a local `.env` is
never deployed.

## 5. Credentials

The owner runs `deploy/create_secrets.sh` (hidden prompt or `--from-env-file`): values
are trimmed, refused if they hold spaces, quotes, or a placeholder, and written with
`printf '%s' ... | gcloud secrets versions add --data-file=-` (G36). The script turns
tracing off on its first line, never prints a value, and never passes one as an
argument. `deploy.sh` unsets the four key variables at start, never reads a value, and
pins each secret's newest enabled version, as Cloud Run recommends for secrets exposed
as environment variables (they are resolved at instance start).

## 6. Live verification (`scripts/verify_live.py`)

- Groups `smoke`, `full`, `durable`, `cold`, and `settings`, with free checks (health,
  page, validation) on every run; criteria in `evaluation/m8/live_checks_v1.json`,
  fixed before any live run. `docs/sections/deployment.md` lists what each covers.
- Bounds: request timeouts (30 s to headers, 75 s between bytes, the service timeout
  plus 30 s per turn); at most 50 turns per run (below the 60 per hour per client
  default); `--max-usd` required, at most 5.00; a pre-turn estimate check and a mid-turn
  stop that closes the stream; an HTTP 429 stops the run.
- Spend: the `llm_call` costs the server priced with `src.llm.pricing`, recomputed by
  the client from the reported usage with the same table; query embeddings estimated;
  Tavily calls and estimated credits counted separately.
- Audit items: G74 (durable Firestore asserted on every run); G15 (three providers
  configured, one success each, no fallback decisions, every route on its tier's
  primary; the smoke group includes an Anthropic call); G42 (both agents' `tavily_search`
  with status ok and results, different arguments, three new web-summary wordings and a
  two-agent web turn, the Summary answer citing its own web result); G43 (the smoke
  group calls Tavily); G37, G72, G75 (both cold entry paths, the page's own web example
  after a pause, several samples after idle waits); G32, G80 (a new process shown by
  `/health` `started_at`, and instance and revision IDs when the app reports them);
  G38 (T-DEP-02 also reads public access, the runtime account, secret references, the
  image digest, labels, and ingress).
- Evidence: a fresh report path; ASCII; selected fields only; session IDs reduced to a
  suffix; configuration read through `gcloud` projections that name environment
  variables but not their values, and any value present is dropped before anything is
  kept; every received byte scanned for key-shaped strings (counts only). Only the
  four read-only `gcloud` commands it needs can run (`run services describe`,
  `run services get-iam-policy`, `run revisions describe`, `logging read`).

## 7. Proposals for the owner

Cost, risk, and a recommendation for each are in
[the decision note](../evidence/m8-owner-decision-note-20261028.md).

1. Memory 2 GiB instead of 1 GiB.
2. CPU allocated outside requests (`--no-cpu-throttling`).
3. Minimum instances: 0 for development; 0 or 1 through the grading window.
4. Execution environment gen2.
5. The usage-limit values (G84): turns per hour per client and the daily spend limit.
6. A throwaway-project rehearsal of the fresh-project commands (G28, G57), or the
   per-step `exists`/`creating` log as T-DEP-01's evidence instead.
7. Grading-window monitoring (G34, G52, G56): daily smoke runs, an uptime check, a
   budget alert, and a credit check.
8. The budget for the M8 live runs.

## 8. Proposed application hooks (for the coordinator; `src/` is M6's)

1. Instance attribution (G32, G80): `/health` gains
   `instance: {revision: K_REVISION, instance_id: <uuid4 hex made at process start>,
   started_at, source_commit: SOURCE_COMMIT}`, and `turn_start` and `state_load` trace
   events carry `revision` and `instance_id`. `verify_live.py` already reads both
   shapes and then requires different IDs across the forced replacement.
2. Source commit on `/health` (G61): the same `source_commit` field, from the
   `SOURCE_COMMIT` variable `deploy.sh` sets.
3. Readiness (G72): a startup probe that passes only after the warm-up has finished or
   timed out (a bounded wait, never a failure), for example `GET /health?ready=1`
   answering 503 while the warm-up runs, so the warm-up gets startup CPU and boost.
   Until then the proposal in 7.2 covers it.
4. If M6 implements the 30-day conversation expiry as a Firestore TTL policy, its
   collection group and field, so `deploy.sh` can add the
   `gcloud firestore fields ttls update` step.

## 9. Proposed plan-file changes (need the coordinator's OK)

- T-LIVE-05, T-ROUTE-04, ROUTE-07: "both providers" becomes "all three documented
  providers", with no fallback decision under normal conditions (G15).
- T-DEP-02: add public access, the state backend, secret references, the runtime
  account, and the scaling rationale (G38); T-DEP-01: record each step as changed or
  no-op (G50).
- T-LIVE-06: both entry paths, the page's web example after a pause, at least three
  samples each (G37, G75); T-LIVE-08: status ok with results for both agents, different
  arguments, new wordings, a compound turn (G42); a GT row for "summarize recent news
  on X" (G42).
- DEP-09: a post-submission monitoring check (for example T-LIVE-10) (G56).

## Alternatives considered

- **`gcloud builds submit --tag` with the default build account** (as in the D8 spike
  and the handout): one step fewer, but it depends on the project's default build
  account and its roles, which differ between projects created before and after 2024.
- **Secrets as `latest`**: simpler, but a new instance after a rotation would silently
  run with a different key than the revision was verified with.
- **A `.env` passed with `--set-env-vars`** (the Assignment 1 method): rejected by D6;
  values would show in the revision configuration.
- **Request-based CPU with a warm-up awaited before serving**: cleaner billing, but
  needs the app hook in 8.3, and the probe change has to be verified on Cloud Run.

## Consequences

- A fresh project needs one more service account, one bucket, and three more grants
  than the handout's minimal example; each one is written out and created by
  `--setup-only`.
- The tooling targets the API at `d528e58` plus M6's announced contracts (memory
  backend, usage limits, history route). After M6 and M7 merge, the offline checks rerun
  and the tooling is adjusted before any live run.
- The doubles tests prove the verifier's parsing, caps, and verdicts. They prove
  nothing about Cloud Run.
