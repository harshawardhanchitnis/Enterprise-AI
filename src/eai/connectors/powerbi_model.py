"""Power BI semantic models: TMDL files (Power BI projects) and .pbix files (through pbixray).

Both formats are normalised into one small model (tables, columns, measures, relationships, Power
Query sources), then turned into passages and graph edges by the same code:

  * BI table   --reads-->   SQL table or view named in its Power Query (M) source
  * BI column  --maps_to--> the source column of that table or view (column-level lineage)
  * measure / calculated column --uses--> every column and measure its DAX references
  * relationship: from-column --relates_to--> to-column
"""

from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import PurePosixPath

import sqlglot
from sqlglot import exp

from eai.connectors.base import FileContext, anchor_passage_id, line_slice, node_id, passage_id
from eai.connectors.sql import table_name
from eai.connectors.tsql import qualify
from eai.models import ConnectorResult, Edge, Node, Passage

# --------------------------------------------------------------------------- TMDL parsing

_DECL_KEYWORDS = (
    "table", "column", "measure", "partition", "hierarchy", "level", "relationship", "expression", "model", "ref",
    "annotation", "calculationGroup", "calculationItem", "role", "perspective", "culture", "database",
    "dataSource", "queryGroup", "variation", "extendedProperty", "tablePermission", "formatStringDefinition",
)
_DECL = re.compile(r"^(?P<kw>" + "|".join(_DECL_KEYWORDS) + r")\b\s*(?P<rest>.*)$")
_PROP = re.compile(r"^(?P<key>[A-Za-z][A-Za-z0-9_]*)\s*:\s*(?P<val>.*)$")
_PROP_EXPR = re.compile(r"^(?P<key>[A-Za-z][A-Za-z0-9_]*)\s*=\s*(?P<val>.*)$")


@dataclass
class TmdlObject:
    kind: str
    name: str
    indent: int
    start: int
    end: int
    expression: str | None = None
    props: dict[str, str] = field(default_factory=dict)
    children: list[TmdlObject] = field(default_factory=list)
    description: str = ""


def _indent(line: str) -> int:
    width = 0
    for ch in line:
        if ch == "\t":
            width += 4
        elif ch == " ":
            width += 1
        else:
            break
    return width // 4


def _split_name(rest: str) -> tuple[str, str | None]:
    """'Name with spaces' = expr  |  Name = expr  |  Name"""
    rest = rest.strip()
    if rest.startswith("'"):
        i, name = 1, []
        while i < len(rest):
            if rest[i] == "'" and rest[i + 1:i + 2] == "'":
                name.append("'")
                i += 2
                continue
            if rest[i] == "'":
                break
            name.append(rest[i])
            i += 1
        after = rest[i + 1:].strip()
        expr = after[1:].strip() if after.startswith("=") else None
        return "".join(name), expr
    if "=" in rest:
        name, expr = rest.split("=", 1)
        return name.strip(), expr.strip()
    return rest, None


