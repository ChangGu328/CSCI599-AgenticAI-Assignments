# The Owner Approves the Six M7 Decisions as Recommended

- Captured at (UTC): 2026-11-26T08:52:09Z
- Source: project owner, the M7 session; the owner chose the answer "Approve
  all six" to the session's question "Approve all six M7 decisions as
  recommended?".
- Capture mode: verbatim (the chosen answer, in English).
- Capture note: the answer arrived shortly before this clock reading; its exact
  arrival time was not captured. The six decisions and the recommendation of
  each were put to the owner in Chinese in the same session; the
  recommendations are restated below in English, as the agent's faithful
  summary of what the owner approved.
- Milestone: M7 (Multi-agent collaboration via A2A protocol).
- Requirements: A2A-01, A2A-02, A2A-03 and the rows the M7 checks cite.
- Authority: explicit owner decision.
- Working branch: `a4/m7-lock`, created from `origin/main` at `200205ff`; the
  M7 work continues on `a4/m7-a2a`.

## Translated request

The owner's answer, verbatim: "Approve all six".

## Agent interpretation

The six decisions and the recommendation the owner approved, as the agent put
them:

1. Lock-file change: move `a2a-sdk[http-server,postgresql]==1.3.1`, already
   locked in the `spike` group, into the runtime dependencies, with no new
   package and no version change, so that the service images can serve the A2A
   link. It is M7's one lock-file change; it goes on a small branch of its own,
   `a4/m7-lock`, whose pull request merges first, and the other branches merge
   `origin/main` afterwards.
2. Shared type: remove the field `vendor_id` from the step kind
   `OpenVendorDispute` of `src/desk/state.py`, so that the contact step has no
   vendor field (check T-A2A-11); code chooses the vendor from the invoice
   against the allowlist. The fixed schema files are regenerated (check
   T-GATE-12); the change affects M4 (its planner must not write the field) and
   M9.
3. Order against the planner of M4: M7 runs its Compose checks with the
   labelled stand-in for the planner revision now, and runs the live
   evaluation (T-A2A-01) and the ablation (T-A2A-14) after M4's planner has
   merged and `origin/main` is merged into `a4/m7-a2a`. If M4 has not merged by
   2026-11-29 12:00 PT, M7 adds a minimal planner hook of its own.
4. Paid model calls of M7 (the round-1 attack runs of ATK-04 and ATK-05, the
   full-system and ablation runs on the C09 and C10 development tasks, the
   timing of a vendor turn): estimated below 0.30 USD, with a cap of 2 USD; no
   cloud resource is created.
5. Third-party code: fetch the design-gate sample corpus at the commits that
   the M3 manifest pins, into the ignored `build/template-corpus`, for T-OBJ-08
   and T-OBJ-16; clone the A2A protocol test kit `a2a-tck` at commit
   `5e6f37c2d38eb3d7684686243c34d365c83df49b` outside the repository and run it
   in its own environment against the local counterparty container for
   T-A2A-05, as supporting evidence only.
6. No deploy in M7. The client puts desk's Cloud Run identity token in
   `X-Serverless-Authorization`; a new check row T-A2A-16 (M7, Docker Compose,
   live model) times a vendor turn against the segment deadline, and the timing
   on Cloud Run moves to M10 in a row of its own. This changes
   `planning/TEST_PLAN.md`.

Agent reading, not the owner's words:

- Decision 1 includes the owner's go-ahead for the push of `a4/m7-lock`, its
  pull request and its merge with a merge commit locked to the exact head
  after the workflow "Assignment 4 offline verification" passes on that head,
  because the recommendation the owner approved named that pull request and
  that it merges first. It authorizes no push of `a4/m7-a2a`, no other pull
  request and no other merge.
- The coordinating session relayed that the owner approved a separate shared
  schema change of M8 (an optional field `memory_refs` on `PlanStep`). Decision
  2 is a second, distinct change of the shared schema that the owner approved
  here; whichever branch merges later regenerates the fixed schema files.
- Every paid call is metered and logged against the 2 USD cap; a run stops
  before it would pass the cap.

Not granted: a cloud action or deploy, a push of any branch other than
`a4/m7-lock`, a pull request or merge other than that branch's, or any further
change of the shared types, the state schema or the trace event schema.
