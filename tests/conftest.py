"""Shared fixtures: a small shop codebase indexed with the offline hash embedder (no downloads)."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest
import yaml

from eai.config import PROJECT_ROOT, load_settings
from eai.ingest import run_ingest
from eai.retrieval.embed import HashEmbedder

# Hermetic tests: never read the developer's .env (or its API key), and start without model settings.
os.environ["EAI_DOTENV"] = str(Path(tempfile.gettempdir()) / "eai-tests-no-dotenv" / ".env")
for _var in ("OPENROUTER_API_KEY", "OPENROUTER_MODEL", "OPENROUTER_FALLBACK_MODELS", "GEMINI_API_KEY",
             "GEMINI_MODEL", "GEMINI_FREE_TIER_CONFIRMED", "EAI_LLM_CHAIN", "EAI_MEMORY", "EAI_MEMORY_STORE", "EAI_GUARD", "EAI_LLM_PROVIDER", "EAI_LLM_MODEL", "OLLAMA_BASE_URL"):
    os.environ.pop(_var, None)

MINI = Path(__file__).parent / "fixtures" / "mini"


@pytest.fixture(scope="session")
def mini_settings(tmp_path_factory):
    root = tmp_path_factory.mktemp("eai")
    cfg = {
        "version": 1,
        "paths": {"data_dir": str(root / "data"), "index_dir": str(root / "data" / "index"),
                  "graph_db": f"sqlite:///{(root / 'data' / 'graph.db').as_posix()}"},
        "sources": [
            {"name": "shop", "path": str(MINI / "app"), "include": ["src/**/*.java", "db/*.sql"],
             "sql_dialect": "postgres"},
            {"name": "analytics", "path": str(MINI / "analytics"), "include": ["*.sql"], "sql_dialect": "postgres"},
            {"name": "docs", "path": str(MINI / "docs"), "include": ["*.md"]},
            {"name": "bi", "path": str(MINI / "powerbi"), "include": ["**/*.tmdl", "**/definition.pbir"]},
        ],
        "retrieval": {"embedder": "hash", "reranker": "none", "vector_store": "local", "top_k": 5,
                      "candidates": 20, "default_mode": "hybrid"},
        "llm": {"provider": "none"},
        "prompts": {"answer": str(PROJECT_ROOT / "prompts" / "answer_c0.yaml")},
    }
    path = root / "settings.yaml"
    path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    return load_settings(path)


@pytest.fixture(scope="session")
def indexed(mini_settings):
    report = run_ingest(mini_settings, embedder=HashEmbedder())
    assert not report.errors, report.errors
    return mini_settings, report