def parse_tmdl(text: str) -> list[TmdlObject]:
    lines = text.splitlines()
    roots: list[TmdlObject] = []
    stack: list[TmdlObject] = []
    description: list[str] = []
    i = 0

    def collect(start_idx: int, min_indent: int, fenced: bool) -> tuple[str, int]:
        """Collect an expression body starting at line index start_idx; returns (text, next index)."""
        body: list[str] = []
        j = start_idx
        while j < len(lines):
            raw = lines[j]
            if fenced:
                if raw.strip() == "```":
                    return "\n".join(body), j + 1
                body.append(raw.strip("\t"))
                j += 1
                continue
            if raw.strip() and _indent(raw) < min_indent:
                break
            body.append(raw.strip("\t"))
            j += 1
        while body and not body[-1].strip():
            body.pop()
        return "\n".join(body), j

    while i < len(lines):
        raw = lines[i]
        stripped = raw.strip()
        if not stripped:
            i += 1
            continue
        ind = _indent(raw)
        if stripped.startswith("///"):
            description.append(stripped[3:].strip())
            i += 1
            continue
        while stack and stack[-1].indent >= ind:
            stack.pop()
        m = _DECL.match(stripped)
        if m and not _PROP.match(stripped):
            kw, rest = m.group("kw"), m.group("rest")
            if kw == "ref":
                kw2, _, rest = rest.partition(" ")
                kw = f"ref {kw2}"
            name, expr = _split_name(rest)
            obj = TmdlObject(kind=kw, name=name, indent=ind, start=i + 1, end=i + 1,
                             description=" ".join(description))
            description = []
            nxt = i + 1
            if expr == "```":
                obj.expression, nxt = collect(i + 1, 0, fenced=True)
            elif expr is not None:
                cont, nxt = collect(i + 1, ind + 2, fenced=False)
                obj.expression = (expr + ("\n" + cont if cont else "")).strip()
            (stack[-1].children if stack else roots).append(obj)
            stack.append(obj)
            i = nxt
            continue
        owner = stack[-1] if stack else None
        if owner and stripped in ("isKey",):
            owner.props[stripped] = "true"
            i += 1
            continue
        pm = _PROP.match(stripped)
        if pm and owner is not None:
            owner.props[pm.group("key")] = pm.group("val").strip()
            i += 1
            continue
        pe = _PROP_EXPR.match(stripped)
        if pe and owner is not None:
            val = pe.group("val").strip()
            if val == "```":
                body, i = collect(i + 1, 0, fenced=True)
            elif val:
                cont, i = collect(i + 1, ind + 1, fenced=False)
                body = val + ("\n" + cont if cont else "")
            else:
                body, i = collect(i + 1, ind + 1, fenced=False)
            owner.props[pe.group("key")] = body.strip()
            continue
        i += 1

    def close(obj: TmdlObject, end_limit: int) -> int:
        last = obj.start
        for child in obj.children:
            last = max(last, close(child, end_limit))
        obj.end = max(obj.end, last)
        return obj.end

    # an object ends where the next sibling (or the file) begins, minus trailing blank lines
    def assign_ends(objs: list[TmdlObject], limit: int) -> None:
        for idx, obj in enumerate(objs):
            stop = objs[idx + 1].start - 1 if idx + 1 < len(objs) else limit
            while stop > obj.start and not lines[stop - 1].strip():
                stop -= 1
            while stop > obj.start and lines[stop - 1].strip().startswith("///"):
                stop -= 1
            obj.end = stop
            assign_ends(obj.children, stop)

    assign_ends(roots, len(lines))
    for r in roots:
        close(r, len(lines))
    return roots


# --------------------------------------------------------------------------- DAX and M

_DAX_STRING = re.compile(r'"(?:[^"]|"")*"')
_DAX_COMMENT = re.compile(r"//[^\n]*|--[^\n]*|/\*.*?\*/", re.DOTALL)
_DAX_REF = re.compile(r"(?:'((?:[^']|'')+)'|([A-Za-z_][A-Za-z0-9_]*))?\[([^\[\]]+)\]")


def dax_references(expr: str) -> list[tuple[str | None, str]]:
    """(table or None, name) for every column or measure reference in a DAX expression."""
    clean = _DAX_COMMENT.sub(" ", _DAX_STRING.sub('""', expr or ""))
    out: list[tuple[str | None, str]] = []
    for m in _DAX_REF.finditer(clean):
        table = (m.group(1) or "").replace("''", "'") or m.group(2)
        ref = (table, m.group(3).strip())
        if ref not in out:
            out.append(ref)
    return out


_NAV = re.compile(r"\{\s*\[([^\]]*)\]\s*\}\s*\[\s*Data\s*\]")
_KV = re.compile(r'(\w+)\s*=\s*"([^"]*)"')
_M_STRING = re.compile(r'"((?:[^"]|"")*)"')
_SQL_START = re.compile(r"^\s*(select|with)\b", re.IGNORECASE)
_SQL_SERVER_DB = re.compile(r'Sql\.Databases?\s*\(\s*"(?:[^"]|"")*"\s*(?:,\s*"((?:[^"]|"")*)")?')


def m_unescape(text: str) -> str:
    """Body of an M string literal: "" is a quote, #(lf), #(cr) and #(tab) are control characters."""
    return text.replace('""', '"').replace("#(lf)", "\n").replace("#(cr)", "").replace("#(tab)", "\t")


