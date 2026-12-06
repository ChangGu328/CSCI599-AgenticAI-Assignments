# The Owner Chooses the Demo World Regeneration and Approves the Demo Runs

- Captured at (UTC): 2026-12-06T07:21:35Z
- Source: project owner, three button answers in this M10 session to questions
  the agent asked.
- Capture mode: faithful English record of the questions and the options
  chosen.
- Capture note: the answers arrived shortly before this clock reading.
- Milestone: M10 (the demo driver and storyboard runs, checks T-GATE-81,
  T-GATE-82 and T-GATE-83).
- Authority: explicit owner decisions. The reading below is the agent's
  interpretation.
- Working branch: `a4/m10-release-candidate`.

## Context given with the questions

Beat 10 of the demo (the memory recall of long-term memory, a firm claimed
feature of ADR 0004) cannot pass on the committed demo world: case 3 (demo-3)
belongs to vendor V003, and the fact case 1 learns belongs to V001. A helper
found a generator input that works: case 3 of evals/constraints/demo.json as
V001 with invoice date 2026-01-05 and a case offset of 15 days. Regenerated, 22
demo files change; demo-1 and demo-2 stay byte-identical, and the committed
world regenerates byte-identically. The M9 seal record pins the demo manifest
digest, so the sealed set's collision check (rule D2) must be run again by a
session that may read sealed data. The paid demo checks were estimated from a
helper's call counts at about 0.35 USD in model calls in total.

## Translated request

1. "How should beat 10 be fixed?" Chosen: "Regenerate demo world
   (Recommended)". The other options offered were "Re-scope beat 10" and
   "Leave the gap".
2. "May I run the paid demo checks on the RC: T-GATE-82 (20 full storyboard
   runs) and T-GATE-83 (3 timed runs), about 0.35 USD in total, inside the
   5 USD cap?" Chosen: "Approve both (Recommended)". The other option was "Not
   yet".
3. "May I also run T-GATE-81 locally (two demo resets, a seed regeneration and
   one driver pass on Docker Compose with the model double, under a private
   csci599-a4-m10-demo project)?" Chosen: "Approve (Recommended)". The other
   option was "Not now".

## Agent interpretation

- The demo world is regenerated through `world_release.py generate` with the
  changed case 3 input, a seed file and an ADR, never by hand. The dev and
  sealed worlds are not touched, `world_release.py seal` is never run, and the
  M10 session never reads sealed data. The M11 session is asked to re-run the
  D2 collision check against the sealed set for the new demo identifiers and
  to say whether the seal record's pinned demo digest needs a recorded update.
  The regenerated world is not kept on the release candidate until that check
  passes.
- T-GATE-82 and T-GATE-83 run on the deployed release candidate with the pinned
  model after the beat fixes land. Spend is projected before each batch, and
  the agent stops and asks if the projection would pass the 5 USD cap on all
  model spend.
- T-GATE-81 runs on local Docker under the private project
  csci599-a4-m10-demo with the model double, under the same Docker rules as the
  other M10 runs: a read-only pre-flight, private ports, no prune, and no other
  project touched.
