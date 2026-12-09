# The M12 Early Start: Brief From the Coordinating Session

- Captured at (UTC): 2026-12-09T01:57:52Z
- Source: the coordinating agent session of Assignment 4, which started this
  M12 session and passed it the brief that the M11 session prepared on
  2026-12-08. The brief carries out the owner's decision recorded on the M11
  branch (prompt record 2026-12-08T032446Z, commit 22bf18aa on
  `a4/m11-sealed-evaluation`); that record is not on this branch.
- Capture mode: sanitized English summary of the brief and of the task
  message (both English); no path outside the repository is recorded.
- Milestone: M12 (deliverables, final audit, archive and submission), the
  parts that need no M11 result; GV-01 triage
  (`planning/evidence/m10-gv-01-triage-20261207.json`); ADR 0177; ADR 0181.
- Authority: the owner's answer "Start in parallel now (Recommended)" to the
  M11 session's question 2 of 2026-12-08, as the coordinating session relays
  it. The reading below is the agent's interpretation.
- Working branch: `a4/m12-early-start`, cut from `origin/main` at e8a8e538.

## Translated request

The brief and the task message say, in substance:

1. Start the parts of M12 that do not depend on the M11 result of record:
   the README, the evaluation report, the slides, the video storyboard and the
   deliverable checks.
2. Order of work, highest grading value first:
   - the GV-01 findings whose fix milestone is M12: README run steps,
     `PROCESS_LOG.md`, the slide and storyboard inconsistencies, the archive
     shipping `planning/evidence`, the topology justification (F12), and the
     wording risks of the beat-10 README text, the beat-1 caption that names
     `enforce_daily_caps` and the T-GATE-83 test-plan row;
   - the sections that rest on existing evidence: the memory and guardrail
     rows from the M8 and M9 evidence, and the limitations, ADR 0177's open
     rc-4 defect included (a case parks with trace_unavailable after a
     scale-in);
   - a clearly marked placeholder for every figure of the M11 result of
     record. No number is invented. Two M11 findings may be named as pending
     items without numbers: the deployed primary model route was rate-limited
     (HTTP 429) during the campaign, so many calls were answered by the
     fallback route; the fallback route returned HTTP 400 at the intake
     reader, which parks a case as dependency_unavailable when both routes
     fail.
3. Limits: never read `evals/*/sealed` or `evals/manifests/sealed.json`; no
   cloud action, gcloud, Docker, model call or download; no edit of M11 files
   (`evals/report/*`, `evals/harness/*` and the M11 scripts) or of `src/`,
   `db/` and `deploy/`; ADR numbers come from the coordinating session (M11
   owns 0181 to 0210); commits stage named paths and pass
   `scripts/workflow.py check --staged` and the pinned gitleaks staged scan;
   English and strict ASCII; nothing is pushed without the owner's word in
   this session.
4. Done: passing commits on the branch and a hand-over note for the
   coordinating session listing what is written, what is a placeholder and
   what waits for M11.

## Agent interpretation

- This session edits only deliverable documents and planning files under
  `assignment4/`: `README.md`, `docs/`, a new `PROCESS_LOG.md` skeleton and
  records. It runs only offline commands.
- `PROCESS_LOG.md` is the owner's own account (AGENTS.md, Academic
  integrity). The agent writes its headings, the recorded facts and the
  attribution table, and drafts no narrative unless the owner asks.
- A GV-01 fix that needs a change under `src/` or `deploy/` (F20, the stale
  argparse text and the intake docstring) is listed for a later fix under
  T-GATE-56, not made here.
- Every M11 figure is a placeholder of the form `[M11: ...]`, so that a
  script can find each one before release.
- A choice that the owner must make (the beat-1 caption, the beat-10 wording)
  is applied in its reversible, recommended form and named in the hand-over
  note with its grading and technical risk.