def m_sources(m: str) -> list[str]:
    """SQL tables or views a Power Query (M) expression reads, in lower case.

    Navigation steps give schema.name; native queries are parsed with sqlglot. For SQL Server
    (Sql.Database) the database named in the call qualifies the names, as the SQL connector does.
    """
    if not m:
        return []
    db_match = _SQL_SERVER_DB.search(m)
    dialect = "tsql" if db_match else "postgres"
    database = m_unescape(db_match.group(1)) if db_match and db_match.group(1) else None

    def q(name: str) -> str:
        return qualify(name, database, dialect) if dialect == "tsql" else name

    out: list[str] = []
    for nav in _NAV.finditer(m):
        kv = dict(_KV.findall(nav.group(1)))
        item = kv.get("Item") or kv.get("Name")
        if item:
            schema = kv.get("Schema")
            name = q((f"{schema}.{item}" if schema and "." not in item else item).lower())
            if name not in out:
                out.append(name)
    # Native SQL (Value.NativeQuery or [Query="..."]): any string literal that reads as a query.
    for lit in _M_STRING.finditer(m):
        sql = m_unescape(lit.group(1))
        if not _SQL_START.match(sql):
            continue
        try:
            tree = sqlglot.parse_one(sql, read=dialect)
        except Exception:
            continue
        ctes = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
        for t in tree.find_all(exp.Table):
            if table_name(t) in ctes:
                continue
            name = q(table_name(t))
            if name not in out:
                out.append(name)
    return out


def m_column_lineage(m: str) -> tuple[dict[str, list[tuple[str, str]]], list[tuple[str, str]]]:
    """Column lineage of the native SQL query in a Power Query expression.

    Returns (outputs, used): each output column (lower case) -> the (table, column) pairs it is computed
    from, and every (table, column) the query names anywhere (joins, filters, grouping). A column the query
    does not qualify could come from any of its tables, so every table is listed; the graph build keeps
    only the pairs that exist. A qualifier that names no table (T-SQL ``Location.Lat`` on a geography
    column) is taken as the column. Navigation-only sources return nothing: their columns map one to one.
    """
    if not m:
        return {}, []
    db_match = _SQL_SERVER_DB.search(m)
    dialect = "tsql" if db_match else "postgres"
    database = m_unescape(db_match.group(1)) if db_match and db_match.group(1) else None

    def q(name: str) -> str:
        return qualify(name, database, dialect) if dialect == "tsql" else name

    for lit in _M_STRING.finditer(m):
        sql = m_unescape(lit.group(1))
        if not _SQL_START.match(sql):
            continue
        try:
            tree = sqlglot.parse_one(sql, read=dialect)
        except Exception:
            continue
        ctes = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
        aliases: dict[str, str] = {}
        tables: list[str] = []
        for t in tree.find_all(exp.Table):
            if table_name(t) in ctes:
                continue
            name = q(table_name(t))
            tables.append(name)
            aliases[(t.alias or t.name).lower()] = name
            aliases[t.name.lower()] = name

        def sources(col: exp.Column, aliases=aliases, tables=tables) -> list[tuple[str, str]]:
            qual = (col.table or "").lower()
            if qual and qual in aliases:
                return [(aliases[qual], col.name.lower())]
            name = qual or col.name.lower()  # unknown qualifier: a property of the column it names
            return [(t, name) for t in dict.fromkeys(tables)]

        select = tree if isinstance(tree, exp.Select) else tree.find(exp.Select)
        outputs: dict[str, list[tuple[str, str]]] = {}
        for proj in (select.expressions if select is not None else []):
            pairs = [p for c in proj.find_all(exp.Column) for p in sources(c)]
            if proj.alias_or_name and pairs:
                outputs[proj.alias_or_name.lower()] = list(dict.fromkeys(pairs))
        used = list(dict.fromkeys(p for c in tree.find_all(exp.Column) for p in sources(c)))
        return outputs, used
    return {}, []


_M_IDENTIFIER = r'(?:[A-Za-z_]\w*|#"(?:[^"]|"")+")'
_M_NAME = r'"((?:[^"]|"")*)"'
_RENAME_PAIRS = re.compile(r"\{\s*" + _M_NAME + r"\s*,\s*" + _M_NAME + r"\s*\}")
_M_RENAME = re.compile(
    rf"(?m)^\s*({_M_IDENTIFIER})\s*=\s*Table\.RenameColumns\s*\(\s*({_M_IDENTIFIER})\s*,\s*"
    r"\{((?:\s*\{[^{}]*\}\s*,?)+)\}\s*\)",
)


