# Owner Instruction: Run the Final Rubric Audit (T-AUDIT-01) Before Submission

- Captured at (UTC): 2026-10-28T23:31:08.889Z, the time of the owner's reply in the
  coordinating session.
- Source: the project owner, directly in the coordinating session.
- Capture mode: the owner chose a reply written in English; this record quotes it.
- Relevant milestone: M10 (check T-AUDIT-01).

## Context

All milestones M0 to M10 were merged, with main at `d3ffe93` (PR #38). The final ZIP
`csci599-assignment2-source-9c93eeb0e97c.zip` (SHA-256 `0c49e619...`) had been rebuilt
by the coordinator from merged main, with identical bytes, and sent to the owner.

The coordinator asked whether to run the final rubric audit before submission. It said:
- the audit uses several agents against the rubric;
- it reads main only, without changing it, and takes about 20 to 30 minutes;
- a finding that must be fixed means a new commit and a new ZIP.

## The owner's reply

"Run the final rubric audit (T-AUDIT-01) on main before I submit, and report the
findings."

## What the coordinator runs

The audit is workflow `wf_6d65e24f-8bf`. It reads, and never changes:
- a fresh export of main `d3ffe93`;
- the extracted final ZIP;
- the live URL, with GET requests only to `/`, `/health` and static files. It sends
  no chat turn and makes no paid call.

It has eight lenses: the six rubric areas, the deliverables, and a grader's view. Each
lens maps its REQUIREMENTS rows to evidence. Every gap gets two verifiers, and a
completeness critic runs last.

These items are owner-decided, so the audit does not report them as gaps:
- the RAGAS build;
- suite B's B05 failure;
- the drafting of PROCESS_LOG;
- T-PKG-04 recorded as computed;
- the checks shortened under the owner's speed instruction;
- the known limitations.

## Why this record is outside the repository

The coordinator does not commit. The work unit that commits the audit report commits
this record unchanged with it.
