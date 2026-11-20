# Milestones

Status: written 2026-11-19 in M0; the owner adopted the plan the same day (ADR
0015). The definitions are in
`milestones.json`; the generated state is in `STATUS.md`. The exit checks of a
milestone are the rows of `TEST_PLAN.md` whose `Milestone` cell names it. The
prose exit lines in `milestones.json` summarize the checks and are not read by the
tool. A milestone is marked complete only with an acceptance report that
settles every one of its exit checks (`workflow.py milestone --status
complete`).

## Summary

| ID | Milestone | Main rubric weight it protects | Depends on | Branch |
| --- | --- | --- | --- | --- |
| M0 | Planning package and owner decisions | all | - | `a4/m0-planning` |
| M1 | Risk spikes with numeric gates | TI 40 | M0 | `a4/m1-risk-spikes` |
| M2 | World, generator, gold labels and oracles | ER 15 | M0 | `a4/m2-world-and-oracles` |
| M3 | Walking skeleton, harness and thin-slice gate | TI 40, ER 15 | M1, M2 | `a4/m3-walking-skeleton` |
| M4 | Multi-step planning with self-correction | TI 40 | M3 | `a4/m4-planning` |
| M5 | Agentic RAG with iterative retrieval | TI 40 | M3 | `a4/m5-retrieval` |
| M6 | Human-in-the-loop approval workflows | TI 40 | M3 | `a4/m6-approvals` |
| M7 | Multi-agent collaboration via A2A protocol | TI 40, OD 20 | M3 | `a4/m7-a2a` |
| M8 | Long-term memory with cross-session persistence | TI 40 | M6 | `a4/m8-memory` |
| M9 | Safety subsystem and mitigations | SE 10, ER 15 | M4, M5, M6, M7, M8 | `a4/m9-safety` |
| M10 | Deployment hardening and release candidate | TI 40, PD 15 | M9 | `a4/m10-release-candidate` |
| M11 | Sealed evaluation, attack round 2 and freeze | ER 15, SE 10 | M10 | `a4/m11-sealed-evaluation` |
| M12 | Deliverables, final audit, archive and submission | PD 15, all caps | M11 | `a4/m12-deliverables` |

M1 and M2 run in parallel after M0 (ADR 0020). M4, M5, M6 and M7 run in
parallel after M3 on the terms of plan Section 11.3.
M7 is the gated feature and the first cut (ADR 0004). M9 depends on it: either
M7 passes its exit checks, or a decision record removes the feature from the
claim list and M7 is closed with its checks waived by that record, which is
not a pass. The day budget, the release candidate and the freeze are defined
in plan Section 11.

## M0: Planning package and owner decisions

Done in this work unit (evidence in the ledger):

- the instructor files identified by digest;
- the requirement register (240 rows) with its source mapping;
- current facts about the protocol, the frameworks, the model routes, the
  cloud services and the evaluation tools read from primary sources;
- twelve application concepts scored by a four-judge panel of model agents;
- the proposed plan and decision records 0001 to 0014;
- the development ledger with its tests;
- a review of the package by four reviewers, with its findings and their
  resolution in `planning/evidence/m0-package-review-20261119.json`;
- the owner's adoption of decisions 0002 to 0014 (ADR 0015);
- the exemption of the attribution line from the ASCII rule (ADR 0010) and the
  version-pinned secret-scanner configuration with its test;
- the workflow file and the two root pointers, committed on their own branch
  `a4/ci-workflow-and-root-pointers` (ADR 0009);
- the test plan (311 checks): seven authors wrote it, five independent
  reviewers judged it, three arbiters decided their 175 findings
  (`planning/evidence/m0-test-plan-review-20261119.json`), and `workflow.py
  trace` reports no gap;
- the inventory of AI tools and models
  (`planning/evidence/m0-ai-tool-inventory-20261119.json`) and the facts about
  Assignment 3 that ADR 0017 relies on
  (`planning/evidence/m0-assignment3-design-facts-20261119.json`);
- the submission checklist, written to the proposal of ADR 0016;
- the design-gate record `planning/evidence/m0-design-gate-20261119.md`
  (neighbours, the skeptic's case, the axes against the earlier assignments,
  two storyboard versions with their checks) and the refinements it led to
  (ADR 0017);
- the owner's adoption of ADR 0001 and ADR 0016 (ADR 0018);
- the due time, 2026-12-10 23:59 PT, and the replanned day budget with the
  options the fallback rule calls for (ADR 0019);
- the owner's choice: the application and its scope stay, every day counts as
  working time, and M1 and M2 run in parallel (ADR 0020);
- the Academic Integrity template, quoted by the owner and identified by digest,
  with the rules of the process log (ADR 0021);
- the scripted M0 exit checks and the independent design-gate review
  (`planning/evidence/m0-acceptance-checks-*`,
  `planning/evidence/m0-design-gate-review-20261120.json`);
- the owner's acceptance of storyboard version 2 (check T-GATE-94) and the
  acceptance report `planning/evidence/m0-acceptance-report-20261120.json`,
  which settles all ten exit checks of M0 with evidence.

M0 was marked complete on 2026-11-20 (event
`20261120T011056420945Z-milestone-bd5f1d3b46`).

Delivery of M0, in this order:

1. The owner approved the push of `a4/m0-planning` and of the root branch and
   a pull request for each, the root pull request first (prompt record of
   2026-11-20T01:17:07Z). Each merge needs the owner's word.
2. The root pull request changes the root `AGENTS.md`, so it also triggers
   the Assignment 1 workflow. According to the owner's project notes that
   workflow fails on known false positives of its history scan (ADR 0009);
   merging the root pull request then needs the owner's exception, as for
   Assignments 2 and 3.
