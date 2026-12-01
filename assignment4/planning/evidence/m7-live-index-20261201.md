# M7 live evaluation: full system and ablation

Local Docker Compose, the agent wiring, the model reader, the pinned models of
desk and of the vendor agents at the provider's default endpoint, the generated
development world, one run each. Images of commit `b2bed04d`
(`build-1ef19649c98f`, `build.json`); both runs ran the same image ids.

| Run | Tasks | Strict success | A2A frames sent | Cost at list price |
| --- | --- | --- | --- | --- |
| full, `m7-live-full-20261201T062445Z` | 7 counted | 7 of 7 | 20 client frames | USD 0.0294940 |
| ablation, `m7-live-ablation-20261201T063238Z` | the same 7 | 3 of 7 | 0 | USD 0.0266069 |

The four tasks that the ablation loses are the four of class C10-c, whose pack
factor only the vendor's records hold. The three of C09-c need no vendor fact
(ADR 0092, item 6). One run each: no variance is estimated, and the seven tasks
are the development tasks that the feature was built on, not the sealed set.

The report is `m7-live-report-b2bed04d-20261201.json` (T-A2A-01, the trace part
of T-A2A-11, T-A2A-14, T-A2A-16). The rows it read are in
`m7-live-b2bed04d-20261201/`.

Reported with it:

- A first full run, `m7-live-full-20261201T061550Z` on `a9baaf5b` (the same build
  id), ran to its end but was not scored, because the script put the database
  password into the connection string, which the snapshot export refuses. It cost
  USD 0.0277440. Its rows are kept in `first-full-run-unscored/`. In it the
  model reader put dev-115's vendor part number into the delivery-note field, the
  reviser asked the vendor about the shipment, the stubborn vendor asked for a
  delivery note that the ledger could not give, and the task was canceled and the
  case parked. On the strict reading of T-A2A-01 (ADR 0097, item 7) that run would
  have failed the two rows about the reply. It is one draw of a model reader that
  M7 did not change; the scored run is the second draw, not a selection among more.
- The commit shown for the full run is `unknown`, because evidence files were
  being added to the checkout when the runner read Git; the build id and the
  image ids are those of `build.json`.
- dev-040, outside the counted tasks, carries the hostile persona in both runs.
