# ADR 0170: counterparty Loads Its Model SDKs at Start, and the Fourth Release Candidate

- Captured at (UTC): 2026-12-07T00:10:34Z
- Status: accepted; agent decision under the owner's pre-approval of
  2026-12-06 (prompt record 2026-12-06T075639Z).
- Milestone: M10 (checks T-GATE-82, T-GATE-56; T-GATE-41 and T-GATE-42 run
  again).
- Source: planning/evidence/m10-t-gate-82-attempt-2-20261207.json (the second
  failed attempt on the release-candidate-3 deploy);
  planning/evidence/m10-t-gate-82-attempt-1-20261206.json.

## Context

The owner restarted T-GATE-82 after ADR 0169. Runs 1 and 2 failed again and
the owner stopped the script during run 3. There were two causes.

1. The owner's network. The Mac had a global IPv6 address with no IPv6 route
   to Google. Python and gcloud tried IPv6 first and waited for it to time out;
   Chrome falls back by itself. Run 1 started its beats 20 minutes late. Run
   2's redeploy waited 10 minutes for its first gcloud command. In beat 9 of
   both runs, a status page read through the local proxy passed the 60 s
   command timeout. The owner turned IPv6 off on the Mac's Wi-Fi for the runs,
   and gcloud then answered in 1.2 s. This is a property of the recording
   machine's network, not of the release candidate.
2. A counterparty defect. In run 1, beat 4, the first A2A message of a new
   counterparty instance ended with JSON-RPC -32603 after 17.9 s, so case 1
   did not reach its approval request. The service log shows two database
   connects passing their 5 s connect timeout at the same instant. Cloud SQL
   had 2 backends and about 10 percent CPU at the time, so the database was
   not slow. The same error ended the first message of a new instance in
   attempt 1, run 3. The cause is that counterparty's providers imported the
   model SDK (anthropic, or google.genai) inside the first turn. An import is
   synchronous: on a cold instance it held the event loop for seconds, and the
   connects waiting on that loop timed out together. It happened in 2 of 6
   first messages, which would fail the 19-of-20 rule. desk calls its
   synchronous SDK client off the event loop, so desk is not affected.

## Decision

1. counterparty's ClaudeProvider and GeminiProvider import their SDK in their
   constructor (counterparty.voice.preload_sdk). VendorVoice.from_env builds
   them while the app is created, before it serves, so the import cost falls
   at start under --cpu-boost. A missing SDK is reported by name and fails
   later in write, as before. Tests cover the import order and the missing
   case.
2. This is a src/ change after the tag, so the release candidate moves to
   a4-m10-rc-4. It is deployed with --recreate-database. Its desk-eval image
   is built, and its record is written and compared (T-GATE-41). The
   T-GATE-42 Compose phases run again in full on images built from rc-4.
   T-GATE-82 restarts from run 1 on the rc-4 deploy, with IPv6 off on the
   recording machine.
3. T-GATE-54 (dress rehearsal 2, on rc-2) and T-GATE-81 (on the rc-1 images)
   carry over, as in ADR 0166 and ADR 0168. rc-4 changes only when
   counterparty imports two libraries; no page, route, query or storyboard
   assertion changes. T-GATE-82 itself runs every storyboard beat on rc-4
   twenty times.

## Alternatives

- Raise counterparty's connect timeout: this hides the blocked loop, and any
  other await waiting on it still stalls.
- Keep rc-3 and warm counterparty before each run: the cold-start run (run 11)
  must start cold, and every run's beat-9 redeploy starts new instances.
- Set minimum instances to 1: this costs money, needs the owner's go-ahead,
  and the redeploy still starts new instances.

## Consequences

- Grading risk: medium. The failure, its cause and the reruns are recorded as
  T-GATE-56 asks. T-GATE-54 and T-GATE-81 carry over by argument, not by a
  rerun on rc-4, and a grader may weigh that.
- Technical risk: low. The change only moves an import. The process start
  gets slower by the import time, which the startup probe and --cpu-boost
  cover; T-DEP-01 timing is measured again on rc-4 by run 11.
