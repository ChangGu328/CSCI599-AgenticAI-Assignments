# Coordinator Instruction: Fix the Review Findings on 966e939 (K1 to K38)

- Captured at (UTC): 2026-10-28T01:33:03.752446+00:00
- Source: the coordinating Claude Code session, as a cross-session message to this
  M7 session after its independent export check and adversarial review of
  `a2/m7-container` at `966e939`. This is the coordinator's instruction, not an
  owner decision; no owner quote was relayed with it.
- Capture mode: paraphrase of the coordinator's English message. The full review
  output stays outside the repository (the coordinator's scratchpad, read-only for
  this session); the findings are cited by their IDs K1 to K38.
- Relevant milestone: M7. Requirements DEP-03, DEP-10, UI-08, SEC-01; checks T-CON-01,
  T-CON-02, T-SEC-02 (image part).
- Working branch: `a2/m7-container`, head `07a6479` when captured.

## Instruction (paraphrase)

- The export checks passed (pytest 738 passed, 1 skipped; Gitleaks clean apart from
  the known 246 without the baseline). The review (79 agents, two verifiers per
  finding, a critic) found nothing blocking but several confirmed gaps.
- Fix them on top of `07a6479`. Each fix needs a check that fails on the code
  before it (a mutation or a probe), small commits naming the K ID, no history
  rewrite, ADRs in this session's range.
- Highest priority:
  - K13/K18: Gitleaks skips SQLite, ELF, zip, and gzip files by content type, so the
    two databases in `/app` are never scanned and the coverage probe cannot see the
    skip. Scan the databases' text content, and make the coverage probe plant a fake
    key inside a SQLite file.
  - K27: the keys scenario must assert real success (providers reachable, Tavily
    discovery ok, and with paid turns, turns that answer).
  - K29: define and run the repeat of the native acceptance checks against the
    container: the offline suites in the image, plus the M5 8-turn live set in keyed
    run B, compared with the native results.
  - K14/K20: the real-credential run needs a real-value leak check. Check the
    captured output (logs, `/health`, SSE frames, `docker inspect`) against the
    actual key values in memory, without printing them, because Gitleaks misses
    Tavily keys. A missing or failing Gitleaks must fail the check.
  - K26/K28/K2/K37: verify the linux/amd64 build too (layer scan and in-image suite,
    emulation is fine), give `suite` a platform, assert the image platform, and
    reword the claim that the image M7 verifies is the image M8 deploys.
  - K16/K19: build the suite context from `git ls-files` or an allowlist, tested
    with a planted ignored `.env`.
- Next: K1/K9 (an init so SIGTERM during startup is not dropped, exit code 143, a
  `sigterm-during-startup` scenario), K4/K15 (never-lists mirroring the `.gitignore`
  credential patterns, case-insensitive), K5, K10/K35, K11/K38/K32 (memory records:
  about 600 MiB baseline after the first turn, charge the index copy-up), K21 (a run
  that sets PORT), K22 (installed packages against `requirements.txt`), K23, the
  record corrections K30/K34/K36 as superseding records, the nits K3/K6/K25, and the
  disputed K7/K17/K24/K31 (fix the cheap ones or record why not).
- Not this session's: K8 (an open stream dropped at SIGTERM without `error`/`done`)
  and K12 (`mkdtemp` in `store.py`) go to the M6 session. The `stream-at-sigterm`
  assertion stays strict, so it fails until M6's fix lands.
- After the fixes, rerun the provisional set and report the head. Keyed run B still
  waits for the M6 merge.

## Effect

- The fixes follow these records; ADR 0055 records the decisions and corrections.
- The real-value leak check changes this session's earlier rule "never compare any
  key's value": the coordinator, who set that rule in this session's brief, now
  directs a comparison in memory. This session keeps the values out of its own
  process: a helper container started with the same `--env-file` reads the
  captured texts on stdin and prints only one boolean per variable name.
