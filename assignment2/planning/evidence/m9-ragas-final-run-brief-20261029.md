# Run Brief: RAGAS on the Final Build (Once, All Four Configurations, Cap USD 30)

- Written at (UTC): 2026-10-29T01:32:03Z, before the run.
- Approval: the owner's decision of 2026-10-29T01:27:49Z
  (`planning/prompts/2026-10-29T012749Z-docs-merge-and-ragas-rerun.md`).
- Branch: `a2/m9-ragas-final`, from origin/main d3ffe93. The run starts from a clean tree
  at the commit that adds this brief.

## What is scored

- **The final build.** The application files the run records (the ADR 0071 production
  set: `src/` outside `src/eval/`, `static/`, `data/corpus/`, `main.py`, `uv.lock`,
  `requirements.txt`; 78 files) have the digest
  `2613d8dc4a24d9409bd36def66ad7d68faf667ac8b0569c8bb6d59e33c4836b3`. That equals the
  digest of the same set at commit C = 8016915, from which the deployed image
  `sha256:4bed118e...` was built: checked before the run, no file differs. The
  runner's set and `scripts/package_source.py` `is_application` select the same 78
  files.
- **The frozen set v2**, `evaluation/m9/ragas_questions_v2.json`, SHA-256
  `20995cfb698a893894ea375bc12b2077b59b1c93b3c27556aca064a4981c8a1b`, with its freeze
  record `planning/evidence/m9a-ragas-set-freeze-v2-20261028.json`.

## Method (unchanged from the first run, `m9a-ragas-run-20261028T060521Z.json`)

- The runner `src/eval/ragas_eval.py`, with no change to `src/eval/` or
  `src/llm/pricing.py` since the first run's M9 merge, except `live_render.py`, which
  plays no part in it.
- Four configurations, run at once (`--parallel`): `routed`, `forced-openai`,
  `forced-anthropic`, and `forced-google`.
- Judges: Anthropic `claude-sonnet-5-5` and OpenAI `gpt-6-sol`, wrapped with
  `bypass_temperature` and `bypass_n`, one pass per provider at a time; answer
  relevance embeddings `text-embedding-3-small`. The headline judge of each sample is
  from a provider other than its writer's.
- Rules: NaN, failure, and refusal as in ADR 0061 and 0062; a judge output that cannot
  be parsed is NaN and is not rerun; the run stops on an infrastructure failure of a
  judge, an unmetered judge call, a graph error, or the cap.
- Cap USD 30 (`--max-usd 30`). The runner keeps a margin of USD 3, so no turn or judge
  pass starts once the exposure would pass USD 27.
- Battery floor 20 percent (`--battery-floor 20`); the Mac is on AC at 100 percent
  and a sleep-prevention assertion is held.

## Cost

- `--plan`: USD 29.76 estimated (answers 5.60, judges 24.16): 100 graph turns,
  200 judge passes, about 3,824 judge LLM calls.
- The same plan's first run spent USD 19.63 (answers about 2.83, judges 16.80).
  Answers on the final build cost about 26 percent more per question live; a repeat
  is expected at about USD 21 to 23.
- Risk: the estimate is above the USD 27 stop. If spending ran to the estimate, the
  run would stop at the cap with part of the judge passes not run. The run would then
  be reported as stopped, and the first run's results would stay in the documents.

## Records

- Report: `planning/evidence/m9-ragas-final-run-20261029.json`.
- Samples: `evaluation/m9/ragas_final_run_20261029_samples.json` (the progress file
  beside it is removed when the run completes).
- Both are recorded unchanged. The first run's records stay as history and are not
  edited.
