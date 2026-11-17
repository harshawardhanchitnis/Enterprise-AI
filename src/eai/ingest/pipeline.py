"""Ingestion: every configured source -> connectors -> graph + passage file + BM25 + vectors.

Phase 1 rebuilds everything on each run (a few seconds at demo-estate scale). Incremental
re-indexing by commit is a later Phase 1 task.
"""

from __future__ import annotations

import os
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime

from eai.config import Settings
from eai.connectors import FileContext, connector_for
from eai.connectors.dbt import DbtConnector
from eai.connectors.wiki import WWI_ASSET_SOURCES, WikiConnector
from eai.graph import GraphStore, build_graph
from eai.ingest.crawler import file_date, git_metadata, iter_files
from eai.ingest.secrets import ScanReport, redact
from eai.models import ConnectorResult
from eai.retrieval.embed import Embedder, make_embedder
from eai.retrieval.stores import PassageStore, write_manifest


@dataclass
class IngestReport:
    sources: dict[str, dict] = field(default_factory=dict)
    passages: int = 0
    nodes: int = 0
    edges: int = 0
    by_layer: dict[str, int] = field(default_factory=dict)
    errors: list[tuple[str, str]] = field(default_factory=list)
    secrets: dict[str, dict[str, int]] = field(default_factory=dict)  # source -> kind -> passages redacted
    embedder: str = ""
    seconds: float = 0.0


def collect(settings: Settings) -> tuple[ConnectorResult, IngestReport]:
    combined = ConnectorResult()
    report = IngestReport()
    scan = ScanReport()
    # Off only for the red-team index of "defences off" (eai redteam); never for a real estate.
    redact_secrets = os.environ.get("EAI_INGEST_REDACT_SECRETS", "true").strip().lower() not in ("0", "false", "no", "off")
    for src in settings.sources:
        if not src.path.exists():
            report.errors.append((src.name, f"source path not found: {src.path}"))
            continue
        meta = git_metadata(src.path)
        files = iter_files(src.path, src.include, src.exclude)
        counts = Counter()
        dbt = DbtConnector() if (src.path / "dbt_project.yml").is_file() or (src.path / "dbt_project.yaml").is_file() else None
        wiki = WikiConnector(WWI_ASSET_SOURCES) if src.name == "wwi-wiki" else None
        for rel in files:
            connector = connector_for(rel)
            if dbt is not None and any(rel.endswith(ext) for ext in dbt.extensions):
                connector = dbt
            if wiki is not None and any(rel.endswith(ext) for ext in wiki.extensions):
                connector = wiki
            if connector is None:
                continue
            path = src.path / rel
            commit, date = meta.get(rel, (None, file_date(path)))
            try:
                binary = getattr(connector, "binary", False)
                text = "" if binary else path.read_text(encoding="utf-8-sig", errors="replace")
                result = connector.parse(FileContext(source=src.name, path=rel, text=text, commit=commit,
                                                     commit_date=date, sql_dialect=src.sql_dialect, database=src.database,
                                                     root=src.path, abs_path=path))
            except Exception as exc:  # one bad file must not stop the whole ingest
                report.errors.append((f"{src.name}:{rel}", repr(exc)))
                continue
            counts[connector.name] += 1
            for passage in result.passages:  # secrets are redacted before anything is stored or embedded
                if not redact_secrets:
                    continue
                clean, kinds = redact(passage.text)
                if kinds:
                    passage.text = clean
                    scan.add(src.name, passage.id, kinds)
            combined.extend(result)
        report.sources[src.name] = {"files": sum(counts.values()), "by_connector": dict(counts)}
    report.secrets = scan.summary()
    return combined, report


def source_systems(settings: Settings) -> dict[str, str]:
    """Source name -> its system, so the graph never matches a name across systems."""
    return {s.name: s.system or s.name for s in settings.sources}


def rebuild_graph(settings: Settings) -> tuple[int, int, IngestReport]:
    """Parse every source and rebuild only the dependency graph (no passages saved, nothing embedded)."""
    raw, report = collect(settings)
    nodes, edges = build_graph(raw.nodes, raw.edges, raw.facts, source_systems(settings))
    GraphStore(settings.graph_db_url).replace_all(nodes, edges)
    return len(nodes), len(edges), report


def run_ingest(settings: Settings, embedder: Embedder | None = None, vector_location: str | None = None) -> IngestReport:
    from eai.runtime import open_vector_index

    t0 = time.perf_counter()
    raw, report = collect(settings)
    nodes, edges = build_graph(raw.nodes, raw.edges, raw.facts, source_systems(settings))
    GraphStore(settings.graph_db_url).replace_all(nodes, edges)

    # Table profiles and a data catalog per system, from the graph just built and the sample databases.
    from eai.catalog import build_catalog

    try:
        raw.passages.extend(build_catalog(settings, nodes, edges, raw.passages))
    except Exception as exc:  # noqa: BLE001 - the index stays usable without the generated catalog
        report.errors.append(("catalog", f"table profiles not generated: {exc}"))

    store = PassageStore(raw.passages)
    store.save(settings.index_dir)

    cfg = settings.retrieval
    emb = embedder or make_embedder(cfg.embedder, cfg.embed_model, settings.data_dir / "models")
    vectors = open_vector_index(settings, vector_location)
    try:
        vectors.rebuild(raw.passages, emb)
    finally:
        vectors.close()

    report.passages = len(raw.passages)
    report.nodes = len(nodes)
    report.edges = len(edges)
    report.by_layer = dict(Counter(p.layer for p in raw.passages))
    report.embedder = emb.name
    report.seconds = round(time.perf_counter() - t0, 2)
    write_manifest(settings.index_dir, {
        "built_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "config_version": settings.version,
        "embedder": emb.name,
        "embed_dim": emb.dim,
        "passages": report.passages,
        "nodes": report.nodes,
        "edges": report.edges,
        "by_layer": report.by_layer,
        "sources": report.sources,
        "errors": report.errors,
        "secrets_redacted": report.secrets,
    })
    return report
