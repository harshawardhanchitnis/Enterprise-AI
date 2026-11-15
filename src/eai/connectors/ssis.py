"""SSIS connector: Integration Services packages (.dtsx).

A package becomes:
  * nodes for the package, its containers (sequences, loops) and its tasks, joined by ``contains``
    edges, with ``precedes`` edges for the precedence constraints (control-flow order);
  * for each Execute SQL task, ``calls`` edges to the stored procedures it runs and ``reads`` or
    ``writes`` edges to the tables its statement touches (T-SQL token scan, see ``tsql.py``);
  * for each data flow, ``reads`` (or ``calls``, for a source that runs a procedure) edges from its
    sources and ``writes`` edges into its destinations;
  * citable passages for the package, each container and each SQL task and data flow, cited by
    the lines of the task's XML.
Connection managers (in the package or in the project's .conmgr files next to it) give each task its
database, so names are qualified as database.schema.name and meet the SQL connector's nodes.

Packages are XML from outside the team, so the parser refuses DTDs and entity declarations
(SSIS never writes them) and keeps nothing but element names, attributes, text and line numbers.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from xml.parsers import expat

import sqlglot

from eai.connectors.base import FileContext, input_file, node_id, passage_id
from eai.connectors.sql import projected_columns
from eai.connectors.tsql import dotted, qualify, scan
from eai.models import ConnectorResult, Edge, Node, Passage

# --------------------------------------------------------------------------- minimal XML tree


@dataclass(eq=False)
class XNode:
    tag: str  # local name, namespace removed
    attrs: dict[str, str]
    line: int
    end_line: int = 0
    children: list[XNode] = field(default_factory=list)
    _text: list[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "".join(self._text)

    def find(self, tag: str) -> XNode | None:
        return next((c for c in self.children if c.tag == tag), None)

    def findall(self, tag: str) -> list[XNode]:
        return [c for c in self.children if c.tag == tag]

    def iter(self, tag: str | None = None):
        if tag is None or self.tag == tag:
            yield self
        for c in self.children:
            yield from c.iter(tag)


def parse_xml(text: str) -> XNode:
    parser = expat.ParserCreate(namespace_separator="}")

    def forbid(*_args):
        raise ValueError("DTDs and entity declarations are not allowed in an SSIS package")

    parser.StartDoctypeDeclHandler = forbid
    parser.EntityDeclHandler = forbid
    parser.UnparsedEntityDeclHandler = forbid
    parser.ExternalEntityRefHandler = forbid
    root = XNode(tag="#document", attrs={}, line=1)
    stack = [root]

    def start(name, attrs):
        node = XNode(tag=name.rsplit("}", 1)[-1], attrs={k.rsplit("}", 1)[-1]: v for k, v in attrs.items()},
                     line=parser.CurrentLineNumber)
        stack[-1].children.append(node)
        stack.append(node)

    def end(_name):
        stack.pop().end_line = parser.CurrentLineNumber

    def chars(data):
        stack[-1]._text.append(data)

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = chars
    parser.Parse(text.lstrip("﻿"), True)
    return root


def prop(el: XNode, name: str) -> str | None:
    """An SSIS property: an attribute (2012+ format) or a <DTS:Property DTS:Name=...> child (2008)."""
    if name in el.attrs:
        return el.attrs[name]
    for c in el.children:
        if c.tag == "Property" and c.attrs.get("Name") == name:
            return c.text
    return None


# --------------------------------------------------------------------------- connections


@dataclass
class Connection:
    name: str
    database: str | None
    server: str | None
    file: str | None = None  # a flat-file connection: the path of the file it reads or writes


def _conn_string(cs: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for part in cs.split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip().lower()] = v.strip()
    return out


def _connections_in(root: XNode) -> dict[str, Connection]:
    found: dict[str, Connection] = {}
    for cm in root.iter("ConnectionManager"):
        name = prop(cm, "ObjectName")
        if not name:
            continue
        inner = next((c for c in cm.iter("ConnectionManager") if c is not cm and "ConnectionString" in c.attrs), None)
        cs = (inner.attrs.get("ConnectionString") if inner else prop(cm, "ConnectionString")) or ""
        kv = _conn_string(cs)
        flat = "FLATFILE" in (prop(cm, "CreationName") or "").upper()
        conn = Connection(name=name, database=kv.get("initial catalog") or kv.get("database"),
                          server=kv.get("data source") or kv.get("server"), file=cs.strip() if flat and cs.strip() else None)
        found[name] = conn
        if dtsid := prop(cm, "DTSID"):
            found[dtsid.upper()] = conn
    return found


_BRACKET = re.compile(r"\[([^\]]+)\]")
_HAS_SQL = re.compile(r"\b(SELECT|INSERT|UPDATE|DELETE|MERGE|EXEC|EXECUTE)\b", re.I)


def _lookup(conns: dict[str, Connection], *refs: str | None) -> Connection | None:
    for ref in refs:
        if not ref:
            continue
        key = ref.split(":", 1)[0].upper() if ref.startswith("{") else ref
        if connection := conns.get(key) or conns.get(key.upper()):
            return connection
        m = _BRACKET.search(ref)  # Project.ConnectionManagers[Name] or Package.ConnectionManagers[Name]
        if m and m.group(1) in conns:
            return conns[m.group(1)]
    return None


# --------------------------------------------------------------------------- connector

CONTAINER_TYPES = {"STOCK:SEQUENCE": "Sequence", "STOCK:FORLOOP": "For Loop", "STOCK:FOREACHLOOP": "Foreach Loop"}


@dataclass
class _Task:
    xml: XNode
    ref: str  # Package\Container\Task
    name: str
    etype: str
    nid: str
    kind: str
    summary: str = ""
    children: list[_Task] = field(default_factory=list)
    precedence: list[tuple[str, str]] = field(default_factory=list)  # (from ref, to ref) among children


class SsisConnector:
    name = "ssis"
    extensions = (".dtsx",)
    binary = False

    def parse(self, ctx: FileContext) -> ConnectorResult:
        result = ConnectorResult()
        doc = parse_xml(ctx.text)
        pkg_el = next((c for c in doc.children if c.tag == "Executable"), None)
        if pkg_el is None:
            return result
        conns: dict[str, Connection] = {}
        folder = (ctx.root / ctx.path).parent if ctx.root else None
        if folder and folder.is_dir():
            for f in sorted(folder.glob("*.conmgr")):
                conns.update(_connections_in(parse_xml(f.read_text(encoding="utf-8-sig", errors="replace"))))
        conns.update(_connections_in(pkg_el.find("ConnectionManagers") or XNode("x", {}, 0)))

        # A package is known by its file: an Execute Package task names the file, and Visual Studio leaves the
        # object name of many packages at its default ("Package1"), which several files then share.
        object_name = prop(pkg_el, "ObjectName")
        pkg_name = PurePosixPath(ctx.path).stem
        base = f"{ctx.source}/{pkg_name}"
        pkg = _Task(xml=pkg_el, ref=prop(pkg_el, "refId") or "Package", name=pkg_name,
                    etype="Microsoft.Package", nid=node_id("etl", "package", base), kind="package")
        self._children(pkg, base, ctx, conns, result)

        conn_text = "; ".join(sorted({f"{c.name} (database {c.database or '?'})" for c in conns.values()}))
        head = [f"SSIS PACKAGE {pkg_name}", f"File: {ctx.path}"]
        if object_name and object_name != pkg_name:
            head.append(f"Object name in the package: {object_name}")
        if conn_text:
            head.append(f"Connections: {conn_text}")
        variables = [prop(v, "ObjectName") for v in (pkg_el.find("Variables") or XNode("x", {}, 0)).findall("Variable")]
        if any(variables):
            head.append("Variables: " + ", ".join(v for v in variables if v))
        head.append("Steps in order:")
        head.extend(self._outline(pkg))
        pid = passage_id(ctx.source, ctx.commit, ctx.path, pkg_el.line, pkg_el.end_line)
        result.nodes.append(Node(id=pkg.nid, kind="package", layer="etl", name=pkg_name, source=ctx.source,
                                 path=ctx.path, passage_id=pid, props={"tasks": sum(1 for _ in self._all(pkg)) - 1}))
        result.passages.append(self._passage(ctx, pid, pkg_el.line, pkg_el.end_line, "package", pkg_name, head,
                                             "", pkg.nid))
        return result

    # ------------------------------------------------------------- executables
    def _all(self, t: _Task):
        yield t
        for c in t.children:
            yield from self._all(c)

    def _children(self, parent: _Task, base: str, ctx: FileContext, conns, result: ConnectorResult) -> None:
        exes = parent.xml.find("Executables")
        for ex in (exes.findall("Executable") if exes else []):
            etype = prop(ex, "ExecutableType") or prop(ex, "CreationName") or "?"
            name = prop(ex, "ObjectName") or "?"
            ref = prop(ex, "refId") or f"{parent.ref}\\{name}"
            rel = "/".join(ref.split("\\")[1:]) or name
            if etype in CONTAINER_TYPES:
                kind = "container"
            elif etype == "Microsoft.ExecuteSQLTask":
                kind = "sql_task"
            elif etype == "Microsoft.Pipeline":
                kind = "data_flow"
            else:
                kind = "task"
            task = _Task(xml=ex, ref=ref, name=name, etype=etype, nid=node_id("etl", kind, f"{base}/{rel}"), kind=kind)
            parent.children.append(task)
            pid = passage_id(ctx.source, ctx.commit, ctx.path, ex.line, ex.end_line)
            result.edges.append(Edge(src=parent.nid, dst=task.nid, type="contains", evidence=pid))
            disabled = (prop(ex, "Disabled") or "").lower() == "true"
            props = {"type": etype, "package": base.split("/", 1)[1], "disabled": disabled}
            where = " > ".join([base.split("/", 1)[1], *rel.split("/")[:-1]])
            if kind == "container":
                self._children(task, base, ctx, conns, result)
                head = [f"SSIS CONTAINER '{name}' ({CONTAINER_TYPES[etype]})", f"Package: {where}", "Steps in order:"]
                head.extend(self._outline(task))
                task.summary = f"{CONTAINER_TYPES[etype].lower()} of {len(task.children)} steps"
                result.passages.append(self._passage(ctx, pid, ex.line, ex.end_line, "container", f"{where} > {name}",
                                                     head, "", task.nid))
                has_passage = True
            elif kind == "sql_task":
                has_passage = self._sql_task(task, where, ctx, conns, pid, result)
            elif kind == "data_flow":
                has_passage = self._data_flow(task, where, ctx, conns, pid, result)
            else:
                has_passage = False
                expr = next((c.attrs.get("Expression") for c in ex.iter("ExpressionTask")), None)
                child_pkg = next((c.text.strip() for c in ex.iter("PackageName")), None)
                if expr:
                    task.summary = f"expression: {expr}"
                elif child_pkg:
                    task.summary = f"runs package {child_pkg}"
                    result.edges.append(Edge(src=task.nid, dst=node_id("etl", "package", f"{ctx.source}/{Path(child_pkg).stem}"),
                                             type="calls", evidence=pid))
                else:
                    task.summary = etype
            if disabled:
                task.summary += " (disabled)"
            if not has_passage:
                result.passages.append(self._passage(ctx, pid, ex.line, ex.end_line, kind, f"{where} > {name}",
                    [f"SSIS TASK {name}", f"Type: {etype}", f"Summary: {task.summary}"],
                    "\n".join(ctx.text.splitlines()[ex.line - 1:ex.end_line]), task.nid))
            result.nodes.append(Node(id=task.nid, kind=kind, layer="etl", name=rel.replace("/", " > "), source=ctx.source,
                                     path=ctx.path, passage_id=pid, props=props))
        pcs = parent.xml.find("PrecedenceConstraints")
        by_ref = {c.ref: c for c in parent.children}
        for pc in (pcs.findall("PrecedenceConstraint") if pcs else []):
            src, dst = by_ref.get(prop(pc, "From") or ""), by_ref.get(prop(pc, "To") or "")
            if src and dst:
                parent.precedence.append((src.ref, dst.ref))
                result.edges.append(Edge(src=src.nid, dst=dst.nid, type="precedes",
                                         evidence=passage_id(ctx.source, ctx.commit, ctx.path, parent.xml.line, parent.xml.end_line),
                                         props={"value": prop(pc, "Value") or "success"}))

    @staticmethod
    def _ordered(t: _Task) -> list[_Task]:
        """Children in execution order (precedence constraints; ties in document order)."""
        indeg = {c.ref: 0 for c in t.children}
        nxt: dict[str, list[str]] = {c.ref: [] for c in t.children}
        for a, b in t.precedence:
            nxt[a].append(b)
            indeg[b] += 1
        order: list[_Task] = []
        ready = [c for c in t.children if indeg[c.ref] == 0]
        by_ref = {c.ref: c for c in t.children}
        while ready:
            cur = ready.pop(0)
            order.append(cur)
            for b in nxt[cur.ref]:
                indeg[b] -= 1
                if indeg[b] == 0:
                    ready.append(by_ref[b])
        order.extend(c for c in t.children if c not in order)  # a cycle: keep document order
        return order

    def _outline(self, t: _Task) -> list[str]:
        return [f"{i}. {c.name} ({c.summary})" for i, c in enumerate(self._ordered(t), 1)]

    # ------------------------------------------------------------- Execute SQL task
    def _sql_task(self, task: _Task, where: str, ctx, conns, pid, result: ConnectorResult) -> bool:
        data = next(task.xml.iter("SqlTaskData"), None)
        if data is None:
            task.summary = "Execute SQL"
            return False
        sql = data.attrs.get("SqlStatementSource", "")
        conn = _lookup(conns, data.attrs.get("Connection"))
        db = conn.database if conn else None
        found = self._edges_for_sql(task.nid, sql, db, pid, result)
        task.summary = "Execute SQL: " + " ".join(sql.split())[:90]
        head = [f"SSIS EXECUTE SQL TASK '{task.name}'", f"Package: {where}"]
        if conn:
            head.append(f"Connection: {conn.name} (database {conn.database or '?'})")
        head.extend(found)
        result.passages.append(self._passage(ctx, pid, task.xml.line, task.xml.end_line, "sql_task",
                                             f"{where} > {task.name}", head, "SQL:\n" + sql, task.nid))
        return True

    @staticmethod
    def _edges_for_sql(src: str, sql: str, database: str | None, pid: str, result: ConnectorResult,
                       role: str | None = None, as_write: bool = False) -> list[str]:
        s = scan(sql)

        def q(n: str) -> str:
            return qualify(n, database, "tsql")

        reads, writes = {q(n) for n in s.reads}, {q(n) for n in s.writes}
        if as_write:
            reads, writes = set(), writes | reads
        calls, funcs = {q(n) for n in s.calls}, {q(n) for n in s.functions}
        props = {"method": "token-scan", **({"role": role} if role else {})}
        stars = {q(n) for n in s.star_tables}

        def table_props(t: str) -> dict:
            # only real SQL says which columns it names; a bare destination table takes every mapped column
            if as_write or not _HAS_SQL.search(sql):
                return props
            return {**props, "idents": sorted(s.names), "star": t in stars}
        for t in sorted(writes):
            result.edges.append(Edge(src=src, dst=node_id("data", "table", t), type="writes", evidence=pid,
                                     props=table_props(t)))
        for t in sorted(reads - writes):
            result.edges.append(Edge(src=src, dst=node_id("data", "table", t), type="reads", evidence=pid,
                                     props=table_props(t)))
        for p in sorted(calls):  # a data flow source that runs a procedure reads its result set
            result.edges.append(Edge(src=src, dst=node_id("data", "procedure", p),
                                     type="reads" if role == "source" else "calls", evidence=pid, props=props))
        for f in sorted(funcs):
            result.edges.append(Edge(src=src, dst=node_id("data", "function", f), type="calls", evidence=pid,
                                     props=props))
        lines = []
        if writes:
            lines.append("Writes: " + ", ".join(sorted(writes)))
        if reads - writes:
            lines.append("Reads: " + ", ".join(sorted(reads - writes)))
        if role == "source" and calls:
            lines.append("Reads the result of: " + ", ".join(sorted(calls)))
            calls = set()
        if calls | funcs:
            lines.append("Calls: " + ", ".join(sorted(calls | funcs)))
        return lines

    # ------------------------------------------------------------- data flow
    def _data_flow(self, task: _Task, where: str, ctx, conns, pid, result: ConnectorResult) -> bool:
        def role_of(comp: XNode) -> int:
            cls = comp.attrs.get("componentClassID", "") + " " + comp.attrs.get("description", "")
            return 2 if "Destination" in cls else (0 if "Source" in cls else 1)

        comps = sorted(task.xml.iter("component"), key=role_of)  # sources, transforms, destinations
        head = [f"SSIS DATA FLOW '{task.name}'", f"Package: {where}"]
        body: list[str] = []
        parts: list[str] = []
        output_columns: dict[str, set[str]] = {}
        mappings: list[tuple[str, str]] = []
        transforms: list[tuple[XNode, str | None]] = []
        for comp in comps:
            cls = comp.attrs.get("componentClassID", "")
            label = comp.attrs.get("description") or cls.split(".")[-1]
            cname = comp.attrs.get("name", "?")
            props = {p.attrs.get("name"): p.text for p in (comp.find("properties") or XNode("x", {}, 0)).findall("property")}
            conn_el = next(comp.iter("connection"), None)
            conn = _lookup(conns, conn_el.attrs.get("connectionManagerID"),
                           conn_el.attrs.get("connectionManagerRefId")) if conn_el is not None else None
            db = conn.database if conn else None
            role = "destination" if "Destination" in cls or "destination" in label.lower() else (
                "source" if "Source" in cls or "source" in label.lower() else "transform")
            access = (props.get("AccessMode") or "").strip()
            command = (props.get("SqlCommand") or "").strip()
            rowset = (props.get("OpenRowset") or props.get("TableOrViewName") or "").strip()
            line = f"{role.capitalize()} '{cname}' ({label})"
            if conn and conn.file:  # a flat file: the data flow reads (or writes) the file itself
                fid, fname = input_file(conn.file)
                etype = "writes" if role == "destination" else "reads"
                result.nodes.append(Node(id=fid, kind="file", layer="data", name=fname, source=ctx.source,
                                         props={"stated_path": conn.file}))
                result.edges.append(Edge(src=task.nid, dst=fid, type=etype, evidence=pid,
                                         props={"role": role, "component": cname, "stated_path": conn.file}))
                body.append(f"{line}: file {conn.file}")
                parts.append(f"{'Writes' if etype == 'writes' else 'Reads'} file: {fname} (stated path {conn.file})")
                continue
            if conn:
                line += f" on {conn.name} (database {conn.database or '?'})"
            if command and (role != "destination" or access == "2"):
                # a destination given as a SQL command writes the table its SELECT names
                found = self._edges_for_sql(task.nid, command, db, pid, result, role, as_write=role == "destination")
                body.append(f"{line}: SQL command\n{command}")
                parts.extend(found)
            elif rowset:
                name = qualify(dotted(rowset), db, "tsql")
                etype = "writes" if role == "destination" else "reads"
                result.edges.append(Edge(src=task.nid, dst=node_id("data", "table", name), type=etype, evidence=pid,
                                         props={"role": role, "component": cname}))
                fast = " (fast load)" if role == "destination" and access in ("3", "4") else ""
                body.append(f"{line}: table {rowset}{fast}")
                parts.append(f"{'Writes' if etype == 'writes' else 'Reads'}: {name}")
            else:
                body.append(line)
            if role == "source":
                self._source_columns(comp, rowset, command, db, output_columns)
            if role == "transform":
                transforms.append((comp, db))
            if role == "destination":
                ext = {c.attrs.get("refId"): c.attrs.get("name") for c in comp.iter("externalMetadataColumn")}
                mapping = []
                for ic in comp.iter("inputColumn"):
                    src_col, dst_col = ic.attrs.get("cachedName"), ext.get(ic.attrs.get("externalMetadataColumnId"))
                    if src_col and dst_col:
                        mapping.append(src_col if src_col == dst_col else f"{src_col} -> {dst_col}")
                    lineage_id = ic.attrs.get("lineageId")
                    if rowset and lineage_id and dst_col:
                        target = qualify(dotted(rowset), db, "tsql")
                        mappings.append((f"{target}.{dst_col.lower()}", lineage_id))
                if mapping:
                    body.append("Columns: " + ", ".join(mapping))
        # Components in exported XML need not be in data-flow order. Resolve known lineage IDs
        # to a fixed point before applying destination mappings; never invent unknown inputs.
        for _ in range(len(transforms) + 1):
            before = {key: set(value) for key, value in output_columns.items()}
            for comp, database in transforms:
                self._transform_columns(comp, database, output_columns)
            if before == output_columns:
                break
        head.extend(dict.fromkeys(parts))
        for target, lineage_id in mappings:
            sources = output_columns.get(lineage_id, set())
            for source in sources:
                result.edges.append(Edge(src=node_id("data", "column", target), dst=source, type="maps_to",
                                         evidence=pid, confidence="verified" if len(sources) == 1 else "possible"))
        writes = [p for p in parts if p.startswith("Writes")]
        task.summary = "data flow" + (f"; {writes[0].lower()}" if writes else "")
        result.passages.append(self._passage(ctx, pid, task.xml.line, task.xml.end_line, "data_flow",
                                             f"{where} > {task.name}", head, "\n".join(body), task.nid))
        return True

    @staticmethod
    def _source_columns(comp: XNode, rowset: str, command: str, database: str | None, columns: dict) -> None:
        by_name = SsisConnector._query_columns(command, database)
        table = qualify(dotted(rowset), database, "tsql") if rowset and not command else None
        for col in comp.iter("outputColumn"):
            lineage_id, name = col.attrs.get("lineageId") or col.attrs.get("refId"), col.attrs.get("name")
            if lineage_id and name:
                sources = {node_id("data", "column", f"{table}.{name.lower()}")} if table else by_name.get(name.lower(), set())
                columns.setdefault(lineage_id, set()).update(sources)

    @staticmethod
    def _query_columns(command: str, database: str | None) -> dict[str, set[str]]:
        if command:
            try:
                query = sqlglot.parse_one(command, read="tsql")
                return {name.casefold(): refs for name, refs in projected_columns(query, "tsql", database).items()}
            except sqlglot.errors.SqlglotError:
                pass
        return {}

    @staticmethod
    def _transform_columns(comp: XNode, database: str | None, columns: dict) -> None:
        # SSIS displays human-readable expressions but records their input IDs in the compiled expression.
        # Component order, casts and nested expressions may be opaque, so emit only complete mappings.
        query = next((p.text for p in comp.iter("property") if p.attrs.get("name") == "SqlCommand"), "")
        lookup = SsisConnector._query_columns(query, database)
        lookup_keys = {ic.attrs.get("lineageId") for ic in comp.iter("inputColumn")
                       if any(p.attrs.get("name") == "JoinToReferenceColumn" for p in ic.iter("property"))}
        keys = set().union(*(columns.get(key, set()) for key in lookup_keys))
        for col in comp.iter("outputColumn"):
            lineage_id = col.attrs.get("lineageId") or col.attrs.get("refId")
            metadata = {p.attrs.get("name"): p.text for p in col.iter("property")}
            lookup_ref = metadata.get("CopyFromReferenceColumn", "").strip().casefold()
            if lineage_id and lookup_ref in lookup:
                columns[lineage_id] = lookup[lookup_ref] | keys
            refs = set(re.findall(r"#(\d+)", metadata.get("Expression", "")))
            if lineage_id and refs and refs <= columns.keys() and all(columns[key] for key in refs):
                columns[lineage_id] = set().union(*(columns[key] for key in refs))

    @staticmethod
    def _passage(ctx, pid, start, end, kind, symbol, head: list[str], body: str, node: str) -> Passage:
        return Passage(id=pid, source=ctx.source, path=ctx.path, layer="etl", language="ssis", kind=kind,
                       symbol=symbol, start_line=start, end_line=end, commit=ctx.commit, commit_date=ctx.commit_date,
                       text="\n".join(head) + ("\n\n" + body if body else ""), node_id=node)
