"""Ingestion: every configured source -> connectors -> graph + passage file + BM25 + vectors.

Every run parses the sources it covers and rebuilds the graph, but embeds only passages that are new or
changed (the vector store keeps a hash of each text). `eai ingest --system X` re-reads one system and keeps the
rest of the index as stored. A fingerprint of every indexed file lets the app say what changed since.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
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
from eai.models import ConnectorResult, Edge, Node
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
    vectors: dict[str, int] = field(default_factory=dict)  # embedded, kept, removed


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


FINGERPRINTS = "fingerprints.json"  # source -> file -> content hash, as of the last ingest (for the freshness check)


def fingerprints(settings: Settings, names: set[str] | None = None) -> dict[str, dict[str, str]]:
    """A content hash of every file each source indexes (its include and exclude patterns)."""
    out: dict[str, dict[str, str]] = {}
    for src in settings.sources:
        if (names is not None and src.name not in names) or not src.path.exists():
            continue
        out[src.name] = {rel: hashlib.sha1((src.path / rel).read_bytes()).hexdigest()
                         for rel in iter_files(src.path, src.include, src.exclude)}
    return out


def freshness(settings: Settings) -> dict:
    """What changed in the sources since the index was built, per system: files changed, added and removed."""
    from eai.retrieval.stores import read_manifest

    path = settings.index_dir / FINGERPRINTS
    stored = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    built = read_manifest(settings.index_dir).get("built_at")
    if stored is None:
        return {"built_at": built, "known": False, "stale": False, "systems": []}
    now = fingerprints(settings)
    systems: dict[str, dict] = {}
    for src in settings.sources:
        old, new = stored.get(src.name, {}), now.get(src.name, {})
        changed = sorted(f for f in new if f in old and new[f] != old[f])
        added, removed = sorted(set(new) - set(old)), sorted(set(old) - set(new))
        s = systems.setdefault(src.system or src.name, {"system": src.system or src.name, "changed": 0, "added": 0,
                                                        "removed": 0, "files": []})
        s["changed"] += len(changed)
        s["added"] += len(added)
        s["removed"] += len(removed)
        s["files"] += [f"{src.name}/{f}" for f in [*changed, *added, *removed]][:5 - len(s["files"])]
    stale = [s for s in systems.values() if s["changed"] or s["added"] or s["removed"]]
    return {"built_at": built, "known": True, "stale": bool(stale), "systems": stale}


def _partial_graph(settings: Settings, targets: set[str], raw: ConnectorResult) -> tuple[list[Node], list[Edge]]:
    """The graph rebuilt from the stored nodes of the other sources plus the target sources parsed again. The other
    sources' nodes take part in name resolution (a view in one system can read a table in another) and their edges
    are kept; every node and edge the target sources produced is made again from the new parse."""
    g = GraphStore(settings.graph_db_url).graph
    old = {n for n, d in g.nodes(data=True) if d.get("source") in targets}
    other_nodes = [Node(id=n, kind=d.get("kind") or "", layer=d.get("layer"), name=d.get("name") or "",
                        source=d.get("source") or "", path=d.get("path"), passage_id=d.get("passage_id"),
                        props=d.get("props") or {}) for n, d in g.nodes(data=True) if n not in old]
    other_edges = [Edge(src=a, dst=b, type=d["type"], evidence=d.get("evidence"),
                        confidence=d.get("confidence") or "verified", props=d.get("props") or {})
                   for a, b, d in g.edges(data=True) if a not in old]
    nodes, edges = build_graph(other_nodes + raw.nodes, other_edges + raw.edges, raw.facts, source_systems(settings))
    seen: set[tuple[str, str, str]] = set()
    unique = []
    for e in edges:
        if (e.src, e.dst, e.type) not in seen:
            seen.add((e.src, e.dst, e.type))
            unique.append(e)
    return nodes, unique


def run_ingest(settings: Settings, embedder: Embedder | None = None, vector_location: str | None = None,
               systems: list[str] | None = None) -> IngestReport:
    """Index every source, or with systems only those systems' sources (the rest of the index is kept as stored).
    Either way only new or changed passages are embedded again."""
    from eai.catalog import CATALOG_KIND, PROFILE_KIND
    from eai.runtime import open_vector_index

    t0 = time.perf_counter()
    partial = bool(systems) and (settings.index_dir / "passages.jsonl").exists()
    targets = {s.name for s in settings.sources if (s.system or s.name) in (systems or [])} if partial else None
    if partial and not targets:
        raise ValueError(f"No sources belong to {', '.join(systems)}. Systems: {', '.join(settings.systems())}.")
    scope = dataclasses.replace(settings, sources=[s for s in settings.sources if s.name in targets]) if partial else settings
    raw, report = collect(scope)
    kept: list = []
    if partial:  # the other systems' passages and graph, as the last ingest left them
        nodes, edges = _partial_graph(settings, targets, raw)
        kept = [p for p in PassageStore.load(settings.index_dir).passages
                if p.source not in targets and p.kind not in (PROFILE_KIND, CATALOG_KIND)]
    else:
        nodes, edges = build_graph(raw.nodes, raw.edges, raw.facts, source_systems(settings))
    GraphStore(settings.graph_db_url).replace_all(nodes, edges)
    passages = kept + raw.passages

    # Table profiles and a data catalog per system, from the graph just built and the sample databases.
    from eai.catalog import build_catalog

    try:
        passages.extend(build_catalog(settings, nodes, edges, passages))
    except Exception as exc:  # noqa: BLE001 - the index stays usable without the generated catalog
        report.errors.append(("catalog", f"table profiles not generated: {exc}"))

    store = PassageStore(passages)
    store.save(settings.index_dir)

    cfg = settings.retrieval
    emb = embedder or make_embedder(cfg.embedder, cfg.embed_model, settings.data_dir / "models")
    vectors = open_vector_index(settings, vector_location)
    try:
        report.vectors = vectors.sync(passages, emb)
    finally:
        vectors.close()

    prints_path = settings.index_dir / FINGERPRINTS
    prints = json.loads(prints_path.read_text(encoding="utf-8")) if partial and prints_path.exists() else {}
    prints.update(fingerprints(settings, targets))
    prints_path.write_text(json.dumps(prints), encoding="utf-8")

    from eai.retrieval.stores import read_manifest

    old = read_manifest(settings.index_dir) if partial else {}
    report.passages = len(passages)
    report.nodes = len(nodes)
    report.edges = len(edges)
    report.by_layer = dict(Counter(p.layer for p in passages))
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
        "sources": {**old.get("sources", {}), **report.sources},
        "errors": report.errors,
        "secrets_redacted": {**old.get("secrets_redacted", {}), **report.secrets},
        "reindexed_systems": sorted(systems) if partial else "all",
        "vectors": report.vectors,
    })
    return report
