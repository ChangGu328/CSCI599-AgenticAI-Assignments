# ADR 0213: The M11 Campaign Rows Ship in docs/evidence

- Captured at (UTC): 2026-12-10T02:03:00Z
- Status: accepted by the agent under the owner's unattended M12 instruction
  (prompt record 2026-12-10T015200Z); the M11 session asked for a decision
  record before the copy is committed. The owner may reverse it in M12.
- Milestone: M12 (checks T-EVAL-10, T-REP-02, T-SRC-01).
- Source: the M11 session's answer of 2026-12-10 on the rows files; ADR 0016
  (deliverables cite only archived files); ADR 0211 item 4 (evidence copies);
  ADR 0212 (only README.md, PROCESS_LOG.md and docs/ change after the freeze).

## Context

T-EVAL-10 and T-REP-02 need one offline command in a clean copy of the
archive to regenerate the report's tables. The M11 campaign's rows files
were kept only in the M11 worktree's ignored `build/` folder, so the archive
could not regenerate anything. The M11 session checked the files' field
names: each row holds ids, the configuration, pass, class, status, park
reason, failure kind, strict success, usage, latency, trace ids, images and
build id; its oracle verdict is six match flags, with no gold, expected or
answer value; every file is ASCII with no local path, project id or number,
address or service URL. The rows carry held-out task ids and run ids, a class
of content that main already holds in `evals/manifests/m11-closing.json` and
the judge outputs, but `docs/evidence/m11-campaign-rows/` is a new location.

## Decision

1. The 24 rows files, the 6 session files of the FULL-S and ABL-MEM
   sequences and the 3 subset id lists are copied byte-identically to
   `docs/evidence/m11-campaign-rows/` (p1/, p2/, p3/, subsets/), 33 files,
   about 3 MB. All 30 rows and session files equal the SHA-256 that
   `evals/manifests/m11-closing.json` pins; the 3 subset lists equal the
   digests named in the tables file.
2. Not copied: the subset manifest `subsets.json` (it lists the sealed gold
   and meta file paths with their digests, and the regeneration does not read
   it) and the run, start-up and image logs beside the rows (not scanned).
3. The report's regeneration command reads these copies. Rerun on
   2026-12-10, it wrote the tables file byte for byte (SHA-256 c4a58888).

## Alternatives

- Leave the rows out and state the gap: T-EVAL-10 and T-REP-02 would fail.
- Ship them under `evals/`: a change of `evals/` after the freeze breaks
  T-SRC-01 (ADR 0212).

## Consequences

- Grading risk: lower; the report's tables can be regenerated from the
  archive alone.
- Technical risk: low. The files are pinned by digest and checked before
  copying; the archive grows by about 3 MB to about 13 MB.
