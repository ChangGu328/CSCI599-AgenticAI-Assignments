# ADR 0152: The Owner's Release-Candidate Choices

- Captured at (UTC): 2026-12-06T05:13:47Z
- Status: accepted; the owner decided each item, the agent wrote the method.
- Milestone: M10 (checks T-DEP-01, T-DEP-04, T-DEP-05, T-GATE-82,
  T-GATE-83, T-SRC-08; the release-candidate record).
- Source: [the decision batch](../prompts/2026-12-05T214716Z-owner-accepts-the-m10-decision-batch-as-recommended.md);
  [the induced failure](../prompts/2026-12-06T013452Z-owner-chooses-the-public-access-toggle-as-the-induced-failure.md);
  [the corpus download](../prompts/2026-12-06T012856Z-owner-chooses-the-narrow-redaction-mirror-and-allows-the-corpus-download.md);
  [the upstream docs download](../prompts/2026-12-06T021731Z-owner-allows-the-upstream-docs-download-for-t-src-08.md);
  [ADR 0151](0151-coordination-of-m10-and-m11-around-m9.md).

## Context

The M10 session asked the owner one batch of questions on 2026-12-05 and three
follow-up questions on 2026-12-06. The owner answered each in that session.
Their records were kept as prompt records only, because a decision record
could not be written before M9 merged (ADR 0151 item 5). This record states
the choices and the methods that carry them out. The narrow redaction mirror
(O3) has its own record, ADR 0153.

## Decision

1. Image set (O4). The release-candidate record names the four production
   images (desk, gate, counterparty, migrate) and desk-eval, labeled as used
   by evaluation only and never deployed.
2. Monitoring (O5). One uptime check of gate's `/health` every 15 minutes from
   three regions, with the content match `status == "ok"`, and one alert
   policy on it, both defined in `deploy/monitoring/`. The Cloud Monitoring
   API is enabled at the release-candidate deployment. The check is deleted
   during the cold-start and T-DEP-05 idle measurements, because its requests
   keep gate warm, and is created again from its file afterwards.
3. Induced failure of the T-DEP-04 drill. The drill removes the allUsers
   binding of `roles/run.invoker` from gate and adds it back, in a `finally`,
   up to three attempts, printing the manual command if all fail. It replaces
   the first choice (gate's ingress set to internal and back), which could not
   work: the Cloud Run ingress documentation lists synthetic monitors,
   uptime checks included, among the same-project sources that internal
   ingress still admits on the run.app URL, so no incident would open. The
   binding is a service setting: the drill checks that gate's latest ready
   revision and image digest are unchanged. It records only whether gate is
   public, never a member list, and runs while no case is running
   (`evals/release/incident_drill.py`).
4. Notification channel (O6). The owner creates an email channel and passes
   its numeric id at run time. Neither the id, its resource name nor the
   address enters the repository or a record; the drill checks deploy/ for 0
   email addresses and phone numbers.
5. Database (O7). The cloud database is rebuilt at the pre-release-candidate
   and the release-candidate deployments, because M9 changed the telemetry and
   grant SQL. Every row goes; the SQL instance stays.
6. Cold start (O8). Option 1, free: the measurement waits until the service
   has scaled to zero, with the uptime check deleted and the two scheduler
   ticks paused. A minimum instance costs money and needs a priced proposal
   and a new owner decision.
7. Dependency corpus (O10 and its follow-up). The 23 locked distributions of
   the direct dependencies were downloaded, each checked against its uv.lock
   SHA-256 before it was written. The docs and example files of 15 of them,
   which their distributions do not ship, were downloaded from their upstream
   repositories at the commits their locked-version tags name: 298 files,
   each checked against its git blob hash. All stay outside the repository and
   are read as text only. The corpus manifest and the T-SRC-08 result are
   recorded with the release-candidate run.
8. Narration (O11). The agent drafts the narration outside the repository;
   the owner's timed read gives the timing file for T-GATE-83.
9. Schedule (O12). Scope is unchanged. Release candidate on the day M9 merges,
   drills the next two days, freeze, video, upload by 2026-12-09; the deadline
   of 2026-12-10 23:59 PT is fixed.
10. Backup (O13). Only `a4/m10-release-candidate` is pushed, with an explicit
    refspec, after the push gate. A branch push starts no workflow run.
11. T-DEP-05 method: idle scale-in. With the uptime check deleted and the
    ticks paused, the drill waits at least 15 minutes until the service has
    no instance, sends the probes, and requires a new instance id under the
    same revision in the request logs, equal probe results, the read-back on
    the new instances and the case completed with no repeated vendor message
    (`evals/release/scale_in_drill.py`).
12. Drafts stay in a folder outside the repository until they are recorded.

## Alternatives

- Induced failure by stopping the Cloud SQL instance: closer to an outage,
  but every service fails, recovery takes minutes and a restart has its own
  risk. Not chosen.
- A minimum instance for the cold start: costs money every hour. Not chosen.

## Consequences

- Grading risk: low. Each item has the owner's words in a prompt record and a
  drill that records its own evidence. T-DEP-04 asks for an incident opened on
  an induced failure; the IAM toggle produces a failure the uptime check
  sees, which the ingress toggle did not.
- Technical risk: medium. While gate is not public its pages refuse and
  desk's calls to gate may fail, so the drill runs between cases; a failed
  restore leaves gate closed until the printed command runs. The idle
  measurements need the uptime check deleted and recreated, and a forgotten
  recreation fails T-DEP-04 later; the drills print the restore step.
