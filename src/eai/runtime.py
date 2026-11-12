"""Wires the query-time services together from the config: passages, retriever, graph, model."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from eai.answer.prompt import PromptTemplate
from eai.answer.service import AnswerService
from eai.config import Settings
from eai.graph import GraphStore
from eai.llm.client import ChatLLM, make_llm
from eai.retrieval.embed import Embedder, HashEmbedder, make_embedder
from eai.retrieval.hybrid import HybridRetriever
from eai.retrieval.rerank import Reranker, make_reranker
from eai.retrieval.router import SystemRouter
from eai.retrieval.stores import BM25Index, PassageStore, VectorIndex, read_manifest

log = logging.getLogger("eai")


def open_vector_index(settings: Settings, location: str | None = None) -> VectorIndex:
    cfg = settings.retrieval
    loc = location or cfg.vector_store
    return VectorIndex(cfg.collection, loc, url=cfg.qdrant_url, path=settings.index_dir / "qdrant")


@dataclass
class Runtime:
    settings: Settings
    store: PassageStore
    retriever: HybridRetriever
    graph: GraphStore
    answers: AnswerService
    manifest: dict
    router: SystemRouter | None = None
    guard: object | None = None  # eai.guard.Guard, shared by the C0 answers and the agent team

    def scope(self, question: str, systems: list[str] | None = None, auto: bool | None = None,
              earlier: list[str] | None = None) -> tuple[set[str] | None, dict]:
        """Sources to search, and how they were chosen: by the caller, guessed by the router, or all.

        earlier: the user's previous questions in the conversation, oldest first; a question with no
        system words of its own keeps the system they were about. Raises KeyError for an unknown system."""
        if systems:
            return self.settings.sources_for(systems), {"systems": systems, "how": "chosen"}
        use_router = self.settings.retrieval.auto_scope if auto is None else auto
        if use_router and self.router is not None:
            route = self.router.route_conversation(question, earlier or [])
            if route.system:
                how = {"systems": [route.system], "how": "guessed", "reason": route.reason}
                if route.carried_from is not None:
                    how["carried_from"] = route.carried_from
                return self.settings.sources_for([route.system]), how
            return None, {"systems": None, "how": "all", "reason": route.reason}
        return None, {"systems": None, "how": "all"}

    def close(self) -> None:
        if self.retriever.vectors is not None:
            self.retriever.vectors.close()


def build_runtime(settings: Settings, embedder: Embedder | None = None, reranker: Reranker | None | str = "config",
                  llm: ChatLLM | None | str = "config", vector_location: str | None = None) -> Runtime:
    cfg = settings.retrieval
    manifest = read_manifest(settings.index_dir)
    store = PassageStore.load(settings.index_dir)

    if embedder is None:
        built_with = manifest.get("embedder", "")
        if built_with.startswith("hash"):
            embedder = HashEmbedder(int(manifest.get("embed_dim", 384)))
        else:
            embedder = make_embedder(cfg.embedder, built_with or cfg.embed_model, settings.data_dir / "models")
            if built_with and built_with != cfg.embed_model:
                log.warning("Index was built with %s; config asks for %s. Re-run `eai ingest`.",
                            built_with, cfg.embed_model)

    if reranker == "config":
        try:
            reranker = make_reranker(cfg.reranker, cfg.rerank_model, settings.data_dir / "models")
        except Exception as exc:  # reranker download failed: hybrid search still works
            log.warning("Reranker unavailable (%s); falling back to hybrid without rerank.", exc)
            reranker = None

    vectors = open_vector_index(settings, vector_location)
    retriever = HybridRetriever(store, BM25Index(store.passages), vectors, embedder, reranker, cfg)

    if llm == "config":
        llm = make_llm(settings.llm)
    template = PromptTemplate.load(settings.prompts["answer"])
    from eai.guard import build_guard

    guard = build_guard(settings, [template.system()])
    answers = AnswerService(retriever, llm, template, settings.llm, guard)
    system_of = {src: system for system, srcs in settings.systems().items() for src in srcs}
    router = SystemRouter(store.passages, system_of) if len(settings.systems()) > 1 else None
    return Runtime(settings=settings, store=store, retriever=retriever, graph=GraphStore(settings.graph_db_url), guard=guard,
                   answers=answers, manifest=manifest, router=router)
