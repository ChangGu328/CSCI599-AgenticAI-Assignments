# Session Brief: Build M4 in Its Own Worktree

- Captured at (UTC): 2026-11-12T04:02:38Z
- Source: the coordinating agent session, which started this session at the
  owner's request. The owner's own instruction is in
  `2026-11-12T020500Z-push-merge-continue-m1-m3-fork-m4-m5.md`. This brief was
  not typed by the owner.
- Capture mode: condensed English record of an English brief, made by the M4
  agent.
- Relevant milestones: M4 (checks T-DOC-03, T-SEC-17, T-SEC-02, T-SEC-03,
  T-SEC-04, T-SEC-07, T-SEC-08, T-SEC-05, T-SEC-06, T-SEC-01).
- Authority: delegation by the coordinating session under the owner's
  instruction to fork M4 work.
- Working branch: `a3/m4-security`, cut from `a3/m1-live-checks` at 7f5bbe0.

## Brief as received (condensed)

- Build milestone M4 "Security and attack suite" as the planning documents
  define it, in a separate git worktree, with tests.
- Use decision numbers 0040 to 0049 only. The M5 session uses 0050 to 0059
  and owns memory, persona, snapshot and persistence files.
- Keep edits to shared planning documents small and report each one.
- Offline work with fakes only: no live Google, Telegram or cloud call, no
  cloud resource, no change to the owner's Hermes home or Ollama settings.
- No push, pull request or merge. Do not mark M4 complete.
- Record how M4 depends on two open router findings (the availability probe
  flaps during a cold model load; cron traffic carries the same session
  prefix as the command line). Router fixes belong to a separate branch
  unless an M4 check cannot pass without them; in that case report back.

## Agent interpretation

- The branch is cut from a working branch, not from origin/main, because the
  coordinating session's unmerged records are needed here. This differs from
  the branch rule in AGENTS.md and is recorded as instructed by the
  coordinating session.
- The deployed parts of T-SEC-07, T-SEC-08, T-SEC-05 and T-SEC-06 belong to
  M7 and M8 and are not run here. Only their offline parts can pass in M4.
