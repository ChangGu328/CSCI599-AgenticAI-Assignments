# Owner Instruction: Accept ADR 0061, Pre-Approve the M6 Steps, Minimal Verification

- Captured at (UTC): 2026-11-15T05:13:20Z
- Message times: the first message arrived shortly before 2026-11-15T05:11:00Z
  (the first clock reading of this work unit); the second arrived while the
  agent was working, between the clock readings 2026-11-15T05:11:00Z and
  2026-11-15T05:12:21Z.
- Source: project owner, the session that holds the M6 branch.
- Capture mode: faithful English translation from Chinese, made by the agent.
- Relevant milestones: M6.
- Authority: owner instruction and decision. Accepts the proposals of ADR 0061;
  the decision record is ADR 0062.
- Working branch: `a3/m6-proactive`.

## Translated messages

1. "I pre-approve your actions. I decide to allow your recommendations to be
   adopted directly. ADR 0061 is approved outright. M6 needs to be accepted as
   soon as possible; skip unnecessary checks and re-reviews, and do only the
   most necessary simple verification."
2. "Give the time needed now. I need M6 passed as soon as possible; approve
   everything; deliver as soon as possible."

## Agent interpretation

- ADR 0061 points 1 to 12 are accepted as proposed (each proposal, not its
  alternative). ADR 0062 records this.
- Pre-approved for M6 in this conversation, each step as the agent recommended:
  committing on `a3/m6-proactive`; pushing that branch only; opening a pull
  request; marking M6 complete after CI passes on the pull-request head (the
  M4 and M5 precedent); merging that pull request with a merge commit after CI
  passes on its exact final head (ADR 0014). No push to main.
- Process: the second review round that was running was stopped. Its four
  reviewers had reported nothing yet, and its one half-made edit (new verdicts
  in `scripts/m6_cron_check.py`) was replaced by the last complete version of
  that file. No further review round runs, and the planned extra verdicts are
  not built.
- Kept as the most necessary verification: the commands of T-DOC-03 (ruff,
  format, mypy, pytest and unittest under the project interpreter), the
  `workflow.py` status and check, the Gitleaks scans before the push, CI on
  the pull-request head, one run of the existing real-Hermes check on the
  final tree (the job registration changed after its last run), and a direct
  read of the tool lists that Hermes stored for the jobs. These are conditions
  of a merge or a mark in AGENTS.md, or the only test of a change on Hermes.
- Not read as approval, because M6 does not need them: live calls to Google or
  Telegram, cloud resources, changes to the owner's Hermes home, planting the
  seeds in the test accounts (M8).
