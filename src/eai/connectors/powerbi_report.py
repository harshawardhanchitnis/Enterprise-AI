"""Power BI reports: pages, visuals and the fields each visual uses.

Handles the PBIR folder format of Power BI projects (definition.pbir plus definition/pages/**) and the
legacy single-file layout (report.json, or Report/Layout inside a .pbix). Field references are found by
walking the JSON for Column / Measure / Aggregation nodes, including JSON stored inside strings, as the
legacy format does.
"""

from __future__ import annotations

import json
from pathlib import Path, PurePosixPath

from eai.connectors.base import FileContext, anchor_passage_id, node_id
from eai.connectors.powerbi_model import bi_ref
from eai.models import ConnectorResult, Edge, Node, Passage

FIELD_KINDS = ("Column", "Measure")


def field_refs(obj, aliases: dict[str, str] | None = None) -> list[tuple[str, str, str]]:
    """(kind, entity, property) for every field a visual definition references."""
    aliases = dict(aliases or {})
    out: list[tuple[str, str, str]] = []

    def walk(o) -> None:
        if isinstance(o, str):
            s = o.strip()
            if s.startswith("{") and len(s) > 2:
                try:
                    walk(json.loads(s))
                except ValueError:
                    pass
            return
        if isinstance(o, list):
            for x in o:
                walk(x)
            return
        if not isinstance(o, dict):
            return
        for src in o.get("From", []) if isinstance(o.get("From"), list) else []:
            if isinstance(src, dict) and src.get("Name") and src.get("Entity"):
                aliases[src["Name"]] = src["Entity"]
        for key, val in o.items():
            if key in FIELD_KINDS and isinstance(val, dict) and "Property" in val:
                ref = (val.get("Expression") or {}).get("SourceRef") or {}
                entity = ref.get("Entity") or aliases.get(ref.get("Source", ""))
                if entity:
                    item = (key, entity, val["Property"])
                    if item not in out:
                        out.append(item)
            walk(val)

    walk(obj)
    return out


def _title(visual: dict) -> str:
    for holder in (visual.get("visualContainerObjects"), visual.get("vcObjects"), visual.get("objects")):
        try:
            text = holder["title"][0]["properties"]["text"]["expr"]["Literal"]["Value"]
            return text.strip("'")
        except (KeyError, IndexError, TypeError):
            continue
    return ""


def _emit_page(result: ConnectorResult, ctx: FileContext, report: str, model: str, page: str,
               visuals: list[dict], page_path: str) -> str:
    rid = node_id("bi", "report", report)
    pg_id = node_id("bi", "page", f"{report}/{page}")
    pid = anchor_passage_id(ctx.source, ctx.commit, page_path, f"page={page}")
    lines = [f"POWER BI REPORT PAGE '{page}' in report {report} (model {model})", "Visuals:"]
    for v in visuals:
        vid = node_id("bi", "visual", f"{report}/{page}/{v['name']}")
        fields = [f"{e}[{p}]" if k == "Column" else f"[{p}]" for k, e, p in v["refs"]]
        label = f"{v['type']}" + (f" '{v['title']}'" if v["title"] else "")
        lines.append(f"- {label}: " + (", ".join(fields) if fields else "no data fields"))
        result.nodes.append(Node(id=vid, kind="visual", layer="bi", name=f"{report} > {page} > {label}",
                                 source=ctx.source, path=v.get("file", page_path), passage_id=pid,
                                 props={"visual_type": v["type"], "title": v["title"], "report": report,
                                        "page": page, "model": model, "refs": v["refs"],
                                        "line": v.get("line"), "field_lines": v.get("field_lines", {})}))
        result.edges.append(Edge(src=pg_id, dst=vid, type="contains", evidence=pid))
        for _, entity, prop in v["refs"]:
            result.edges.append(Edge(src=vid, dst=bi_ref(model, entity, prop), type="uses", evidence=pid))
    result.passages.append(Passage(id=pid, source=ctx.source, path=page_path, layer="bi", language="json",
                                   kind="report_page", symbol=f"{report} > {page}", start_line=0, end_line=0,
                                   commit=ctx.commit, commit_date=ctx.commit_date, text="\n".join(lines),
                                   node_id=pg_id))
    result.nodes.append(Node(id=pg_id, kind="page", layer="bi", name=f"{report} > {page}", source=ctx.source,
                             path=page_path, passage_id=pid, props={"report": report, "model": model}))
    result.edges.append(Edge(src=rid, dst=pg_id, type="contains", evidence=pid))
    return page


def _emit_report(result: ConnectorResult, ctx: FileContext, report: str, model: str, pages: list[str]) -> None:
    rid = node_id("bi", "report", report)
    pid = anchor_passage_id(ctx.source, ctx.commit, ctx.path, f"report={report}")
    result.nodes.append(Node(id=rid, kind="report", layer="bi", name=report, source=ctx.source, path=ctx.path,
                             passage_id=pid, props={"model": model, "pages": pages}))
    result.edges.append(Edge(src=rid, dst=node_id("bi", "model", model), type="uses", evidence=pid))
    result.passages.append(Passage(
        id=pid, source=ctx.source, path=ctx.path, layer="bi", language="json", kind="report", symbol=report,
        start_line=0, end_line=0, commit=ctx.commit, commit_date=ctx.commit_date,
        text=f"POWER BI REPORT {report}\nSemantic model: {model}\nPages: " + ", ".join(pages), node_id=rid,
    ))


