# Decision: Wait for M2 to Merge Before Pushing M3

- Captured at (UTC): 2026-11-11T22:26:46Z
- Source: project owner, current conversation user request.
- Capture mode: faithful English translation from Chinese, made by the
  coordinating agent.
- Relevant milestone: M3.
- Authority: explicit user instruction.
- Working branch: `a3/m3-skills` at `03791f7`.

## Translated request

"Wait for M2 to merge first."

This answered the coordinator's question whether to push the M3 branch and open
its pull request now. The coordinator had explained that M2 and M3 both edit the
mypy file list in `pyproject.toml`, so whichever merges second must merge main
again and keep both entries.

## Agent interpretation

- Explicit: do not push `a3/m3-skills` or open its pull request until pull
  request 46 (M2) is merged.
- After that merge: merge main into `a3/m3-skills`, keep both entries in the
  mypy file list, regenerate the status view, rerun the checks, and then ask
  the owner before pushing.
- Not authorized: merging pull request 46; that belongs to the M2 session and
  the owner.
