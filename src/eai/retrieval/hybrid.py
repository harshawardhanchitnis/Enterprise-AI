"""Hybrid retrieval: BM25 + vectors fused with RRF, then an optional cross-encoder rerank.

Modes (each one is a configuration we can measure with Recall@5):
  bm25 | vector | hybrid | hybrid_rerank
Query rewriting applies to the BM25 leg and can be switched off for before/after comparisons.
De-duplication is by passage ID only, so two distinct passages from one file always survive.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from eai.config import RetrievalConfig
from eai.models import Passage
from eai.retrieval.embed import Embedder
from eai.retrieval.fusion import rrf
from eai.retrieval.rerank import Reranker
from eai.retrieval.rewrite import QueryRewriter
from eai.retrieval.stores import BM25Index, PassageStore, VectorIndex

MODES = ("bm25", "vector", "hybrid", "hybrid_rerank")
RERANK_TEXT_CHARS = 1500


@dataclass
class Hit:
    passage: Passage
    score: float
    ranks: dict[str, int] = field(default_factory=dict)


@dataclass
class SearchResult:
    query: str
    mode: str
    rewritten: str
    added_terms: list[str]
    hits: list[Hit]
    sources: list[str] | None = None  # the scope searched; None = every source
    discovery: dict | None = None  # optional production evidence planning; baseline search is unchanged
    best_rerank: float | None = None  # the cross-encoder's best score for the question (None: no reranker ran)


class HybridRetriever:
    def __init__(self, store: PassageStore, bm25: BM25Index, vectors: VectorIndex | None,
                 embedder: Embedder | None, reranker: Reranker | None, cfg: RetrievalConfig,
                 system_of_source: dict[str, str] | None = None):
        self.store = store
        self.bm25 = bm25
        self.vectors = vectors
        self.embedder = embedder
        self.reranker = reranker
        self.cfg = cfg
        self.system_of_source = system_of_source or {}
        self.rewriter = QueryRewriter(store.passages)

    def search_evidence(self, query: str, top_k: int | None = None, mode: str | None = None,
                        rewrite: bool | None = None, sources: set[str] | None = None, *, graph=None) -> SearchResult:
        """Production evidence discovery. ``search`` remains the fixed retrieval baseline for evaluations."""
        from eai.retrieval.discovery import discover

        return discover(self, query, top_k, mode, rewrite, sources, graph)

    def search(self, query: str, top_k: int | None = None, mode: str | None = None,
               rewrite: bool | None = None, sources: set[str] | None = None) -> SearchResult:
        """Search every source, or only the given ones (a question scoped to one system)."""
        mode = mode or self.cfg.default_mode
        if mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}")
        if mode == "hybrid_rerank" and self.reranker is None:
            mode = "hybrid"
        k = top_k or self.cfg.top_k
        n = max(self.cfg.candidates, k)
        use_rewrite = self.cfg.query_rewrite if rewrite is None else rewrite
        rw = self.rewriter.rewrite(query, sources) if use_rewrite else None
        bm25_query = rw.expanded if rw else query

        lexical = self.bm25.search(bm25_query, n, sources) if mode != "vector" else []
        semantic: list[tuple[str, float]] = []
        if mode != "bm25" and self.vectors is not None and self.embedder is not None:
            semantic = self.vectors.search(self.embedder.embed_query(query), n, sources=sources)

        ranks: dict[str, dict[str, int]] = {}
        for name, ranking in (("bm25", lexical), ("vector", semantic)):
            for r, (pid, _) in enumerate(ranking, start=1):
                ranks.setdefault(pid, {})[name] = r

        if mode == "bm25":
            ordered = lexical
        elif mode == "vector":
            ordered = semantic
        else:
            ordered = rrf([[p for p, _ in lexical], [p for p, _ in semantic]], k=self.cfg.rrf_k)[:n]

        best = None
        if mode == "hybrid_rerank" and ordered:
            pool = [pid for pid, _ in ordered if pid in self.store.by_id][: max(self.cfg.rerank_top, k)]
            scores = self.reranker.scores(query, [self.store.by_id[p].text[:RERANK_TEXT_CHARS] for p in pool])
            reranked = sorted(zip(pool, scores, strict=True), key=lambda x: -x[1])
            best = round(float(reranked[0][1]), 4) if reranked else None
            for r, pid in enumerate(pool, start=1):
                ranks.setdefault(pid, {})["fused"] = r
            for r, (pid, _) in enumerate(reranked, start=1):
                ranks.setdefault(pid, {})["rerank"] = r
            if self.cfg.rerank_strategy == "replace":
                ordered = reranked
            else:  # the cross-encoder is a third voter; it cannot erase strong lexical and semantic agreement
                ordered = rrf([pool, [p for p, _ in reranked]], k=self.cfg.rrf_k)

        hits = [Hit(passage=self.store.by_id[pid], score=round(score, 6), ranks=ranks.get(pid, {}))
                for pid, score in ordered[:k] if pid in self.store.by_id]
        return SearchResult(query=query, mode=mode, rewritten=bm25_query,
                            added_terms=rw.added if rw else [], hits=hits,
                            sources=sorted(sources) if sources is not None else None, best_rerank=best)
