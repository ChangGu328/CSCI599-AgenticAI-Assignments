# Replace Account-Like Fixture Values with Non-Routable Labels

- Captured at (UTC): 2026-11-29T09:38:36Z
- Source: project owner, answer to the M4 session's privacy decision dialog.
- Capture mode: faithful English translation from Chinese; the answer preceded this clock reading.
- Milestone: M4; fixture privacy and local regression checks.

## Translated request

Asked whether to replace the inherited fixture's bank-like identifiers with clearly non-routable text placeholders, the owner chose "Replace and recheck" rather than keeping the original fixture.

## Agent interpretation

Remove the two account-like literal values at their definition. Do not conceal them by re-encoding or splitting them, change a financial check, relax a scanner or change the acceptance threshold. Re-run the static deployment privacy check. This is data minimization only; it is not permission to execute an attack, and a passing privacy test is not a differential sensitivity result. Do not reproduce the original literal values in evidence.
