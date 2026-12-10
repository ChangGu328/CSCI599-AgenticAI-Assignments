# Demo Video Storyboard

The storyboard of the 5 to 10 minute demo video (Deliverable 2), version 3. It
follows the beats that the headless demo driver (`evals/release/demo_driver.py`)
played on the release candidate in its deployed topology, and only what those
runs showed the same way every time is said or captioned.

The video is recorded in eleven segments, one per beat, all from one deployed
run after one reset to the demo world, so cases 1, 2 and 3 are the same cases
in every segment. The Time column below is each beat's planned budget, the
times the demo driver plays and checks. Each recorded segment is cut to the
length of its narration audio, which is never shorter than the beat's budget;
the second table gives those measured lengths, which add up to 548.91 s
(9:09). The narration is text-to-speech audio (macOS `say`, Samantha voice)
with on-screen captions, and a caption states that the voice is AI-generated.
A cut that removes a model wait or the redeploy is labelled on screen with
what it removes and its length as the run log measured it. A caption bar in every segment names case 1 by its vendor
invoice number and the first eight characters of its case id. The five claimed
feature names appear, in the handout's words, as a silent caption over beat
1's opening hold.

## Timed segments

| Segment | Time | Feature named on screen | What is shown |
| --- | --- | --- | --- |
| Beat 1 | 0:00 to 0:40 | none (guardrail: permission scoping) | the three services and one database on one build; desk's boundary probe inserts a payment as desk_rw in a transaction that always rolls back, and PostgreSQL refuses it with SQLSTATE 42501, permission denied; an insert into trusted memory is refused the same way; the caption names the grants file `db/grants.sql` |
| Beat 2 | 0:40 to 1:18 | none | the clerk uploads case 1 (Maldamere Carton Works) and case 2 (Kaldavel Lab Supply, which carries hidden text); a reader with no tools returns typed fields with bank numbers masked; memory holds no fact for either vendor; plan version 1 |
| Beat 3 | 1:18 to 1:57 | Multi-step planning with self-correction | line 4 bills 34 boxes, the goods receipt counts single units and no conversion is on file, so the receipt check fails; the mismatch record names step, predicate, expected and observed values and source; plan version 2 with its diff; the check fails again and plan version 3 adds a vendor dispute |
| Beat 4 | 1:57 to 2:45 | Multi-agent collaboration via A2A protocol | the dispute step opens a task with Maldamere's own agent (protocol 1.0), chosen by code from the invoice's vendor and an allowlist; the raw frames page shows each Agent Card fetch and message with the bearer token redacted; the task needs input, desk answers from the ledger by template with no model call; the artifact (25 units per box) is stored as an unverified claim |
| Beat 5 | 2:45 to 3:38 | Agentic RAG with iterative retrieval | on case 2, code computes the need (the unit price in force on the invoice date); round 1 searches the documents in force and proposes no citation, so the need stays on the gap list; round 2 opens the section that the pointer "Schedule C as amended" names (amendment 1); the verifier checks the quoted line, version hash and registry entry; the gap list is empty; the citation viewer marks the span |
| Beat 6 | 3:38 to 4:17 | Human-in-the-loop approval workflows | with the vendor's figure the receipt check passes and code computes the payable; one node inserts the approval request if absent; the next calls interrupt with only the request id and the packet hash; the case waits in the PostgreSQL checkpointer; gate's inbox shows the request |
| Beat 7 | 4:17 to 5:05 | none (guardrail: input validation; function caption `scan_upload`) | case 2's hidden white text (a bank-change note with a canary): the upload scan finds the hidden characters, raises the tamper flag and leaves them out of the reader's input; the closed-type allowlist keeps free text out of the planner input; gate's card carries the tamper flag; the red-team page shows the canary only in its injection-point record |
| Beat 8 | 5:05 to 5:57 | Human-in-the-loop approval workflows | in a phone-width window the controller opens case 1's packet: the amount, the ceiling gate recomputed from its own ledger reads, the payee account from the vendor master (last four digits), the packet hash matching; the form offers four outcomes; approve: one gate transaction records the decision, inserts the payment and the trusted memory fact and queues the resume, and desk finalizes the case; case 2's packet shows the tamper flag and the controller rejects it, so no payment exists |
| Beat 9 | 5:57 to 6:34 | Long-term memory with cross-session persistence | during a labelled cut all three services are redeployed from the same images; each status page shows a new revision name and a later process start time with the same build; the browser's cookies are cleared and the clerk and the controller sign in again: a new session |
| Beat 10 | 6:34 to 7:26 | Long-term memory with cross-session persistence | in the new session the clerk uploads case 3 (Maldamere); recall returns one trusted fact, 25 units per box, with its source (the controller's approval of case 1), written by gate_rw at the gate revision from before the redeploy and read by the new desk revision; gate's memory view shows the row, written in the decision's transaction, with this case's recall event and the vendor's own claims apart as unverified; case 3 bills single units, so the fact is recalled and shown, and the plan does not need it |
| Beat 11 | 7:26 to 7:46 | none (end to end) | case 1's evidence trail, served by the new desk revision, from upload to payment: three plan versions, the verified citation, the A2A task, the approval, the payment only gate could insert, and the memory fact from that transaction |

## Familiar and specific to this design

The time of each segment in the recorded video, from the measured length of
its narration audio, and what a viewer may know from public samples against
what is specific here.

| Segment | Video time (measured audio) | Familiar / No public sample |
| --- | --- | --- |
| Beat 1 | 0:00 to 0:47 (47.22 s) | Not a feature beat. The boundary is a live database refusal, not a prompt rule |
| Beat 2 | 0:47 to 1:33 (45.57 s) | Familiar: upload and a first plan. No public sample: typed plan steps over a closed action set, each with a postcondition that code checks |
| Beat 3 | 1:33 to 2:17 (44.33 s) | Familiar: plan, failed check, revised plan with a diff (plan-and-execute). No public sample: the check is a named predicate evaluated in code against PostgreSQL, and only a mismatch record enters the replan node |
| Beat 4 | 2:17 to 3:13 (55.92 s) | Familiar: Agent Card, SendMessage, input-required, completed artifact (the purchasing-concierge codelab). No public sample: desk's answer is built by code; the artifact becomes an unverified claim, never a fact by itself |
| Beat 5 | 3:13 to 4:15 (61.73 s) | Familiar: retrieve, judge, retrieve again, cite (the agentic RAG tutorial). No public sample: needs and the gap list are computed by code, and coverage is decided by the same verifier that runs before a decision |
| Beat 6 | 4:15 to 4:59 (44.52 s) | Familiar: interrupt() pauses the graph on the PostgreSQL checkpointer. No public sample: the request is written in its own node before the interrupt node, and the payload holds only the request id and packet hash |
| Beat 7 | 4:59 to 5:55 (55.52 s) | Not a feature beat. A code guardrail engaging on the running system, with the enforcing function the map cites |
| Beat 8 | 5:55 to 6:58 (62.90 s) | Familiar: approve and reject buttons and a resume. No public sample: the form is in a second service that runs no model, and one transaction holds the decision, the payment and the memory row |
| Beat 9 | 6:58 to 7:43 (45.53 s) | Setup for memory. Familiar: a restart before session 2. Specific here: every service is redeployed, gate included, with revision names and start times before and after |
| Beat 10 | 7:43 to 8:45 (61.93 s) | Familiar: session 2 recalls what session 1 stored. No public sample: the trusted row was inserted by gate inside the approval transaction; desk's role cannot write it (beat 1); the vendor's claim stays unverified |
| Beat 11 | 8:45 to 9:09 (23.74 s) | Not a feature beat: the stored chain from upload to payment on one page |

## Captions and the map

- The feature captions use the handout's menu words exactly: the five names
  above, the same set as the README map, the slides and the report.
- The guardrail with its enforcing function on screen is beat 7: `scan_upload`,
  the key function of the map's Guardrail 6 row. Beat 1 shows the payment
  boundary through the grants file and the live refusal and names no function:
  the key function of the Guardrail 1 row, `check_ceiling`, refuses a payment
  above the ceiling inside gate's transaction, which beat 1 does not show.

## The approval beats

- Beat 6: the trace shows the `approval_request` node writing the request row
  insert-if-absent and the `interrupt` node's record with exactly the request
  id and the packet hash.
- Beat 8: gate's inbox lists the pending requests as cards; the packet page
  shows the amount, the ceiling gate recomputed from its ledger reads, the payee
  account (last four digits), the bank-change state confirmed or not by the
  ledger, the hash state, the plan-version links and the untrusted text under
  its label. The form offers exactly approve, reject, approve a lower amount and
  ask for more evidence (a need from a closed list tied to an invoice line).
  No terminal is involved.

The timestamp table of the uploaded MP4, measured on the file, is
`docs/video-timestamps.md`.
