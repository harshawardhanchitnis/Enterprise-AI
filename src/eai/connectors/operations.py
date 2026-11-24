"""Index business definitions, data checks and job history as citable graph objects."""

from __future__ import annotations

from eai.connectors.base import FileContext, anchor_passage_id, node_id
from eai.connectors.sql_agent import _job_id
from eai.models import ConnectorResult, Edge, Node, Passage
from eai.operations import Catalogue


def _sql_uses(sql: str) -> dict:
    """The column names a metric's query uses, as the SQL connector records them for routines ("idents"), so an
    impact walk can tell a metric that reads a view's changed column from one that only reads the view."""
    import sqlglot
    from sqlglot import exp

    try:
        tree = sqlglot.parse_one(sql or "", read="sqlite")
    except sqlglot.errors.SqlglotError:
        return {}
    if tree is None:
        return {}
    return {"idents": sorted({c.name.lower() for c in tree.find_all(exp.Column) if c.name}),
            "star": any(True for _ in tree.find_all(exp.Star))}


class OperationsConnector:
    name = "operations"
    extensions = (".operations.json",)
    binary = False

    def parse(self, ctx: FileContext) -> ConnectorResult:
        c = Catalogue.model_validate_json(ctx.text)
        r = ConnectorResult()
        for kind, entries in (("runbook", c.runbooks), ("glossary", c.glossary)):
            for key, note in entries.items():
                nid = node_id("doc", kind, f"{ctx.source}/{key}")
                pid = anchor_passage_id(ctx.source, ctx.commit, ctx.path, f"{kind}-{key}")
                r.nodes.append(Node(id=nid, kind=kind, layer="doc", name=note.title, source=ctx.source,
                                    path=ctx.path, passage_id=pid, props={"document": note.document}))
                r.passages.append(Passage(id=pid, source=ctx.source, path=ctx.path, layer="doc", language="json",
                                          kind=kind, symbol=note.title, start_line=0, end_line=0, commit=ctx.commit,
                                          commit_date=ctx.commit_date, node_id=nid,
                                          text=f"{note.title}\n{note.description}\nDocument: {note.document}\n"
                                               + "Linked assets: " + ", ".join(note.assets)))
                r.edges.append(Edge(src=nid, dst=node_id("doc", "file", f"{ctx.source}/{note.document}"),
                                    type="documented_in", evidence=pid))
                r.edges.extend(Edge(src=nid, dst=asset, type="documents", evidence=pid) for asset in note.assets)
        for kind, layer, entries in (("metric", "data", c.metrics), ("quality_check", "etl", c.checks),
                                     ("freshness", "etl", c.freshness)):
            for key, item in entries.items():
                nid = node_id(layer, kind, f"{ctx.source}/{key}")
                pid = anchor_passage_id(ctx.source, ctx.commit, ctx.path, f"{kind}-{key}")
                text = f"{kind.replace('_', ' ').title()} {item.title}\n{item.description}"
                if kind == "freshness":
                    text += f"\nExpected successful run of {item.job} every {item.max_age_hours} hours."
                    r.edges.append(Edge(src=nid, dst=_job_id(ctx.source, item.job), type="checks", evidence=pid))
                elif kind == "quality_check":
                    text += f"\nExpected result: {item.expected}. Query: {item.sql}"
                else:
                    text += f"\nUnits: {item.unit}. Approved query: {item.sql}"
                r.nodes.append(Node(id=nid, kind=kind, layer=layer, name=item.title, source=ctx.source, path=ctx.path,
                                    passage_id=pid, props={"operational": True}))
                r.passages.append(Passage(id=pid, source=ctx.source, path=ctx.path, layer=layer, language="json", kind=kind,
                                          symbol=item.title, start_line=0, end_line=0, commit=ctx.commit,
                                          commit_date=ctx.commit_date, text=text, node_id=nid))
                uses = _sql_uses(item.sql) if kind == "metric" else {}
                r.edges.extend(Edge(src=nid, dst=asset, type="checks" if kind != "metric" else "reads", evidence=pid,
                                    props=uses) for asset in item.assets if asset.count(":") >= 2)
        for i, run in enumerate(c.runs, start=1):
            nid = node_id("etl", "job_run", f"{ctx.source}/{run.job.casefold()}/{i}")
            pid = anchor_passage_id(ctx.source, ctx.commit, ctx.path, f"job-run-{i}")
            when = run.finished_at.isoformat()
            evidence = f"{'Sample' if c.sample_history else 'Recorded'} run of {run.job}: {run.status} at {when}. {run.detail}"
            r.nodes.append(Node(id=nid, layer="etl", kind="job_run", name=f"{run.job} · {run.status} · {when}", source=ctx.source,
                                path=ctx.path, passage_id=pid, props={"sample": c.sample_history, "status": run.status,
                                                                     "finished_at": when}))
            r.passages.append(Passage(id=pid, source=ctx.source, path=ctx.path, layer="etl", language="json", kind="job_run",
                                      symbol=run.job, start_line=0, end_line=0, commit=ctx.commit,
                                      commit_date=ctx.commit_date, text=evidence, node_id=nid))
            r.edges.append(Edge(src=_job_id(ctx.source, run.job), dst=nid, type="recorded_run", evidence=pid))
        return r
