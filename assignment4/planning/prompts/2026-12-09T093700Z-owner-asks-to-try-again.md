# The Owner Asks to Try Again

- Captured at (UTC): 2026-12-09T09:37:00Z
- Source: project owner, a typed chat message in the M11 session, received
  shortly before this capture. It came after the campaign host had slept a
  second time: the M12 early-start session had stopped on a network error,
  and the deployed FULL-T pass 2 invocation had exited on a DNS error.
- Capture mode: verbatim; the owner wrote it in English.
- Milestone: M11 (sealed evaluation, attack round 2 and freeze).
- Authority: an explicit owner instruction; the reading below is the agent's
  interpretation.
- Working branch: `a4/m11-sealed-evaluation`.

## Translated request

"Try again"

## Agent interpretation

- The M12 early-start session is asked to start its task again.
- The interrupted deployed invocation is queued again through the owner
  queue, with the runner's documented restart, and the overnight automation
  (feeder, round 2 step) is restarted.
- How rows run during the host's sleeps are treated is a separate decision,
  ADR 0185, recorded before any further handling of those rows.
