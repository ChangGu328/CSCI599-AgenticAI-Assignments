# ADR 0025: M6 Cloud Run Deployment

- Status: accepted. Credential delivery, the project, and the account are owner
  decisions; the other items are agent implementation choices within the owner's
  instruction to enter M6.
- Owner prompt: [start M6](../prompts/2026-10-05T075309Z-start-m6.md).
- Decision snapshot: [deployment decision](../evidence/m6-deployment-decision-20261005.json).
- Branch: `a1/m6-gcp-deployment` from `origin/main` `bd1fa84`.
- Requirements: DEPLOY-01, DEPLOY-04, LIVE-01, OWNER-10.
- Builds on [ADR 0021](0021-cloud-run-readiness-and-integration-health.md),
  [ADR 0023](0023-pre-m5c-runtime-hardening.md), and
  [ADR 0024](0024-m5c-container-image-and-acceptance.md).

## Context

- M5C verified the image locally. The owner created project
  `csci599-assignment1-510707` under a personal Google account. Its billing account is
  named "Billing Account for Education"; the project has no organization, and the
  owner holds `roles/owner`.
- The handout builds with `gcloud builds submit` and deploys with `gcloud run deploy`.
  It passes credentials from the sourced `.env` through `--set-env-vars`, and its
  example deploy uses 512 MiB and `--max-instances 1`.
- Earlier decisions require:
  - at least 1 GiB of memory;
  - a liveness probe on `/health`;
  - a request timeout of at least 180 seconds;
  - the exact Node binary that the image already carries.

## Decision

1. **Credentials (owner decision).** `deploy.sh` reads `OPENAI_API_KEY` and
   `TAVILY_API_KEY` from the caller's shell, sourced from `.env` as in the handout. It
   passes them with `--set-env-vars`, and also passes `OPENAI_MODEL`. It never prints,
   logs, or stores the values, and the repository never holds them. `PORT` and `HOST`
   are not passed: Cloud Run injects `PORT`, and `K_SERVICE` and the image select
   `0.0.0.0` and stdout logs.
2. **Image.** Cloud Build builds the M5C `Dockerfile` for linux/amd64 from the
   assignment directory; `.gcloudignore` excludes `.env`, planning records, tests, and
   dependencies.
   - The image goes to an Artifact Registry Docker repository `csci599` in
     `us-west1`, tagged with the Git commit or, without Git, a UTC timestamp.
   - This replaces the handout's `gcr.io` path, which in a new project is itself served
     by Artifact Registry.
   - The service deploys the image by digest, so each revision is pinned.
3. **Service.** Service `csci599-a1` in `us-west1` with:
   - `--allow-unauthenticated`;
   - `--memory 1Gi --cpu 1`;
   - `--min-instances 0 --max-instances 1`;
   - `--concurrency 8`, matching the application's in-flight limit;
   - `--timeout 300`;
   - `--cpu-boost` for cold starts;
   - `--execution-environment gen2` for full Linux behavior of the Node child
     processes;
   - a liveness probe on `/health` every 30 seconds with three failures allowed.
     `/health` returns 503 only for a failed local stdio child (ADR 0023).

   The default TCP startup probe waits for the port, which opens only after MCP
   discovery.
4. **Identity.** The service runs as a dedicated service account
   `csci599-a1-runtime` with no project roles. The application calls no Google API,
   and Cloud Run collects stdout without them. Cloud Build gets only the roles a
   failed build shows it needs, and each grant is recorded.
5. **Deployment script.** `deploy.sh` takes the project ID from `GCP_PROJECT_ID` and
   the region from `GCP_REGION` (default `us-west1`). It is idempotent:
   - it enables the three APIs;
   - it creates the repository and runtime account only when they are missing;
   - it then builds, deploys by digest, and prints the URL.

   It contains no literal credentials and uses no Secret Manager.
6. **Acceptance.** `scripts/verify_m5.py --live URL` reuses the native case plan and
   correlation checks against the public URL:
   - exact `/health`;
   - seven invalid requests;
   - ten chats across all three MCP servers, memory, and isolation;
   - request metadata read from Cloud Logging.

   A short set of unfamiliar public questions checks reasonable general behavior. The
   live verifier never prints the credentials, and its report keeps metadata only.

## Alternatives

- Secret Manager: rejected by the owner in favor of the handout's method.
- The handout's `gcr.io` image path: equivalent storage through Artifact Registry, but
  the explicit regional repository needs no `gcr.io` repository bootstrap.
- 512 MiB as in the handout: rejected. Idle memory was about 349 MB natively, and the
  container used 232.6 MiB after chats; 1 GiB leaves headroom for long conversations.
- The default compute service account at runtime: rejected for least privilege.

## Consequences

- The configured keys are visible in the revision configuration to anyone with view
  access to the Cloud Run service, and appear in the local `gcloud` argument list
  during a deploy. The project has a single owner. Rotating a key requires a new
  deploy.
- A revision is replaced only by a new deploy; instance-lifetime memory resets on
  scale-to-zero, as the handout allows.
- Costs come from Cloud Build minutes, Artifact Registry storage, Cloud Run requests,
  and logging. They are disclosed from the deployment record and billing data, and
  estimates are labeled as such.

## Revision: new project and Los Angeles region (2026-10-05)

- The owner deleted project `csci599-assignment1-510707`, which `gcloud` reports as
  `DELETE_REQUESTED`, and created `csci599-agenticai-510708` under the same account
  ([prompt](../prompts/2026-10-05T081105Z-redeploy-new-project.md)).
- The owner then asked for the Los Angeles region
  ([prompt](../prompts/2026-10-05T081544Z-deploy-to-los-angeles-region.md)).
  `gcloud run regions list` names `us-west2` "Los Angeles" and `us-west1` "Oregon", so
  the service, its Artifact Registry repository, and Cloud Build now use `us-west2`
  ([region decision](../evidence/m6-region-decision-20261005.json)).
- `deploy.sh` and the live verifier default to `us-west2`; `GCP_REGION` still
  overrides. The handout pairs `us-west1` with Los Angeles, but that region ID is
  Oregon.
- A redeployment to `us-west1` in the new project finished before it could be stopped.
  Its service and repository remain until the owner confirms their deletion.

