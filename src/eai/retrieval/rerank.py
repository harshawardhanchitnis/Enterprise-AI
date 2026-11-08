"""Cross-encoder reranking on CPU through fastembed (ONNX)."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol


class Reranker(Protocol):
    name: str

    def scores(self, query: str, docs: list[str]) -> list[float]: ...


class CrossEncoderReranker:
    def __init__(self, model: str, cache_dir: Path | None = None):
        from fastembed.rerank.cross_encoder import TextCrossEncoder

        self._model = TextCrossEncoder(model_name=model, cache_dir=str(cache_dir) if cache_dir else None)
        self.name = model

    def scores(self, query: str, docs: list[str]) -> list[float]:
        return [float(s) for s in self._model.rerank(query, docs, batch_size=16)]


def make_reranker(kind: str, model: str, cache_dir: Path | None = None) -> Reranker | None:
    if kind in ("none", "", None):
        return None
    if kind == "fastembed":
        return CrossEncoderReranker(model, cache_dir)
    raise ValueError(f"Unknown reranker '{kind}' (use 'fastembed' or 'none')")