def m_renames(m: str) -> list[tuple[str, dict[str, str]]]:
    """Final chain of static rename steps, from final output backwards to the source."""
    result = re.search(rf"(?ims)\bin\s+({_M_IDENTIFIER})\s*$", m)
    if not result:
        return []
    found = {}
    for match in _M_RENAME.finditer(m):
        pairs = {m_unescape(after).lower(): m_unescape(before).lower()
                 for before, after in _RENAME_PAIRS.findall(match[3])}
        if pairs and not _RENAME_PAIRS.sub("", match[3]).strip(", \t\r\n"):
            found[match[1]] = (match[2], pairs)
    chain, seen = [], set()
    current = result[1]
    while current in found and current not in seen:
        seen.add(current)
        parent, pairs = found[current]
        chain.append((current.removeprefix('#"').removesuffix('"'), pairs))
        current = parent
    if current in seen:
        return []
    # Finish on a navigation or native source, not the result of an unparsed transformation.
    base = re.search(rf"(?m)^\s*{re.escape(current)}\s*=\s*(.*)", m)
    return chain if base and (_NAV.search(base[1]) or _SQL_SERVER_DB.search(base[1])) else []


# A .pbix is a zip from outside the team: refuse parts that would decompress to more than this
# (a "zip bomb"), before pbixray or this module reads them.
MAX_PART_BYTES = 512 * 1024 * 1024


def check_zip_sizes(z: zipfile.ZipFile, limit: int = MAX_PART_BYTES) -> None:
    for info in z.infolist():
        if info.file_size > limit:
            raise ValueError(f"{info.filename} would decompress to {info.file_size} bytes (limit {limit}); refused")


_SHARED = re.compile(r'\bshared\s+(#"(?:[^"]|"")*"|[A-Za-z_][\w.]*)\s*=')


def m_section_queries(section: str) -> dict[str, str]:
    """`shared Name = <expression>;` members of an M section document (Section1.m)."""
    heads = list(_SHARED.finditer(section))
    out: dict[str, str] = {}
    for i, h in enumerate(heads):
        name = h.group(1)
        if name.startswith('#"'):
            name = name[2:-1].replace('""', '"')
        end = heads[i + 1].start() if i + 1 < len(heads) else len(section)
        out[name] = section[h.end():end].strip().rstrip(";").strip()
    return out


def datamashup_queries(z: zipfile.ZipFile) -> dict[str, str]:
    """Power Query members from a .pbix DataMashup part (older files that pbixray reads no queries from).

    Layout: 4-byte version, 4-byte length, then a zip package holding Formulas/Section1.m.
    """
    if "DataMashup" not in z.namelist():
        return {}
    check_zip_sizes(z)
    raw = z.read("DataMashup")
    if len(raw) < 8:
        return {}
    size = int.from_bytes(raw[4:8], "little")
    try:
        with zipfile.ZipFile(io.BytesIO(raw[8:8 + size])) as inner:
            check_zip_sizes(inner)
            names = [n for n in inner.namelist() if n.lower().startswith("formulas/") and n.endswith(".m")]
            return {k: v for n in names for k, v in m_section_queries(inner.read(n).decode("utf-8", "replace")).items()}
    except zipfile.BadZipFile:
        return {}


# --------------------------------------------------------------------------- normalised model

@dataclass
class BiColumn:
    name: str
    data_type: str | None = None
    source_column: str | None = None
    expression: str | None = None  # calculated column (DAX)
    span: tuple[int, int] | None = None
    key: bool = False


@dataclass
class BiMeasure:
    name: str
    expression: str
    format_string: str | None = None
    description: str = ""
    span: tuple[int, int] | None = None  # lines in a text file; None for .pbix
    format_known: bool = True


@dataclass
class BiTable:
    name: str
    columns: list[BiColumn] = field(default_factory=list)
    measures: list[BiMeasure] = field(default_factory=list)
    m_expression: str = ""
    span: tuple[int, int] | None = None
    text: str = ""
    date_marked: bool | None = None
    partition_count: int = 1


@dataclass
class BiRelationship:
    from_table: str
    from_column: str
    to_table: str
    to_column: str
    active: bool = True
    span: tuple[int, int] | None = None
    from_cardinality: str = "many"
    to_cardinality: str = "one"
    cross_filter: str = "oneDirection"


def bi_id(kind: str, model: str, table: str, name: str | None = None) -> str:
    return node_id("bi", kind, f"{model}/{table}" + (f".{name}" if name is not None else ""))


def bi_ref(model: str, table: str | None, name: str) -> str:
    return node_id("bi", "ref", f"{model}/{table or ''}|{name}")