def layout_result(layout_json: str, report: str, model: str, ctx: FileContext, page_path: str) -> ConnectorResult:
    """Legacy layout: {"sections": [{"displayName", "visualContainers": [{"config": "<json>"}]}]}."""
    result = ConnectorResult()
    data = json.loads(layout_json)
    pages: list[str] = []
    for section in data.get("sections", []):
        page = section.get("displayName") or section.get("name") or "Page"
        visuals = []
        for i, vc in enumerate(section.get("visualContainers", []), start=1):
            cfg = vc.get("config")
            cfg = json.loads(cfg) if isinstance(cfg, str) else (cfg or {})
            single = cfg.get("singleVisual", {})
            visuals.append({"name": cfg.get("name") or f"visual{i}", "type": single.get("visualType", "visual"),
                            "title": _title(single), "refs": field_refs(single.get("prototypeQuery", single))})
        pages.append(_emit_page(result, ctx, report, model, page, visuals, page_path))
    _emit_report(result, ctx, report, model, pages)
    return result


class ReportConnector:
    """Triggered by a report's definition.pbir; reads the rest of the report folder itself."""

    name = "powerbi-report"
    extensions = (".pbir",)
    binary = False

    def parse(self, ctx: FileContext) -> ConnectorResult:
        assert ctx.root is not None
        folder = (ctx.root / ctx.path).parent
        rel_folder = PurePosixPath(ctx.path).parent
        report = folder.name.removesuffix(".Report")
        model = _model_name(json.loads(ctx.text or "{}"), report)

        legacy = folder / "report.json"
        pages_dir = folder / "definition" / "pages"
        if pages_dir.is_dir():
            return self._pbir(ctx, folder, rel_folder, report, model)
        if legacy.exists():
            return layout_result(legacy.read_text(encoding="utf-8"), report, model, ctx,
                                 (rel_folder / "report.json").as_posix())
        result = ConnectorResult()
        _emit_report(result, ctx, report, model, [])
        return result

    def _pbir(self, ctx: FileContext, folder: Path, rel_folder: PurePosixPath, report: str,
              model: str) -> ConnectorResult:
        result = ConnectorResult()
        pages_dir = folder / "definition" / "pages"
        order: list[str] = []
        pages_json = pages_dir / "pages.json"
        if pages_json.exists():
            order = json.loads(pages_json.read_text(encoding="utf-8")).get("pageOrder", [])
        page_dirs = sorted((p for p in pages_dir.iterdir() if p.is_dir()),
                           key=lambda p: order.index(p.name) if p.name in order else len(order))
        pages: list[str] = []
        for pdir in page_dirs:
            page_file = pdir / "page.json"
            meta = json.loads(page_file.read_text(encoding="utf-8")) if page_file.exists() else {}
            page = meta.get("displayName") or pdir.name
            visuals = []
            vroot = pdir / "visuals"
            for vdir in sorted(vroot.iterdir()) if vroot.is_dir() else []:
                vfile = vdir / "visual.json"
                if not vfile.exists():
                    continue
                raw = vfile.read_text(encoding="utf-8")
                v = json.loads(raw)
                body = v.get("visual", {})
                refs = field_refs(body.get("query", body))
                field_lines = {}
                lines = raw.splitlines()
                for _, _, field in refs:
                    value = json.dumps(field, ensure_ascii=False)
                    line = next((i for i, row in enumerate(lines, 1) if '"Property"' in row and value in row), 1)
                    field_lines[field] = line
                visuals.append({"name": v.get("name") or vdir.name, "type": body.get("visualType", "visual"),
                                "title": _title(body), "refs": refs, "line": min(field_lines.values(), default=1),
                                "field_lines": field_lines,
                                "file": (rel_folder / "definition" / "pages" / pdir.name /
                                         "visuals" / vdir.name / "visual.json").as_posix()})
            page_rel = (rel_folder / "definition" / "pages" / pdir.name / "page.json").as_posix()
            pages.append(_emit_page(result, ctx, report, model, page, visuals, page_rel))
        _emit_report(result, ctx, report, model, pages)
        return result


def _model_name(pbir: dict, fallback: str) -> str:
    ref = pbir.get("datasetReference", {})
    by_path = (ref.get("byPath") or {}).get("path")
    if by_path:
        name = PurePosixPath(by_path.replace("\\", "/")).name
        for suffix in (".SemanticModel", ".Dataset"):
            name = name.removesuffix(suffix)
        return name
    conn = (ref.get("byConnection") or {}).get("connectionString", "")
    for part in conn.split(";"):
        if part.strip().lower().startswith("initial catalog="):
            return part.split("=", 1)[1].strip()
    return fallback
