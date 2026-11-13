# M1 to M3 per-check summary (head a20d796, branch a3/m1-m3-acceptance)

Counting rules: total = clauses owed in that milestone (reconciliation rows plus clauses added by its refute pass; moved clauses excluded). met = met in the reconciliation and unchanged, plus clauses met now. 'of which accepted' = met only under the narrowed scope the owner accepted in ADR 0032. 'ordering accepted' = clause cannot be met as written; the owner accepted the ordering deviation (not counted as met). Blockers show the number of open clauses per closer.

No check that was open at the reconciliation is fully closed except T-ROUTE-14 (M1), T-ROUTE-08 and T-ROUTE-12 (M2 offline parts). No milestone can be marked complete.

## M1 (7 of 23 groups have at least half their clauses met; 1 fully met)

| Check | Met of total | Of which accepted (ADR 0032) | Ordering accepted | What blocks it |
|---|---|---|---|---|
| T-ROUTE-13 | 6 of 7 | 1 | 0 | agent_laptop_live 1 (frozen install on a Linux 3.14 base, or M7 image build) |
| T-ROUTE-14 | 3 of 3 | 0 | 0 | nothing; rerun rows lack a second-agent check |
| T-ROUTE-15 | 2 of 10 | 0 | 0 | owner_decision 4 (tool-turn latency, fallback meaning, 'thinking disabled' wording, D4), owner_action 2 (open recorder and Telegram), agent_laptop_live 2 (cold turn, swap) |
| T-ROUTE-16 | 1 of 5 | 0 | 0 | owner_decision 1 (NIM, D2), agent_laptop_live 2 (save stream bodies), M7_or_later 1 (IDs in tracked deployment config) |
| T-ROUTE-19 | 2 of 3 | 0 | 0 | agent_laptop_live 1 (routing-change time in all 10 trials, or owner confirms probe only) |
| T-ROUTE-20 | 2 of 5 | 1 | 0 | owner_decision 1 (derived tag counts as gemma4), agent_laptop_live 2 (loaded 5 min after a Hermes tool turn; store the 3 command outputs) |
| T-ROUTE-23 | 0 of 6 | 0 | 0 | needs_telegram_setup 2, agent_laptop_live 2, code_fix 1 (source signal), owner_decision 1 (source-field ADR; timing already accepted) |
| T-SEC-13 | 3 of 6 | 0 | 0 | owner_action 2 (root lsof, policy export), M7_or_later 1 (second tailnet node) |
| T-DEP-16 | 1 of 4 | 0 | 0 | M7_or_later 3 (spike instance deleted; production node or owner re-decision) |
| T-DOC-08 | 3 of 6 | 0 | 0 | owner_decision 2 (Python pin, Gemma tag), agent_offline 1 (corrected pin record) |
| T-SEC-19 | 0 of 7 | 0 | 0 | agent_laptop_live 5, needs_telegram_setup 1, owner_decision 1 (5 s reading) |
| T-SEC-17 | 0 of 2 | 0 | 0 | agent_offline 1 (key locations in pinned source), agent_laptop_live 1 (30-minute idle run) |
| T-SEC-12 | 0 of 4 | 0 | 0 | needs_google_token 2, owner_action 1, agent_laptop_live 1 (dated finding, needs network) |
| T-DEP-15 | 0 of 5 | 0 | 0 | owner_decision 3 (accept owner report, skippable prompt), owner_action 1, needs_google_token 1 |
| T-DEP-02 | 1 of 3 | 0 | 0 | M7_or_later 2 |
| T-ADV-01 | 4 of 6 | 4 | 0 | agent_laptop_live 2 (install shown through the tap; agent-driven run) |
| T-SKILL-03 | 0 of 4 | 0 | 1 | needs_telegram_setup 3 |
| T-REL-08 | 0 of 2 | 0 | 0 | needs_google_token 2 (owner re-authorizes while a probe runs) |
| T-PRO-14 | 2 of 6 | 1 | 0 | owner_decision 3 (60 s tick reading, router-in-path for the no-change polls, scheduler ADR), needs_telegram_setup 1 |
| T-PRO-12 | 0 of 6 | 0 | 0 | needs_telegram_setup 2, owner_decision 2 (operator path), code_fix 1 (cron source and trigger field), agent_laptop_live 1 |
| M1 acceptance sentence 1 | 0 of 4 | 0 | 1 | owner_decision 2 (gates open, misses without ADR), agent_laptop_live 1 |
| M1 acceptance sentence 2 | 2 of 3 | 0 | 0 | agent_laptop_live 1 (Python 3.14 base) |
| M1 acceptance sentence 3 | 0 of 4 | 0 | 0 | owner_decision 4 (tag question, e2b gate rerun) |

