"""Citable PowerShell script text, including help and parameters; scripts are never executed."""

from eai.connectors.base import FileContext, node_id, passage_id
from eai.models import ConnectorResult, Edge, Node, Passage


class PowerShellConnector:
    name = "powershell"
    extensions = (".ps1", ".psm1")
    binary = False

    def parse(self, ctx: FileContext) -> ConnectorResult:
        result = ConnectorResult()
        lines = ctx.text.splitlines()
        if not lines:
            return result
        script = node_id("code", "script", f"{ctx.source}/{ctx.path}")
        for offset in range(0, len(lines), 80):
            start, end = offset + 1, min(offset + 80, len(lines))
            pid = passage_id(ctx.source, ctx.commit, ctx.path, start, end)
            nid = script if offset == 0 else node_id("code", "script_part", f"{ctx.source}/{ctx.path}#{start}")
            result.nodes.append(Node(id=nid, layer="code", kind="script" if offset == 0 else "script_part",
                                     name=ctx.path if offset == 0 else f"{ctx.path} lines {start}-{end}",
                                     source=ctx.source, path=ctx.path, passage_id=pid, props={"language": "powershell"}))
            result.passages.append(Passage(id=pid, source=ctx.source, path=ctx.path, layer="code", language="powershell",
                kind="script", symbol=ctx.path, start_line=start, end_line=end, commit=ctx.commit,
                commit_date=ctx.commit_date, node_id=nid, text=f"PowerShell script {ctx.path}\n" + "\n".join(lines[offset:end])))
            if offset:
                result.edges.append(Edge(src=script, dst=nid, type="contains", evidence=pid))
        return result