3. The Assignment 4 workflow runs on a pull request only once it is on main.
   Its first run on the Assignment 4 pull request therefore needs the root
   merge and then a new commit on that pull request or its reopening. Until
   then the offline checks run locally on the exact head and the result is
   stated in the pull request (ADR 0009).
4. M1 and M2 start from `origin/main` after the merge.

## M1: Risk spikes with numeric gates

Assumptions A-1 to A-4 and A-8 of the implementation plan, each with a probe kept as
evidence. A-4 runs first, on two throwaway Cloud Run services and one small
database. A-1 then runs on those services with default CPU allocation and
records one choice: blocking sends only, or instance-based billing with its
weekly cost. That is the first A2A go or no-go. Owner prerequisites: an NVIDIA
developer key; a billed Gemini key if that route is to be measured; the spend
cap; approval of the throwaway cloud resources, asked with the cost from the
Cloud SQL fact sheet. Also: the project table, dependency groups, the lock
file and the offline checks in a clean export.

## M2: World, generator, gold labels and oracles

Measurement comes before features. The seeded generator; the ledger schema as
one SQL file per schema with the generated grants file; the gold labels; the
oracles with their tests; the document corpus with its registry; the invoice
file rendering; the vendor-side records. The development set exists at the end
of this milestone. The test-set specification is drafted here by an author
that has not seen agent code, and the hash of the draft is recorded; it is
sealed in M9, after the A2A decision at the M7 exit.

## M3: Walking skeleton, harness and thin-slice gate

One clean invoice from upload to an approved payment through both services, on
Docker Compose and on the deployed topology; the deployment starts the billing
window for the weekly cost. Health endpoints, build identifier, failure
injection per dependency and phase. Also here: the graph skeleton and the two
schemas that parallel work needs (plan Section 11.3); the cross-cutting safety
pieces (closed-type allowlist, tool policy, trace redaction); the M3 items of
plan Section 11.2; the harness, the rules-only baseline through the real
interface and the meters; the first round-1 attack runs. The milestone ends
with the thin-slice gate: A-5, A-6, A-7 and A-9. Owner prerequisite: approval of
the cloud resources and their weekly cost.

## Feature milestones M4 to M8

One milestone per claimed feature. Each is closed by every check that the test
plan assigns to it and by its ablation; the design and the exit checks are in
Section 4 of the implementation plan. Each feature is exercised by evaluation
tasks from its first day and has no demo-only code path. Each milestone also
delivers its screen (plan Section 11.2), the round-1 run of the attack catalog
entry for its surface (on a tagged commit, before the feature's own guard
lands where the order allows it), and a comparison of its model-written
modules with the samples and tutorials named in the design-gate record. The
test plan is to assign the README map row of a feature to M12, so that a
feature milestone does not wait for the map.

## M4: Multi-step planning with self-correction

The differential injection test runs from here on.

## M5: Agentic RAG with iterative retrieval

Screen: the citation viewer.

## M6: Human-in-the-loop approval workflows

Screen: the approval inbox with four outcomes. The seam between the interrupt
and the payment is in plan Section 5. From the end of M6 a current README with
the map, a short report, a slide skeleton and a storyboard are kept up to date
at every merge.

## M7: Multi-agent collaboration via A2A protocol

Screen: the raw A2A frame panel. The second go or no-go is at this exit and is
recorded before the test-set specification is sealed. The fallback if the
feature is cut is written in ADR 0004.

## M8: Long-term memory with cross-session persistence

Screen: the memory view. It follows M6 because the write path accepts only
approved resolutions and ledger events.

## M9: Safety subsystem and mitigations

Round 1 is not an event of this milestone: each surface was attacked when it
first worked, in M3 to M8, through the real interfaces with the real model.
M9 completes every guardrail layer of plan Section 6 with its removal test,
applies the mitigations for what round 1 found, and builds the red-team page
with trace identifiers. The attacks need only the model key from M1; round 2
also needs the deployment.

## M10: Deployment hardening and release candidate

Hardening; drills for restart, replacement and redeploy; logging, an uptime
check and an alert; a dress rehearsal of the evaluation on the development
set; the headless demo driver, the demo seed and the database reset script.
The milestone ends with the release candidate, identified by commit and image
digests, and with the video rehearsal gate on it: each beat passes 19 of 20
headless runs and three full timed runs fit 9 minutes 30 seconds including
narration time. If they do not, the claim list shrinks here. Single take or
segments is decided and recorded.

## M11: Sealed evaluation, attack round 2 and freeze

The analysis plan is recorded. The sealed test set is unsealed and run three
times on the release candidate in its deployed topology, with the baseline and
the ablations: this is the result of record. Round 2, with the held-back
wordings, runs on the same build. A fix after that is allowed only for a
recorded failure or a round-2 finding, by a decision record, and is followed by
a rerun of stated size on a fresh seed; the report then states both. The build
and the claim list are frozen only after these runs succeed. The exit also
gives tokens per session (mean, median, 95th percentile, n, run identifiers)
and the deployment cost per week from a billing window of at least seven days
that started in M3.

## M12: Deliverables, final audit, archive and submission

On the frozen build: README with the verified map; evaluation report; slides;
the video recorded by the owner; the process log. The gates are in plan Section
10: after recording, the timestamp table for the final MP4 confirmed from
frames, legibility, audio or captions, and the claim-name check against the
final captions; for the README, the fresh-copy walkthrough from the release
archive and the section and topology-table checks. Then the attribution
comparison and its test, the similarity comparison with the earlier
submissions, the release review from the grader's seat, the archive, and the
upload one day before the due time, followed by a download and a check of
every item.
