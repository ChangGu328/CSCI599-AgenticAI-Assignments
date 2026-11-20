# ADR 0026: Test-Plan Rules Corrected After the Pull Request 68 Review

- Captured at (UTC): 2026-11-20T08:13:39Z
- Status: accepted. Agent decision under the owner's instruction to fix the
  confirmed findings before the merge; the owner may change it.
- Milestone: M0 (corrections before the merge); applies to the milestones that
  own the changed checks.
- Source: [owner's reply](../prompts/2026-11-20T062031Z-owner-chooses-fix-pr68-findings-then-merge.md); review record
  `planning/evidence/m0-pr68-review-and-ci-20261120.json`; ADR 0004; the
  package-review dispositions.

## Context

The pre-merge review of pull request 68 found that the procedure for removing a
feature (ADR 0004 and rule 6 of the test plan) could not be followed: the
repository tests refused a check that cites a requirement out of scope, and
trace reported a check that cites none. Three checks named ledger run events as
their evidence, which an acceptance report cannot cite. Read literally, T-VID-07
forbade the report's own explanation of why two benchmarks do not fit. The
items that the package review carried to the completion of M0 asked for
stronger checks and several plan additions.

## Decision

1. Removing a feature (rule 6 of the test plan): its register rows get the
   applicability `not selected (ADR NNNN)` and are never deleted; no check row
   is deleted. A check whose every cited requirement is out of scope by an
   accepted decision record is retired: the repository tests accept it, trace
   lists it as retired, and an acceptance report written after the removal
   settles it as `waived` with that decision. A check that also cites
   requirements in scope loses only its out-of-scope citations. A test
   simulates the removal of A2A.
2. Run-event evidence (rule 9 of the test plan): runs are still made with
   `workflow.py run`, and a JSON file under `planning/evidence/` lists each run
   event with its label, exit status, revision, dirty flag, command and
   non-secret environment; the acceptance report cites that file.
3. T-VID-07: the exception for a sentence that states a feature is not claimed
   covers every scanned text, and the methodology section of the report may
   name a benchmark of T-EVAL-03 that it rejects as unfit.
4. Stronger checks: T-GATE-11 and T-HITL-07 (200 of 200 synchronized double
   submissions, and a redelivered resume that writes nothing), T-GATE-82 (a
   cold start answered within a limit recorded beforehand, or minimum instances
   with the cost reported and the owner's go-ahead), T-OBJ-20 (the lesson column
   covers every value shared with Assignment 3 in the axes addendum), T-GATE-14
   (the digest of the embedding weights equals their pin), T-GATE-55 (the rule
   for runs ended by an infrastructure failure).
5. Plan additions: the owner-time table of Section 14 (agent estimates), the
   rule for runs ended by an infrastructure failure in Section 7, embedding
   weights pinned by digest and shipped in the desk image (Section 8), GRD-07 as
   an informational restatement of FEAT-09, the wording of the A-3 gate, and the
   removal record naming the personas it removes.

## Alternatives

- Keep rule 6 as written: a removal of A2A would fail 20 check rows under
  schedule pressure.
- Let a decision delete the rows of a removed feature: the plan would lose the
  trace of what was planned and why it went.
- Leave the carried items to later milestones: the package review carried them
  to the completion of M0, and each is cheapest now.

## Consequences

- Grading risk: favorable. A removal of the gated A2A feature (ADR 0004) can be
  carried out cleanly; the claim scan no longer forbids the report's
  methodology; stronger seam and cold-start checks protect the approval demo.
- Technical risk: the stronger checks cost test time (200 double submissions),
  and the cold-start option with minimum instances costs money while it is set,
  so it needs the owner's go-ahead under the cost rule.
