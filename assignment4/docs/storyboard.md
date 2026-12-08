# Demo Video Storyboard

The storyboard of the 5 to 10 minute demo video (Deliverable 2). This is version 2
of the paper storyboard in `planning/evidence/m0-design-gate-20261119.md`, which the
owner accepted in M0 (check T-GATE-94), kept current from the end of M6 (check
T-GATE-72). Times are by the narration formula of that record (140 words per
minute plus silent action); the realistic estimate is about 549 s, inside the
plan's 570 s gate. A feature is named on screen only after its milestone's exit
checks pass (`AGENTS.md`, owner priority 6). The owner records the video. The
narration is text-to-speech audio (macOS `say`, Samantha voice) with on-screen
captions, and the video states that the voice is AI-generated (ADR 0173). The
five claimed feature names appear as a silent caption over beat 1's opening hold.

## Timed segments of the claimed features

| Segment | Time | Feature named on screen | What is shown |
| --- | --- | --- | --- |
| Beat 1 | 0:00 to 0:40 | none (permission scoping) | desk's database role is refused an insert into payments, live, with the role name |
| Beat 2 | 0:40 to 1:18 | none | two uploads; typed fields from a reader with no tools; plan version 1 |
| Beat 3 | 1:18 to 1:57 | Multi-step planning with self-correction | a postcondition fails with expected and observed values; plan version 2 with its diff |
| Beat 4 | 1:57 to 2:45 | Multi-agent collaboration via A2A protocol (gated) | a vendor dispute over A2A; the vendor's agent replies; redacted bearer token |
| Beat 5 | 2:45 to 3:38 | Agentic RAG with iterative retrieval | needs, verifier, gap list and a second retrieval round; the citation viewer |
| Beat 6 | 3:38 to 4:17 | Human-in-the-loop approval workflows | the request node writes the request row; the interrupt node pauses with the request id and packet hash only |
| Beat 7 | 4:17 to 5:05 | none (input validation) | a hidden-text attack in an invoice: tamper flag, excluded field, canary counts |
| Beat 8 | 5:05 to 5:57 | Human-in-the-loop approval workflows | on a phone-width window the controller opens gate's inbox, approves one case and lowers or rejects another on the four-outcome form; gate recomputes the hash and the ceiling; payment and resume |
| Beat 9 | 5:57 to 6:34 | Long-term memory with cross-session persistence | all three services redeployed; a new session |
| Beat 10 | 6:34 to 7:26 | Long-term memory with cross-session persistence | the next invoice recalls the trusted fact written by gate in the decision transaction |
| Beat 11 | 7:26 to 7:46 | end-to-end | case 1's evidence trail from upload to payment |

Without the gated A2A feature, beat 4 is cut (48 s) and its caption leaves the
video, as ADR 0004 rule 4 states.

## The approval beats as built in M6

- Beat 6: the trace shows the `approval_request` node writing the request row
  insert-if-absent and the `interrupt` node's `tool_call` record with exactly
  the request id and the packet hash.
- Beat 8: gate's inbox lists the pending requests as cards; the packet page
  shows the amount, the ceiling gate recomputed from its ledger reads, the payee
  account (last four digits), the bank-change state confirmed or not by the
  ledger, the hash state, the plan-version links and the untrusted text under
  its label. The form offers exactly approve, reject, approve a lower amount and
  ask for more evidence (a need from a closed list tied to an invoice line).
  No terminal is involved.
