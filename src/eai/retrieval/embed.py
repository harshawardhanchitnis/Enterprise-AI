"""Embedding back-ends. fastembed runs ONNX models on CPU (no GPU or PyTorch); the hashing
embedder is deterministic and offline, for tests and CI."""

from __future__ import annotations

import hashlib
import math
from pathlib import Path
from typing import Protocol

from eai.retrieval.tokenize import tokenize


class Embedder(Protocol):
    name: str
    dim: int

    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


class HashEmbedder:
    """Feature-hashed bag of identifier tokens. Not semantic, but stable and fast."""

    def __init__(self, dim: int = 384):
        self.dim = dim
        self.name = f"hash-{dim}"

    def _vec(self, text: str) -> list[float]:
        v = [0.0] * self.dim
        for tok in tokenize(text):
            h = int.from_bytes(hashlib.blake2b(tok.encode(), digest_size=8).digest(), "little")
            v[h % self.dim] += 1.0 if (h >> 63) & 1 else -1.0
        norm = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / norm for x in v]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vec(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vec(text)


class FastEmbedEmbedder:
    def __init__(self, model: str, cache_dir: Path | None = None):
        from fastembed import TextEmbedding

        self._model = TextEmbedding(model_name=model, cache_dir=str(cache_dir) if cache_dir else None)
        self.name = model
        self.dim = len(next(iter(self._model.embed(["probe"]))))

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [v.tolist() for v in self._model.embed(texts, batch_size=32)]

    def embed_query(self, text: str) -> list[float]:
        return next(iter(self._model.query_embed(text))).tolist()


def make_embedder(kind: str, model: str, cache_dir: Path | None = None) -> Embedder:
    if kind == "hash":
        return HashEmbedder()
    if kind == "fastembed":
        return FastEmbedEmbedder(model, cache_dir)
    raise ValueError(f"Unknown embedder '{kind}' (use 'fastembed' or 'hash')")
