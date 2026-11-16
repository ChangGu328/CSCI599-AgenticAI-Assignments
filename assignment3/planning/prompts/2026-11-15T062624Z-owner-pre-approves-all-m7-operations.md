# Owner Instruction: Pre-Approve All M7 Operations, Adopt the Agent's Recommendations, Minimal Checks

- Captured at (UTC): 2026-11-15T06:26:24Z
- Message time: the message arrived while the agent was reading the planning
  files, before the first clock reading of this work unit
  (2026-11-15T06:25:56Z).
- Source: project owner, typed directly in the session that holds the M7
  branch. That session was started by the coordinating session with the M7
  task; the task text is not an owner message and is not recorded here.
- Capture mode: faithful English translation from Chinese, made by the agent.
- Relevant milestone: M7.
- Authority: owner instruction and decision. Decision records: ADRs 0070 to
  0079 (each M7 recommendation of the agent is recorded there as an agent
  proposal adopted under this message).
- Working branch: `a3/m7-deploy`, created from `origin/main` at
  `550e9494f4dbadf96f7368a586d494d30af53289`.

## Translated message

"I pre-approve all M7 operations, and I agree to adopt all of your
recommendations as decisions. In the M7 stage keep only the most necessary
checks and reviews, leave out repeated reviews and checks, and push the M7
acceptance forward at the fastest speed."

## Agent interpretation

- Pre-approved for M7 in this conversation, each step as the agent
  recommends it: commits on `a3/m7-deploy`; pushing that branch only; opening
  a pull request; marking M7 complete after CI passes on the pull-request
  head (the M4 to M6 precedent); merging that pull request with a merge
  commit after CI passes on its exact final head (ADR 0014). No push to main.
- Cloud and paid actions of M7 are pre-approved: the Assignment 3 resources
  named `csci599-a3...` with the label `app=csci599-a3` (Cloud Build runs,
  Artifact Registry images, the Cloud Run instance, the state bucket, Secret
  Manager secrets, identities and IAM bindings on those resources only), and
  bounded live calls that the M7 checks need. The cost rule's report (what is
  created or called, the expected cost, the budget used so far, how it is
  removed) is still given before the first cloud action; the go-ahead for
  the milestone is given in advance by this message.
- Not covered, rules unchanged: billing settings, billing accounts, quotas,
  plan upgrades and budget alerts (the owner sets them); the resources of
  other assignments; any change of remote main except a pull-request merge;
  the owner-only actions of `AGENTS.md` (creating accounts, entering account
  credentials, every OAuth sign-in including ChatGPT on the cloud instance,
  the video, the Process Log prose, the Brightspace upload). Where M7 needs
  one of them, the agent prepares it and asks once, in one batch.
- Recommendations adopted as decisions: every decision the agent recommends
  in M7 is recorded in an ADR with the grading risk and the technical risk,
  and marked as an agent proposal adopted under this message, not as a
  decision the owner stated in words.
- Process: the most necessary checks only. Each check runs once on the final
  tree and its result is stored unchanged, misses included: the T-DOC-03
  commands, `workflow.py status` and `check`, the Gitleaks scans before the
  push, CI on the pull-request head, and one run of each deployed M7 check.
  No second review round and no repeated rerun of a passed check. A clause
  that cannot pass in M7 is reported plainly and carried forward or
  re-decided in an ADR, as ADRs 0035 and 0054 did; a carried clause is not a
  passed clause.
