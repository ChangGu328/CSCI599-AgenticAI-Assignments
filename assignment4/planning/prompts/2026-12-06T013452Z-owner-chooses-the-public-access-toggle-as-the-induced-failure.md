# The Owner Chooses the Public-Access Toggle as the Induced Failure

- Captured at (UTC): 2026-12-06T01:34:52Z
- Source: project owner, a reply in this M10 session to a question the agent
  asked there.
- Capture mode: faithful English translation from Chinese.
- Capture note: the reply arrived shortly before the capture time; its exact
  time is not known to this session.
- Milestone: M10 (release candidate); check T-DEP-04.
- Authority: explicit owner instruction. It replaces item 2's induced failure of
  the owner's earlier reply recorded in
  `2026-12-05T214716Z-owner-accepts-the-m10-decision-batch-as-recommended.md`.
  The reading below is the agent's interpretation.
- Working branch: `a4/m10-release-candidate`.

## Context given with the question

The induced failure first chosen for the T-DEP-04 drill set gate's ingress to
internal and then back to all. The Cloud Run ingress documentation lists
"Synthetic monitors (including uptime checks)" among the Google Cloud products
that internal ingress still admits when they are in the same project and use
the default run.app URL, which is how the deployment's uptime check reaches
gate. So that change would not fail the check and no incident would open.

The agent offered two replacements:

- "Remove public access" (recommended): remove the allUsers binding of
  `roles/run.invoker` from gate for the drill, then add it back. Requests
  without authentication, including the uptime check's, are refused by Cloud
  Run. It is a setting of the service, not of a revision, and the drill checks
  that no new revision appears. During the drill all of gate's public pages
  refuse, and desk's calls to gate and the scheduler ticks may fail, so it runs
  while no case is running. Adding the binding back is tried up to three times;
  if all three fail, the manual command is printed, and until it is run gate
  stays closed to the public.
- "Stop the database": stop the Cloud SQL instance and start it again, so that
  /health reports a failure. Closer to a real outage, but all three services
  are affected, recovery takes minutes, and an instance restart has its own
  risk.

## Translated request

"Remove public access."

## Agent interpretation

- The T-DEP-04 drill induces the failure by removing the allUsers binding of
  `roles/run.invoker` from gate and restores it by adding the binding back. The
  restore runs in a `finally` on every path.
- The drill reads gate's IAM policy before, during and after. It records only
  whether gate is public, never a member list. It also reads gate's latest ready
  revision and image before and after.
- The ingress method is dropped. The drill's decision record (after the M9
  merge, M10 block) states why, citing the ingress documentation.
- The live run itself is still the owner's to start, after the M9 merge, at a
  time with no case running.
