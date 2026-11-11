# Start M3 While M2 Runs in Another Session

- Captured at (UTC): 2026-11-11T13:11:05Z
- Source: project owner, current conversation user request.
- Capture mode: faithful English translation from Chinese, made by the
  coordinating agent.
- Relevant milestone: M3.
- Authority: explicit user instruction.
- Working branch: `a3/m3-skills` at `f2ccec6` (own worktree, built on the
  unmerged M1 branch).

## Translated request

"M2 has already been started in another session; you can start working on M3
first."

## Agent interpretation

- Explicit: start M3 (skills and the public skill) now, in parallel with M2.
- The M2 session works in the main checkout on `a3/m2-routing-proxy`. To avoid
  collisions, M3 uses its own worktree and branch, the package directory
  `a3_assistant/`, the directory `skills/`, test files `tests/test_skill_*.py`,
  and ADR numbers 0030 to 0039. M2 keeps `a3_router/` and ADR numbers 0021 to
  0029.
- Not authorized: publishing the public skill repository (needs the owner's
  explicit approval at that moment, ADR 0008), cloud actions, spend, pushes,
  pull requests, merges.
- Live checks of calendar and email need the dedicated test Google account,
  which the owner has not created yet; M3 builds and tests against fakes first.
