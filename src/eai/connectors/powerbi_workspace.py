"""Power BI workspace inventory from scanner JSON and legacy live-connection exports."""

from __future__ import annotations

import json
from pathlib import PurePosixPath
from uuid import UUID

from eai.connectors.base import FileContext, anchor_passage_id, node_id
from eai.models import ConnectorResult, Edge, Node, Passage


def _uuid(value) -> str | None:
    try:
        return str(UUID(str(value)))
    except (TypeError, ValueError):
        return None


def _node(result, ctx, kind, key, name, text, **props) -> str:
    nid = node_id("bi", kind, key)
    pid = anchor_passage_id(ctx.source, ctx.commit, ctx.path, f"{kind}-{key}")
    result.nodes.append(Node(id=nid, layer="bi", kind=kind, name=name, source=ctx.source, path=ctx.path,
                             passage_id=pid, props=props))
    result.passages.append(Passage(id=pid, source=ctx.source, path=ctx.path, layer="bi", language="json", kind=kind,
                                   symbol=name, start_line=0, end_line=0, commit=ctx.commit, commit_date=ctx.commit_date,
                                   text=text, node_id=nid))
    return nid


def powerbi_inventory(payload: dict, include_local: bool = False) -> dict:
    """Keep only fields used by the visual catalogue. Omit users, credentials, URLs and connection details."""
    def items(items, keys):
        return [{key: item[key] for key in keys if key in item and isinstance(item[key], str)}
                for item in items if isinstance(item, dict) and _uuid(item.get("id"))]

    workspaces = []
    for ws in payload.get("workspaces", []):
        if not isinstance(ws, dict) or not _uuid(ws.get("id")):
            continue
        datasets = items(ws.get("datasets", []), ("id", "name", *(("localModel",) if include_local else ())))
        reports = items(ws.get("reports", []), ("id", "name", "datasetId", "datasetWorkspaceId",
                                              *(("localReport",) if include_local else ())))
        workspaces.append({"id": ws["id"], "name": str(ws.get("name") or ws["id"]),
                           "datasets": datasets, "reports": reports})
    return {"workspaces": workspaces}


class WorkspaceConnector:
    name = "powerbi-workspaces"
    extensions = (".powerbi.json", "/connections.json")
    binary = False

    def parse(self, ctx: FileContext) -> ConnectorResult:
        data = json.loads(ctx.text)
        if ctx.path.lower().endswith("/connections.json"):
            return self._legacy(ctx, data)
        result = ConnectorResult()
        workspaces = powerbi_inventory(data, include_local=True)["workspaces"]
        known_models = {(_uuid(ds["id"])): (_uuid(w["id"]), ds) for w in workspaces for ds in w["datasets"]}
        workspace_names = {_uuid(w["id"]): w["name"] for w in workspaces}

        def link(src, dst, kind):
            result.edges.append(Edge(src=src, dst=dst, type=kind,
                                     evidence=anchor_passage_id(ctx.source, ctx.commit, ctx.path, src.replace("bi:", "", 1).replace(":", "-", 1))))

        for w in workspaces:
            wid, label = _uuid(w["id"]), w["name"]
            workspace = _node(result, ctx, "workspace", wid, label, f"Power BI workspace {label}.")
            for ds in w["datasets"]:
                key, name = _uuid(ds["id"]), ds.get("name") or ds["id"]
                model = _node(result, ctx, "shared_model", key, name,
                              f"Power BI semantic model {name} in workspace {label}. Model ID {key}.",
                              workspace=label, workspace_id=wid)
                link(workspace, model, "contains")
                if ds.get("localModel"):
                    link(model, node_id("bi", "model", ds["localModel"]), "using_definition")
            for report in w["reports"]:
                key, name = _uuid(report["id"]), report.get("name") or report["id"]
                model_id = _uuid(report.get("datasetId"))
                owner = _uuid(report.get("datasetWorkspaceId")) or known_models.get(model_id, (None, None))[0] or wid
                dataset = known_models.get(model_id, (None, None))[1]
                model_name = (dataset or {}).get("name", model_id)
                cross_workspace = bool(model_id and owner != wid)
                desc = f"Power BI report {name} in workspace {label}."
                if model_id:
                    desc += f" Uses semantic model {model_name} in {workspace_names.get(owner, owner)}."
                    if cross_workspace:
                        desc += " The report connects to a shared model across workspaces."
                rid = _node(result, ctx, "workspace_report", key, name, desc, workspace=label, workspace_id=wid,
                            cross_workspace=cross_workspace, model_id=model_id, model_name=model_name)
                link(workspace, rid, "contains")
                if model_id:
                    mid = node_id("bi", "shared_model", model_id)
                    if not dataset and all(n.id != mid for n in result.nodes):
                        _node(result, ctx, "shared_model", model_id, model_id,
                              f"Referenced Power BI model {model_id}; its definition was outside this export.",
                              workspace_id=owner, external=True)
                    link(rid, mid, "uses")
                if report.get("localReport"):
                    link(rid, node_id("bi", "report", report["localReport"]), "using_definition")
        return result

    @staticmethod
    def _legacy(ctx: FileContext, data: dict) -> ConnectorResult:
        result = ConnectorResult()
        artifacts = data.get("RemoteArtifacts") or data.get("remoteArtifacts") or []
        folders = PurePosixPath(ctx.path).parts[:-1]
        if not folders:
            return result
        legacy_source = folders[-1].casefold() == "src" and len(folders) >= 2
        report = folders[-2] if legacy_source else folders[-1].removesuffix(".Report")
        workspace = folders[-3] if legacy_source and len(folders) >= 3 else (folders[-2] if len(folders) >= 2 else ctx.source)
        wid = _node(result, ctx, "workspace", f"{ctx.source}/{workspace}", workspace,
                    f"Power BI workspace {workspace} inferred from its export folder.")
        connection = "live connection to a remote artifact" if artifacts else "local or imported model"
        rid = _node(result, ctx, "workspace_report", f"{ctx.source}/{workspace}/{report}", report,
                    f"Power BI report {report} has a {connection}. Workspace inferred from its export folder.",
                    workspace=workspace, connection="live" if artifacts else "imported")
        pid = result.passages[-1].id
        result.edges.extend([Edge(src=wid, dst=rid, type="contains", confidence="possible", evidence=pid),
                             Edge(src=rid, dst=node_id("bi", "report", report), type="using_definition",
                                  confidence="possible", evidence=pid)])
        for artifact in artifacts:
            if not isinstance(artifact, dict):
                continue
            mid = _uuid(artifact.get("DatasetId") or artifact.get("datasetId") or artifact.get("Id") or artifact.get("id"))
            if mid:
                result.nodes.append(Node(id=node_id("bi", "shared_model", mid), layer="bi", kind="shared_model",
                                         name=mid, source=ctx.source, path=ctx.path, props={"external": True}))
                result.edges.append(Edge(src=rid, dst=node_id("bi", "shared_model", mid), type="uses",
                                         evidence=result.passages[-1].id))
        return result
