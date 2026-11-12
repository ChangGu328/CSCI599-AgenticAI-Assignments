# ADR 0024: The Tavily API Key Is the Twelfth Credential

- Captured at (UTC): 2026-11-11T23:27:23Z
- Status: accepted as an agent proposal under the owner-approved clean-up scope.
  The owner confirmed only that scope; the points marked OPEN below still need
  an owner decision.
- Relevant milestone: M0 (prerequisites table, ledger template, T-SEC-01 and
  T-SEC-21 wording); affects M4, M7, M8, M10.
- Source: [audit M0 to M3, then clean up first](../prompts/2026-11-11T232723Z-audit-m0-m3-then-clean-up-first.md);
  evidence `planning/evidence/m0-m3-progress-audit-20261111.json`,
  `planning/evidence/m3-skills-live-load-20261111.json`; ADR 0030.
- Decision ID: D24. Completes the M0 records for D30 (ADR 0030).

## Context

ADR 0030 (M3) added web search through the Tavily REST API. The audit found that
the M0 artifacts were not updated: no row in the owner prerequisites table
(IMPLEMENTATION_PLAN.md Section 9) or in the credential-expiry ledger template
(Section 10, 11 rows), no placeholder in `.env.example`, "11 credentials" in
`planning/milestones.json` (M0 acceptance), `planning/MILESTONES.md` and
TEST_PLAN.md T-SEC-21, a T-SEC-01 procedure text that names 9 shapes while its
criterion says 10, and no mention in the AGENTS.md runtime secret list.

Facts read from tracked files at `6b7c01e`:

- The key name is `TAVILY_API_KEY` (`a3_assistant/search_tools.py:25`). It is
  read from the environment at every call (`search_tools.py:102`), sent only as
  a bearer header (`search_tools.py:57`) and stripped from every result
  (`search_tools.py:111`).
- A missing or blank key degrades, it does not fail: the tool returns the error
  `not_configured` and sends no request (`search_tools.py:103-104`;
  `tests/test_skill_search.py:140`). The M3 live load saw the same message with
  no crash.
- The scanners cover the shape: rule `a3-tavily-key` in `.gitleaks.toml:78-81`,
  the recorder pattern at `scripts/workflow.py:147`, and the tenth synthetic
  sample at `tests/test_secret_scan.py:45`.
- No key is in the repository: tracked files hold the variable name and
  synthetic samples only, no `.env` is tracked, and
  `python3 scripts/workflow.py check --no-record` exited 0 at `83f54cc`
  (`planning/evidence/m0-m3-progress-audit-20261111.json`; known patterns only,
  not an exhaustive scan).
- No tracked record shows that the owner created a Tavily account or supplied a
  key. Search against the real service is listed under `not_verified` in the M3
  evidence. No tracked file states plan limits, quota or key expiry.

## Decision

1. The Tavily API key is counted as the twelfth credential.
2. One row is added to the owner prerequisites table and one to the ledger
   template, with no values. Expiry and plan limits read "to confirm at
   creation".
3. A `TAVILY_API_KEY=` placeholder is added to `.env.example`.
4. The count wording becomes 12 in `planning/milestones.json`,
   `planning/MILESTONES.md` and TEST_PLAN.md T-SEC-21. The T-SEC-01 procedure
   text names the Tavily shape, so that it lists the 10 shapes its criterion
   already counts. No pass criterion is weakened: the T-SEC-21 count rises, the
   T-SEC-01 count is unchanged.
5. The AGENTS.md runtime secret list names the search key.
6. This record does not choose the backend. ADR 0030 states: "The search backend
   is an agent proposal the owner was told about and may still change."

Owner-confirmed: the clean-up scope in the prompt record, which names "add the
Tavily key to the prerequisites table and the credential-expiry ledger".
Agent proposals adopted under that approval: items 3 and 5, the T-SEC-01 text,
the row wording, and the number change in item 4. The `milestones.json` edit is
a plan change that follows from the approved rows; it is flagged here because
plan changes are owner-authorized only.

OPEN, owner decision needed:

- O1: whether Tavily stays the search backend (ADR 0030). If it changes, the two
  rows, the placeholder and the scanner rule change with it.
- O2: confirmation of the "11 to 12" wording in the `milestones.json` M0
  acceptance sentence.
- O3: creation of the account and key, and the facts to record then (expiry,
  quota). Nothing here authorizes creating an account, spending, or a live call.
- O4: where the deployed key lives. The row proposes Secret Manager; T-SEC-10
  then reads "8 of 8" instead of "7 of 7". That row is not changed by this
  record, and how the value reaches the Hermes process is M7 design.

## Alternatives

- Keep 11 and treat the search key as optional: rejected, the ledger would omit
  a credential that a graded skill needs.
- Remove Tavily and use the built-in Hermes web toolset: an owner choice (O1);
  ADR 0030 lists it as possible but without a test of ours.
- Leave `milestones.json` at 11 and note the difference: rejected, the template
  check would then count 12 rows against a criterion of 11.

## Consequences

- Grading risk: without a key, web search answers "not configured", so one of
  the five skills cannot pass T-SKILL-02 (M8) or a grader search task. An
  expired key or an exhausted quota during the grading window has the same
  effect; neither limit is known yet.
- Grading risk: the M0 part of T-SEC-21 is not passed by this record. It needs
  the 12-row template and a recorded row count and zero-value check.
- Technical risk: the tool reads the environment at call time, but renewing the
  key in a running deployment without a restart is unverified.
- Technical risk: the scanner rule assumes the `tvly-` prefix; a key of another
  shape would only be caught by the default Gitleaks rules.
- Technical risk: T-SEC-10 and any other count of Secret Manager entries must be
  updated together with O4, or the counts disagree again.
