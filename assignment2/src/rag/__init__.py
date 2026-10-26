"""Retrieval-augmented generation over the pinned PEP corpus (M2).

Stages: corpus (fetch, verify, license gate) -> pep (parse) -> chunking ->
embeddings -> store (embedded Chroma) -> retriever (top-k) -> chain (LCEL
augmentation and generation) -> citations (post-check). `ingest` runs the build.
"""
