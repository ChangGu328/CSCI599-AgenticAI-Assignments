# Corrections to Earlier M1 Records, Second Note

- Recorded at (UTC): 2026-11-21T01:50:49Z
- Written after the independent pre-merge review of pull request 70, before
  its merge.

The records named below are immutable. This file states what each of them got
wrong or left out, and where the correction lives. Nothing here changes a
decision.

1. The first correction note, `planning/evidence/m1-record-corrections-20261120.md`
   (event `20261120T224351023785Z-note-f08439d47e`).
   - Its header line "Written at the start of M1, before the first M1 records
     are committed" is wrong. The first M1 records, the owner's start of M1 and
     the milestone event, were committed in `846a662` at 22:14:04Z, before the
     note was written at 22:43:36Z. The records that the note corrects were
     committed with it in `6169ef0`.
   - It left out a second effect of the branch switch. Event
     `20261120T223447569341Z-prompt-ba166afa27` names two predecessors:
     `20261120T135557298805Z-milestone-f51ea1249e`, the ledger tip of the tree
     of `main` (`02051e5`) on which the working copy then stood, and
     `20261120T221831339447Z-decision-40c7e429b3`, the uncommitted decision
     event that the switch carried over. It is the only event with two
     predecessors. The ledger stays intact, because the first is an ancestor
     of the second, and the check passes.
   - Its statement that no agent ran a branch command rests on a search of
     every session transcript on this machine that changed after 22:00Z, the
     parallel M2 session and its workflow agents included, not only the M1
     session's.
   - Its mitigation calls the new worktree "outside the folder open in the
     IDE". The worktree lies under the repository's root folder, at
     `.claude/worktrees/a4-m1-risk-spikes`, inside the folder that the IDE
     opened. The IDE's three checkouts acted on the root's working copy;
     whether the IDE registers the nested worktree as a Git root of its own was
     not checked. What protects the M1 branch: Git refuses to check it out in
     another working copy while the worktree holds it, and the agent reads the
     branch in the same command as every record and commit.
2. Events that name revisions of a branch that was never pushed: event
   `20261120T210821394257Z-prompt-f8db066a73` names `67dca3b`, and event
   `20261120T210907278503Z-note-1ff2e0c325` names `a8c1301`, both commits of
   the local branch `a4/post-m0-records`. Their content reached the M1 branch
   by cherry-pick, with identical patch ids: `67dca3b` as `171bba4`, `a8c1301`
   as `3e85d0d`, and `ae1d8a7` as `5678b03`.
3. Event `20261120T210259897749Z-note-62a7c95088` summarizes the merges of pull
   requests 67 and 68 as "each after its checks". Pull request 67 merged
   although the Assignment 1 workflow failed on it, as the owner's exception
   under ADR 0022; its pinned evidence,
   `planning/evidence/m0-merge-outcomes-20261120.json`, says so.
4. Package counts. Event `20261121T004203612517Z-change-f076757f7e` says that
   the lock holds 87 packages; that count includes the project's own virtual
   entry, and 86 are third-party packages, the number that the license review
   checks. The review's counts of direct dependencies (15 packages in 16 group
   entries) predate the declaration of httpx2 in the `spike` group. At the head
   of pull request 70 the groups hold 16 distinct direct packages in 17
   entries; the check of httpx2 in three places is in the review's coordinator
   section.
5. ADR 0032 (decision 6) and the comment in `pyproject.toml` say that ADR 0016
   keeps the spikes out of the submission archive. ADR 0016 does not name the
   spikes. Its item 3 leaves out only `AGENTS.md`, `planning/` and
   `scripts/workflow.py` with its tests, and check T-SRC-01 compares the
   archive's manifest with the release commit's files under `assignment4/`
   minus those paths, so a tracked `spikes/` directory would ship. How
   `spikes/` stays out of the archive (removed before the freeze, or added to
   ADR 0016 item 3 and to T-SRC-01 by a new decision) is decided when the spike
   code is first committed. The comment in `pyproject.toml` is corrected in the
   same change as this note.
6. ADR 0032 (consequences) says: "With the window in place, the workflow's uvx
   runs of ruff and mypy still resolve". That is true, but the window does not
   reach those runs: uvx does not read the project's `[tool.uv]` table. With an
   empty cache, uvx resolves mypy 2.4.1 with librt 0.17.0, uploaded on
   2026-11-19 inside the window, where the lock's `dev` group holds librt
   0.16.0; ruff and mypy themselves are the pinned versions. The root change of
   ADR 0031 item 3 runs them from the locked environment. `AGENTS.md` now says
   so.
7. ADR 0033 (context): its account of LangGraph 1.2.21 holds for a plain resume
   value sent at the thread's latest checkpoint. A resume given as a map keyed
   by interrupt ids stores no resume write, and a resume addressed to an
   earlier checkpoint forks the thread and saves a checkpoint (`pregel/_loop.py`
   of the installed version). The A-2 result file records which form the
   redelivery used and the checkpoint it addressed.
8. The license review `planning/evidence/m1-dependency-licenses-20261121.json`
   quoted a copyright line with a link to a third-party author's personal web
   page, which ADR 0029 does not allow. Withdrawal event
   `20261121T015011686494Z-withdrawal-c1eb630fc2` released its pin, the link
   was removed from that one line, and event
   `20261121T015025368878Z-note-b7fe9c08e0` pins the corrected file. The
   review's coordinator section names the digests of `pyproject.toml` and
   `uv.lock` at review time. Since then only a comment in `pyproject.toml` has
   changed (SHA-256 now `65449e10c770e27ba151deeb9771fd177205d2a96afaf9907f67763732a2a2a6`),
   and `uv.lock` is unchanged.
