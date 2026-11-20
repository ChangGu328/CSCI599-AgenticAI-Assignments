# Planning and Traceability

This directory keeps the Assignment 4 plan, its decision history and its
development records inside the assignment. All text is English and ASCII. A
prompt written in another language is translated before it is recorded here.

## Files and ownership

| Path | Purpose | Updated by |
| --- | --- | --- |
| `IMPLEMENTATION_PLAN.md` | Application, architecture, features, safety, evaluation, deployment, deliverables, risks, owner prerequisites | Reviewed documentation edit |
| `MILESTONES.md` | Milestones, their order and their exit criteria | Reviewed documentation edit |
| `milestones.json` | Machine-readable milestone definitions with prose exit lines; holds no status | Owner-approved plan changes only |
| `REQUIREMENTS.md` | Every gradable clause of the handout with a requirement ID | Reviewed edit; `workflow.py trace` |
| `TEST_PLAN.md` | Every check, its method, its pass condition, its milestone and the requirements it covers; the exit checks of each milestone | Reviewed edit; `workflow.py trace` and the tests |
| `SUBMISSION_CHECKLIST.md` | What is uploaded, in which form, the archive contents (ADR 0016, accepted by ADR 0018) and the last steps in order | Reviewed documentation edit |
| `STATUS.md` | Generated milestone summary | `workflow.py status` |
| `decisions/` | Numbered decision records | Agent capture; a change is a new record |
| `prompts/` | Material owner prompts as labeled English translations | Agent capture |
| `events/` | Append-only ledger of sealed JSON events | `workflow.py` only |
| `evidence/` | Immutable reports and snapshots | `workflow.py check --record` and reviewed reports |

Generated status is not evidence. A test result proves that test at that
revision and nothing later.

## Decision index

The status column is a summary; the decision file governs. A record is accepted
or replaced only by a later record (see Record formats).

| ADR | Decision | Status |
| --- | --- | --- |
| [0001](decisions/0001-workflow-of-earlier-assignments-carried-as-process.md) | The workflow of Assignments 1 to 3 is carried over as a process | accepted by ADR 0018 |
| [0002](decisions/0002-no-file-from-earlier-assignments.md) | No application file from an earlier assignment enters Assignment 4 | accepted by ADR 0015 |
| [0003](decisions/0003-application-accounts-payable-exception-desk.md) | Application: an accounts-payable exception desk | accepted by ADR 0015 |
| [0004](decisions/0004-claimed-advanced-features-and-the-claim-rule.md) | Claimed advanced features, the claim rule and the cut order | accepted by ADR 0015 |
| [0005](decisions/0005-architecture-services-frameworks-and-boundaries.md) | Architecture: services, frameworks and trust boundaries | accepted by ADR 0015; spike items are assumptions until M1 |
| [0006](decisions/0006-model-access-and-the-course-priority-order.md) | Model access and the course priority order | accepted by ADR 0015; the primary model is chosen by the M1 bake-off |
| [0007](decisions/0007-deployment-topology-and-persistence.md) | Deployment topology and persistence | accepted by ADR 0015 |
| [0008](decisions/0008-safety-subsystem-and-evaluation-method.md) | Safety subsystem and evaluation method | accepted by ADR 0015 |
| [0009](decisions/0009-continuous-integration-for-assignment-4.md) | Continuous integration for Assignment 4 | accepted by ADR 0015 |
| [0010](decisions/0010-attribution-separator-and-ascii-rule.md) | Attribution separator and the ASCII rule | accepted by ADR 0015 |
| [0011](decisions/0011-due-date-grace-days-and-full-marks-priority.md) | Due date, grace days and the full-marks priority | accepted by ADR 0015; the due date is still missing |
| [0012](decisions/0012-review-intensity.md) | Review intensity | accepted by ADR 0015 |
| [0013](decisions/0013-individual-submission-and-process-log-authorship.md) | Individual submission and process-log authorship | accepted by ADR 0015; individual submission adopted by a general approval |
| [0014](decisions/0014-identity-and-authentication-on-every-edge.md) | Identity and authentication on every edge | accepted by ADR 0015 |
| [0015](decisions/0015-owner-adopts-the-recommended-plan.md) | The owner adopts the recommended plan (accepts ADR 0002 to 0014) | accepted; owner decision |
| [0016](decisions/0016-submission-archive-contents.md) | What the submission archive contains | accepted by ADR 0018 |
| [0017](decisions/0017-design-gate-refinements-before-code.md) | Design-gate refinements before application code | accepted; agent decision under the general approval of ADR 0015 |
| [0018](decisions/0018-owner-adopts-adr-0001-and-adr-0016.md) | The owner adopts ADR 0001 and ADR 0016 | accepted; owner decision |
| [0019](decisions/0019-due-date-recorded-budget-replanned-fallback-rule.md) | Due date recorded, day budget replanned, fallback rule applies | accepted; the owner's choice is ADR 0020 |
| [0020](decisions/0020-owner-keeps-scope-and-counts-every-day.md) | The owner keeps the scope and counts every day as working time | accepted; owner decision with the agent's reading (option A) |
| [0021](decisions/0021-process-log-follows-the-earlier-template.md) | The process log follows the template of the earlier assignments | accepted; owner decision with agent decisions on length and format |
| [0022](decisions/0022-pull-request-67-merged-as-owner-exception.md) | Pull request 67 is merged as an owner-approved exception | accepted; owner decision with the agent's merge procedure |

