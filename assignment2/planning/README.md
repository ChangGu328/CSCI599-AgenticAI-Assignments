# Planning and Traceability

This directory keeps the Assignment 2 plan, decision history, and development
records inside the assignment boundary. All text is English; translate non-English
prompts explicitly before recording them here.

## Files and ownership

| Path | Purpose | Update method |
| --- | --- | --- |
| `IMPLEMENTATION_PLAN.md` | Proposed architecture, open decisions, risks | Reviewed documentation edit |
| `MILESTONES.md` | Milestone gates, rubric coverage, exit checks | Reviewed documentation edit |
| `REQUIREMENTS.md` | Rubric clause -> requirement -> check -> milestone | Reviewed edit; traceability test |
| `TEST_PLAN.md` | Every check, grader tasks, held-out protocol | Reviewed edit; traceability test |
| `milestones.json` | Stable milestone definitions; no status fields | Owner-authorized plan changes only |
| `STATUS.md` | Generated progress summary | `workflow.py status` |
| `SUBMISSION_CHECKLIST.md` | The six handout Section 5 items, what is uploaded, and the checks before upload | Reviewed documentation edit (M10) |
| `decisions/` | Numbered material decision records | Automatic agent capture; new or superseding record |
| `prompts/` | Material prompts as English text or labeled translations | Automatic agent capture |
| `events/` | Unique append-only JSON event files | Workflow utility |
| `evidence/` | Immutable English verification reports and snapshots | Workflow check and reviewed reports |

Generated status is not evidence. A test result proves that test at that revision,
not later changes.

## Routine commands

Run from the `assignment2` directory:

```sh
python3 scripts/workflow.py check
python3 scripts/workflow.py status
python3 -m unittest discover -s tests -p "test_*.py" -v
python3 scripts/workflow.py record --kind decision --summary "Describe a decision in English" --evidence planning/evidence/<snapshot>
```

Valid milestone states are `pending`, `in_progress`, `complete`, and `blocked`.
Use `workflow.py milestone` only with an existing immutable evidence report that
shows the exit checks passed.

## Evidence rules

- Record what actually happened, and keep plan, attempt, failure, correction, and
  verified outcome distinct.
- Referenced evidence is hashed and must stay unchanged. Put new results in a new
  file. Mutable plans, ADR drafts, and `STATUS.md` are not immutable evidence;
  snapshot them first when an event needs them.
- Never give the recorder secret arguments, credentials, personal chat history, or
  raw authentication responses. Its secret patterns are a guard, not a complete
  scanner. Review each report before committing it.
- Record observable model behavior, not hidden reasoning.
- Keep small essential evidence in version control. Large or sensitive raw output
  stays outside the submission, summarized in a sanitized report.

## Release linkage

```text
Rubric clause -> requirement -> implementation -> check run -> Git commit
              -> image digest -> Cloud Run revision -> submission ZIP checksum
```

GitHub workflow logs expire. Keep essential release evidence inside the
assignment, and verify that the final ZIP contains what a grader needs.
