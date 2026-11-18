"""Compare an offline model snapshot with the sandbox and a registered SQL definition."""

from __future__ import annotations

import json
import math
import re
from decimal import Decimal, InvalidOperation

from eai.answer.feature_reply import FeatureReply
from eai.connectors.snapshots import bound_snapshot
from eai.data_answers import DataAnswerService
from eai.operations import catalogues, metric_sql
from eai.powerbi_dax import Measure, Model, compute, find_measure, literal, measures, quote
from eai.query_semantics import validate
from eai.sandbox import SandboxDB


def imported_value(raw: str, dtype: str):
    if not raw:
        return None
    if dtype in {"int64", "int32", "integer"}:
        return int(raw)
    if dtype in {"double", "decimal", "currency", "float64"}:
        value = float(Decimal(raw))
        if math.isfinite(value):
            return value
        raise ValueError("The snapshot has a non-finite numeric value.")
    if dtype in {"boolean", "bool"}:
        if raw.casefold() in ("false", "true", "0", "1"):
            return 1 if raw.casefold() in ("true", "1") else 0
        raise ValueError("The snapshot has an invalid boolean value.")
    if dtype in {"string", "datetime", "date"}:
        return raw
    raise ValueError(f"The snapshot uses an unsupported type {dtype!r}.")


def embedded_query(runtime, model: Model, sql: str) -> tuple[str, list[dict]]:
    """Shadow every compiled table with typed inline rows from its bound export partition."""
    ctes, inputs = [], []
    occupied = set()
    for table_key, physical in model._relations.items():
        nid = model.tables[table_key]
        snapshot, _, edge = bound_snapshot(runtime, nid)
        if physical in occupied:
            raise ValueError(f"More than one model table refers to {physical}.")
        occupied.add(physical)
        evidence = model.graph.nodes[nid]
        used = [(field, col, dtype) for field, (col, dtype) in model._columns.items()
                if field.table.casefold() == table_key]
        projections, positions = [], []
        for field, sql_col, dtype in used:
            # Embedded bindings use the actual CSV field name. A renamed column must carry its source name.
            column = next((model.graph.nodes[child]["props"] for child, _ in model.outgoing(nid, {"contains"})
                           if (model.graph.nodes[child].get("props", {}).get("column") or "").casefold() ==
                           field.name.casefold()), {})
            src = column.get("source_column") or field.name
            if src not in snapshot.columns:
                raise ValueError(f"The embedded data has no column {field.table}[{src}].")
            if sql_col in positions:
                continue
            positions.append(sql_col)
            projections.append((snapshot.columns.index(src), dtype, sql_col))
        data = json.dumps([[imported_value(row[i], dtype) for i, dtype, _ in projections]
                           for row in snapshot.rows], ensure_ascii=False, separators=(",", ":"))
        if len(data) > 2_000_000:
            raise ValueError("The embedded query input exceeds the local calculation limit.")
        select = ", ".join(f"JSON_EXTRACT(j.value, '$[{i}]') AS {quote(name)}"
                           for i, (_, _, name) in enumerate(projections)) or "1 AS row_marker"
        ctes.append(f"{quote(physical)} AS (SELECT {select} FROM JSON_EACH({literal(data)}) AS j)")
        inputs.append({"table": evidence["name"], "file": evidence["path"], "line": snapshot.line,
                       "rows": len(snapshot.rows), "evidence": evidence.get("passage_id"),
                       "binding_evidence": edge.get("evidence")})
    if not ctes:
        raise ValueError("This measure has no embedded table to compare.")
    return "WITH " + ", ".join(ctes) + " " + sql, inputs


def moderate_equal(a, b) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return math.isclose(a, b, rel_tol=1e-11, abs_tol=1e-8)


def counterpart(runtime, item: Measure) -> tuple[str, str, str | None] | None:
    matched = [(source.name, path, key, definition) for source, path, c in catalogues(runtime.settings)
               if c.system == item.system for key, definition in c.metrics.items()
               if definition.powerbi and tuple(x.casefold() for x in definition.powerbi) ==
               (item.model.casefold(), item.name.casefold())]
    if len(matched) > 1:
        raise ValueError("More than one registered SQL metric matches this measure.")
    if not matched:
        return None
    source, path, _, definition = matched[0]
    passage = next((p.id for p in runtime.store.by_id.values()
                    if p.source == source and p.path == path and p.symbol == definition.title), None)
    return metric_sql(definition), definition.title, passage


