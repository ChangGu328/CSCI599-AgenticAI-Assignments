# ADR 0050: M7 Is Prepared in Parallel with M6; Its Exit Gate Runs After M6 Merges

- Captured at (UTC): 2026-10-27T21:46:00.549492+00:00
- Status: accepted by explicit owner decision, relayed by the coordinating session.
  The gate mechanics below are this session's reading of that decision and of
  ADR 0004.
- Relevant milestone: M7 (with M6 in progress). Requirements DEP-03, DEP-10, UI-08,
  SEC-01; checks T-CON-01, T-CON-02, T-SEC-02 (image part).
- Source: [owner decision](../prompts/2026-10-27T214516Z-prepare-m7-container-in-parallel.md)
  (2026-10-27T21:37:53Z, coordinator's translation in this session's brief), and
  Question 1 of the coordinator's fuller English rendering of the same answer,
  [committed unchanged](../prompts/2026-10-27T213753Z-parallel-work-gcp-prep-d8-sealed-held-out-audit.md)
  (added 2026-10-27T22:09Z; the decision is unchanged). Question 2 of that record
  (D6, D8, D11) is [ADR 0052](0052-d6-d8-d11-reconfirmed-gcp-preparation.md).
- Amends, in part: the milestone path of `IMPLEMENTATION_PLAN.md` Section 5 and
  `MILESTONES.md` ("M7 depends on M6") for preparation work only. The dependency of
  M7's exit gate on M6 is unchanged. `milestones.json`, `MILESTONES.md`, and the
  plan are not edited by this ADR.

## Context

M7 (containerization and local image verification) depends on M6 (durable state,
resilience, and behavior acceptance). M6 is in progress in its own session. ADR 0004
requires that each milestone runs to its full exit gate before the next one depends
on it, and rejects merging or reordering milestones (D13) and early incremental
deploys (D12). The owner chose to prepare M7's container now so that it is ready
when M6 lands.

## Decision

1. M7's preparation runs now, on `a2/m7-container` from `d528e58`, in parallel with
   M6. It produces the `Dockerfile`, `.dockerignore`, `.gcloudignore`, the container
   checks and their tests, and the deployment documentation, and runs every check
   it can on the `d528e58`-based code.
2. Results on the `d528e58`-based code are **provisional**. They show that the
   container design works, but they never pass an M7 exit check, because M6 may
   change dependencies, settings, startup, or the code the image runs.
3. **The gate.** After the coordinator reports that M6 has merged, this branch
   merges `origin/main`, rebuilds the image from the merged code, and reruns every
   M7 exit check (T-CON-01, T-CON-02, T-SEC-02 image part) and the assignment-local
   checks. Only that rerun can complete M7. M7 is recorded `complete` only with an
   evidence report from that rerun.
4. No cloud action is part of M7. The D8 SSE spike and the GCP preparation are run
   by the coordinator, outside this session; their sanitized records are committed
   here unchanged when the coordinator hands them over.
5. M7 does not change `src/` behavior, which M6 owns. A container need that only an
   application change can meet is proposed to the coordinator first.

## Alternatives considered

- **Wait for M6 to merge, then start M7** (the M0 plan): not chosen by the owner.
  Safe, but leaves the container's own risks (build, image size, non-root and
  read-only behavior, memory) undiscovered until later.
- **Treat the provisional results as the gate**: rejected here. It would let an M7
  exit check pass on code that is not the code M8 deploys, which ADR 0004 forbids.

## Risks (as the owner was told them, and as this session sees them)

- Docker Desktop must be started (stated in Question 1 of the record). It was not
  running when M7 began, so the static parts came first.
- If M6 changes dependencies or how the app starts, the container work needs
  rework (the owner's option text). Mitigation: the container reads the same entry
  point (`uvicorn main:app`) and the same exported `requirements.txt`, and the
  static contract test fails loudly on drift.
- Merging `origin/main` later may conflict in generated `STATUS.md` and in shared
  documents. Mitigation: `STATUS.md` is regenerated after the merge, never
  hand-merged; shared documents are edited only where M7 must.
- A provisional pass could be mistaken for a gate pass. Mitigation: every
  provisional evidence file says "provisional" and names its base revision.
  **Correction:** this held only from `f8891ea` on: earlier per-check reports had
  no base revision, three had no label, and all recorded `dirty: true`.
  (Corrected by [ADR 0055](0055-m7-review-fixes-and-corrections.md), K34.)

## Consequences

- M7 is recorded `in_progress` now; it stays `in_progress` until the post-merge
  rerun passes.
- The milestone order of ADR 0004 still holds for gates: M6's gate, then M7's gate,
  then M8.