## Routine commands

Run from the assignment directory:

```sh
python3 scripts/workflow.py status
python3 scripts/workflow.py check
python3 scripts/workflow.py check --staged
python3 scripts/workflow.py trace
python3 -m unittest discover -s tests -p "test_*.py"
python3 scripts/workflow.py record --kind decision --summary "Describe the decision in English" --evidence planning/decisions/<file>.md
```

- Run `status` before `check`; the check fails when `STATUS.md` is missing or
  stale.
- `check` writes nothing. `check --record` stores its report under `evidence/`
  and appends a ledger event.
- `check --staged` exports the whole index of the assignment directory to a
  temporary directory and runs every rule on it, so it answers what the next
  commit will contain.
- `trace` reports requirement coverage. It fails until the test plan covers
  every applicable requirement and every decision that takes a row out of scope
  is accepted.
- Valid milestone states are `pending`, `in_progress`, `complete` and `blocked`.
  `complete` needs an acceptance report under `evidence/` that settles every
  exit check of the milestone.

## Record formats

- Prompt record: `prompts/YYYY-MM-DDTHHMMSSZ-kebab-case.md` with the header
  lines `- Captured at (UTC):`, `- Source:`, `- Capture mode:`, `- Milestone:`
  and the sections `## Translated request` and `## Agent interpretation`.
- Decision record: `decisions/NNNN-kebab-case.md`, first line
  `# ADR NNNN: Title`, header lines `- Captured at (UTC):`, `- Status:`,
  `- Milestone:`, `- Source:`, sections `## Context`, `## Decision`,
  `## Alternatives`, `## Consequences`, and the phrases `Grading risk` and
  `Technical risk` in the consequences.
- The `- Status:` line starts with one of: proposed, open, accepted,
  superseded, rejected. A recorded file is never edited to change it. A later
  record accepts an earlier one with a header line `- Accepts: ADR NNNN`
  (several numbers allowed, comma separated) and replaces one with
  `- Supersedes: ADR NNNN`. Such a line takes effect only in a record whose own Status is accepted and that has a higher number than the record it names; a drafted proposal accepts nothing.
- Requirement row: a table whose header starts with `ID` and has an `Applies`
  column. IDs look like `OBJ-01`. A row for something that was not chosen says
  `not selected (ADR NNNN)` or `not applicable (ADR NNNN)`. The cited record
  must exist, and `trace` reports a gap while it is not accepted.
- Check row: a table whose header starts with `ID` and has `Milestone` and
  `Requirements` columns. IDs look like `T-OBJ-01`; a check written from the
  grader's seat looks like `GV-01`.
- Acceptance report: a JSON file under `evidence/` with the fields `schema`,
  `milestone` and `checks`, one entry per exit check of the milestone. A passed
  entry cites evidence files under `planning/evidence/` other than the report
  itself. A waived entry names a decision record whose effective status is
  accepted. Example:

  ```json
  {
    "schema": "a4-acceptance/1",
    "milestone": "M0",
    "checks": [
      {"id": "T-OBJ-01", "status": "pass",
       "evidence": [{"path": "planning/evidence/run.json", "sha256": "<digest>"}]},
      {"id": "T-OBJ-02", "status": "waived", "decision": "ADR 0015"}
    ]
  }
  ```

`workflow.py check` verifies the prompt and decision formats and that every
decision is linked from the index above. `workflow.py trace` verifies the
requirement and check tables.

## Evidence rules

- Record what happened, and keep plan, attempt, failure, correction and verified
  outcome apart.
- A file that a ledger event references is hashed and must stay unchanged. Put a
  new result in a new file. A plan or a status page is not evidence; snapshot it
  first when an event needs it.
- Evidence must not be an ignored file, a file under a skipped directory or a
  forbidden file name.
- Each event stores `previous`, the ids of the ledger tips when it was written.
  The check detects an edited or renamed event, a missing predecessor, and
  inside Git any committed event that was deleted or changed. The comparison is with the last commit: the newest event is protected only once it is committed, and a commit that itself carries a deletion shows only in the Git history.
- Digest lists are lists of objects with `path` and `sha256` fields.
- Drafts stay outside the repository until they are final. Stage named paths
  only.
- Never give the ledger a secret, a credential, personal chat history or a raw
  authentication response. Its secret patterns are a guard, not a complete
  scanner. Review every report before committing it.
- Record observable model behavior, not hidden reasoning.

## Source inputs

The two instructor files are identified in
`evidence/a4-source-inputs-20261119.json`. They stay outside the repository.

## Release linkage

```text
Rubric clause -> requirement -> implementation -> check run -> Git commit
              -> evaluation and attack evidence -> video and slides
              -> submission archive checksum
```

Continuous-integration logs expire, so the evidence a release depends on is kept
inside the assignment.