def simple_projection(m: str) -> bool:
    """Accept a navigation step with only a static, optional column rename."""
    name = r"[A-Za-z_]\w*"
    literal = r'"(?:[^"]|"")*"'
    arg = rf"(?:{name}|{literal})"
    pair = rf"\{{\s*{literal}\s*,\s*{literal}\s*\}}"
    return re.fullmatch(
        rf'\s*let\s+'
        rf'(?P<root>{name})\s*=\s*(?:Sql|PostgreSQL)\.Database\(\s*{arg}\s*,\s*{arg}\s*\)\s*,\s*'
        rf'(?P<nav>{name})\s*=\s*(?P=root)\{{\s*\[\s*Schema\s*=\s*{literal}\s*,\s*'
        rf'Item\s*=\s*{literal}\s*\]\s*\}}\s*\[Data\]'
        rf'(?:\s*,\s*(?P<rename>{name})\s*=\s*Table\.RenameColumns\(\s*(?P=nav)\s*,\s*'
        rf'\{{\s*{pair}(?:\s*,\s*{pair})*\s*\}}\s*\)\s+in\s+(?P=rename)|\s+in\s+(?P=nav))\s*',
        m,
    ) is not None


def build_model_result(model: str, tables: list[BiTable], relationships: list[BiRelationship],
                       ctx: FileContext, model_node: bool = False) -> ConnectorResult:
    result = ConnectorResult()
    mid = node_id("bi", "model", model)
    if model_node:
        result.nodes.append(Node(id=mid, kind="model", layer="bi", name=model, source=ctx.source, path=ctx.path))

    def pid(span: tuple[int, int] | None, anchor: str) -> str:
        if span:
            return passage_id(ctx.source, ctx.commit, ctx.path, span[0], span[1])
        return anchor_passage_id(ctx.source, ctx.commit, ctx.path, anchor)

    for t in tables:
        tid = bi_id("table", model, t.name)
        t_pid = pid(t.span, f"table={t.name}")
        sources = m_sources(t.m_expression)
        outputs, used = m_column_lineage(t.m_expression) if len(sources) > 1 else ({}, [])
        renames = m_renames(t.m_expression) if len(sources) == 1 else []
        result.edges.append(Edge(src=mid, dst=tid, type="contains", evidence=t_pid))
        for rel in sources:
            result.edges.append(Edge(src=tid, dst=node_id("data", "table", rel), type="reads", evidence=t_pid))
        for rel, col in used:  # the native query names these columns (joins, filters, grouping): it breaks without them
            result.edges.append(Edge(src=tid, dst=node_id("data", "column", f"{rel}.{col}"), type="reads", evidence=t_pid))

        for c in t.columns:
            cid = bi_id("column", model, t.name, c.name)
            result.nodes.append(Node(id=cid, kind="column", layer="bi", name=f"{t.name}[{c.name}]",
                                     source=ctx.source, path=ctx.path, passage_id=t_pid,
                                     props={"model": model, "table": t.name, "data_type": c.data_type,
                                            "column": c.name, "source_column": c.source_column,
                                            "calculated": bool(c.expression), "key": c.key,
                                            "line": c.span[0] if c.span else None}))
            result.edges.append(Edge(src=tid, dst=cid, type="contains", evidence=t_pid))
            if c.source_column and len(sources) == 1:
                _m_column_edges(result, ctx, model, t.name, c.source_column, cid, sources[0], renames, t_pid)
            for rel, col in outputs.get((c.source_column or c.name).lower(), []):  # through the native query
                result.edges.append(Edge(src=cid, dst=node_id("data", "column", f"{rel}.{col}"), type="maps_to",
                                         evidence=t_pid))
            for ref_table, ref_name in dax_references(c.expression or ""):
                result.edges.append(Edge(src=cid, dst=bi_ref(model, ref_table or t.name, ref_name), type="uses",
                                         evidence=t_pid))

        for meas in t.measures:
            ms_id = bi_id("measure", model, t.name, meas.name)
            m_pid = pid(meas.span, f"measure={t.name}.{meas.name}")
            result.nodes.append(Node(id=ms_id, kind="measure", layer="bi", name=f"[{meas.name}]", source=ctx.source,
                                     path=ctx.path, passage_id=m_pid,
                                     props={"model": model, "table": t.name, "measure": meas.name,
                                            "expression": meas.expression, "format": meas.format_string,
                                            "format_known": meas.format_known,
                                            "line": meas.span[0] if meas.span else None}))
            result.edges.append(Edge(src=tid, dst=ms_id, type="contains", evidence=m_pid))
            for ref_table, ref_name in dax_references(meas.expression):
                result.edges.append(Edge(src=ms_id, dst=bi_ref(model, ref_table, ref_name), type="uses",
                                         evidence=m_pid))
            head = [f"POWER BI MEASURE [{meas.name}] in table '{t.name}' (model {model})"]
            if meas.description:
                head.append(f"Description: {meas.description}")
            if meas.format_string:
                head.append(f"Format: {meas.format_string}")
            refs = [f"{rt or t.name}[{rn}]" if rt else f"[{rn}]" for rt, rn in dax_references(meas.expression)]
            if refs:
                head.append("References: " + ", ".join(refs))
            result.passages.append(Passage(
                id=m_pid, source=ctx.source, path=ctx.path, layer="bi", language="dax", kind="measure",
                symbol=f"{model}/{t.name}[{meas.name}]", start_line=meas.span[0] if meas.span else 0,
                end_line=meas.span[1] if meas.span else 0, commit=ctx.commit, commit_date=ctx.commit_date,
                text="\n".join(head) + "\n\nDAX:\n" + meas.expression, node_id=ms_id,
            ))

        head = [f"POWER BI TABLE '{t.name}' (model {model})"]
        if sources:
            head.append("Source: " + ", ".join(sources))
        if t.columns:
            head.append("Columns: " + ", ".join(
                f"{c.name}" + (f" ({c.data_type})" if c.data_type else "") + (" [calculated]" if c.expression else "")
                for c in t.columns))
        if t.measures:
            head.append("Measures: " + ", ".join(f"[{m.name}]" for m in t.measures))
        body = t.text or ("Power Query:\n" + t.m_expression if t.m_expression else "")
        result.passages.append(Passage(
            id=t_pid, source=ctx.source, path=ctx.path, layer="bi", language="tmdl" if t.span else "pbix",
            kind="table", symbol=f"{model}/{t.name}", start_line=t.span[0] if t.span else 0,
            end_line=t.span[1] if t.span else 0, commit=ctx.commit, commit_date=ctx.commit_date,
            text="\n".join(head) + ("\n\n" + body if body else ""), node_id=tid,
        ))
        result.nodes.append(Node(id=tid, kind="table", layer="bi", name=t.name, source=ctx.source, path=ctx.path,
                                 passage_id=t_pid, props={"model": model, "sources": sources,
                                                         "direct_projection": t.partition_count == 1
                                                         and simple_projection(t.m_expression),
                                                         "date_marked": t.date_marked,
                                                         "line": t.span[0] if t.span else None}))

    for r in relationships:
        r_pid = pid(r.span, f"relationship={r.from_table}.{r.from_column}->{r.to_table}.{r.to_column}")
        result.passages.append(Passage(id=r_pid, source=ctx.source, path=ctx.path, layer="bi", language="tmdl",
            kind="relationship", symbol=f"{model}/{r.from_table}.{r.from_column}->{r.to_table}.{r.to_column}",
            start_line=r.span[0] if r.span else 0, end_line=r.span[1] if r.span else 0,
            commit=ctx.commit, commit_date=ctx.commit_date,
            text=f"Power BI relationship in {model}: '{r.from_table}'[{r.from_column}] -> '{r.to_table}'[{r.to_column}]. Active: {r.active}."))
        result.edges.append(Edge(src=bi_id("column", model, r.from_table, r.from_column),
                                 dst=bi_id("column", model, r.to_table, r.to_column), type="relates_to",
                                 evidence=r_pid, props={"active": r.active, "from_cardinality": r.from_cardinality,
                                                        "to_cardinality": r.to_cardinality,
                                                        "cross_filter": r.cross_filter}))
    return result


