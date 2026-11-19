# Owner Instruction: Draft the Process Log, Finalize the README and Docs

- Captured at (UTC): 2026-11-19T00:05:32Z (clock). The message arrived a few
  minutes earlier, after the agent reported at 2026-11-18T23:58Z (15:58 PST)
  that the blurred video had not been exported yet.
- Source: project owner, chat message in the session that holds the M10
  branch. The owner sent the same text twice; the first copy was interrupted.
- Capture mode: faithful English translation from Chinese.
- Relevant milestone: M10. Requirement IDs: INT-01, INT-11 to INT-21
  (Process Log), DOC-01 and DOC-03 to DOC-17 (README), SKILL rows for the
  published skill, SUB rows for the release.

## Request (translation)

"Draft a concise PROCESS_LOG.md for me directly, and at the same time finish
the final writing and wrap-up of the project's other documents. The README
may name the skill repository's real address. The current README still
contains much development-process status content; revise it directly into a
final version that can be submitted as is and meets the README
requirements."

## Agent interpretation (not the owner's words)

1. The owner asks the agent to draft `PROCESS_LOG.md`. Until now the
   assignment instructions made the Process Log prose an owner-only action
   (assignment `AGENTS.md`, "Academic integrity" and "Owner-only actions").
   This message changes that for
   this file: the agent drafts it from recorded facts only (prompt records,
   decision records, the attribution manifest, `planning/process-log-facts.md`
   and stored evidence), in the first person, invents no experience or
   learning, and states that the draft was prepared by the agent. The owner
   reviews it before the upload. The handout asks the Process Log to be
   written in the student's own voice (INT-20); that grading risk is stated
   in ADR 0103.
2. The README may give the real address of the public skill repository,
   which contains the owner's GitHub login. This answers the open owner
   question recorded in `planning/process-log-facts.md` and the owner sheet.
3. "Final version" means: no milestone status, pending owner steps, plans or
   process notes in the README; it states what the submitted system is and
   does, how to set it up, deploy it and verify it, and its disclosed limits.
   Sections that tests compare with the code stay identical in substance.
4. "Wrap-up" covers the other submission documents and the release: final
   checks, the pull request of M10, its merge, and the release ZIP with its
   checksum. The owner's earlier general pre-approval of operations covers
   the push, the pull-request update and the merge after CI passes.
