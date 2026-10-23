# ADR 0002: English Deliverables and Assignment-Local Traceability

- Date: 2026-09-24
- Status: accepted
- Related milestones: M0-M7
- Related requirements: DOC-03, ATTR-01, OWNER-02 through OWNER-07

## Context

The owner requests English-only submitted content while allowing Chinese discussion.
They also request traceable, verifiable, testable incremental development and
automatic preservation of important process records. Assignment 1 must stand alone
when removed from the semester repository. The course requires a process log with
a personal narrative and reflection, not merely machine output.

## Decision

1. Keep `../../../CLAUDE.md`, plans, decisions, prompts, workflow scripts, tests, and evidence
   inside Assignment 1. No essential instruction or command depends on a parent.
2. Use English for submitted code, comments, prose, data, messages, and evidence.
   Prefer ASCII source text for an easy first automated guard, then manually review
   language because ASCII alone cannot establish English content.
3. Record non-English material prompts only as explicitly labeled English
   translations or paraphrases. Do not represent a translation as a verbatim quote.
4. Use `scripts/workflow.py` to record significant events and safe command metadata
   as separate JSON event files. Command arguments, environment variables, stdout,
   and stderr are deliberately not persisted. Add reviewed reports for details.
   Generate milestone status from stable assignment-local definitions and
   append-only transition events; do not update JSON status fields. Preserve
   failures and corrections as distinct events.
5. Keep milestone definitions, requirements, a test plan, and numbered decisions in
   `planning/`. Keep immutable English verification artifacts in `planning/evidence/`.
6. Require an end-of-work-unit record for meaningful changes, tests, decisions, and
   external actions. Capture useful prompts explicitly when automatic capture is
   unavailable. Do not promise desktop monitoring or complete AI-chat capture.
7. Never intentionally send actual credentials into recorded summaries or logs;
   review evidence before committing. The foundation has a limited known-pattern
   guard, not comprehensive log redaction. Later runtime redaction is defense in
   depth and must receive separate verification.
8. Preserve a concise `PROCESS_LOG.md` with the four course-required sections. The
   owner writes and verifies the final 200-300-word development narrative and the
   2-3-sentence reflection in their own voice based on actual events.
9. Use Python 3.13 (`>=3.13,<3.14`) and local standard-library tests for the
   foundation; adopt pytest, Ruff, and type checks after version selection. Verify
   the assignment from a clean copy before release, independent of GitHub automation.

## Alternatives considered

- A process log at the semester root: rejected because it would not accompany a
  standalone Assignment 1 submission.
- Raw full-chat export: unsuitable as a default because it may contain Chinese,
  secrets, personal information, and irrelevant material.
- A background watcher that captures everything: unnecessary and cannot reliably
  reconstruct intent, GUI activity, or personal learning.
- AI-generated final personal narrative before implementation: rejected because it
  would invent experiences and undermine the process-log requirement.
- Manual-only evidence: too easy to omit command failures, timestamps, and actual
  outcomes; a recorder reduces omissions while preserving human review.

## Consequences

Developers must route important commands through the recorder and explicitly log
unobserved external actions. This is a small deliberate habit, not a guarantee that
every action is automatically tracked. The records make later debugging and release
verification easier without claiming to capture hidden reasoning.

The owner retains responsibility for truthful personal writing, academic attribution,
and the final content review. Placeholder narrative text must be replaced before
submission, and draft diagrams must match the tested application.

## Evidence

- [Bootstrap request translation](../prompts/2026-09-24-bootstrap.md)
- [Assignment-local instructions](../../AGENTS.md)
- [Traceability workflow](../README.md)
- [Process-log outline](../../PROCESS_LOG.md)

Actual workflow checks and command outcomes are stored separately. The presence of
this decision record is not proof that any particular test has passed.
