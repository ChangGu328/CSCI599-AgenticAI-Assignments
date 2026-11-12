# M5 Session Brief from the Coordinating Session

- Captured at (UTC): 2026-11-12T04:02:32Z
- Source: the coordinating agent session, acting on the owner instruction
  recorded in
  `planning/prompts/2026-11-12T020500Z-push-merge-continue-m1-m3-fork-m4-m5.md`.
  The brief was not typed by the owner.
- Capture mode: condensed English record of an English brief.
- Relevant milestone: M5. Checks: T-DOC-03, T-SEC-14, T-MEM-02, T-MEM-03,
  T-MEM-04, T-MEM-05, T-MEM-07.
- Authority: delegated task under the owner's instruction to start M5 in a
  forked session with its own worktree.
- Working branch: `a3/m5-memory`, cut from `a3/m1-live-checks` at 7f5bbe0.
  `planning/MILESTONES.md` names the branch `a3/m5-memory-persistence`; the
  brief gave the shorter name and it is used as given.

## Brief (condensed)

- Implement M5: state sync with snapshot, restore, kill-and-restore and
  concurrent-write tests; 0 duplicate deliveries in 10 kill-and-restore
  trials; synthetic persona and memory files.
- Decision records use numbers 0050 to 0059 only. The M4 session uses 0040 to
  0049 and owns the send-approval, attack-suite and security code of the
  `a3_assistant` plugin.
- Keep edits to shared planning documents small; prefer new files; report
  every shared file touched.
- Offline work with fakes and throwaway Hermes homes only. No live Google,
  Telegram or cloud call, no cloud resource, no change to the owner's Hermes
  home or Ollama settings.
- No push, pull request or merge. M5 is not marked complete, because M2 is
  not marked complete.
- Take into account the M1 finding that a Hermes cron slot is skipped when
  the previous run of the same job crosses the next minute boundary, and that
  every cron run creates a session row and an output file.

## Agent interpretation

- The deployed parts of T-MEM-05 and T-MEM-07 belong to M8 and are not run
  here. This work unit covers the offline parts only and says so in its
  evidence.
- The base branch is not yet merged to main. If main receives it by a merge
  commit, this branch stays compatible.
