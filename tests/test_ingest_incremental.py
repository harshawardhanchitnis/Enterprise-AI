"""Re-indexing: only changed passages are embedded again, one system can be re-read alone, and the app can say
which sources changed since the index was built."""

from __future__ import annotations

import shutil
from pathlib import Path

import yaml

from eai.config import PROJECT_ROOT, load_settings
from eai.graph import GraphStore
from eai.ingest import run_ingest
from eai.ingest.pipeline import freshness
from eai.retrieval.embed import HashEmbedder
from eai.retrieval.stores import PassageStore

MINI = Path(__file__).parent / "fixtures" / "mini"


def _settings(root: Path):
    shutil.copytree(MINI, root / "src")
    cfg = {
        "version": 1,
        "paths": {"data_dir": str(root / "data"), "index_dir": str(root / "data" / "index"),
                  "graph_db": f"sqlite:///{(root / 'data' / 'graph.db').as_posix()}"},
        "sources": [
            {"name": "shop", "system": "shop", "path": str(root / "src" / "app"), "include": ["src/**/*.java", "db/*.sql"]},
            {"name": "analytics", "system": "reporting", "path": str(root / "src" / "analytics"), "include": ["*.sql"]},
            {"name": "bi", "system": "reporting", "path": str(root / "src" / "powerbi"),
             "include": ["**/*.tmdl", "**/definition.pbir"]},
        ],
        "retrieval": {"embedder": "hash", "reranker": "none", "vector_store": "local", "top_k": 5, "candidates": 20},
        "llm": {"provider": "none"},
        "prompts": {"answer": str(PROJECT_ROOT / "prompts" / "answer_c0.yaml")},
    }
    (root / "settings.yaml").write_text(yaml.safe_dump(cfg), encoding="utf-8")
    return load_settings(root / "settings.yaml")


def _snapshot(settings):
    g = GraphStore(settings.graph_db_url).graph
    return ({p.id for p in PassageStore.load(settings.index_dir).passages}, set(g.nodes),
            {(s, d, k) for s, d, k in g.edges(keys=True)})


def test_reindexing_embeds_only_what_changed_and_one_system_matches_a_full_rebuild(tmp_path):
    settings = _settings(tmp_path)
    emb = HashEmbedder()
    first = run_ingest(settings, embedder=emb)
    assert first.vectors == {"embedded": first.passages, "kept": 0, "removed": 0}
    again = run_ingest(settings, embedder=emb)
    assert again.vectors == {"embedded": 0, "kept": again.passages, "removed": 0}
    assert freshness(settings) == {"built_at": freshness(settings)["built_at"], "known": True, "stale": False, "systems": []}

    views = tmp_path / "src" / "analytics" / "views.sql"
    views.write_text(views.read_text(encoding="utf-8") +
                     "\nCREATE VIEW reporting.v_big_orders AS\nSELECT o.id, o.total FROM orders o WHERE o.total > 100;\n",
                     encoding="utf-8")
    stale = freshness(settings)
    assert stale["stale"] and [s["system"] for s in stale["systems"]] == ["reporting"]
    assert stale["systems"][0]["changed"] == 1 and stale["systems"][0]["files"] == ["analytics/views.sql"]

    partial = run_ingest(settings, embedder=emb, systems=["reporting"])
    assert 0 < partial.vectors["embedded"] < partial.passages and set(partial.sources) == {"analytics", "bi"}
    assert not freshness(settings)["stale"]
    after_partial = _snapshot(settings)
    assert any("v_big_orders" in n for n in after_partial[1])
    full = run_ingest(settings, embedder=emb)  # a full rebuild from the same files gives the same index
    assert _snapshot(settings) == after_partial and full.vectors["embedded"] == 0