def reconcile(runtime, item: Measure) -> dict:
    svc = DataAnswerService(runtime.settings, graph=runtime.graph)
    out = {"measure": item.name, "model": item.model, "system": item.system, "status": "unverified",
           "evidence": [item.evidence] if item.evidence else [], "scope": "full snapshot"}
    try:
        model = Model(svc, item)
        data = compute(svc, item, plan=model)
        if data["status"] != "verified":
            raise ValueError(data["reason"])
        out.update(dax=item.dax, model_sql=data["sql"], model_sql_value=data["value"], model_sql_display=data["display"])
        registered = counterpart(runtime, item)
        if registered:
            sql, title, evidence = registered
            checked = svc.validate_query(sql, item.system)
            result = model.db.select(checked, max_rows=2)
            if result.truncated or len(result.rows) != 1 or len(result.columns) != 1:
                raise ValueError("The registered counterpart must return one scalar.")
            ref_value = result.rows[0][0]
            if ref_value is not None and not isinstance(ref_value, (int, float)):
                raise ValueError("The registered counterpart did not return a numeric value or BLANK.")
            out.update(sql_value=ref_value, sql=checked, sql_source=title,
                       sql_agreement=moderate_equal(ref_value, data["value"]))
            if evidence:
                out["evidence"].append(evidence)
        else:
            out.update(sql_value=data["value"], sql=data["sql"], sql_source="Mapped SQL reporting view")
    except (OSError, ValueError) as exc:
        out["reason"] = str(exc)
        return out
    try:
        sql, inputs = embedded_query(runtime, model, data["sql"])
        db = SandboxDB(model.db.database, max_rows=model.db.max_rows, timeout_ms=model.db.timeout_ms, dialect="sqlite")
        res = db.select(validate(db, sql, joins=svc.joins(item.system)), max_rows=1)
        value = res.rows[0][0]
        matches = moderate_equal(value, out["sql_value"])
        out.update(status="match" if matches else "mismatch", snapshot_value=value, snapshot_tables=inputs,
                   difference=(value - out["sql_value"] if value is not None and out["sql_value"] is not None else None))
        out["evidence"].extend(ref["binding_evidence"] for ref in inputs if ref["binding_evidence"])
    except (OSError, ValueError, InvalidOperation) as exc:
        out.update(status="sql_only" if registered else "unverified", snapshot_reason=str(exc))
    return out


def value_text(value, fmt: str | None) -> str:
    if value is None:
        return "BLANK"
    if "%" in (fmt or ""):
        return f"{value:.6%}"
    if "$" in (fmt or ""):
        return f"{value:.2f} USD"
    return format(value, ".12g")


def reconcile_reply(result: dict, item: Measure) -> FeatureReply:
    text = [f"### Reconciliation · {item.model}[{item.name}]", "Scope: full snapshot."]
    if "reason" in result:
        text.append(result["reason"])
    else:
        if "snapshot_value" in result:
            text.append("**Match.**" if result["status"] == "match" else "**Mismatch.**")
            text.append(f"- Embedded snapshot: **{value_text(result['snapshot_value'], item.format)}**")
        else:
            text.append(f"- Embedded snapshot unavailable. {result.get('snapshot_reason', '')}")
        text.append(f"- SQL counterpart ({result['sql_source']}): **{value_text(result['sql_value'], item.format)}**")
        if "sql_agreement" in result:
            suffix = "matches the registered SQL" if result["sql_agreement"] else "differs from the registered SQL"
            text.append(f"- DAX on the sandbox: **{result['model_sql_display']}**. This {suffix}.")
        if result.get("difference") not in (None, 0) and result["status"] == "mismatch":
            text.append(f"- Embedded minus SQL: **{value_text(result['difference'], item.format)}**")
        text.append(f"\n**Power BI DAX**\n\n```dax\n{item.dax}\n```\n\n"
                    f"**SQL counterpart**\n\n```sql\n{result['sql']}\n```")
    return FeatureReply("\n".join(text), "powerbi_reconcile", result["evidence"])


def reconcile_chat(runtime, question: str, systems: list[str] | None) -> FeatureReply | None:
    if not re.search(r"\b(?:reconcil\w*|agree with|compare)\b", question, re.I) \
            or not re.search(r"\b(?:warehouse|sql|embedded|snapshot)\b", question, re.I):
        return None
    found = find_measure(measures(runtime.graph, runtime.settings, systems), question)
    if len(found) != 1:
        return None
    if re.search(r"\b20\d{2}\b|\b(?:where|filtered to|only for|by (?:region|month|status))\b", question, re.I):
        return FeatureReply("Reconciliation currently compares the full snapshot. For slicers use measure calculation.",
                            "powerbi_reconcile", [found[0].evidence])
    return reconcile_reply(reconcile(runtime, found[0]), found[0])