M1 open clauses by closer: owner_decision 24, agent_laptop_live 22, needs_telegram_setup 9, M7_or_later 7, owner_action 6, needs_google_token 5, agent_offline 2, code_fix 2. Accepted ordering deviations: 2.

## M2 (5 of 13 groups fully met)

| Check | Met of total | What blocks it |
|---|---|---|
| T-DOC-03 (M2) | 2 of 2 | nothing |
| T-ROUTE-01 | 3 of 4 | owner_decision 1 (long_context wording, D3 and D4) |
| T-ROUTE-02 | 4 of 6 | owner_decision 2 (D1) |
| T-ROUTE-03 | 2 of 2 | nothing |
| T-ROUTE-04 | 2 of 2 | nothing |
| T-ROUTE-05 | 5 of 6 | agent_laptop_live 1 (capture a real web UI payload) |
| T-ROUTE-06 | 3 of 5 | owner_decision 2 (D3; review of ADR 0031 section 5) |
| T-ROUTE-07 | 1 of 7 | owner_decision 6 (all D2: second cloud model and the 401 path) |
| T-ROUTE-08 | 5 of 5 | nothing for M2; deployed half at M8 |
| T-ROUTE-09 | 4 of 5 | owner_decision 1 (review of the deadline-cut exception, ADR 0031 section 2) |
| T-ROUTE-10 | 2 of 4 | owner_decision 1 (10 s helper-call limit, ADR 0031 section 4), agent_laptop_live 1 (compression call) |
| T-ROUTE-11 | 6 of 8 | owner_decision 1 (keep-alive mechanism), M7_or_later 1 (SOCKS value in deployment config) |
| T-ROUTE-12 | 5 of 5 | nothing |
| T-REL-07 (offline clause) | 0 of 1 | owner_decision 1 (deadline scope, ADR 0031 section 2) |
| M2 acceptance sentences | 3 of 3 | nothing |
| Ledger precondition | 0 of 1 | M1 must be complete first |

M2 open clauses by closer: owner_decision 15, agent_laptop_live 2, M7_or_later 1, agent_offline 1 (ledger step). Clauses closed by PR 51: 8 (T-ROUTE-01 README table, T-ROUTE-05 earlier cues, T-ROUTE-06 README sentence and doc test, T-ROUTE-08 commands, T-ROUTE-09 restart actions, T-ROUTE-11 API-key scan, T-ROUTE-12 disk). Clause changed from met to partly_met by PR 51: 1 (T-ROUTE-09 failed local call).

## M3 (3 of 8 groups fully met)

| Check | Met of total | What blocks it |
|---|---|---|
| T-DOC-03 (M3) | 2 of 2 | nothing |
| T-SKILL-01 | 3 of 3 | nothing |
| T-SKILL-04 | 2 of 5 | owner_action 1 (originality statement), agent_offline 1 (provenance review), owner_decision 1 (move the proactive-use clause) |
| T-SEC-18 | 0 of 3 | owner_decision 2 (move static check to M7 and gated-tool clause to M4), needs_google_token 1 (draft through the tool) |
| T-ADV-02 | 7 of 7 | nothing |
| T-ADV-03 | 5 of 7 | owner_decision 1 (container; ADR 0032 does not name T-ADV-03), agent_laptop_live 1 (version line first) |
| T-INT-04 | 1 of 3 | agent_laptop_live 2 (repository listing and collaborator count, network) |
| M3 acceptance sentences | 1 of 3 | agent_laptop_live 2 (install shown through the tap) |
| Ledger precondition | 0 of 1 | M1 must be complete first |

M3 open clauses by closer: agent_laptop_live 5, owner_decision 4, agent_offline 2 (one is the ledger step), needs_google_token 1, owner_action 1. Nothing in M3 changed since the reconciliation: no skill code, test or evidence was added.

## Totals over the 132 listed rows

met 21, partly_met 49, not_run 35, missed 17 (3 of them accepted ordering deviations), owner_reported_only 10.
