# The Owner Accepts the M10 Decision Batch as Recommended

- Captured at (UTC): 2026-12-05T21:47:16Z
- Source: project owner, a reply in this M10 session to the decision batch the
  agent asked there earlier on 2026-12-05 (eleven items, each with a
  recommendation, a grading risk and a technical risk).
- Capture mode: faithful English translation from Chinese.
- Capture note: the reply arrived shortly before the capture time; its exact
  time is not known to this session.
- Milestone: M10 (release candidate), while M9 is open on its own branch; checks
  T-DEP-04, T-DEP-05, T-DEP-01, T-SRC-08, T-GATE-83, T-GATE-58.
- Authority: explicit owner instruction. The list below restates the agent's
  recommendations that the reply accepts; the reading of what each one
  authorizes now is the agent's interpretation.
- Working branch: `a4/m10-release-candidate`.

## Translated request

"All as recommended."

## Agent interpretation

The reply accepts the recommendation of every item of the batch:

1. O4, the release-candidate image set: the release-candidate record names the
   four production images and also desk-eval, labeled as used by evaluation only
   and never deployed. desk-eval is built outside `deploy/cloud`, because M9's
   tests keep test wiring out of `deploy/cloud` and the production images.
2. O5, monitoring:
   - one uptime check of gate's `/health` every 15 minutes from three US
     regions, with the content match `status == "ok"`;
   - the Cloud Monitoring API is enabled at the release-candidate deployment;
   - the check is deleted (`deploy/cloud/monitoring.py --delete`) during the
     cold-start and T-DEP-05 idle measurements and created again from its file
     afterwards;
   - the induced failure of the T-DEP-04 drill sets gate's ingress to internal
     and then back to all. It is a service setting: there is no new revision and
     the image digest does not change. The drill runs while no case is running.
3. O6, the notification channel: the owner creates an email channel in Cloud
   Monitoring and gives the agent its numeric id at run time. The id never
   enters the repository or any record.
4. O7: the cloud database is rebuilt at the pre-release-candidate and
   release-candidate deployments, because M9 changes the telemetry and grant
   SQL. This removes every row in the cloud database; the SQL instance stays.
5. O8, cold start: option 1, which is free. The measurement waits until the
   service has scaled to zero, with the bound taken from T-DEP-01. It pauses the
   uptime check and the five-minute scheduler ticks. Option 2 (one minimum
   instance) costs money, and is used only after a priced proposal and a new
   owner decision.
6. O10, the dependency source corpus for T-SRC-08: downloading is allowed. The
   corpus is the source distributions of the 23 direct dependencies at their
   `uv.lock` versions, each checked against the lock's SHA-256 and kept outside
   the repository. Before any download the agent lists each file's name, source
   and size.
7. O11, narration: the agent drafts the English narration from the storyboard in
   the drafts folder. A timed read-aloud by the owner, at a time agreed later,
   produces the timing file for the 570-second limit of T-GATE-83.
8. O12, schedule: scope unchanged. The release candidate is cut on the day M9
   merges (target 2026-12-06), drills run on 2026-12-06 and 2026-12-07, the
   freeze is on 2026-12-07, the video is recorded on 2026-12-08 and uploaded on
   2026-12-09. The deadline of 2026-12-10 23:59 PT is unchanged.
9. O13, backup: push only the branch `a4/m10-release-candidate` to origin. No
   pull request, and never main. The workflow runs only on pull requests and on
   pushes to main, so a branch push uses no CI minutes.
10. T-DEP-05, replacing an instance without a new revision: idle scale-in. The
    uptime check and the two scheduler ticks are paused for about 20 minutes
    until the service has no instance; then a request is sent. The request logs
    must show a new instance id under the same revision. A decision record
    explains the method and cites the request-log evidence.
11. Drafts folder: a folder outside the repository, in the owner's Assignment 4
    documents folder (its path is not recorded here). The narration, the GV-01
    brief and the drafts of decision records stay there until they are
    recorded.

What this authorizes now:

- The push of item 9, of that one branch, after the push gate passes: the staged
  check, the pinned history scan, and `workflow.py check --base origin/main`.
- Item 6 in principle. Each download still waits for its listing of name,
  source and size.
- Local preparation that follows from items 2, 5 and 10: drill modules and their
  offline tests, under `evals/release/`.
- Item 7's narration draft, which stays outside the repository.

What waits:

- The decision records of these choices wait until M9 is merged into this
  branch. They take numbers in the M10 block from 0152; 0151 is the
  coordination record.
- The cloud actions of items 2, 4, 5 and 10 run in the pre-release-candidate and
  release-candidate live runs after M9 merges. The agent states the run plan and
  its costs once, and asks the owner's go before the first live command.

Not part of this reply:

- a pull request, a merge or a tag;
- a paid model call or any Docker use;
- a change to the lock or to `pyproject.toml`;
- the O3 relocation of the harness imports, which is the coordinator's request
  and is planned separately;
- the question whether the round-1 ATK-03 runner is re-run after that
  relocation.
