# ADR 0043: The T-UI-06 Definition, a State-Store Clause in T-SEC-03, and P13 to P15

- Captured at (UTC): 2026-10-27T23:55:31.652679+00:00
- Status: Decision 1 is the owner's (R24 option B, 2026-10-27T23:33:27Z). Decisions 2
  and 3 are the coordinator's (approval of ADR 0040 P13 to P15 with conditions, and
  the instruction to add a state-store clause to T-SEC-03 within the coordinator's
  approval of TEST_PLAN edits). The implementation notes are this session's.
- Relevant milestones: M5 and M8 (T-UI-06), M6 (T-SEC-03, P13 to P15).
  Requirements UI-01, UI-05, SEC-01, DEP-03, REL-01.
- Sources: [owner decisions](../prompts/2026-10-27T233327Z-m6-m7-budget-r24-firestore-approval.md);
  [coordinator decisions](../prompts/2026-10-27T233650Z-m6-p13-p15-approval-and-sequencing.md);
  the options note `m6-r24-options-and-budget-20261027.md` (side-session notes).
- Snapshots: `m6-test-plan-before-adr0043-20261027.md`, `m6-test-plan-after-adr0043-20261027.md`,
  `m6-milestones-before-adr0043-20261027.md`, `m6-milestones-after-adr0043-20261027.md`.

## Decision 1 (owner): T-UI-06 is defined by generation

TEST_PLAN T-UI-06 now reads:
- every answer of 200 or more characters arrives in at least 5 token frames;
- the first token frame is sent before the final-answer provider stream ends. The
  final-answer `llm_call` trace frame is emitted when that stream ends, so the first
  token frame must come before it in the stream;
- trace frames arrive from the first second of the turn.

M5 live run 3 met this on every turn. Session a2-m6-ui builds the page progress lines
(option B's page part). The C1 hold-back (ADR 0040 P4) delays no first token frame
(measured in `m6-regression-power-v2-20261027.json`).

## Decision 2 (coordinator): a state-store clause in T-SEC-03

T-SEC-03 also searches the stored conversation state: every channel of the
checkpoint the runtime's saver writes, after a turn in which a model and a web result
carry the sentinel. T-SEC-03 is now scheduled in M6 as well (MILESTONES M6 exit
checks), so the traceability test stays consistent.

## Decision 3 (coordinator): P13 to P15, approved with conditions

| Item | Commit | Change | Regression power |
| --- | --- | --- | --- |
| P13 | `61eb3c0` | `/health` keeps every component when the index cannot be read: file checks never raise (an unreadable path reads not present, with its errno under `unreadable`), and the retriever detail keeps `IndexUnavailable`'s own safe text | `test_m6_health_complete.py` 3 of 3 fail on d528e58 (an unreadable index directory; a read-only root). The fault matrix's two strict xfails pass, and an `index-read-only-root` row is added (72 cells, all pass) |
| P14 | `2fa0893` | `providers` is degraded while any provider has no key or a circuit that is not closed; `degraded_providers` names them; each provider has its own `status`. The page's health panel needs no change | `test_m6_provider_health.py` 5 of 6 fail on d528e58; the fault matrix's single-provider rows now expect `providers` degraded |
| P15 | `eb462aa` | The runtime's saver scrubs every stored channel value and pending write with the configured-credential redactor before it is stored | `test_m6_state_scrub.py` fails on d528e58; the T-SEC-05 strict xfail becomes a passing check |

The P15 audit (the coordinator asked for every stored channel): at d528e58, with a
scripted model and a web result leaking the sentinel key wherever they can, the
stored checkpoint held it in these channels:
- `messages` (the assistant turn);
- `final_answer`;
- `route_history` (`routing_reason`, `subtask`);
- `agent_results` (`subtask`, `answer`);
- `sources` (web result text).

Now none holds it. The scrub runs on every channel, so `query`, `routing_reason`,
`subtask`, `notices`, `citations`, and `agent_errors` are covered as well.

## Consequences

- The plan edits are limited to T-UI-06, T-SEC-03, and MILESTONES M6's exit-check
  line, between the snapshots above.
- `scripts/verify_firestore_saver.py` builds the guard without a scrubber, because
  it checks the store. The scrub is the runtime's (`build_saver`), and the offline
  tests check it.
