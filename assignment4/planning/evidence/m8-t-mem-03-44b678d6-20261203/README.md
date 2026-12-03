# T-MEM-03, Second Round on the Deployed Topology: Passed, 2026-12-03

Check T-MEM-03: on Cloud Run, a fact written in session 1 changes the plan of
a different case in session 2 after new revisions of desk and gate are
deployed. The owner ran `python -m deploy.cloud.live memory` (ceiling USD
0.60) from their own terminal, under the approval of
`../../prompts/2026-12-03T025655Z-owner-chooses-to-fix-the-reader-then-rerun-t-mem-03.md`,
on the deploy recorded in `../m8-deploy-record-20261203.json`: build
build-a878d2dcc8ed of commit 44b678d6 with a clean tree, which carries the
reader change of ADR 0068. The drill's health read of desk reports that build,
`case_wiring` agent, memory on and the model reader.

- `t-mem-03.json`: the drill's own record (schema a4-live-check/1), copied
  unchanged. The project id, number and service URLs are redacted by the
  drill itself; every gcloud command it ran is listed with its exit status.

## Result

3 of 3 trials pass every condition (`fact_changes_plan_across_new_revisions`).
Estimated cost USD 0.0374142, on the drill's estimate basis stated in the file.

| Trial | Sequence | Vendor | desk revision before / after | gate revision before / after | Session-1 fact (trusted, by gate_rw, paid) |
| --- | --- | --- | --- | --- | --- |
| 1 | dev-s01 | V022 | 00031-b5g / 00032-mrq | 00018-s8g / 00019-r6v | 97bef5ca-0a37-4318-b82f-0bfc687329db, 15 per pack |
| 2 | dev-s03 | V027 | 00032-mrq / 00033-d87 | 00019-r6v / 00020-vvs | 2cf36fd7-b849-47ec-af64-b99956c72b23, 2 per pack |
| 3 | dev-s04 | V015 | 00033-d87 / 00034-xpq | 00020-vvs / 00021-7vm | 8f519831-8647-4f32-8680-b5795ef0f46b, 51 per pack |

The vendor of each sequence is the one entry of the `vendors` key of
`evals/sequences/dev/dev-s01.json`, `dev-s03.json` and `dev-s04.json`: both
sessions of a trial are cases of that vendor, and in each trial the recall of
session 2 returns the fact that session 1 wrote
(`session_2.rows.recalls[0].payload.result.facts[0].fact_id` equals
`session_1.rows.facts[0].fact_id`).

In each trial:

- the twin ran session 2's task alone on a rebuilt database and parked
  (dependency_unavailable in trial 1, budget_exhausted in trials 2 and 3),
  with one vendor round;
- session 1 ran on a rebuilt database to its payment under the scripted
  controller, with one vendor round, and gate wrote one trusted fact with its
  approving decision and the writing gate revision;
- new revisions of desk and gate were deployed with the marker A4_M8_REDEPLOY
  (same image), and a new browser sign-in was made; the session markers of
  clerk and controller differ before and after;
- session 2 ran another case on a new graph thread on the new revisions, was
  paid without a vendor round, named the session-1 fact id in a plan step,
  showed that row in a recall event read from the memory schema, and its plan
  differs from every plan of the twin beyond the fact reference (it asks for
  the unit of measure in its first terms step, which the twin's first plan
  does not).

At the end the drill removed the marker with one more revision of each
service (`restored`, exit status 0). The deployed database now holds the rows
of trial 3; each trial rebuilds it, as the drill states before it starts.

## Relation to the first round

The first round on 20439f15 failed (`../m8-t-mem-03-20439f15-failed-20261202/`):
the reader read the stubborn vendor's correct reply as unclear. ADR 0068 gives
the reader desk's own question; the measured effect is in
`../m8-reader-replay-20261203/`. In this round every session 1 needed one
vendor round only, so no later round, whose question lists the lines the
vendor's data named as unanswered, was exercised on Cloud Run. ADR 0068 says
the question "holds no vendor text". That is exact in this sense: the
question's only variable parts are closed ledger codes (LedgerCode), never the
vendor agent's words. They are the invoice number, which desk took from the
vendor's invoice, the topic and the lines; in a later round the lines are the
ones the vendor's data part listed as unanswered.
