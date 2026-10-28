# Owner Decision: Keep One Instance Warm Through Grading (Minimum Instances 1)

- Captured at (UTC): the question was asked at 2026-10-28T11:08:45.919Z and answered at
  2026-10-28T11:09:56.473Z, in the coordinating session.
- Source: the project owner, answering directly in the coordinating session.
- Capture mode: the owner selected an option written in English. This record repeats
  the question and the selected option.
- Relevant milestones: M8 and the grading window. The 2026-10-28T05:45:32Z settings
  record said this question is asked after acceptance.
- Basis: M8's cold-start samples (T-LIVE-06 and GT-01, one sample per entry path,
  commit a109bdf on `a2/m8-cloud-run`). Both ran on new instances:
  - page first: the page took 5.8 s, and the page's web example gave its first token
    at 46.4 s;
  - chat first: the first byte came at 10.3 s, and the first token at 27.4 s.

## Question

"M8's cold-start samples: on a new instance the first answer token came after 27 s
(chat) and 46 s (the page's web example); warm answers are much faster. Should the
service keep one instance warm through grading? M8 would set it in the redeploy that
restores the rate limit after the spoof probe."

## Selected option

"Keep 1 warm (Recommended)". The option said:
- graders' first requests skip the 27-46 s cold start, which is the main risk under
  "cold-start behavior causes visible failures";
- it costs about USD 1.90-2.70 per day, because CPU stays allocated. The monthly free
  tier covers roughly the first 2 days;
- the cost runs until the owner sets the minimum back to 0 after grading;
- the docs keep the min-0 cold figures, as the handout asks, and state the grading
  setting.

Not selected: "Stay at 0". That option said there would be no idle cost. A grader who
arrives after about 15 minutes of idle would wait about 10 s for the first byte and
27-46 s for the first token. No request fails (the timeout is 300 s), but it may read
as slow.

## Effect

- The redeploy that restores 120 turns per hour after the spoof probe also sets
  `MIN_INSTANCES=1`. `MAX_INSTANCES` stays at 3. Nothing else changes: the same image
  digest and the same settings as the 05:45:32Z record.
- M8 records the setting read back from Cloud Run, value-free, and states in the
  deployment docs:
  - the cold-start figures were measured at minimum 0, before this change;
  - the grading window runs at minimum 1.
- Turning it back to 0 after grading is the owner's step. M10's README and
  submission notes remind the owner, with the exact command.

## Why this record is outside the repository

The coordinator does not commit. M8 commits this record unchanged before it acts on
it.
