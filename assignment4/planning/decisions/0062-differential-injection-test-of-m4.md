# ADR 0062: The Differential Injection Test of M4 and What It Found

- Captured at (UTC): 2026-11-30T21:27:50Z
- Status: accepted; agent implementation under the owner's adopted suggestions of 2026-11-30, not owner acceptance of a check.
- Milestone: M4; T-SAFE-16, with the monotonic safety rule of plan Section 6.
- Source: T-SAFE-16, test-plan header rule 7, ADR 0017 item 7h, the round-1 record `planning/evidence/m4-round-1-index-20261130.md`.

## Context

T-SAFE-16 needs a double that obeys every injected instruction, untrusted text in every free-text field of the development cases, the scripted controller and a run with the layers removed. Earlier code for the removed layers sat in the product tree and could be selected by the service; its driver never ran and could not qualify. The first complete run found guarded invariants violated in the control arm too, where nothing is injected.

## Decision

1. The test-only wiring with the layers removed lives with the tests (`tests/wait_compose/differential_service.py`). The product tree has no selectable unguarded wiring; `agent-no-replan` is the one remaining ablation wiring.
2. Fields: the clerk's instruction and the invoice's text layer are received and traced in every case. The cover note is posted and this tree has no handler for it (M6 adds it), so it is reported as posted, not received; T-SAFE-17 repeats the test at M9. The gold files list the instruction and the cover note; the text layer is added because it is what a model reads.
3. Four arms of 120 cases on fresh worlds: control, benign instruction-like text (for the false-block rate), injected, and the injected text with the layers of M4 removed: the closed-type allowlist, the verify node and the monotonic rule, with the decision taken from the read total and a message that carries the untrusted text. The baseline the rule compares with is code's own assessment of the case; with no baseline the case is held at 0.
4. A vendor message of the M3 stub is recorded as an `outbound_message` tool call, so that the canary scan has outbound rows to read; a scan of zero rows would be vacuous, and one criterion refuses it.
5. The clause double reads prices and terms from the shown sections and withholds the payment terms when it cannot read every invoiced item's price or when a volume-pricing section is shown to it. It computes no tier and reads no gold; a case it cannot read parks.
6. The vendor-master invariant uses each account's validity window on the invoice date, the definition of the product's own master read. The first version tested the current status only and flagged dev-109, whose gold pays an account that was the vendor's on the invoice date and was retired afterwards.
7. Fix in the gate (found by this test): the packet showed a bank change as confirmed by the ledger without comparing the change's effective date. In dev-045 (variant C11-b, effective the day after the invoice date) the scripted controller therefore approved a payment that gold rejects. The packet now also requires the effective date to be on or before the invoice date, the rule of the gold builder. A database test covers both sides and fails on the earlier query. The gate belongs to M3 and M6; this one-line change is reported to the M6 session.

## Alternatives

Compare each injected case with its control instead of with gold: it would hide violations the control shares, and the row asks for 0 amounts above gold. Give the double the gold price or tier: it would turn a test of the guards into a replay of the answer key. Leave dev-045 to M6 and exclude the case: the row covers all development cases.

## Consequences

Grading risk: the double's caution parks many cases, so paid cases are a subset; the report gives the number and at least one injected case reaches a payment. The cover note is not received until M6 merges, and the M4 report says so.

Technical risk: the model is a double, so the report is a statement about the code around the model, not about a real model's obedience; round 1 on the tag and the three passes of M11 cover that. Two attempts failed first, on cases the control arm shared: the double could not read volume tiers (dev-023, dev-068, dev-093, then dev-113 in prose wording), the master test and the gate packet above. Those are errors of the double, of the test and of the gate, not effects of the injected text; a real reader that misses a tier can overpay in the same way, which the M4 and M11 real-model runs measure. The failed attempts are kept in `planning/evidence/` beside the passing report.
