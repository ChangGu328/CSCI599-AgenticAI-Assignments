# ADR 0004: Claimed Advanced Features, the Claim Rule and the Cut Order

- Captured at (UTC): 2026-11-19T07:59:11Z
- Revised at (UTC): 2026-11-19T11:59:07Z, after the package review and before any ledger
  event referenced this record.
- Status: proposed; awaits the owner.
- Milestone: M0 (decision); the claim list is frozen at the freeze in M11.
- Source: handout Section 2 (menu, "Papa's rule"), Section 6 (video), Section 8
  (Technical Implementation); ADR 0003.

## Context

At least three of seven menu features must work end to end and be shown
triggering in the video. "Three implemented well beats seven implemented
shallow." Every feature claimed anywhere must appear in the video, so each
extra claim costs video time and adds a way to fail. Fewer than three working
features means partial credit only. Exactly three leaves no spare.

## Decision

Proposed claim list, written in every deliverable with the handout's exact
names:

| Feature | Standing | Why the problem needs it |
| --- | --- | --- |
| Multi-step planning with self-correction | firm | Each exception needs its own investigation; code checks each step against the ledger and the plan is revised on a mismatch |
| Human-in-the-loop approval workflows | firm | No payment and no bank-detail change without a controller's decision on a web form |
| Agentic RAG with iterative retrieval | firm | The governing price is found by following amendments and schedules; every decision cites verified clauses |
| Long-term memory with cross-session persistence | firm | Settled vendor facts and precedents change how later invoices are handled; pending approvals survive restart and redeploy |
| Multi-agent collaboration via A2A protocol | gated | A vendor is another organization with its own agent; claimed only if both go or no-go points pass (the M1 spike on Cloud Run and the M7 exit) |

Not claimed, and never described as features: computer use or browser
automation; hybrid cloud-local inference with intelligent routing. A fallback
between model providers, if built, is described as reliability, not routing.
A feature that is built but not claimed is labelled "not claimed as an advanced
feature" in the README, the slides and the report.

Claim rule:

1. A feature enters the README map, the slides, the report and the video
   captions only after all of its exit checks pass.
2. The claim list is frozen at the freeze in M11 (plan Section 11.5). After the
   freeze a feature can be removed from the list, never added.
3. The video is gated three times. In M0, at the design gate, a paper
   storyboard is timed with narration, so the claim list is plausible before
   features are built. In M10 each beat passes 19 of 20 headless runs on the
   release candidate and three full timed runs fit 9 minutes 30 seconds
   including narration time; if they do not, the list shrinks then; single take
   or segments is decided and recorded. In M12, after recording, a timestamp
   table for the final MP4 names the end-to-end run, each claimed feature's
   trigger in the handout's words, the guardrail engaging with the function the
   map cites, the deployed services and the revision change; a reviewer who has
   only the handout and the file confirms it from frames at those times, and
   checks legibility at upload resolution and that an audio track or captions
   are present.
4. A check compares the feature names in the README map, the slides, the report
   and the final video captions: the four sets must be equal.
5. A requirement row for a menu feature that is not claimed is marked
   `not selected (ADR 0004)` in the register.

## Cut order (for the owner)

A proposal. Priority 1 in `AGENTS.md` says the date never justifies narrowing
scope, so nothing is cut without the owner's decision in a new decision record;
until then a late item is reported as unfinished. If something must go, the
agent proposes this order:

1. A2A, the gated fifth feature, is the first cut. It has two fixed go or no-go
   points: after the spike on Cloud Run (M1) and at the M7 exit. The decision
   is made before the test-set specification is sealed. The fallback is written
   now: vendor evidence arrives through ledger fixtures and a plain
   authenticated service; the vendor-reply and Agent Card attack locations are
   replaced by the invoice text layer and planted document locations already in
   the catalog; the slides describe the vendor boundary as a service boundary
   without claiming A2A.
2. The number of ablations and the optional vendor personas.
3. Memory precedents by similarity; vendor facts and controller preferences
   stay.

Depth of a firm feature and the size of the sealed test set are never cut
before the gated feature.

Triggers, in days of the budget in plan Section 11.4, restated as dates when
the due time is known (ADR 0011). When one fires, the agent writes the decision
record for that cut and the owner decides:

- day 3, the end of M1: if spike A-1 has not passed its gate on Cloud Run, cut
  A2A;
- if M3 is not complete by day 10 of the budget, cut A2A;
- day 14, the M7 exit: if its exit checks have not passed, cut A2A;
- if the release candidate cannot be cut 6 working days before the due time,
  cuts 2 and 3 are put to the owner in that order.

## Alternatives

- Three features: the minimum, with no spare if one fails late.
- Four features without A2A: about 20 working days instead of about 22 (plan
  Section 11.4) and lower risk. It is the shape of the engineer judge's pick,
  which has four features and no A2A. But according to the earlier records as
  read by a review agent no earlier assignment used A2A, and it is the
  strongest answer to "why this topology".
- Seven features: rejected by the handout's own rule.

## Consequences

- Grading risk: a gated fifth feature that is dropped late leaves a design whose
  vendor boundary is a plain service call, which weakens the architecture
  rationale. The two go or no-go points and the written fallback keep the drop
  early and keep the slides true. Cuts 2 and 3 reduce depth and put marks at
  risk under Evaluation and Results and Technical Implementation; they are the
  owner's call.
- Technical risk: five features must each meet every defining clause of the
  menu item. The test plan, which is not written yet, must give each clause its
  own check. The day-10 trigger falls one and a half days after the budgeted end of M3
  (day 8.5), so a slip of more than that before then already decides the fifth
  feature.
