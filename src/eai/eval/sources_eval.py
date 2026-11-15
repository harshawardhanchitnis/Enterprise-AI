"""Evaluation of the sources added after the golden set was frozen: Shopizer (Java tracing), the Data
Warehouse and Analytics Project (sales lineage), and the WideWorldImporters warehouse rows (verified numbers).

The cases are in eval/sources/ (cases.jsonl and warehouse_cases.jsonl, written by the two build scripts
there), in the golden set's format and scored by its frozen checker. They are kept apart from the golden
set, whose 62 cases and results do not change.

Two checks:
  graph    no model: for each trace in GRAPH_CHECKS, the walk from a named start node must reach the
           named nodes and must not reach the forbidden ones. Free, exact, repeatable.
  answers  the assistant answers each case (an arm of eval/experiments/arms.yaml) and the checker scores it.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from eai.config import PROJECT_ROOT
from eai.eval import golden

FOLDER = PROJECT_ROOT / "eval" / "sources"
FILES = {"sources": FOLDER / "cases.jsonl", "warehouse": FOLDER / "warehouse_cases.jsonl"}
REPORTS = PROJECT_ROOT / "eval" / "reports" / "sources"
SALES = "data:column:datawarehouse.silver.crm_sales_details.sls_sales"
ORDERS = "com.salesmanager"

# What the dependency graph must hold for the two traces the cases rest on (read from the sources by hand).
GRAPH_CHECKS = [
    {"id": "shopizer-order-list", "start": "code:endpoint:GET /api/v1/auth/orders", "depth": 8,
     "reach": [f"code:method:{ORDERS}.shop.store.api.v1.order.OrderApi.list~2",
               f"code:method:{ORDERS}.shop.store.controller.order.facade.OrderFacade.getReadableOrderList",
               f"code:method:{ORDERS}.shop.store.controller.order.facade.OrderFacadeImpl.getReadableOrderList",
               f"code:method:{ORDERS}.shop.store.controller.order.facade.OrderFacadeImpl.getReadableOrderList~3",
               f"code:method:{ORDERS}.core.business.services.order.OrderService.listByStore",
               f"code:method:{ORDERS}.core.business.services.order.OrderServiceImpl.listByStore",
               f"code:method:{ORDERS}.core.business.repositories.order.OrderRepositoryCustom.listByStore",
               f"code:method:{ORDERS}.core.business.repositories.order.OrderRepositoryImpl.listByStore"],
     "not_reach": [f"code:method:{ORDERS}.shop.store.api.v1.order.OrderApi.list",  # the administrator's overload
                   "data:table:wideworldimporters.sales.orders"]},                # another system's table
    {"id": "shopizer-order-status", "start": "code:endpoint:PUT /api/v1/private/orders/{id}/status", "depth": 6,
     "reach": [f"code:method:{ORDERS}.shop.store.api.v1.order.OrderApi.updateOrderStatus",
               f"code:method:{ORDERS}.shop.store.controller.order.facade.OrderFacadeImpl.updateOrderStatus",
               f"code:method:{ORDERS}.core.business.services.order.OrderServiceImpl.addOrderStatusHistory"],
     "not_reach": []},
    {"id": "total-sales-lineage", "start": "bi:measure:Power Bi dashboard datawarehouse/_All Measures.Total Sales",
     "depth": 12,
     "reach": ["bi:column:Power Bi dashboard datawarehouse/gold fact_sales.sales_amount",
               "data:column:datawarehouse.gold.fact_sales.sales_amount", SALES,
               "data:procedure:datawarehouse.silver.load_silver",
               "etl:data_flow:dwh-etl/Load_Silver_SalesDetails/Load Silver SalesDetails",
               "data:table:datawarehouse.bronze.crm_sales_details",
               "data:procedure:datawarehouse.bronze.load_bronze",
               "etl:data_flow:dwh-etl/Load_CRM_SalesDetails/Load crm_sales_details",
               "data:file:source_crm/sales_details.csv"],
     "not_reach": ["data:file:source_crm/cust_info.csv", "data:file:source_erp/loc_a101.csv",
                   "data:table:datawarehouse.bronze.crm_cust_info"]},
    {"id": "total-sales-on-a-card", "start": "bi:measure:Power Bi dashboard datawarehouse/_All Measures.Total Sales",
     "depth": 2, "direction": "impact", "reach_named": ["Sales Overview > cardVisual"], "reach": [], "not_reach": []},
    {"id": "master-package-order", "start": "etl:package:dwh-etl/master_load_all", "depth": 4,
     "reach": ["etl:package:dwh-etl/bronze_load_bronze", "etl:package:dwh-etl/silver_load_silver",
               "etl:package:dwh-etl/Load_CRM_SalesDetails", "etl:package:dwh-etl/Load_Silver_SalesDetails"],
     "not_reach": []},
]


def load_cases(which: str = "sources", split: str | None = None, ids: list[str] | None = None) -> list[dict]:
    path = FILES[which]
    if not path.exists():
        return []
    return golden.load_cases(path, split, ids)


def graph_checks(settings) -> dict:
    """Walk the graph for each trace: which expected nodes are reached, which forbidden ones are."""
    from eai.graph import GraphStore

    store = GraphStore(settings.graph_db_url)
    g = store.graph
    rows = []
    for c in GRAPH_CHECKS:
        if c["start"] not in g:
            rows.append({"id": c["id"], "passed": False, "problem": f"start node not in the graph: {c['start']}"})
            continue
        walk = store.impact(c["start"], c["depth"]) if c.get("direction") == "impact" \
            else store.dependencies(c["start"], c["depth"])
        reached = {i["id"]: i for i in walk}
        names = {i["name"] or "" for i in walk}
        if c["start"].startswith("etl:package:"):  # a package holds its tasks: follow what its tasks run
            reached.update(_packages_run(g, c["start"]))
        missing = [n for n in c["reach"] if n not in reached]
        missing += [n for n in c.get("reach_named", []) if not any(n in x for x in names)]
        wrong = [n for n in c["not_reach"] if n in reached]
        total = len(c["reach"]) + len(c.get("reach_named", []))
        rows.append({"id": c["id"], "passed": not missing and not wrong, "reached": total - len(missing),
                     "of": total, "missing": missing, "wrongly_reached": wrong,
                     "possible": sorted(n for n in c["reach"] if n in reached and reached[n].get("confidence") == "possible")})
    return {"checks": rows, "passed": sum(r["passed"] for r in rows), "of": len(rows)}


def _packages_run(g, package: str, seen: set[str] | None = None) -> dict[str, dict]:
    """The packages a package runs, through its Execute Package tasks, to any depth."""
    seen = seen if seen is not None else set()
    out: dict[str, dict] = {}
    for _, task, d in g.out_edges(package, data=True):
        if d["type"] != "contains":
            continue
        for _, child, dd in g.out_edges(task, data=True):
            if dd["type"] == "calls" and child not in seen:
                seen.add(child)
                out[child] = {"confidence": dd.get("confidence", "verified")}
                out.update(_packages_run(g, child, seen))
    return out


def run_answers(settings, which: str, arm_name: str = "c2", split: str = "dev", ids: list[str] | None = None) -> dict:
    """Answer the cases with an arm and score them with the golden set's checker. Not resumable: the sets
    are small. An answer made while no free model could reply is reported as such, never scored."""
    import asyncio

    from eai.agents import AgentService
    from eai.eval.golden_run import answer_case, load_arms
    from eai.runtime import build_runtime

    arm = load_arms()[arm_name]
    cases = load_cases(which, split, ids)
    rt = build_runtime(settings)
    rows = []

    async def go():
        async with AgentService.open(settings, rt, checkpoints="memory",
                                     use_knowledge_graph=arm.get("knowledge_graph", True)) as svc:
            for c in cases:
                t0 = time.perf_counter()
                try:
                    ans = await answer_case(svc, rt, arm, c)
                except Exception as exc:
                    ans = {"degraded": True, "error": f"{type(exc).__name__}: {exc}"[:300]}
                if ans.get("degraded"):
                    rows.append({"id": c["id"], "kind": c["kind"], "split": c["split"], "answered": False,
                                 "why": ans.get("error") or "no free model answered (rules fallback)"})
                    print(f"{c['id']}: no model answer; not scored", flush=True)
                    continue
                row = {**golden.check(c, ans), **ans, "answered": True, "arm": arm_name}
                if ans.get("thread_id"):
                    state = await svc.values(ans["thread_id"])
                    row["trace"] = state.get("trace", [])
                    row["findings"] = state.get("findings", [])
                    row["tool_events"] = state.get("tool_events", [])
                rows.append(row)
                print(f"{c['id']} {arm_name}: {'pass' if row['passed'] else 'FAIL'} facts={row['facts']} "
                      f"numbers={row['numbers']} cited={row['cited']} missed={row['facts_missed']} "
                      f"{round(time.perf_counter() - t0, 1)}s", flush=True)

    try:
        asyncio.run(go())
    finally:
        rt.close()
    scored = [r for r in rows if r["answered"]]
    return {"which": which, "arm": arm_name, "split": split, "cases": len(cases), "answered": len(scored),
            "summary": golden.summarise(scored) if scored else None, "rows": rows}


def write_report(report: dict, name: str) -> Path:
    REPORTS.mkdir(parents=True, exist_ok=True)
    out = REPORTS / name
    out.write_text(json.dumps(report, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    return out
