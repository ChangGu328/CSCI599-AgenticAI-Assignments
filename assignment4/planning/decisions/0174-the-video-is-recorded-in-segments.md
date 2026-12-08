# ADR 0174: The Video Is Recorded in Segments

- Captured at (UTC): 2026-12-07T13:14:00Z
- Status: accepted; the owner chose segments (prompt record
  2026-12-07T131400Z) after the agent recommended them; the segment list and
  the identifier rule are the agent's, under the owner's pre-approval of
  2026-12-06 (prompt record 2026-12-06T075639Z).
- Milestone: M10 (check T-GATE-84).
- Source: the owner's choice of 2026-12-07, made after the fifth T-GATE-82
  attempt (19 of 20 runs) and after T-GATE-83 passed on its runs 1 to 3
  (timed summary m10-t-gate-83-timed-rc4-20261207.json).

## Context

T-GATE-84 asks for the choice of a single take or segments, made after the
rehearsal (T-GATE-82 and T-GATE-83) and recorded. For segments, the record
lists each segment's beats and keeps the end-to-end run's case identifier
visible across cuts. The narration is one text-to-speech audio file per
storyboard beat (ADR 0173), and three beats wait for the model or for a
redeploy for up to about 100 s, which the video cuts with labels (T-GATE-83's
model-wait cuts). A single take would have to match the 549 s of audio second
by second and could not cut those waits.

## Decision

1. The video is recorded in eleven segments, one per storyboard beat, in
   storyboard order. Each segment is cut to the length of its narration file:

   | Segment | Beats | Length (s) | Labelled cut inside |
   | --- | --- | --- | --- |
   | 1 | beat 1 | 47.22 | none |
   | 2 | beat 2 | 45.57 | the intake model waits of cases 1 and 2 |
   | 3 | beat 3 | 44.33 | none |
   | 4 | beat 4 | 55.92 | case 1's vendor round, when it is still running |
   | 5 | beat 5 | 61.73 | case 2's retrieval rounds, when still running |
   | 6 | beat 6 | 44.52 | none |
   | 7 | beat 7 | 55.52 | none |
   | 8 | beat 8 | 62.90 | none |
   | 9 | beat 9 | 45.53 | the redeploy of the three services |
   | 10 | beat 10 | 61.93 | case 3's intake model wait |
   | 11 | beat 11 | 23.74 | none |

   The lengths are those of the audio files of
   m10-t-gate-83-narration-tts-v2-20261207.json (548.91 s in all).
2. All eleven segments come from one deployed run of the release candidate:
   one database reset to the demo world, then the beats in order, so cases 1,
   2 and 3 are the same cases in every segment. Each cut is labelled on screen
   with what it removes, as the run logs name the waits.
3. The end-to-end run's case identifier stays visible across the cuts: a
   caption bar in every segment names case 1 by its vendor invoice number and
   the first eight characters of its case id, as desk's pages show them, and
   segments 2 to 11 open on a page that shows that identifier. Segment 11's
   evidence trail shows it again with the payment.
4. The five claimed feature names appear as a silent caption over segment
   1's opening hold, and the video says in a caption that the narration voice
   is AI-generated (ADR 0173).

## Alternatives

- A single take: it cannot cut the model and redeploy waits, and it must
  match the audio second by second; a slip in one beat means retaking the
  whole run.
- Fewer, longer segments: the narration files are per beat, so cutting at
  beat boundaries keeps each segment equal to its audio.

## Consequences

- Grading risk: low. The choice is dated after the third timed run, lists
  every segment's beats and keeps one case identifier visible across cuts, as
  T-GATE-84 asks. Cuts are labelled, so the video does not hide a wait.
- Technical risk: low. A segment that goes wrong is re-recorded only if the
  same run's cases can still show it; otherwise the whole run is recorded
  again from a fresh reset, so that the identifier stays the same.
