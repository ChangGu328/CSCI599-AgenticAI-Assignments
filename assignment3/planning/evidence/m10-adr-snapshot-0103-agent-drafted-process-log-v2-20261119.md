# ADR 0103: Agent-Drafted Process Log, Skill Address in the README, Final README

- Captured at (UTC): 2026-11-19T00:08:00Z (clock reading before writing).
- Status: accepted. Items 1 to 3 are the owner's explicit instruction
  (`planning/prompts/2026-11-19T000532Z-owner-asks-agent-to-draft-process-log-and-finalize-docs.md`);
  items 4 and 5 are agent proposals adopted under the owner's earlier general
  pre-approval of operations.
- Relevant milestone: M10.
- Source: the prompt record above.
- Decision ID: ADR-0103.

## Context

- The assignment instructions made the Process Log prose an owner-only action
  and asked agents to supply facts only (`AGENTS.md`, "Academic integrity" and
  "Owner-only actions"). The handout asks for a Process Log in the student's
  own voice (INT-20) that documents actual AI-assisted development (INT-01).
- The README named the public skill repository as `<owner>/deadline-radar`
  because the real address contains the owner's GitHub login, and the
  repository rule allows no account names. Graders need the real address to
  check the published-skill credit (SKILL-01, SKILL-02).
- The README had grown with the milestones and still held status lines,
  pending owner steps and process notes.

## Decision

1. The agent drafts `PROCESS_LOG.md` from recorded facts only: the prompt and
   decision records, the attribution manifest,
   `planning/process-log-facts.md` and stored evidence. It is written in the
   first person for the owner, invents no experience, learning or opinion,
   and says that the agent drafted it and the owner reviewed it. The owner
   reviews and may edit it before the upload. This replaces, for this file,
   the owner-only rule of the assignment `AGENTS.md`.
2. The README gives the real address of the public skill repository. This is
   a narrow exception to the no-account-names rule: one address, in
   `README.md` only. The synthetic-data scan accepts exactly that address.
3. The README becomes the final submission README: what the system is, how to
   set it up, deploy it and verify it, its evidence and its disclosed limits.
   Milestone status, pending owner steps and plans are removed. The blocks
   that tests compare with the code keep their substance.
4. Wrap-up: the final commits go to the M10 pull request; it is merged after
   the Assignment 3 workflow passes on the exact head; the release ZIP is
   built from the merge commit, verified, and its SHA-256 given to the owner.
5. The demo video is a separate MP4 upload in the same Brightspace
   submission, as the video instructions and the local-Gemma handout
   describe; no copy goes into the ZIP. This settles conflict C8
   (ADR 0027).

## Alternatives

- Owner writes the Process Log alone (the earlier rule). Rejected by the
  owner in the prompt above.
- An agent-drafted Process Log without saying so. Rejected: it would present
  machine-written text as the owner's own, which the integrity rules forbid.
- Keep `<owner>/deadline-radar` in the README. Rejected by the owner; graders
  could not open the repository from the README.

## Consequences

- Grading risk: a grader may read an agent-drafted Process Log as not "in
  your own voice" (INT-20). Mitigation: the draft states how it was made, the
  owner reviews and edits it, and every statement in it traces to a record.
- Grading risk: a rewrite can drop a statement that a grader or a test needs.
  Mitigation: the required-statements table stays, the compared blocks stay,
  and the full offline suite runs before the push.
- Privacy: the README and the ZIP contain the owner's GitHub login, which is
  already public as the skill repository's owner.
- Grading risk: the description lists the video as item 7 of the ZIP; the
  later video instructions ask for the renamed MP4 as its own upload. A
  grader who looks for it in the ZIP finds the README pointer to the upload.
- Technical risk: each push costs a CI run of about 20 to 45 minutes before
  the merge; the remaining time before the grace deadline is about 8 hours.
