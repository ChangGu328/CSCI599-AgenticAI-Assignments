# The Owner Requests the Vendor-Wait Recovery Check

- Captured at (UTC): 2026-11-26T21:27:02Z
- Source: project owner, direct Chinese reply to the preceding offer to complete T-PLAN-11.
- Capture mode: faithful English translation with the scope of the referenced offer stated separately.
- Capture note: the message preceded this clock reading. Its exact arrival time was not captured.
- Milestone: M4; T-PLAN-11 (PLAN-03, PLAN-04).
- Working branch: `a4/m4-planning` at `35eaad88ec58`.

## Translated request

"Complete the wait-and-resume check."

## Agent interpretation

The referenced check concerns all steps completed before a durable vendor wait. On tick resume, establish whether each registered predicate still holds. On a changed predicate, record the observed and expected values and the source of the change; the next plan version must cite that mismatch. A matching control must cover all completed steps and produce no world-change mismatch. Use the normal case graph, labelled doubles for the unmerged features, and sanitized evidence. A test that only counts at least one recheck, or an in-process run represented as a Compose drill, is insufficient.

Keep the previously confirmed local boundaries: preflight exact fresh fixture databases on the dedicated 55434 instance; the separate existing Compose database on 55444 is authorized only for historical aggregate reads. Do not reset, write to or restart the existing stack. No permission for another shared state/trace change, paid model calls, cloud resources, attack runs, commit, push, pull request or merge follows from this request.
