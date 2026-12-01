# ADR 0090: What the Merge of M4 Changed in M6

- Captured at (UTC): 2026-12-01T05:52:05Z
- Status: accepted. Agent decision under the owner's instruction to advance
  the feature milestones M4 to M8 (prompt record 2026-11-26T07:33:02Z) and the
  owner's approval of the push (prompt record 2026-12-01T05:30:31Z). It
  corrects item 9 of ADR 0081 on one point.
- Milestone: M6 (check T-HITL-14), after its acceptance.
- Source: the Compose checks of M6, run again on the merge of main with M4
  (commit `06b34e65`, the browser part), which stopped at T-HITL-14.

## Context

M6 was accepted on a branch without M4. The plan-version table came from M4's
first commit, but the planning nodes that write its rows did not: M6's own
fallback wrote them, with a diff whose kept steps are objects. M4 stores the
kept steps as indexes, and adds changed expectations and the references to
trusted facts. On the merged build gate's plan page listed a kept step without
its number and kind and left the other two out, and the check itself failed on
the shape. Every other difference was mechanical: gate's own change rule already
counts a record only from its effective date, which M4 had added to the query
that M6 had replaced, and the double submit, the crash and the restart parts
read nothing of a plan.

## Decision

1. One shape of diff: M6's fallback uses M4's `desk.planning.revision.plan_diff`.
   M6's own function is removed.
2. gate reads that stored shape in `gate.plan_diff` and lists every entry of it:
   the kept, removed and added steps with their arguments, the changed
   expectations, and the changed and retained fact references. The first
   version's diff lists all its steps as added, which the page says.
3. The check T-HITL-14 builds its expectation from the stored diff in code of its
   own, and fails on an entry it does not know.
4. `tests/test_app_m6_replan_merged.py` runs a request for more evidence through
   M4's planner, replan and reviser and gate's pages.

## Alternatives

- Keep two shapes and let gate read both: rejected, since a fallback row and a
  real row would differ and the check would hold two expectations.
- Change M4's stored diff to M6's shape: rejected, M4 is merged, its case page
  and its evidence read that shape, and it says more.
- Record the mismatch as a known limit for M9: rejected, T-HITL-14 is an exit
  check of M6 and the page would be wrong on the first merged build.

## Consequences

- Grading risk: without the fix the packet's plan page, which the demo shows,
  would list blank steps on the merged build; with it T-HITL-14 holds on the
  build that is graded. The acceptance report names a commit before this fix.
- Technical risk: a later milestone that adds an entry to the stored diff makes
  the check fail until gate lists it, which is the intent.

- The Compose checks of M6 are run again on the merged build; the records of
  the acceptance stay, and their report is not changed.
- A case that used its three revisions parks with the reason budget_exhausted
  when a controller asks for more evidence: M4's revision budget counts the
  controller's request like any other mismatch. It is visible on the case page
  and nothing is paid; M9's T-GATE-97 reads it on the merged build.
- The merged test covers three of the four needs: no development case with a
  charge line reaches an approval under its model double.