def _m_column_edges(result, ctx, model, table, column, cid, relation, renames, pid):
    name = column.lower()
    previous = cid
    for step, pairs in renames:
        if name not in pairs:
            continue
        source = pairs[name]
        mid = node_id("bi", "m_step", f"{model}/{table}/{step}/{name}")
        result.nodes.append(Node(id=mid, layer="bi", kind="m_step", name=f"{step}: {source} → {name}",
                                 source=ctx.source, path=ctx.path, passage_id=pid,
                                 props={"step": step, "from": source, "to": name}))
        result.edges.append(Edge(src=previous, dst=mid, type="maps_to", evidence=pid))
        previous, name = mid, source
    result.edges.append(Edge(src=previous, dst=node_id("data", "column", f"{relation}.{name}"), type="maps_to", evidence=pid))


# --------------------------------------------------------------------------- connectors

def model_name_from_path(path: str) -> str:
    parts = PurePosixPath(path).parts
    for p in reversed(parts):
        for suffix in (".SemanticModel", ".Dataset"):
            if p.endswith(suffix):
                return p[: -len(suffix)]
    return parts[-3] if len(parts) >= 3 else PurePosixPath(path).stem


def _ref_column(value: str) -> tuple[str, str]:
    """'Table Name'.Column or Table.'Column Name' -> (table, column)."""
    value = value.strip()
    if value.startswith("'"):
        name, rest = _split_name(value)
        table, column = name, rest
        if column is None:
            after = value[len(name) + 2:]
            column = after.lstrip(".")
        return table, column.strip("'")
    table, _, column = value.partition(".")
    return table, column.strip("'")


