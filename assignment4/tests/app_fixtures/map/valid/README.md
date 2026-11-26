# Map fixture: valid

A valid map: every cited file exists, every range lies inside its file, and each key symbol is defined by a def,
async def or class statement inside a cited range of its row.

## Capability-to-Code Map

| Category | Claimed Feature / Guardrail / Eval | Source File(s) & Line Numbers | Key Class / Function | Notes / Scope |
| --- | --- | --- | --- | --- |
| Advanced Feature 1 | Long-term memory | src/map_fixture_valid_store.py (L6-L18) | DurableCaseStore | A decorated class: the class keyword is on line 7. |
| Advanced Feature 2 | Human-in-the-loop approval | src/map_fixture_valid_review.py (L6-L8), src/map_fixture_valid_store.py (L12-L14) | review_interrupt() | Two citations; the first holds the def. |
| Guardrail 1 | Tool scope | `src/map_fixture_valid_review.py` (L11-L18) | ScopeGuard.enforce_scope() | A method named as Class.method, with the path in backticks. |
| Adversarial Evals | 3 Prompt Injection tests | evals/map_fixture_attacks.json, src/map_fixture_valid_review.py (L21-L24) | run_eval_suite() | An async def; the log is cited by path. |
| Deployment / Persistence | Container service with a durable store | deploy/NOTICE, deploy/service.yaml (L1-L3), src/map_fixture_valid_store.py (L6-L18) | `DurableCaseStore.save` | Files without a suffix and with a range are checked too. |
