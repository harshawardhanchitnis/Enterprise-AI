"""Recall@k harness for retrieval. Each labelled query lists the passages (by symbol) that answer it.

Run every configuration on the same queries so changes can be compared before and after, as the
capstone's retrieval evidence requires (Recall@5 on 30+ labelled queries, before and after one change).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from eai.retrieval.hybrid import HybridRetriever


@dataclass
class LabelledQuery:
    id: str
    query: str
    relevant: list[str]
    tags: list[str]
    system: str | None = None  # the system the question is about, for scoped evaluation
    history: list[str] = field(default_factory=list)  # earlier questions in the conversation, oldest first


def load_queries(path: Path) -> list[LabelledQuery]:
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.lstrip().startswith("//"):
            raw = json.loads(line)
            out.append(LabelledQuery(raw["id"], raw["query"], raw["relevant"], raw.get("tags", []),
                                     raw.get("system"), raw.get("history", [])))
    return out


def evaluate(retriever: HybridRetriever, queries: list[LabelledQuery], configs: list[tuple[str, bool]],
             k: int = 5, systems: dict[str, list[str]] | None = None, router=None,
             use_history: bool = True) -> dict:
    """Scope of each query: with ``router``, the system it guesses (or all, when it abstains); with
    ``systems`` alone (system -> sources), the query's labelled system, as if the user had picked it;
    with neither, every source."""
    rows = []
    for mode, rewrite in configs:
        per_query = []
        for q in queries:
            if router is not None:
                guess = router.route_conversation(q.query, q.history if use_history else []).system
                sources = set(systems[guess]) if guess else None
            else:
                guess = q.system if systems else None
                sources = set(systems[q.system]) if systems and q.system else None
            res = retriever.search(q.query, top_k=k, mode=mode, rewrite=rewrite, sources=sources)
            got = [h.passage.symbol for h in res.hits]
            found = [r for r in q.relevant if r in got]
            first = next((i for i, s in enumerate(got, start=1) if s in q.relevant), None)
            per_query.append({"id": q.id, "recall": len(found) / len(q.relevant), "hit": bool(found),
                              "rr": 1.0 / first if first else 0.0, "missing": [r for r in q.relevant if r not in got],
                              "top": got, "scope": guess})
        n = len(per_query) or 1
        rows.append({
            "config": f"{res.mode if queries else mode}{'+rewrite' if rewrite else ''}",
            "mode": mode, "rewrite": rewrite,
            f"recall@{k}": round(sum(r["recall"] for r in per_query) / n, 3),
            f"hit@{k}": round(sum(r["hit"] for r in per_query) / n, 3),
            "mrr": round(sum(r["rr"] for r in per_query) / n, 3),
            "queries": per_query,
        })
    return {"k": k, "n_queries": len(queries), "run_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "results": rows}
