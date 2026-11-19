# ADR 0001: The Workflow of Assignments 1 to 3 Is Carried Over as a Process

- Captured at (UTC): 2026-11-19T07:15:25Z
- Revised at (UTC): 2026-11-19T11:59:07Z, after the package review and before any ledger
  event referenced this record.
- Status: proposed. The first part is the owner's instruction: follow the
  workflow of Assignments 1 to 3 and guarantee code quality and traceability
  (explicit in the start request). The second part, the list of what is kept
  and what changes for Assignment 4, is the agent's proposal and awaits the
  owner.
- Milestone: M0; applies to every later milestone.
- Source: [start request](../prompts/2026-11-19T070919Z-start-a4-read-handout-plan-first.md).

## Context

The owner asked for the same workflow as the three earlier assignments, for full
marks, and for guaranteed code quality and traceability. According to the
Assignment 3 records read in this work unit, that workflow produced a
planning package, requirement traceability, decision and prompt records, an
append-only ledger with immutable evidence, a branch per milestone and an
independent acceptance pass. Facts about earlier assignments in this record are
listed with their origin in
`planning/evidence/m0-earlier-assignment-facts-20261119.json`.

Assignment 4 differs from Assignment 3 in ways that change what the process must
protect:

- The teaching assistants grade from a demo video and from source inspection
  through a README map. They are not required to install or run the application
  and will not reach a live endpoint; a grader may still run the source.
- There are five deliverables and five items under the handout's hard-cap
  heading: three caps with a named criterion, the guardrail rule with none, and
  one fixed deduction.
- The application is chosen by the student, so a design decision can cost marks
  in Originality and Design in a way that no earlier assignment allowed.

## Decision

Kept, as process (the agent's enumeration of the workflow the owner named):

1. A planning package: assignment-local instructions, an implementation plan,
   milestones, a requirement register, a test plan and a submission checklist.
   The last two are not written yet.
2. A requirement ID for every gradable clause of the handout, each with at least
   one check and a milestone, enforced by a coverage gate.
3. Numbered decision records and English prompt records with real clock times.
4. An append-only ledger and immutable evidence.
5. A fresh branch per milestone from `origin/main`; the owner is asked before
   every push, pull request and merge; merge commits only.
6. Checks before every commit and on the exact head before every merge.
7. An independent acceptance pass by a reviewer that has seen only the handout
   and the deliverables.
8. A final rubric audit, a reproducible secret-free archive and a manifest.

Changed for Assignment 4 (agent proposal). The first five rows describe the
ledger tool as it is. Of the others, the rubric column of the register and the
need-by milestones exist in the planning package; the rest are planned, and the
plan names their milestone.

| Change | Reason |
| --- | --- |
| The tooling is written new and no earlier code is copied (ADR 0002) | The originality cap and the words "not carrying prior code forward" |
| `check` is read-only unless `--record` is given | A check that writes on every plain run can only be used on a working branch; a read-only default is safe everywhere |
| Ledger events are sealed and each stores the ids of the ledger tips it follows; the check detects an edited or renamed event, a missing predecessor, and inside Git any committed event that was deleted or changed The comparison is with the last commit: the newest event is protected only once it is committed, and a commit that itself carries a deletion shows only in the Git history.; it also detects changed or missing evidence | Append-only is checked on every run instead of being assumed; outside Git the deletion of the newest event is not visible |
| Hygiene (`check`) and plan completeness (`trace`) are separate gates | Hygiene must pass on every commit; coverage can only pass once the test plan exists and the decisions that take rows out of scope are accepted |
| The milestone of a check is stated once, in the test plan; `milestones.json` keeps prose exit lines that summarize them and that the tool does not read | A second machine-read list in the milestone file would have to be kept in step by hand |
| The README Capability-to-Code Map is verified by a test (file, line range, symbol) | The graders inspect the source through that map; a stale line number sends them to the wrong code |
| Deliverable gates are tests: slide count and topic coverage, process-log word count, report sections, video length | Each hard cap and the fixed deduction is triggered by a countable property |
| The independent acceptance pass grades the deliverables as a teaching assistant would, from the recorded video, the slides, the report and the README | Grading is video-based; running hidden tasks against a live endpoint is no longer what a grader does |
| Model traces are redacted evidence kept inside the assignment | The adversarial tests must show "the actual agent trace" |
| Every requirement row names the rubric criterion it protects, and the final audit reports by criterion | According to the Assignment 3 records as read by a review agent, its final audit closed with 270 of 436 rows passed, 49 exceptions and 101 rows waiting on the owner; a flat count hides which marks are at risk |
| The sealed evaluation and attack round 2 run on a release candidate; the freeze comes only after they succeed, and a fix in between needs a decision record and a rerun on a fresh seed (plan Section 11.5) | According to the Assignment 3 records as read by a review agent, that assignment froze its build for a fixed observation window before deployed acceptance and could only disclose the defects found afterwards |
| Every owner prerequisite has a need-by milestone; the attacks need only the model key (M1) and, for round 2, the deployment (M3) | According to the Assignment 3 records as read by a review agent, checks that waited on an account or a key stayed "not run" |
| Token and cost meters are part of the first runnable build, the M3 skeleton | The evaluation report must give tokens per session and deployment cost per week; according to the Assignment 3 records as read by a review agent, its cost section rested partly on assumptions |

Origin of each priority in `AGENTS.md`:

| Priority or instruction | Origin |
| --- | --- |
| Full marks (priority 1, first sentence); code quality; traceability; the same workflow as Assignments 1 to 3; plan first | Stated in the start request |
| Full marks over the deadline (rest of priority 1); risk at every decision (2); degrade and report, never fail fast (4); never narrow a capability (5) | Standing instruction from an earlier assignment according to the owner's project notes; to be reconfirmed for Assignment 4 |
| The literal reading rule (3); depth over breadth and the claim rule (6); grade from the grader's seat (7) | Agent proposal |

## Alternatives

- A lighter process to save time: not proposed. According to the owner's
  project notes the standing priority is full marks over schedule; the origin
  table above marks it as to be reconfirmed.
- Reusing the earlier tooling unchanged: rejected in ADR 0002.
- Repeated multi-round adversarial reviews of every milestone: according to the
  owner's project notes the owner asked for essential checks only during
  Assignment 3. Whether that instruction also holds for Assignment 4 is an open
  question for the owner (ADR 0012).

## Consequences

- Grading risk: low and favorable. The process itself earns no marks; its value
  is that every hard cap and every rubric bullet has a named check. Its cost
  competes with implementation time, so the plan sizes each gate to the marks it
  protects.
- Technical risk: the ledger and evidence grow with every record. The formats
  must be right from the first commit, because a recorded file cannot be edited
  and a format change needs superseding records.
- The semester root still says that the Assignment 4 requirements are unknown.
  Updating the root instructions and the root README is a root change: it needs
  the owner's approval and its own branch and pull request.
