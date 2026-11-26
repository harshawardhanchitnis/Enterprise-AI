"""Was the gold source retrieved at all? (fewer made-up claims, step 7)

Many made-up claims come from missing evidence: the model writes around a gap. For each golden case of a split, the
production evidence discovery runs as the app runs it (no model) and the report says whether every ``must_cite`` path
is among the passages the writer would see, plus the best cross-encoder score (the abstain rule's input).
``eai eval-recall --split dev``. Development data only by default; held-out cases are for final measurements.
"""

from __future__ import annotations

import json
from pathlib import Path


def gold_recall(runtime, settings, cases: list[dict]) -> dict:
    rows = []
    for c in cases:
        sources = settings.sources_for([c["system"]]) if c.get("system") else None
        result = runtime.retriever.search_evidence(c["question"], None, None, None, sources, graph=runtime.graph)
        paths = [h.passage.path.replace("\\", "/") for h in result.hits]
        # "sandbox/<system>" is a query result from the sample database: tools produce it, search never does
        want = [w for w in c.get("must_cite") or [] if not w.startswith("sandbox/")]
        missing = [w for w in want if not any(w in p for p in paths)]
        rows.append({"id": c["id"], "refuse": bool(c.get("refuse")), "best_rerank": result.best_rerank,
                     "passages": len(paths), "must_cite": want, "missing": missing,
                     "needs_query": len(want) < len(c.get("must_cite") or []),
                     "gold_retrieved": None if not want else not missing})
    judged = [r for r in rows if r["gold_retrieved"] is not None]
    return {"cases": len(rows), "with_gold": len(judged), "gold_retrieved": sum(r["gold_retrieved"] for r in judged),
            "recall": round(sum(r["gold_retrieved"] for r in judged) / len(judged), 3) if judged else None,
            "rows": rows}


def run(settings, split: str = "dev", out: Path | None = None) -> dict:
    from eai.config import PROJECT_ROOT
    from eai.runtime import build_runtime

    cases = [json.loads(x) for x in (PROJECT_ROOT / "eval" / "golden" / "cases.jsonl").read_text(encoding="utf-8")
             .splitlines() if x.strip()]
    report = gold_recall(build_runtime(settings, llm=None), settings, [c for c in cases if c["split"] == split])
    report["split"] = split
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=2), encoding="utf-8", newline="\n")
    return report
