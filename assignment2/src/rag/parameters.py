"""Fixed RAG pipeline parameters.

ADR 0012 records why each value was chosen. `docs/sections/rag-pipeline.md`
documents the same values, and `tests/app/test_rag_docs.py` (T-DOC-03) fails
when the two disagree. Change a value only together with that document, a
rebuilt index, and a fresh corpus manifest.
"""

from __future__ import annotations

from pathlib import Path

ASSIGNMENT_ROOT = Path(__file__).resolve().parents[2]

# Corpus source: Python Enhancement Proposals at a pinned commit of python/peps.
CORPUS_NAME = "Python Enhancement Proposals (PEPs)"
CORPUS_REPOSITORY_URL = "https://github.com/python/peps"
CORPUS_COMMIT = "018ddd7eb73daef5b31ccc557cafdda97bf387ba"
CORPUS_COMMIT_DATE_UTC = "2026-10-24T16:00:19Z"
CORPUS_ARCHIVE_URL = f"https://codeload.github.com/python/peps/tar.gz/{CORPUS_COMMIT}"
PEP_URL_TEMPLATE = "https://peps.python.org/pep-{number:04d}/"

# Chunking (section-aware, then recursive character splitting inside a section).
# 1,600 / 200 was the best of the three measured candidates (ADR 0012) and was
# adopted by the owner's option A decision (ADR 0014).
CHUNK_SIZE = 1600
CHUNK_OVERLAP = 200
# Boilerplate sections that are read (the license gate uses Copyright) but never
# embedded, because every PEP repeats them and they would crowd out real content.
EXCLUDED_SECTION_TITLES = ("Copyright",)

# Retrieval.
TOP_K = 5
COLLECTION_NAME = "peps"
DISTANCE_SPACE = "cosine"
# Hybrid retrieval (ADR 0015): weighted reciprocal rank fusion of the vector and
# BM25 candidate lists. The vector search always runs; BM25 adds candidates and
# re-ranks. Values are the ADR 0015 defaults until the dev tuning record says
# otherwise.
RETRIEVAL_MODE = "hybrid"
FUSION_CANDIDATES = 20
RRF_K = 60
VECTOR_WEIGHT = 1.0
LEXICAL_WEIGHT = 1.0

# Embedding requests: inputs per request. 256 chunks of at most ~1,700
# characters stay far below the per-request token limit.
EMBEDDING_BATCH_SIZE = 256
EMBEDDING_TIMEOUT_SECONDS = 60.0
EMBEDDING_MAX_RETRIES = 2
# Price used for the pre-run cost estimate, USD per one million input tokens,
# from the provider's model page read on 2026-10-25.
EMBEDDING_PRICE_USD_PER_MILLION_TOKENS = 0.02
# Ingestion refuses to start a paid run whose estimate exceeds this bound.
INGESTION_MAX_COST_USD = 1.0

# Corpus size threshold (RAG-07, T-RAG-01): the indexed corpus must be at least
# this large, so retrieval is a real ranking problem rather than a toy.
MIN_CORPUS_DOCUMENTS = 300
MIN_CORPUS_CHUNKS = 5000

# Live retrieval acceptance (T-RAG-06): minimum hit rates at TOP_K over the
# paraphrased question set, fixed before the first measurement.
MIN_SECTION_HIT_RATE = 0.80
MIN_DOCUMENT_HIT_RATE = 0.90

# Tracked and generated paths, relative to the assignment root.
# The current tracked manifest. Manifests are immutable once written; a new chunk
# plan gets a new versioned file (ADR 0014). manifest.json is the pin-time
# version (same source files, 1,200 / 150 plan) and is kept unchanged.
CORPUS_MANIFEST_PATH = Path("data/corpus/manifest-v2.json")
SUPERSEDED_MANIFEST_PATHS = (Path("data/corpus/manifest.json"),)
GENERATED_DIR = Path("data/generated")
ARCHIVE_CACHE_DIR = GENERATED_DIR / "cache"
METADATA_DB_PATH = GENERATED_DIR / "peps.sqlite"
INDEX_MANIFEST_PATH = GENERATED_DIR / "index_manifest.json"

# Safety bounds for reading the downloaded archive.
ARCHIVE_MAX_BYTES = 64 * 1024 * 1024
PEP_FILE_MAX_BYTES = 2 * 1024 * 1024
DOWNLOAD_TIMEOUT_SECONDS = 120.0


def resolve(path: Path) -> Path:
    """Resolve an assignment-relative path; keep absolute paths unchanged."""
    return path if path.is_absolute() else ASSIGNMENT_ROOT / path
