# Corpus Manifests

Both files pin the same 745 source files of `python/peps` at commit
`018ddd7eb73daef5b31ccc557cafdda97bf387ba`, with the same per-file SHA-256
digests and license classes. Manifests are never overwritten, because
evidence cites them by digest. A new chunk plan gets a new versioned file.

| File | Status | Chunk plan |
| --- | --- | --- |
| `manifest-v2.json` | current; read by ingestion (`src/rag/parameters.py` `CORPUS_MANIFEST_PATH`) | 1,600 / 200, 16,591 chunks (ADR 0014) |
| `manifest.json` | superseded; kept unchanged as ADR 0012 evidence | 1,200 / 150, 19,460 chunks (pin-time starting point) |

Rebuild or check with `uv run --frozen python -m src.rag.corpus verify --refresh`.
