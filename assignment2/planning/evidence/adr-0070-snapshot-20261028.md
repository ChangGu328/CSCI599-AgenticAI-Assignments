# ADR 0070: M10 Document and Packaging Preparation Starts Now, in Parallel; the Final M10 Gate Stays after M8 and M9

- Captured at (UTC): 2026-10-28T00:12:46.481026+00:00
- Status: accepted. The plan change is the owner's decision; the split between the
  preparation and the final gate below follows the owner's selected option and the
  coordinator's start brief.
- Relevant milestone: M10. Requirements ORCH-06, RAG-02, ROUTE-03, MCP-03, DEP-04,
  DEP-08, SUB-01 to SUB-13.
- Source: [owner decision](../prompts/2026-10-27T234548Z-rubric-audit-decisions.md)
  (question 2, "Start both M9a and M10 preparation") and
  [the M10 start record](../prompts/2026-10-28T001246Z-start-m10-preparation.md).
- Related: [ADR 0004](0004-full-marks-over-deadline.md) (the due time never changes
  scope or gates).

## Context

`milestones.json` orders the milestones in a line: M10 depends on M9, M9 on M8, M8
on M7, and M7 on M6. The coordinator's rubric gap audit of main d528e58 found that
this holds every Section 5 deliverable behind the Cloud Run deployment (audit item
G85), although `docs/architecture.md`, the README's local and fresh-project
sections, the packaging tool, the submission checklist, and the `PROCESS_LOG.md`
skeleton need no live URL. The owner chose to start the M10 preparation now, in
parallel with M6, M7, and M9a, and said the change needs a plan-change ADR.

## Decision

1. **Preparation now.** On branch `a2/m10-submission`, from d528e58, M10 prepares:
   - `docs/architecture.md`, assembled as a copy of `docs/sections/*`, with the
     pending M6 to M8 behaviour marked plainly and the RAG claims corrected
     against the code (audit items G9, G12, G14, G47);
   - new drift tests that read `docs/architecture.md` (G5, G20, G46, G62);
   - the rewritten `README.md` (G22, G54, G64, and the index rebuild from the ZIP:
     G49, G58, G71, G82);
   - the source ZIP packaging tool and its T-PKG tests;
   - a Brightspace submission checklist (G51);
   - a `PROCESS_LOG.md` skeleton with factual pointers only.
2. **The final M10 gate stays where it is.** The checks against the final
   behaviour (T-DOC-01 to T-DOC-08 on the final build), the final rubric audit
   (T-AUDIT-01), the source ZIP of the final build, the clean-directory
   reproduction of that ZIP (T-PKG-03), the release manifest, and the final live
   health check run after M8 and M9 complete. M10 is recorded `in_progress` now and
   can be recorded `complete` only after M9 is complete; the recorder enforces this
   from `milestones.json`, which is not changed.
3. **No milestone definition changes.** `milestones.json`, `MILESTONES.md`,
   `TEST_PLAN.md`, and `REQUIREMENTS.md` stay as they are. A change the preparation
   finds necessary is proposed to the coordinator, not made.
4. **File ownership.** The M6 sessions own `docs/sections/*` and the README status
   line. M10 does not edit the section files now; `docs/architecture.md` is a copy
   that M10 re-syncs from the final sections before its final gate. M10 may edit the
   rest of the README and owns the new files listed above.
5. **ADR numbers.** M10 uses ADR numbers 0070 to 0079. The parallel sessions use
   0040 to 0047 (M6), 0048 to 0049 (M6 page fixes), 0050 to 0059 (M7), and 0060 to
   0069 (M9a), so their records merge without number collisions.

## Alternatives considered (owner)

- **Only M9a now**, M10 after M9: not selected.
- **Neither**, keep the linear order: not selected.

## Consequences and risks

- Every document prepared now describes the build at d528e58 plus the M6 to M8
  behaviour as planned. Each pending part is marked, and M10 checks the documents
  again against the final behaviour; a preparation-time pass is not that check.
- More sessions and more merges. `docs/architecture.md` duplicates the section
  files until M10 re-syncs it, so the new drift tests compare it with the code, and
  the old section tests stay until M10 decides which file is the single source.
- The README status line will conflict with the M6 session's edit of the same
  line; the coordinator merges it.
- The packaging tool is built and tested now; the ZIP of the final build, its
  manifest, and its clean-directory reproduction are evidence only when produced
  at the final commit.
