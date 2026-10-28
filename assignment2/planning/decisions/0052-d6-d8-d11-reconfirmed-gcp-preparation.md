# ADR 0052: D6, D8, and D11 Reconfirmed; GCP Preparation Done Before M8

- Captured at (UTC): 2026-10-27T22:09:07.044658+00:00
- Status: accepted by explicit owner decision (Question 2 of the 21:37:53Z answers);
  the cloud steps were carried out by the coordinating session, not by this
  session. The "M7 use" and "M8 inputs" sections are this session's reading.
- Relevant milestones: M7 (documentation of the streaming headers), M8 (deployment).
  Requirements UI-05 (the streaming trap), DEP-03 (credentials outside source),
  DEP-04 (fresh-project commands), DEP-05 (the durable state store), DEP-11 (the
  request timeout); check T-UI-06 (live, M8).
- Source: [owner decisions, coordinator's English rendering](../prompts/2026-10-27T213753Z-parallel-work-gcp-prep-d8-sealed-held-out-audit.md),
  Question 2 ("Do it now"); evidence:
  [`gcp-prep-d8-spike-20261027.json`](../evidence/gcp-prep-d8-spike-20261027.json).
  Both files are committed unchanged (sha256 `82407e05...f36ca5` and
  `2b4f1fc5...56d7a`, verified against the coordinator's message). The record's
  phrase "same folder" refers to the coordinator's notes folder; in this repository
  the evidence file is under `planning/evidence/`.
- Updates: the decision table in `IMPLEMENTATION_PLAN.md` Section 4, which still
  says "non-objection; reconfirm" for D6, D8, and D11. The table is not edited here
  (a shared plan file); this ADR is the record until a plan edit.

## Decision (owner)

The owner chose to run the D8 Cloud Run SSE pre-check and the GCP preparation now,
not in M8. The option text said this reconfirms D6 (Secret Manager) and D11
(`us-west2`). Stated risks: the project is shared with Assignment 1, so isolation
must be strict, and a Firestore database's location cannot be changed after it is
created.

| ID | Decision | State after this ADR |
| --- | --- | --- |
| D6 | Credentials through Secret Manager | Reconfirmed. The API is enabled; no secret exists yet. The owner creates the secrets; values never pass through an agent. |
| D8 | Early throwaway Cloud Run SSE spike | Run and passed, then deleted (below). |
| D11 | Region `us-west2` | Reconfirmed: Firestore, Artifact Registry, and the spike all use `us-west2`. |

## What was done (from the evidence file)

- Before: `run`, `cloudbuild`, `artifactregistry`, `iam`, `iamcredentials`, and
  `storage` APIs enabled; `firestore` and `secretmanager` not; the only Cloud Run
  service in `us-west2` was `csci599-a1`.
- 21:46:51Z: Firestore and Secret Manager APIs enabled.
- 21:47:10Z: Firestore database `(default)` created in `us-west2`, Native mode
  (the default database name matches `FIRESTORE_DATABASE=(default)` in
  `src/config.py`).
- 21:47:54Z: Artifact Registry repository `csci599-a2` (Docker) created in
  `us-west2`. Assignment 2 images go to
  `us-west2-docker.pkg.dev/csci599-agenticai-510708/csci599-a2`, never to the
  Assignment 1 repository `csci599`.
- 21:48:31Z to 21:51:00Z: the spike image was built with Cloud Build, deployed as
  the private service `a2-d8-sse-spike` (max 1 instance), measured, and the
  service deleted. Afterwards the only service in `us-west2` was `csci599-a1`,
  which was listed read-only and never touched.
- Left behind: the spike image in `csci599-a2` and its Cloud Build source archive in
  the default Cloud Build bucket. The owner may delete them.

## D8 result

- Stack: `python:3.13-slim`, FastAPI 0.162.0 and uvicorn 0.54.0 (the `uv.lock`
  pins), a `StreamingResponse` with the app's `STREAM_HEADERS` and its keep-alive
  comment line; the spike's own Dockerfile used the same `exec uvicorn ...
  --port ${PORT:-8080}` command shape as this image.
- Every frame arrived as it was produced, over HTTP/2 and HTTP/1.1, for GET and
  for POST with a JSON body (the shape of `POST /api/chat`): arrival gaps matched
  the server's 1.0, 0.5, and 0.2 s intervals with a constant delay, and 20 small
  frames were not coalesced.
- A stream that was silent for 25 s, with a keep-alive comment every 10 s, stayed
  open.
- `Cache-Control: no-cache, no-store, no-transform` and `X-Accel-Buffering: no`
  reached the client unchanged, behind `server: Google Frontend`.
- Limits (from the record): a throwaway app, not this one; one region, one client
  network, one run per case; no cold-start measurement; the 300 s request timeout
  was set but not exercised. M8 repeats the check with the real app (T-UI-06 live
  and the T-LIVE rows).

## M7 use

- No change to the app's streaming headers or keep-alive is needed; the image runs
  the same uvicorn version and command shape as the spike. The deployment docs
  cite the result. **Correction:** the spike served with h11 on asyncio, the image
  with httptools on uvloop; the D8 result holds for the spike's stack, and M8's live
  T-UI-06 check is the proof for the image. (Corrected by [ADR 0055](0055-m7-review-fixes-and-corrections.md), K31.)
- M7 stays local: no push to `csci599-a2`, no Cloud Build, no deploy (ADR 0050).

## M8 inputs (the record's list, plus this session's notes)

- Grant the Cloud Run runtime service account `roles/datastore.user` (Firestore)
  and `roles/secretmanager.secretAccessor` on the Assignment 2 secrets only.
- Push to `csci599-a2` only; deploy by digest.
- The owner creates the secrets.
- Agent note, for the owner's decision in M8: the record shows the Firestore
  database with delete protection disabled and point-in-time recovery disabled.
  Neither blocks M8. Delete protection would guard the durable-state store against
  an accidental deletion, at the cost of one more documented step for a fresh
  project.
- The README's fresh-project commands (DEP-04) must include the API enablement and
  the Firestore database creation that were done here, because a TA's fresh project
  will not have them.
