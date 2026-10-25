"""OpenAI embeddings behind LangChain's `Embeddings` interface, with usage counts.

The official OpenAI SDK is called directly (rather than `OpenAIEmbeddings`) so
that every request reports its billed token usage, which feeds the ingestion
cost record. Inputs are sent as text; no tokenizer download is needed.
"""

from __future__ import annotations

import math
import threading
from collections.abc import Sequence
from typing import Any

from langchain_core.embeddings import Embeddings
from pydantic import SecretStr

from src.rag.parameters import (
    EMBEDDING_BATCH_SIZE,
    EMBEDDING_MAX_RETRIES,
    EMBEDDING_PRICE_USD_PER_MILLION_TOKENS,
    EMBEDDING_TIMEOUT_SECONDS,
)


class EmbeddingError(RuntimeError):
    """An embedding request failed. The message never includes credentials."""


class OpenAIEmbedder(Embeddings):
    """Embed documents and queries with one fixed OpenAI embedding model."""

    def __init__(
        self,
        api_key: SecretStr,
        model: str,
        batch_size: int = EMBEDDING_BATCH_SIZE,
        timeout: float = EMBEDDING_TIMEOUT_SECONDS,
        max_retries: int = EMBEDDING_MAX_RETRIES,
    ) -> None:
        self.model = model
        self.batch_size = batch_size
        self._api_key = api_key
        self._timeout = timeout
        self._max_retries = max_retries
        self._client: Any = None
        self._async_client: Any = None
        self._lock = threading.Lock()
        self.prompt_tokens = 0
        self.requests = 0

    def _sync(self) -> Any:
        if self._client is None:
            from openai import OpenAI

            self._client = OpenAI(
                api_key=self._api_key.get_secret_value(),
                timeout=self._timeout,
                max_retries=self._max_retries,
            )
        return self._client

    def _async(self) -> Any:
        if self._async_client is None:
            from openai import AsyncOpenAI

            self._async_client = AsyncOpenAI(
                api_key=self._api_key.get_secret_value(),
                timeout=self._timeout,
                max_retries=self._max_retries,
            )
        return self._async_client

    def _record(self, response: Any, count: int) -> list[list[float]]:
        data = sorted(response.data, key=lambda item: item.index)
        if len(data) != count:
            raise EmbeddingError("The embedding response has the wrong number of vectors.")
        usage = getattr(response, "usage", None)
        with self._lock:
            self.requests += 1
            self.prompt_tokens += int(getattr(usage, "prompt_tokens", 0) or 0)
        return [list(item.embedding) for item in data]

    def _batches(self, texts: Sequence[str]) -> list[list[str]]:
        return [list(texts[i : i + self.batch_size]) for i in range(0, len(texts), self.batch_size)]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for batch in self._batches(texts):
            try:
                response = self._sync().embeddings.create(model=self.model, input=batch)
            except Exception as error:  # noqa: BLE001 - provider errors become one type
                raise EmbeddingError(f"Embedding request failed: {type(error).__name__}") from None
            vectors.extend(self._record(response, len(batch)))
        return vectors

    def embed_query(self, text: str) -> list[float]:
        return self.embed_documents([text])[0]

    async def aembed_documents(self, texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for batch in self._batches(texts):
            try:
                response = await self._async().embeddings.create(model=self.model, input=batch)
            except Exception as error:  # noqa: BLE001 - provider errors become one type
                raise EmbeddingError(f"Embedding request failed: {type(error).__name__}") from None
            vectors.extend(self._record(response, len(batch)))
        return vectors

    async def aembed_query(self, text: str) -> list[float]:
        return (await self.aembed_documents([text]))[0]


def estimate_tokens(texts: Sequence[str]) -> tuple[int, str]:
    """Count tokens with tiktoken when its encoding is available, else estimate.

    The fallback divides characters by 3, which overestimates for this corpus
    (measured at about 4.35 characters per token), so a cost bound stays safe.
    """
    try:
        import tiktoken

        encoding = tiktoken.get_encoding("cl100k_base")
        total = sum(len(encoding.encode(text, disallowed_special=())) for text in texts)
        return total, "tiktoken cl100k_base"
    except Exception:  # noqa: BLE001 - the estimate must work offline
        return math.ceil(sum(len(text) for text in texts) / 3), "characters / 3 (upper bound)"


def cost_usd(tokens: int) -> float:
    return tokens * EMBEDDING_PRICE_USD_PER_MILLION_TOKENS / 1_000_000
