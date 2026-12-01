# The Owner Directly Confirms Three Local M4 Scopes

- Captured at (UTC): 2026-11-26T20:01:41Z
- Source: project owner, a direct Chinese message in the M4 session replying to the three lettered scopes in the preceding progress report.
- Capture mode: faithful English translation; the scope definitions below restate the preceding choices. No account, raw transcript or credential is included.
- Capture note: the message preceded this UTC clock reading; the exact arrival time was not captured.
- Milestone: M4 (PLAN, the interface to MEM, database fixtures and historical application-model usage).
- Working branch: `a4/m4-planning` at `35eaad88ec58`.

## Translated request

"I confirm all three: A, B and C."

## Agent interpretation

The owner's direct message approves the following previously defined local operations, not a broader evaluation or remote action:

- A: add only `memory_refs: tuple[UUID, ...] = ()` as the final field of the shared `PlanStep`, regenerate the two corresponding fixed state-schema files with the existing generator, and implement trusted per-step references, revision retention and display in the plan-version and diff views. No other shared type, trace schema or lock change.
- B: run database fixtures on the dedicated `csci599-a4-m4-pg` instance at `127.0.0.1:55434`. The existing helper creates and drops uniquely named temporary test databases; its seal step can restrict PUBLIC CONNECT and TEMP privileges on other databases of this dedicated instance. This permission does not extend to any other database instance.
- C: read only aggregate historical call counts and list-price amounts on the existing M4 Compose database at `127.0.0.1:55444` using its read-only role. Do not inspect prompts, responses or secrets as evidence, print credentials, or write to, reset or restart that stack.

Use the existing M3 recall stub or a labelled double for the unmerged M8 feature. No payment-bypass or injection run, paid model call, cloud change, commit, push, pull request or merge is authorized by this message. The separate M4 application spend cap is not permission to start spending in this work unit.