class TmdlConnector:
    name = "powerbi-tmdl"
    extensions = (".tmdl",)
    binary = False

    def parse(self, ctx: FileContext) -> ConnectorResult:
        model = model_name_from_path(ctx.path)
        objects = parse_tmdl(ctx.text)
        tables: list[BiTable] = []
        relationships: list[BiRelationship] = []
        is_model_file = False
        refs: list[str] = []
        for obj in objects:
            if obj.kind == "model":
                is_model_file = True
            elif obj.kind == "ref table":
                refs.append(obj.name)
            elif obj.kind == "table":
                t = BiTable(name=obj.name, span=(obj.start, obj.end), text=line_slice(ctx.text, obj.start, obj.end),
                            date_marked=obj.props.get("dataCategory", "").casefold() == "time",
                            partition_count=sum(c.kind == "partition" for c in obj.children))
                for child in obj.children:
                    if child.kind == "column":
                        t.columns.append(BiColumn(name=child.name, data_type=child.props.get("dataType"),
                                                  source_column=child.props.get("sourceColumn"),
                                                  expression=child.expression, span=(child.start, child.end),
                                                  key=child.props.get("isKey", "").casefold() == "true"))
                    elif child.kind == "measure":
                        t.measures.append(BiMeasure(name=child.name, expression=child.expression or "",
                                                    format_string=child.props.get("formatString"),
                                                    description=child.description,
                                                    span=(child.start, child.end)))
                    elif child.kind == "partition":
                        t.m_expression = child.props.get("source", "") or t.m_expression
                tables.append(t)
            elif obj.kind == "relationship":
                fc, tc = obj.props.get("fromColumn"), obj.props.get("toColumn")
                if fc and tc:
                    ft, fcol = _ref_column(fc)
                    tt, tcol = _ref_column(tc)
                    relationships.append(BiRelationship(ft, fcol, tt, tcol,
                                                        obj.props.get("isActive", "true").lower() != "false",
                                                        (obj.start, obj.end),
                                                        obj.props.get("fromCardinality", "many"),
                                                        obj.props.get("toCardinality", "one"),
                                                        obj.props.get("crossFilteringBehavior", "oneDirection")))
        result = build_model_result(model, tables, relationships, ctx, model_node=is_model_file)
        if is_model_file:  # model.tmdl: which tables the model holds (ref table) and their load order
            result.passages.append(model_file_passage(model, refs, ctx))
        return result


def model_file_passage(model: str, refs: list[str], ctx: FileContext) -> Passage:
    """The model file as evidence: deleting a table from the model also means removing its `ref table` line
    (and its place in the PBI_QueryOrder annotation) here."""
    lines = ctx.text.count("\n") + 1
    order = re.search(r"annotation\s+PBI_QueryOrder\s*=\s*(\[.*?\])", ctx.text)
    head = (f"Power BI model {model} ({PurePosixPath(ctx.path).name}): the model lists {len(refs)} tables "
            f"(ref table): {', '.join(refs) or 'none'}.")
    if order:
        head += f" PBI_QueryOrder annotation: {order.group(1)}."
    return Passage(id=passage_id(ctx.source, ctx.commit, ctx.path, 1, lines), source=ctx.source, path=ctx.path,
                   layer="bi", language="tmdl", kind="model", symbol=f"{model}/model", start_line=1, end_line=lines,
                   commit=ctx.commit, commit_date=ctx.commit_date, text=f"{head}\n\n{ctx.text.strip()}")


