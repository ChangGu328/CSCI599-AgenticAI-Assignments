# The Owner Allows Cloud Deployment and Automated Video Recording

- Captured at (UTC): 2026-12-10T01:57:00Z
- Source: the owner, in this M12 session, directly.
- Capture mode: sanitized English translation of a short Chinese message; no
  path outside the repository is recorded.
- Milestone: M12 (deliverables, final audit, archive and submission); checks
  T-GATE-86, T-VID-01 to T-VID-16, T-DEP-12, T-MEM-15, T-FEAT-03.
- Authority: the owner's own words in the M12 session.
- Working branch: `a4/m12-early-start`.

## Translated request

"You are allowed to deploy to the cloud, and you are allowed to automate the
recording of the video for me directly."

## Agent interpretation

- This lifts the brief's limits on cloud operations for M12: the agent may
  run the deployed release candidate's jobs, reload the demo world on the
  deployed database, and drive the deployed services, including the live
  model calls that the demo makes, within the cost ceilings already recorded.
- The build stays frozen (T-GATE-56, ADR 0212): no new image, no change under
  `src/`, `db/` or `deploy/`. "Deploy" is read as operating the frozen
  release candidate's deployment, not as shipping new code.
- The video is recorded by automation on the frozen build: the headless demo
  driver plays the storyboard on the deployed services, the narration is the
  text-to-speech audio of ADR 0173, and the agent assembles the MP4.
  T-GATE-86 names the owner as the recorder; the owner delegates the
  recording here, and the hand-over says so. The owner still reviews the
  final MP4 before upload (T-GATE-89 and T-SUB-01 stay the owner's).
- Each outward step still keeps its cost and undo stated in the records; the
  merge into `main` still waits for the owner's word.
