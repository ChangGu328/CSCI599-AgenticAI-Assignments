# A-6 variants log (scratch, every variant that ran on any world)

All counts: vendor_and_date filters, gold section found, out of the question count.

## Before the strict reading (first work unit)
- V0 (round-2 rule "first", round 2 excludes round-1 sections, final list = RRF fusion of both rounds' top 5):
  - demo (28): either 28, round 2 26, fused 23  (after earlier demo-only drafts: item sentence as query, no exclusion: fused 18)
  - DEV (40), run twice (2026-11-25, identical): either 37, round 1 6, round 2 31, fused 33. Per-question dev results were read.

## Strict-reading candidates, fixed on design worlds before any dev run
Design worlds: demo (28 questions), scratch design world seed 272881335389611897921713038325962463702 (40 questions).
- V0: first, exclude, fused     -> demo final 23/28, design final 32/40 (either 28/28, 39/40)
- V1: first, no exclusion, round-2 list -> demo final 26/28, design final 37/40 (fused 23/28, 36/40)
- V2: topic, no exclusion, round-2 list -> demo final 26/28, design final 37/40
- V3: topic, exclude, fused     -> demo final 23/28, design final 32/40
Gate variant fixed: V1 (rules.json sha256 1182508c88584b9b07b5689e3c70881eb95a33e66567d2d72e340142c57b7b92 at 2026-11-25T06:31:47Z, before the dev run).

## Dev run of V0 to V3 (one run, all variants)
Database a4_fresh_fbf63438666f (dropped), embed and measure with outbound network denied except localhost.
Result: a6-result-dev-strict.json (rules.json sha256 1182508c...7b92, the pre-dev digest).
- V0: round 1 6, round 2 31, either 37, fused 33, final 33   (reproduces the first run)
- V1 (GATE): round 1 6, round 2 35, either 36, fused 34, final 35  -> strict gate FAILS (35 < 36)
- V2: round 1 6, round 2 35, either 36, fused 34, final 35
- V3: round 1 6, round 2 31, either 37, fused 33, final 33
Gold-derived subset (26), final list: V0 21, V1 23, V2 23, V3 21.
Diagnostics, final/either: vendor filter only V1 27/28, V0 23/29; no filter V1 1/1, V0 0/1.
V1 misses: Q09 (freight, wrong pointer sentence), Q16 (unit price, line query misses), Q25 (freight, round 1 rank 1 but
round 2 followed another pointer), Q31 and Q32 (freight, no pointer sentence in round 1, gold not in round 1).
Note: for a question whose round 2 repeats round 1, V0's excluding round 2 returns round 1's ranks 6 to 10, so V0's
either-round count is in effect a top 10 for those questions (Q31).
No further variant was designed or run on the development world (coordinator rule 4).

## Hybrid phase (owner's choice, prompt record 2026-11-25T06:36:22Z)
New design world E: seed 212064817448896139741685959184409343905, profile dev, scratch only;
world manifest sha256 a9b30cb1d5fc3614b620a092efef10e5ce0211af13a341b2f377144669cd1fd8,
corpus manifest sha256 d14dac732cbc7570113181eaa08c24ba9f80749ad55efefe946f04a87276d14a,
seed-run record sha256 d1e3018fa066df5e0003496422f7065be6fdc791903f5c7e4db818925cf2059a.
Design runs (final list, vendor_and_date), first batch (V0-V3, L1, H1, H2):
- E:    V0 31, V1 36, V2 36, V3 31, L1 37, H1 34, H2 34  (/40)
- D:    V0 32, V1 37, V2 37, V3 32, L1 37, H1 38, H2 38  (/40)
- demo: V0 23, V1 26, V2 26, V3 23, L1 28, H1 28, H2 28  (/28)
H1/H2 on E lost freight clauses that round 1 had found (Q24, Q32) by following the price-basis pointer.
Second batch adds the need form of the round-2 rule (V4 vector, H3 hybrid):
- E: V4 36, H3 37; D: V4 37, H3 38; demo: V4 26, H3 28.
Gate variant fixed: H3 (rules.json sha256 c45137977b53f7587baa66eed06ff0f7c27fdf6302d24fce3148dbfb565f8c29 at 2026-11-25T06:43:11Z, before the dev run).
Variants for the single dev run: V0, V1, V2, V3, L1, H1, H2, V4, H3 (all fixed above).

## Dev run (hybrid phase, single run)
Database a4_fresh_f91849ae57eb (created 2026-11-25T06:43:32Z, after the digest; dropped). Embed and measure with outbound
network denied except localhost. Result: a6-result-dev-hybrid.json, rules sha256 c4513797...8c29 (the pre-dev digest).
Counts vendor_and_date (final, fused, either, round 2, round 1) /40; gold-derived subset final /26:
- V0: 33, 33, 37, 31, 6  | 21
- V1: 35, 34, 36, 35, 6  | 23
- V2: 35, 34, 36, 35, 6  | 23
- V3: 33, 33, 37, 31, 6  | 21
- V4: 35, 34, 35, 35, 6  | 23
- L1: 37, 37, 37, 37, 11 | 24  (diagnostic; never the gate)
- H1: 36, 36, 37, 36, 10 | 23
- H2: 36, 36, 37, 36, 10 | 23
- H3 (GATE): 37, 36, 37, 37, 10 | 24  -> strict gate PASSES (37 >= 36)
Corpus, weights and near-duplicate conditions pass (40 of 40 with a near-duplicate, 40 agree with stored pairs).
H3 misses: Q09, Q32 (freight, no pointer of the need in round 1, gold not in round 1), Q16 (unit price line query).
No further variant was run on the development world.
