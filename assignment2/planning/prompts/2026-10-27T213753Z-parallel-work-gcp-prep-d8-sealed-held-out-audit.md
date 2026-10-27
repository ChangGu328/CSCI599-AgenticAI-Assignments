# Owner Decisions: Parallel Work, GCP Preparation and the D8 Spike, Sealed Held-Out Suites, Rubric Gap Audit

- Captured at (UTC): 2026-10-27T21:37:53.722Z (the owner's answers in the
  coordinating session).
- Source: project owner, directly in the coordinating session. The owner had asked
  what work could run in parallel to speed up progress. The coordinator answered,
  then asked four questions.
- Capture mode: the owner chose options written in Chinese. This is a reviewed
  English rendering of the questions and the chosen options.
- Relevant milestones: M6 (page fixes, held-out order), M7 (prepared in parallel),
  M8 (cloud preparation).

## Constraints the coordinator stated before asking

- ADR 0004: each milestone runs to its full exit gate before the next one depends on
  it, and early incremental deploys (D12) were rejected. Parallel work is therefore
  preparation only, and acceptance still runs in milestone order on the final code.
  This needs a plan-change ADR.
- D8, a throwaway hello-world SSE service deleted afterwards, is the only planned
  early cloud action.

## Question 1: which parallel sessions (multi-select)

Selected:
- "Split out the M5 page fixes": another session fixes R13-R16, R25, R26, R28 and
  R29, changing only `static/` and the page tests. The fixes are then merged into the
  M6 branch and tested together with M6. The coordinator tells M6 not to touch those
  items. Stated risk: coordination is needed if M6 had already started one of them.
- "Prepare M7's container early": on branch `a2/m7-container`, write the Dockerfile,
  `.dockerignore`, `.gcloudignore` and the container checks, then rebuild and
  re-verify on the final code after M6 merges. Stated risks: Docker Desktop must be
  started, and the work needs redoing if M6 changes the dependencies or how the app
  starts.

Not selected: preparing M9's evaluation early.

## Question 2: D8 cloud pre-check and GCP preparation now?

The question named project `csci599-agenticai-510708` and region us-west2, said
`csci599-a1` would not be touched, and listed the actions: a throwaway SSE service
deleted after use, enabling the Firestore, Secret Manager and Artifact Registry
APIs, and creating the Firestore database.

Selected: "Do it now". The option text said:
- the cost is close to zero;
- it confirms early that Cloud Run does not buffer SSE, and gives M6 a possible real
  Firestore check;
- it reconfirms D6 (Secret Manager) and D11 (us-west2);
- the coordinator lists every cloud command before running it.

Stated risks: the project is shared with Assignment 1, so isolation must be strict,
and a Firestore database's location cannot be changed once created.

Not selected: "Do it in M8".

Carried out by the coordinator, with the command list shown to the owner first:
`gcp-prep-d8-spike-20261027.json` (same folder). That list also named the A2
Artifact Registry repository `csci599-a2`, which the spike image needed and which M8
will reuse. The Artifact Registry API was already enabled.

## Question 3: pre-author and seal the held-out suites?

Selected: "Pre-author and seal". Two fresh agents that have seen only the README and
the handout each write a suite: one for M6 (local) and one for M8 (live). The
coordinator records only their hashes and hands a suite over after M6 freezes. This
needs an ADR that changes the order in TEST_PLAN Section 11; sealing is what
prevents tuning against the suite.

Not selected: keep the original protocol (freeze first, then author).

## Question 4: run a read-only rubric gap audit of main now?

Selected: "Run it now". It is read-only, makes no paid calls, and takes about an
hour; any gaps found go to M6 or the right milestone.

## Why this record is outside the repository

The coordinator does not commit. The M7 work unit commits this record and the GCP
evidence file unchanged. The M6 work unit cites the Question 1 and Question 3
decisions in its ADRs, and the page-fix session cites Question 1.
