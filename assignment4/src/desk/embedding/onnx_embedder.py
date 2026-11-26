"""The pinned embedder: the model's tokenizer and an ONNX Runtime session, in process.

Both files are read once and checked against their pins (desk.embedding.pins) before anything is
loaded from them; the tokenizer and the session are then built from those same bytes, so a file
that changes after the check is never loaded. Nothing here opens a network connection: the
tokenizer comes from tokenizer.json and the session from model.onnx, both local.

As the model card specifies: WordPiece tokens truncated at 256, the token embeddings of the last
hidden state averaged with the attention mask as weights, then scaled to unit length. Padding is to
the longest text of a batch; the mask keeps padding out of the average.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any, Final

import numpy as np
import onnxruntime  # type: ignore[import-untyped]
from tokenizers import Tokenizer

from . import pins

BATCH_SIZE: Final = 32
# The model's inputs and output (read from the pinned model.onnx).
INPUT_NAMES: Final = ("input_ids", "attention_mask", "token_type_ids")
OUTPUT_NAME: Final = "last_hidden_state"
PAD_TOKEN: Final = "[PAD]"


def mean_pool_normalize(hidden: Any, mask: Any) -> Any:
    """Mean of the token vectors where the mask is 1, scaled to unit length (float32, one row per text)."""
    weights = np.asarray(mask, dtype=np.float32)[:, :, None]
    summed = (np.asarray(hidden, dtype=np.float32) * weights).sum(axis=1)
    counts = np.clip(weights.sum(axis=1), 1e-9, None)
    pooled = summed / counts
    norms = np.clip(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-12, None)
    return (pooled / norms).astype(np.float32)


class OnnxEmbedder:
    """all-MiniLM-L6-v2 at the pinned revision, as 384-dimensional unit vectors."""

    label: str = pins.MODEL_LABEL
    dimension: int = pins.DIMENSION

    def __init__(self, contents: dict[str, bytes]) -> None:
        """Build from the checked bytes of pins.read_verified; use from_directory instead."""
        tokenizer = Tokenizer.from_str(contents[pins.TOKENIZER_FILE.name].decode("utf-8"))
        tokenizer.enable_truncation(max_length=pins.MAX_TOKENS)
        pad_id = tokenizer.token_to_id(PAD_TOKEN)
        tokenizer.enable_padding(pad_id=0 if pad_id is None else pad_id, pad_token=PAD_TOKEN)
        self._tokenizer = tokenizer
        options = onnxruntime.SessionOptions()
        # One thread each: the vectors are then the same on every run of the same machine.
        options.intra_op_num_threads = 1
        options.inter_op_num_threads = 1
        self._session = onnxruntime.InferenceSession(
            contents[pins.MODEL_FILE.name], sess_options=options, providers=["CPUExecutionProvider"]
        )
        names = tuple(item.name for item in self._session.get_inputs())
        if set(names) != set(INPUT_NAMES):
            raise pins.WeightsError(f"model.onnx takes the inputs {names}; the embedder feeds {INPUT_NAMES}")

    @classmethod
    def from_directory(cls, directory: Path) -> OnnxEmbedder:
        """Check both pinned files in directory, then load them; WeightsError when a check fails."""
        return cls(pins.read_verified(directory))

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """One unit vector of DIMENSION floats per text, in order."""
        vectors: list[list[float]] = []
        for start in range(0, len(texts), BATCH_SIZE):
            batch = list(texts[start : start + BATCH_SIZE])
            encodings = self._tokenizer.encode_batch(batch)
            ids = np.array([encoding.ids for encoding in encodings], dtype=np.int64)
            mask = np.array([encoding.attention_mask for encoding in encodings], dtype=np.int64)
            types = np.array([encoding.type_ids for encoding in encodings], dtype=np.int64)
            (hidden,) = self._session.run(
                [OUTPUT_NAME], {"input_ids": ids, "attention_mask": mask, "token_type_ids": types}
            )
            pooled = mean_pool_normalize(hidden, mask)
            vectors.extend([float(value) for value in row] for row in pooled)
        return vectors
