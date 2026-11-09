"""Baseline C0: a fixed retrieve -> prompt -> generate pipeline with no agent decisions.

It streams three kinds of events: ``retrieval`` (the evidence, before any token), ``token`` and
``done`` (citations checked in code). This pipeline stays in the repository as configuration C0 for
experiment E1 once the LangGraph agent team exists.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator

from eai.answer.citations import check_citations
from eai.answer.prompt import PromptTemplate, build_messages
from eai.config import LLMConfig
from eai.llm.client import ChatLLM
from eai.models import Passage
from eai.retrieval.hybrid import HybridRetriever, SearchResult


def passage_summary(p: Passage, handle: str, score: float, ranks: dict) -> dict:
    return {"handle": handle, "id": p.id, "source": p.source, "path": p.path, "layer": p.layer, "kind": p.kind,
            "symbol": p.symbol, "start_line": p.start_line, "end_line": p.end_line, "commit": p.commit,
            "commit_date": p.commit_date, "score": score, "ranks": ranks, "excerpt": p.text[:700]}


def extractive_answer(question: str, handles: dict[str, Passage]) -> str:
    if not handles:
        return "I found no indexed evidence for that question, so I can't answer it from the sources."
    lines = ["No language model is configured, so here are the most relevant passages for your question:", ""]
    for handle, p in list(handles.items())[:5]:
        body = [ln.strip() for ln in p.text.split("\n\n", 1)[-1].splitlines() if ln.strip()]
        snippet = next((ln for ln in body if not ln.startswith(("@", "//", "/*", "*", "--", "#", "```"))), "")
        snippet = snippet.replace("`", "")
        lines.append(f"- `{p.symbol}` ({p.layer}, {p.path} lines {p.start_line}-{p.end_line}) [{handle}]")
        if snippet:
            lines.append(f"  > {snippet[:160]}")
    lines += ["", "Add OPENROUTER_API_KEY to .env (free models only) or set `llm.provider: ollama` in "
              "config/settings.yaml to get written answers."]
    return "\n".join(lines)


class AnswerService:
    def __init__(self, retriever: HybridRetriever, llm: ChatLLM | None, template: PromptTemplate, llm_cfg: LLMConfig):
        self.retriever = retriever
        self.llm = llm
        self.template = template
        self.llm_cfg = llm_cfg

    @property
    def model_name(self) -> str:
        return self.llm.name if self.llm else "extractive-fallback"

    async def stream(self, question: str, history: list[dict] | None = None, top_k: int | None = None,
                     mode: str | None = None, sources: set[str] | None = None,
                     scope: dict | None = None) -> AsyncIterator[tuple[str, dict]]:
        t0 = time.perf_counter()
        result: SearchResult = await asyncio.to_thread(self.retriever.search, question, top_k, mode, None, sources)
        handles = {f"S{i}": h.passage for i, h in enumerate(result.hits, start=1)}
        yield "retrieval", {
            "mode": result.mode, "rewritten": result.rewritten, "added_terms": result.added_terms,
            "sources": result.sources, "scope": scope or {"systems": None, "how": "all"},
            "passages": [passage_summary(h.passage, f"S{i}", h.score, h.ranks)
                         for i, h in enumerate(result.hits, start=1)],
        }

        parts: list[str] = []
        if self.llm is None:
            text = extractive_answer(question, handles)
            for token in text.split(" "):
                parts.append(token + " ")
                yield "token", {"text": token + " "}
        else:
            messages = build_messages(self.template, question, handles, history, self.llm_cfg.context_window)
            async for token in self.llm.stream(messages, self.llm_cfg.temperature, self.llm_cfg.max_tokens):
                parts.append(token)
                yield "token", {"text": token}

        answer = "".join(parts).strip()
        yield "done", {
            "citations": check_citations(answer, handles),
            "model": self.model_name,
            "prompt": f"{self.template.id}@v{self.template.version}",
            "elapsed_ms": int((time.perf_counter() - t0) * 1000),
            # which model actually served the answer, its token use and the cost OpenRouter reported
            "llm_call": dict(getattr(self.llm, "last_call", {}) or {}) if self.llm else None,
        }
