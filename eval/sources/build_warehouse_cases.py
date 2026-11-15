"""Writes eval/sources/warehouse_cases.jsonl: verified warehouse numbers for WideWorldImportersDW.

Each case's expected numbers and names come from a reference SQL query written here by hand and run on
the read-only sandbox, never from the assistant. Run it once the warehouse tables are in the sandbox:

    eai sandbox build --system wideworldimporters --warehouse
    python eval/sources/build_warehouse_cases.py

It stops if the sandbox does not hold the warehouse tables. The reference SQL is kept in each case's
`evidence`, and the sandbox's recorded coverage (tables, row counts, date range) in `coverage`.

Splits: W-D* are development cases (the sales-by-city example); W-H* are held out.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

# id, split, question, reference SQL (T-SQL as the sandbox reads it), how to turn the rows into a case
QUERIES = [
    ("W-D1", "dev",
     "In the WideWorldImporters data warehouse, which five cities have the highest total sales excluding tax, "
     "and what are their totals?",
     """SELECT c.[City], c.[State Province], ROUND(SUM(s.[Total Excluding Tax]), 2) AS total
        FROM Fact.Sale AS s JOIN Dimension.City AS c ON c.[City Key] = s.[City Key]
        GROUP BY c.[City], c.[State Province] ORDER BY total DESC, c.[City] LIMIT 5""",
     "top"),
    ("W-H1", "heldout",
     "In the WideWorldImporters data warehouse, what were total sales excluding tax for invoices dated in "
     "calendar year 2015, and how many sale lines was that?",
     """SELECT ROUND(SUM(s.[Total Excluding Tax]), 2) AS total, COUNT(*) AS lines
        FROM Fact.Sale AS s JOIN Dimension.Date AS d ON d.[Date] = s.[Invoice Date Key]
        WHERE d.[Calendar Year] = 2015""",
     "numbers"),
    ("W-H2", "heldout",
     "In the WideWorldImporters data warehouse, which state or province has the highest total profit on sales, "
     "and how much is it?",
     """SELECT c.[State Province], ROUND(SUM(s.[Profit]), 2) AS profit
        FROM Fact.Sale AS s JOIN Dimension.City AS c ON c.[City Key] = s.[City Key]
        GROUP BY c.[State Province] ORDER BY profit DESC, c.[State Province] LIMIT 1""",
     "top"),
    ("W-H3", "heldout",
     "What is the first and the last invoice date in the warehouse's sales fact table, and how many rows does "
     "the table hold?",
     """SELECT MIN(s.[Invoice Date Key]) AS first_date, MAX(s.[Invoice Date Key]) AS last_date, COUNT(*) AS n
        FROM Fact.Sale AS s""",
     "dates"),
]


def main() -> int:
    from eai.config import load_settings
    from eai.eval.golden import validate
    from eai.sandbox import SandboxDB, SandboxError

    cfg = load_settings().sandboxes()["wideworldimporters"]
    try:
        db = SandboxDB(cfg.database, cfg.max_rows, cfg.timeout_ms, cfg.dialect)
    except SandboxError as exc:
        print(exc, file=sys.stderr)
        return 2
    needed = {"fact.sale", "dimension.city", "dimension.date"}
    if not needed <= set(db.qualified):
        print("The sandbox does not hold the warehouse tables yet. Run:\n"
              "  eai sandbox build --system wideworldimporters --warehouse", file=sys.stderr)
        return 2
    meta = json.loads(cfg.database.with_suffix(".json").read_text(encoding="utf-8"))["warehouse"]
    coverage = {"tables": meta["tables"], "dates": meta["coverage"], "backup_sha256": meta["source_sha256"]}
    cases = []
    for cid, split, question, sql, shape in QUERIES:
        res = db.select(sql)
        rows = res.rows
        if not rows:
            print(f"{cid}: the reference query returned no rows", file=sys.stderr)
            return 1
        if shape == "top":
            names = [str(r[0]) for r in rows]
            numbers = [float(r[-1]) for r in rows]
            reference = "; ".join(f"{', '.join(str(x) for x in r[:-1])}: {r[-1]:,.2f}" for r in rows)
        elif shape == "numbers":
            names, numbers = [], [float(x) for x in rows[0]]
            reference = ", ".join(f"{c} = {v:,}" for c, v in zip(res.columns, rows[0], strict=True))
        else:  # dates: the dates as text facts, the count as a number
            names, numbers = [str(rows[0][0])[:10], str(rows[0][1])[:10]], [float(rows[0][2])]
            reference = f"First invoice date {names[0]}, last {names[1]}, {rows[0][2]:,} rows."
        case = {"id": cid, "split": split, "system": "wideworldimporters", "kind": "data", "question": question,
                "must_mention": names, "numbers": numbers, "must_cite": ["sandbox/wideworldimporters"], "refuse": False,
                "reference": reference + " (From the warehouse tables in the sandbox: Fact_Sale, Dimension_City, "
                                         "Dimension_Date.)",
                "evidence": [f"reference SQL: {' '.join(sql.split())}"], "result": rows, "coverage": coverage}
        problems = validate(case)
        if problems:
            print("\n".join(problems), file=sys.stderr)
            return 1
        cases.append(case)
        print(f"{cid} ({split}): {reference}")
    out = Path(__file__).with_name("warehouse_cases.jsonl")
    out.write_text("".join(json.dumps(c, ensure_ascii=False, default=str) + "\n" for c in cases), encoding="utf-8",
                   newline="\n")
    print(f"{len(cases)} cases written to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
