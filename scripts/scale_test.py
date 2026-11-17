"""Scale test: generate a synthetic SQL Server estate and measure retrieval on it.

    python scripts/scale_test.py generate --domains 25 --out data/scale/d25   # 25 x 160 = 4,000 objects
    python scripts/scale_test.py generate --domains 2  --out data/scale/d2    # the same first two domains only
    python scripts/scale_test.py measure  --out data/scale/d25 [--ingest]

Every domain has 64 source tables, 24 staging tables, 24 warehouse tables (8 dimensions, 16 facts), 28 reporting
views, 18 load and check procedures and 2 SQL Server Agent jobs. The labelled queries only target the first two
domains, so the 2-domain and 25-domain estates answer the same questions and the difference is the 23 domains of
distractors. Half the queries reuse the words of an object's description ("lexical"); half say the same thing in
other words ("paraphrase"). Everything is written under data/, which Git ignores. Nothing here calls a model.
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import sys
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]

# (name, description used in the DDL, paraphrase used only in queries)
DOMAINS = [
    ("billing", "billing", "invoicing"), ("claims", "insurance claims", "claim handling"),
    ("fleet", "vehicle fleet", "company vehicles"), ("payroll", "payroll", "staff pay"),
    ("inventory", "warehouse inventory", "stock on hand"), ("procurement", "procurement", "purchasing"),
    ("shipping", "outbound shipping", "deliveries"), ("warranty", "product warranty", "guarantee repairs"),
    ("loyalty", "loyalty programme", "reward points"), ("marketing", "marketing campaigns", "promotions"),
    ("support", "customer support", "help desk"), ("pricing", "price management", "price lists"),
    ("treasury", "treasury", "cash management"), ("tax", "tax reporting", "tax filings"),
    ("compliance", "regulatory compliance", "regulator obligations"), ("people", "human resources", "employee records"),
    ("learning", "staff training", "courses and learning"), ("facilities", "facilities management", "buildings and sites"),
    ("energy", "energy usage", "power consumption"), ("telemetry", "network telemetry", "network monitoring"),
    ("subscriptions", "subscriptions", "recurring plans"), ("partners", "partner channel", "resellers"),
    ("returns", "product returns", "goods sent back"), ("forecast", "demand forecasting", "demand predictions"),
    ("audit", "internal audit", "audit reviews"),
]
ENTITIES = [
    ("account", "customer account", "client accounts"), ("invoice", "invoice sent to a customer", "bills we send out"),
    ("invoice_line", "line on an invoice", "individual bill lines"), ("payment", "payment received", "money coming in"),
    ("refund", "refund paid back to a customer", "money returned to clients"),
    ("adjustment", "manual balance adjustment", "hand-made corrections to balances"),
    ("contact", "contact person", "people we can reach"), ("address", "postal address", "mailing locations"),
    ("status", "named status value", "allowed status codes"), ("status_event", "status change event", "when a state changed"),
    ("note", "free-text note written by staff", "comments typed by employees"),
    ("document", "attached document", "uploaded files"), ("approval", "approval decision", "sign-offs by managers"),
    ("schedule", "planned schedule slot", "calendar bookings"), ("rate", "unit rate or price", "per-unit charges"),
    ("category", "category code", "grouping codes"), ("region", "sales or service region", "geographic areas"),
    ("channel", "sales channel", "routes to market"), ("batch", "processing batch", "groups of records run together"),
    ("exception", "data quality exception", "rows that failed validation"),
    ("snapshot", "end-of-day balance snapshot", "daily closing balances"), ("target", "monthly target", "goals per month"),
    ("budget", "approved budget line", "planned spending"), ("assignment", "staff assignment", "who works on what"),
    ("vendor", "external vendor", "outside suppliers"), ("contract", "signed contract", "binding agreements"),
    ("device", "registered device", "hardware units"), ("reading", "meter or sensor reading", "measured sensor values"),
    ("incident", "reported incident", "problems people report"), ("survey", "survey response", "feedback answers"),
    ("discount", "discount granted", "price reductions"), ("tax_line", "tax charged", "tax amounts levied"),
]
STAGED = ENTITIES[:24]
DIMENSIONS = {"account", "contact", "address", "status", "category", "region", "channel", "schedule"}
FACTS = [e for e in STAGED if e[0] not in DIMENSIONS]  # 16
assert len(FACTS) == 16


def _source(d, ddesc, e, edesc) -> str:
    fk = "" if e == "account" else f"\n    account_id BIGINT NULL REFERENCES src.{d}_account (account_id),"
    return (f"CREATE TABLE src.{d}_{e} (\n    -- Source record: one {edesc} in {ddesc}.\n"
            f"    {e}_id BIGINT NOT NULL PRIMARY KEY,{fk}\n    {e}_code VARCHAR(40) NOT NULL,\n"
            f"    amount_cents BIGINT NULL,\n    created_at DATETIME2 NOT NULL,\n    updated_at DATETIME2 NULL\n);\nGO\n")


def _history(d, ddesc, e, edesc) -> str:
    return (f"CREATE TABLE src.{d}_{e}_history (\n    -- Change history: one row per change to a {edesc} in {ddesc}.\n"
            f"    history_id BIGINT NOT NULL PRIMARY KEY,\n"
            f"    {e}_id BIGINT NOT NULL REFERENCES src.{d}_{e} ({e}_id),\n"
            f"    changed_at DATETIME2 NOT NULL,\n    changed_by VARCHAR(80) NULL,\n    old_value NVARCHAR(400) NULL,\n"
            f"    new_value NVARCHAR(400) NULL\n);\nGO\n")


def _staging(d, ddesc, e, edesc) -> str:
    fk = "" if e == "account" else "\n    account_id BIGINT NULL,"
    return (f"CREATE TABLE stg.{d}_{e} (\n    -- Staged, cleaned copy of each {edesc} in {ddesc} before the warehouse load.\n"
            f"    {e}_id BIGINT NOT NULL,{fk}\n    {e}_code VARCHAR(40) NOT NULL,\n    amount_cents BIGINT NULL,\n"
            f"    created_at DATETIME2 NOT NULL,\n    load_batch_id BIGINT NOT NULL\n);\nGO\n")


def _dimension(d, ddesc, e, edesc) -> str:
    region = "\n    region_key INT NULL," if e == "account" else ""
    return (f"CREATE TABLE dw.{d}_dim_{e} (\n    -- Warehouse dimension: one {edesc} in {ddesc}, with history kept by validity dates.\n"
            f"    {e}_key INT NOT NULL PRIMARY KEY,\n    {e}_id BIGINT NOT NULL,{region}\n    {e}_code VARCHAR(40) NOT NULL,\n"
            f"    valid_from DATE NOT NULL,\n    valid_to DATE NULL\n);\nGO\n")


def _fact(d, ddesc, e, edesc) -> str:
    return (f"CREATE TABLE dw.{d}_fact_{e} (\n    -- Warehouse fact: one row per {edesc} in {ddesc}; amounts in cents.\n"
            f"    {e}_key BIGINT NOT NULL PRIMARY KEY,\n"
            f"    account_key INT NOT NULL REFERENCES dw.{d}_dim_account (account_key),\n"
            f"    date_key DATE NOT NULL,\n    amount_cents BIGINT NOT NULL,\n    quantity INT NOT NULL\n);\nGO\n")


def _month_view(d, ddesc, e, edesc) -> str:
    return (f"CREATE VIEW rpt.v_{d}_{e}_month AS\n-- Report view: monthly totals of each {edesc} in {ddesc}, in dollars.\n"
            f"SELECT DATEFROMPARTS(YEAR(f.date_key), MONTH(f.date_key), 1) AS month_start,\n"
            f"       COUNT(*) AS {e}_count, SUM(f.amount_cents) / 100.0 AS amount_usd\n"
            f"FROM dw.{d}_fact_{e} AS f\nGROUP BY DATEFROMPARTS(YEAR(f.date_key), MONTH(f.date_key), 1);\nGO\n")


def _region_view(d, ddesc, e, edesc) -> str:
    return (f"CREATE VIEW rpt.v_{d}_{e}_by_region AS\n-- Report view: each {edesc} in {ddesc} totalled by region.\n"
            f"SELECT r.region_code, COUNT(*) AS {e}_count, SUM(f.amount_cents) / 100.0 AS amount_usd\n"
            f"FROM dw.{d}_fact_{e} AS f\nJOIN dw.{d}_dim_account AS a ON a.account_key = f.account_key\n"
            f"JOIN dw.{d}_dim_region AS r ON r.region_key = a.region_key\nGROUP BY r.region_code;\nGO\n")


def _load(d, ddesc, e, edesc) -> str:
    return (f"CREATE PROCEDURE etl.load_{d}_fact_{e}\nAS\nBEGIN\n"
            f"    -- Loads each {edesc} in {ddesc} from staging into the warehouse fact.\n"
            f"    INSERT INTO dw.{d}_fact_{e} ({e}_key, account_key, date_key, amount_cents, quantity)\n"
            f"    SELECT s.{e}_id, a.account_key, CAST(s.created_at AS DATE), COALESCE(s.amount_cents, 0), 1\n"
            f"    FROM stg.{d}_{e} AS s\n    JOIN dw.{d}_dim_account AS a ON a.account_id = s.account_id;\nEND;\nGO\n")


def _load_dimensions(d, ddesc) -> str:
    body = "".join(f"    INSERT INTO dw.{d}_dim_{e} ({e}_key, {e}_id, {e}_code, valid_from)\n"
                   f"    SELECT {e}_id, {e}_id, {e}_code, CAST(created_at AS DATE) FROM stg.{d}_{e};\n"
                   for e, _, _ in STAGED if e in DIMENSIONS)
    return (f"CREATE PROCEDURE etl.load_{d}_dimensions\nAS\nBEGIN\n"
            f"    -- Loads every {ddesc} dimension from staging.\n{body}END;\nGO\n")


def _check(d, ddesc) -> str:
    body = "\n    UNION ALL ".join(f"SELECT '{e}' AS fact, COUNT(*) AS bad_rows FROM dw.{d}_fact_{e} WHERE amount_cents < 0"
                                 for e, _, _ in FACTS)
    return (f"CREATE PROCEDURE etl.check_{d}_quality\nAS\nBEGIN\n"
            f"    -- Data quality check: counts negative amounts in every {ddesc} fact.\n    {body};\nEND;\nGO\n")


def _jobs(d, ddesc) -> str:
    title = d.capitalize()
    steps = [f"etl.load_{d}_dimensions"] + [f"etl.load_{d}_fact_{e}" for e, _, _ in FACTS]
    out = [f"EXEC msdb.dbo.sp_add_job @job_name=N'{title} nightly warehouse load', @enabled=1,\n"
           f"    @description=N'Loads the {ddesc} warehouse from staging every night.';\n"]
    for n, proc in enumerate(steps, start=1):
        out.append(f"EXEC msdb.dbo.sp_add_jobstep @job_name=N'{title} nightly warehouse load', @step_id={n},\n"
                   f"    @step_name=N'Run {proc}', @subsystem=N'TSQL', @database_name=N'ScaleDW',\n"
                   f"    @on_success_action={3 if n < len(steps) else 1}, @on_fail_action=2, @command=N'EXEC {proc};';\n")
    out.append(f"EXEC msdb.dbo.sp_add_jobschedule @job_name=N'{title} nightly warehouse load', @name=N'{title} nightly',\n"
               f"    @enabled=1, @freq_type=4, @freq_interval=1, @active_start_time=10000;\n")
    out.append(f"EXEC msdb.dbo.sp_add_job @job_name=N'{title} quality check', @enabled=1,\n"
               f"    @description=N'Checks the {ddesc} facts for negative amounts every morning.';\n"
               f"EXEC msdb.dbo.sp_add_jobstep @job_name=N'{title} quality check', @step_id=1,\n"
               f"    @step_name=N'Run etl.check_{d}_quality', @subsystem=N'TSQL', @database_name=N'ScaleDW',\n"
               f"    @on_success_action=1, @on_fail_action=2, @command=N'EXEC etl.check_{d}_quality;';\n"
               f"EXEC msdb.dbo.sp_add_jobschedule @job_name=N'{title} quality check', @name=N'{title} morning',\n"
               f"    @enabled=1, @freq_type=4, @freq_interval=1, @active_start_time=60000;\n")
    return "".join(out)


def generate(out: Path, domains: int) -> dict:
    estate = out / "estate"
    counts = {"source": 0, "staging": 0, "warehouse": 0, "views": 0, "procedures": 0, "jobs": 0}
    for d, ddesc, _ in DOMAINS[:domains]:
        folder = estate / d
        folder.mkdir(parents=True, exist_ok=True)
        source = [_source(d, ddesc, e, ed) for e, ed, _ in ENTITIES] + [_history(d, ddesc, e, ed) for e, ed, _ in ENTITIES]
        staging = [_staging(d, ddesc, e, ed) for e, ed, _ in STAGED]
        warehouse = ([_dimension(d, ddesc, e, ed) for e, ed, _ in STAGED if e in DIMENSIONS] +
                     [_fact(d, ddesc, e, ed) for e, ed, _ in FACTS])
        views = [_month_view(d, ddesc, e, ed) for e, ed, _ in FACTS] + [_region_view(d, ddesc, e, ed) for e, ed, _ in FACTS[:12]]
        procedures = [_load(d, ddesc, e, ed) for e, ed, _ in FACTS] + [_load_dimensions(d, ddesc), _check(d, ddesc)]
        for name, parts, key in (("01_source.sql", source, "source"), ("02_staging.sql", staging, "staging"),
                                 ("03_warehouse.sql", warehouse, "warehouse"), ("04_views.sql", views, "views"),
                                 ("05_procedures.sql", procedures, "procedures")):
            (folder / name).write_text("\n".join(parts), encoding="utf-8", newline="\n")
            counts[key] += len(parts)
        jobs = estate / "sqlagent" / "Jobs"
        jobs.mkdir(parents=True, exist_ok=True)
        (jobs / f"{d}.sql").write_text(_jobs(d, ddesc), encoding="utf-8", newline="\n")
        counts["jobs"] += 2
    counts["total"] = sum(counts.values())
    _write_settings(out)
    _write_queries(out)
    return counts


def _write_settings(out: Path) -> None:
    raw = yaml.safe_load((ROOT / "config" / "settings.yaml").read_text(encoding="utf-8"))
    rel = out.resolve().relative_to(ROOT).as_posix()
    # The models stay in the shared data/models cache; only the index and graph are separate.
    raw["paths"] = {"data_dir": "data", "index_dir": f"{rel}/index", "graph_db": f"sqlite:///{rel}/graph.db"}
    raw["sources"] = [{"name": "scale-sql", "system": "scale", "path": f"{rel}/estate",
                       "include": ["*/0*.sql", "sqlagent/Jobs/*.sql"], "sql_dialect": "tsql"}]
    raw.pop("workspaces", None)
    (out / "settings.yaml").write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")


def _write_queries(out: Path) -> None:
    rng = random.Random(20261118)
    queries = []

    def add(kind, symbol, lexical, paraphrase):
        n = len(queries) // 2 + 1
        queries.append({"id": f"s{n:02d}l", "query": lexical, "relevant": [symbol], "system": "scale", "tags": [kind, "lexical"]})
        queries.append({"id": f"s{n:02d}p", "query": paraphrase, "relevant": [symbol], "system": "scale", "tags": [kind, "paraphrase"]})

    for d, ddesc, dpara in DOMAINS[:2]:
        for e, edesc, epara in rng.sample(ENTITIES, 6):
            add("source", f"src.{d}_{e}", f"Which source table stores each {edesc} in {ddesc}?",
                f"Where do we keep the raw records of {epara} for {dpara}?")
        for e, edesc, epara in rng.sample(ENTITIES, 2):
            add("history", f"src.{d}_{e}_history", f"Where is the change history of a {edesc} in {ddesc}?",
                f"How can I see who changed {epara} in {dpara}, and when?")
        for e, edesc, epara in rng.sample(FACTS, 3):
            add("fact", f"dw.{d}_fact_{e}", f"Which warehouse fact has one row per {edesc} in {ddesc}?",
                f"Which analytical table should I sum for {epara} in {dpara}?")
        for e, edesc, epara in rng.sample(FACTS, 2):
            add("view", f"rpt.v_{d}_{e}_month", f"Which report view gives monthly totals of each {edesc} in {ddesc}?",
                f"I need {epara} in {dpara} month by month. Which view?")
        for e, edesc, epara in rng.sample(FACTS, 2):
            add("procedure", f"etl.load_{d}_fact_{e}", f"Which procedure loads each {edesc} in {ddesc} into the warehouse fact?",
                f"What code moves {epara} for {dpara} from staging into the warehouse?")
    (out / "queries.jsonl").write_text("\n".join(json.dumps(q) for q in queries) + "\n", encoding="utf-8")


def _pct(values: list[float], q: float) -> float:
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, int(round(q * (len(ordered) - 1))))], 1)


def measure(out: Path, ingest: bool) -> dict:
    sys.path.insert(0, str(ROOT / "src"))
    from eai.answer import diagram as diagrams
    from eai.config import load_settings
    from eai.eval.retrieval import load_queries
    from eai.runtime import build_runtime

    settings = load_settings(out / "settings.yaml")
    report: dict = {"estate": out.name}
    if ingest:
        from eai.ingest import run_ingest

        started = time.perf_counter()
        ing = run_ingest(settings)
        report["ingest"] = {"seconds": round(time.perf_counter() - started, 1), "passages": ing.passages,
                            "nodes": ing.nodes, "edges": ing.edges, "by_layer": ing.by_layer,
                            "errors": len(ing.errors)}
    rt = build_runtime(settings, llm=None)
    try:
        store = rt.retriever.store.passages
        report["passages"] = len(store)
        report["objects"] = sum(1 for p in store if p.kind in {"table", "view", "procedure", "job"})
        report["graph"] = {"nodes": rt.graph.graph.number_of_nodes(), "edges": rt.graph.graph.number_of_edges()}
        queries = load_queries(out / "queries.jsonl")
        rt.retriever.search("warm up the models", 5, "hybrid_rerank", False, None)
        results = {}
        for mode in ("bm25", "vector", "hybrid", "hybrid_rerank"):
            latencies, rows = [], []
            for q in queries:
                started = time.perf_counter()
                res = rt.retriever.search(q.query, 5, mode, False, None)
                latencies.append((time.perf_counter() - started) * 1000)
                got = [h.passage.symbol for h in res.hits]
                rows.append({"id": q.id, "tags": q.tags, "found": any(r in got for r in q.relevant),
                             "rank": next((i for i, s in enumerate(got, 1) if s in q.relevant), None)})
            by_tag = {}
            for tag in ("lexical", "paraphrase", "source", "history", "fact", "view", "procedure"):
                hit = [r["found"] for r in rows if tag in r["tags"]]
                by_tag[tag] = round(sum(hit) / len(hit), 3) if hit else None
            results[mode] = {"recall@5": round(sum(r["found"] for r in rows) / len(rows), 3),
                             "mrr": round(sum(1 / r["rank"] for r in rows if r["rank"]) / len(rows), 3),
                             "p50_ms": _pct(latencies, 0.5), "p95_ms": _pct(latencies, 0.95), "by_tag": by_tag,
                             "missed": [r["id"] for r in rows if not r["found"]]}
        report["retrieval"] = results
        latencies = []
        for q in queries:
            started = time.perf_counter()
            rt.retriever.search_evidence(q.query, graph=rt.graph)
            latencies.append((time.perf_counter() - started) * 1000)
        report["evidence_search"] = {"p50_ms": _pct(latencies, 0.5), "p95_ms": _pct(latencies, 0.95),
                                     "mean_ms": round(statistics.mean(latencies), 1)}
        started = time.perf_counter()
        lineage = diagrams.statement_lineage(store)
        flow = diagrams.estate_flow(rt.graph, {"scale-sql"}, lineage, True, 260)
        report["estate_flow"] = {"ms": round((time.perf_counter() - started) * 1000, 1), "drawn_nodes": len(flow["nodes"]),
                                 "drawn_edges": len(flow["edges"]), "total": flow.get("total"),
                                 "truncated": flow.get("truncated")}
    finally:
        rt.close()
    (out / "report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("generate")
    g.add_argument("--domains", type=int, default=25)
    g.add_argument("--out", type=Path, default=ROOT / "data" / "scale" / "d25")
    m = sub.add_parser("measure")
    m.add_argument("--out", type=Path, default=ROOT / "data" / "scale" / "d25")
    m.add_argument("--ingest", action="store_true", help="rebuild this estate's index first and time it")
    args = parser.parse_args()
    out = args.out if args.out.is_absolute() else (Path.cwd() / args.out)
    if args.cmd == "generate":
        if not 1 <= args.domains <= len(DOMAINS):
            parser.error(f"--domains must be 1 to {len(DOMAINS)}")
        print(json.dumps(generate(out, args.domains)))
    else:
        print(json.dumps(measure(out, args.ingest), indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
