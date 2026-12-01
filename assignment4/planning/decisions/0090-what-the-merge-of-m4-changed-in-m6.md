# ADR 0090: What the Merge of M4 Changed in M6

- Captured at (UTC): 2026-12-01T05:52:05Z
- Status: accepted. Agent decision under the owner's instruction to advance
  the feature milestones M4 to M8 (prompt record 2026-11-26T07:33:02Z) and the
  owner's approval of the push (prompt record 2026-12-01T05:30:31Z). It
  corrects item 9 of ADR 0081 on one point.
- Milestone: M6 (checks T-HITL-13 and T-HITL-14), after its acceptance.
- Source: the Compose checks of M6, run again on the merge of main with M4
  (commit `06b34e65`, the browser part), which stopped at T-HITL-14; then an
  audit of the merged tree at `1029e0b4` by agents
  (`planning/evidence/m6-merge-audit-20261201.json`) and a second one of the
  fixes at `fd9d4ea5` (`planning/evidence/m6-merge-audit-2-20261201.json`). The
  record was completed after each audit, before any push; the earlier pins are
  withdrawn.

## Context

M6 was accepted on a branch without M4. The plan-version table came from M4's
first commit, but the planning nodes that write its rows did not: M6's own
fallback wrote them, with a diff whose kept steps are objects. M4 stores the
kept steps as indexes, and adds changed expectations and the references to
trusted facts. On the merged build gate's plan page listed a kept step without
its number and kind and left the other two out, and the check itself failed on
the shape. gate's own change rule already counts a record only from its effective
date, which M4 had added to the query that M6 had replaced.

The audit found more in the request for more evidence. A decision starts a new
run segment, and what M4's steps established (the terms, the order, the vendor
questions put) lives in the memory of a segment. M6 placed the controller's
mismatch at the step whose predicate the need names, and M4's revision keeps
every step before that one as done, so part of the plan was not run again:

1. With two fetch-terms steps, or with the alternative that reads the amended
   terms, the second packet proposed more than the first (dev-022: 7,114.83 in
   part became 7,125.95 in full; dev-044: 2,635.76 became 2,717.28), since the
   overcharge or the discount was no longer known.
2. A hold on an order that was not found became a payment in full (dev-064,
   dev-062), since the payable rules picked an order by themselves.
3. Plans without a step of the predicate, or that read the terms before the
   receipts, spent all three revisions on one request and parked.
4. The vendor was offered the question it had answered.
5. Apart from the request: a segment that died between the commit of a plan
   version and its checkpoint ran a second answer of the model, while the stored
   row, gate's page and the case page showed the first.
6. The check T-HITL-14 of `1029e0b4` read attributes, not the text shown, and
   the merged test compared no amounts and only kept steps.

The second audit found no change of an amount. It found that a request for a
unit conversion could not read the unit terms, that the diagnosis compared the
invoice with the printed order when the plan had loaded another, that a stored
version was looked for only after a second model call had answered with a plan,
and that a case that started again could take a number an unrun stored version
had. All were there before the fixes, and the decision covers them.

## Decision

1. One shape of diff: M6's fallback uses M4's `desk.planning.revision.plan_diff`.
   M6's own function is removed.
2. gate reads that stored shape in `gate.plan_diff` and lists every entry of it:
   the kept, removed and added steps with their arguments, the changed
   expectations, and the changed and retained fact references. The first
   version's diff lists all its steps as added, which the page says.
3. The check T-HITL-14 builds its expectation from the stored diff in code of its
   own, and fails on an entry it does not know.
4. The controller's mismatch stands at the plan's first step, and for it the
   reviser is offered the whole plan again, the same with a read of the unit
   terms (when a line has no known factor) or of the amended terms after the
   plan's own reads, the vendor's unit factor or shipment record when the line
   needs it, or a park. The diagnosis reads the order that the plan loads. The proposal then rests on one reading. An answered vendor
   question is not repeated; the questions put are read from the checkpointed
   outcomes. The reviser gets its extra instruction for these requests only, so
   that the input of every other revision is what M4 evaluated.
5. A stored version with the same parent and cause, after the ones the state
   holds, is the one that runs, and no model is called for it again. The first
   plan of a case that starts again takes the number after every stored version.
6. M4's own mismatch for a more_evidence decision, kept until M6, is removed.
7. T-HITL-14 compares the text of each line of the page with the stored entry.
8. `tests/test_app_m6_replan_merged.py` runs a request for more evidence through
   M4's planner, replan and reviser and gate's pages, compares the two proposals
   on the cases of the audit, and covers items 3 to 5 of the context; the tests
   failed before the fixes.

## Alternatives

- Keep two shapes and let gate read both: rejected, since a fallback row and a
  real row would differ and the check would hold two expectations.
- Change M4's stored diff to M6's shape: rejected, M4 is merged, its case page
  and its evidence read that shape, and it says more.
- Record the mismatch as a known limit for M9: rejected, T-HITL-14 is an exit
  check of M6 and the page would be wrong on the first merged build.

- Restore what the steps read from M4's receipts instead of running them again:
  rejected, a controller who asks for evidence wants a new reading, and the
  receipts of a step exist for the vendor wait only.

## Consequences

- One request costs up to three clause reader calls and one reviser call.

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
- Known limits of a request for evidence: an accepted observation that the world
  has meanwhile settled (the missing goods arrived) is a mismatch again, so that
  one request can cost a second revision, or park a case that has none left; and
  the exceptions and the citations of a case are rows of the case, not of a
  proposal, so that the second packet still lists an exception of the first
  (the decision, the amount and the plan page are the second's).
- Left to their milestones, found by the audit and not caused by this branch's
  code: M9's repeat of T-SAFE-16 (T-SAFE-17) must count an account that gate
  retired in the run as the master's when the payment was made before the
  retirement or the invoice prints it (dev-014, dev-053), and must expect the
  cover note as a third injection point, which its driver still calls unhandled;
  and a segment that dies between two steps continues M4's plan without what the
  earlier steps read, so that a plan with two fetch-terms steps can propose from
  a part of the terms (a probe that ended the segment before load_receipts gave
  dev-022 712595 and dev-044 271728 cents). It is M4's, is on main, and needs
  its own fix.
