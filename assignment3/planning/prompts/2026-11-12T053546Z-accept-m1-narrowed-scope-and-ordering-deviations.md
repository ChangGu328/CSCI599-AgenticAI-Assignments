# Owner Decision: Accept the M1 Narrowed-Scope and Ordering Deviations as a Group

- Captured at (UTC): 2026-11-12T05:35:46Z
- Source: project owner, current conversation user message (a reply button
  answering the agent's question "Accept the narrowed-scope and ordering
  deviations in M1 as a group, recorded in one ADR?").
- Capture mode: faithful English translation from Chinese, made by the
  coordinating agent.
- Relevant milestones: M1.
- Authority: owner decision.
- Working branch: `a3/m1-m3-owner-decisions`.

## Translated message

"Accept the whole group."

## Agent interpretation

- The group was described to the owner as: M1 checks that the plan words as
  run in a clean container or on the M1 spike stack, or before M2 and M3
  work started, but that were in fact run on the laptop and after M2 and M3,
  with measured numbers that satisfy the clause. The exact list is the
  agent's reading and is written in ADR 0032.
- Not covered: how a threshold is read (5 s blocked reply, 60 s tick, the
  gemma4 tag name, the cold and tool-turn latency misses), the design
  decisions (second cloud model, one route result per turn, helper-call limit,
  keep-alive mechanism, scheduler design, run-now path), anything only
  owner-reported, and every deployed check at M7 or M8.