class PbixConnector:
    """Reads the semantic model with pbixray (optional dependency) and the report layout from the zip."""

    name = "powerbi-pbix"
    extensions = (".pbix",)
    binary = True

    def parse(self, ctx: FileContext) -> ConnectorResult:
        from eai.connectors.powerbi_report import layout_result

        assert ctx.abs_path is not None
        name = PurePosixPath(ctx.path).stem
        result = ConnectorResult()
        try:
            from pbixray import PBIXRay
        except ImportError:
            PBIXRay = None  # noqa: N806
        with zipfile.ZipFile(ctx.abs_path) as z:
            check_zip_sizes(z)
            if PBIXRay is not None:
                try:
                    tables, rels = pbix_model(PBIXRay(str(ctx.abs_path)))
                except Exception:  # live-connection or model-less report: the layout below still counts
                    tables, rels = [], []
                if tables and any(not t.m_expression for t in tables):
                    queries = datamashup_queries(z)
                    for t in tables:
                        t.m_expression = t.m_expression or queries.get(t.name, "")
                if tables:
                    result.extend(build_model_result(name, tables, rels, ctx, model_node=True))
            if "Report/Layout" in z.namelist():
                raw = z.read("Report/Layout")
                text = raw.decode("utf-16-le", errors="replace").lstrip("﻿")
                result.extend(layout_result(text, report=name, model=name, ctx=ctx, page_path=ctx.path))
        return result


def _df_rows(df) -> list[dict]:
    if df is None:
        return []
    try:
        return df.to_dict(orient="records")
    except AttributeError:
        return list(df)


def pbix_model(pbix) -> tuple[list[BiTable], list[BiRelationship]]:
    """Normalise pbixray's DataFrames (schema, dax_columns, dax_measures, power_query, relationships)."""
    tables: dict[str, BiTable] = {}

    def table(name: str) -> BiTable:
        return tables.setdefault(name, BiTable(name=name))

    for row in _df_rows(getattr(pbix, "schema", None)):
        table(row["TableName"]).columns.append(BiColumn(name=row["ColumnName"],
                                                        data_type=str(row.get("PandasDataType") or "") or None,
                                                        source_column=row["ColumnName"]))
    for row in _df_rows(getattr(pbix, "dax_columns", None)):
        t = table(row["TableName"])
        existing = next((c for c in t.columns if c.name == row["ColumnName"]), None)
        if existing:
            existing.expression, existing.source_column = row.get("Expression"), None
        else:
            t.columns.append(BiColumn(name=row["ColumnName"], expression=row.get("Expression")))
    for row in _df_rows(getattr(pbix, "dax_measures", None)):
        desc = row.get("Description")
        table(row["TableName"]).measures.append(BiMeasure(
            name=row["Name"], expression=row.get("Expression") or "",
            format_string=row.get("FormatString") if isinstance(row.get("FormatString"), str) else None,
            description=desc if isinstance(desc, str) else "", format_known="FormatString" in row))
    for row in _df_rows(getattr(pbix, "power_query", None)):
        table(row["TableName"]).m_expression = row.get("Expression") or ""
    for row in _df_rows(getattr(pbix, "tmschema_tables", None)):
        if row.get("Name") in tables and "DataCategory" in row:
            tables[row["Name"]].date_marked = str(row.get("DataCategory")).casefold() == "time"
    rels: list[BiRelationship] = []
    for row in _df_rows(getattr(pbix, "relationships", None)):
        if row.get("FromTableName") and row.get("ToTableName"):
            left, _, right = str(row.get("Cardinality") or "").upper().partition(":")
            cardinality = {"M": "many", "*": "many", "1": "one"}
            direction = {"both": "bothDirections", "single": "oneDirection"}.get(
                str(row.get("CrossFilteringBehavior")).casefold(), "unknown")
            rels.append(BiRelationship(row["FromTableName"], row["FromColumnName"], row["ToTableName"],
                                       row["ToColumnName"], bool(row.get("IsActive", True)),
                                       from_cardinality=cardinality.get(left, "unknown"),
                                       to_cardinality=cardinality.get(right, "unknown"), cross_filter=direction))
    # pbixray reports internal tables such as LocalDateTable_*; they carry no project knowledge
    keep = [t for name, t in tables.items() if not name.startswith(("LocalDateTable_", "DateTableTemplate_"))]
    return keep, rels
