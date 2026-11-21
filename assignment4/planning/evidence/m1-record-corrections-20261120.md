# Corrections to Earlier M1 Records

- Recorded at (UTC): 2026-11-20T22:43:36Z
- Written at the start of M1, before the first M1 records are committed.

The records named below are immutable. This file states what each of them got
wrong and where the correction lives. Nothing here changes a decision.

1. Ledger event `20261120T223447569341Z-prompt-ba166afa27`, which pins the
   prompt record
   `planning/prompts/2026-11-20T223446Z-owner-approves-m1-spike-resources-new-project.md`.
   Its Git metadata gives the branch `main` and the revision `02051e5`, but the
   record belongs to the M1 branch `a4/m1-risk-spikes`.
   - Cause: the working copy that M1 used is also the folder open in the
     owner's IDE. The IDE's Git integration switched that working copy from
     `a4/m1-risk-spikes` to `main` at 22:31:52Z, back at 22:32:06Z, and to
     `main` again at 22:32:18Z. The IDE's log lists the three checkout commands
     at those times, and the Git reflog matches them. The agent recorded the
     event at 22:34:47Z without reading the branch again, noticed the switch
     afterwards, and switched the working copy back to `a4/m1-risk-spikes` at
     22:36:13Z. The uncommitted files carried over unchanged both ways.
   - Not the cause: no agent ran a branch command. The transcripts of the agent
     session and of its workflow agents show no checkout or switch between
     22:25Z and 22:36Z except the agent's own switch back.
   - Effect: nothing was committed or staged on `main`, and no push ran. The
     event and its prompt record are committed on `a4/m1-risk-spikes`. The
     event keeps its metadata, which is true to the state of the working copy
     when it was recorded; this entry is the correction.
   - Mitigation: M1 moves to a working copy of its own, a Git worktree on
     `a4/m1-risk-spikes` outside the folder open in the IDE, before more M1
     work starts. The folder open in the IDE goes back to `main`, where the IDE
     had put it. The agent reads the branch in the same command as every
     ledger record and every commit.
