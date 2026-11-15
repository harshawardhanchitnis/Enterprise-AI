"""Static Python symbols and lineage for literal SQL, dataframe operations, files and HTTP calls."""

from __future__ import annotations

import ast
import re
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import PurePosixPath
from urllib.parse import urlsplit

import sqlglot
from sqlglot import exp

from eai.connectors.base import FileContext, line_slice, node_id, passage_id
from eai.connectors.sql import projected_columns
from eai.connectors.tsql import qualify
from eai.models import ConnectorResult, Edge, Node, Passage


@dataclass
class Frame:
    columns: dict[str, set[str]] = field(default_factory=dict)
    reads: set[str] = field(default_factory=set)


@dataclass(frozen=True)
class DatabaseConnection:
    driver: str
    dialect: str
    database: str | None


def _table_id(table: exp.Table, ctx: FileContext) -> str:
    name = ".".join(p for p in (table.catalog, table.db, table.name) if p)
    return node_id("data", "table", qualify(name, ctx.database, ctx.sql_dialect))


def _sql(text: str, ctx: FileContext) -> tuple[Frame, set[str], set[str]]:
    frame, writes, calls = Frame(), set(), set()
    for parsed in sqlglot.parse(text, read=ctx.sql_dialect):
        if parsed is None:
            continue
        table = parsed.this
        if isinstance(table, exp.Schema):
            table = table.this
        if isinstance(parsed, (exp.Insert, exp.Update, exp.Delete, exp.Merge)) and isinstance(table, exp.Table):
            writes.add(_table_id(table, ctx))
        ctes = {c.alias_or_name.lower() for c in parsed.find_all(exp.CTE)}
        frame.reads.update(_table_id(t, ctx) for t in parsed.find_all(exp.Table)
                           if t is not table and (t.db or t.name.lower() not in ctes))
        if isinstance(parsed, exp.Command) and str(parsed.this).upper() in ("EXEC", "EXECUTE"):
            statement = str(parsed.expression.this).split(maxsplit=1)[0] if parsed.expression else ""
            if statement and not statement.startswith(("@", "'")):
                calls.add(node_id("data", "procedure", statement.replace("[", "").replace("]", "").lower()))
        frame.columns.update(projected_columns(parsed, ctx.sql_dialect, ctx.database))
    return frame, writes, calls


def _attr(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return ".".join((_attr(node.value), node.attr)).lstrip(".")
    return ""


def _value(node: ast.AST | None, values: dict):
    if isinstance(node, ast.Name):
        return values.get(node.id)
    if not isinstance(node, (ast.Constant, ast.Dict, ast.List, ast.Tuple)):
        return None
    try:
        return ast.literal_eval(node)
    except (ValueError, TypeError):
        return None


def _arg(call: ast.Call, key: str, position: int | None = None) -> ast.AST | None:
    kw = next((kw.value for kw in call.keywords if kw.arg == key), None)
    if kw is not None:
        return kw
    return call.args[position] if position is not None and len(call.args) > position else None


_FILE_METHODS = {
    "read_csv": ("reads", "filepath_or_buffer"), "read_excel": ("reads", "io"),
    "read_parquet": ("reads", "path"), "read_json": ("reads", "path_or_buf"),
    "to_csv": ("writes", "path_or_buf"), "to_excel": ("writes", "excel_writer"),
    "to_parquet": ("writes", "path"), "to_json": ("writes", "path_or_buf"),
}
_HTTP_METHODS = {"get", "post", "put", "patch", "delete", "request"}
_DB_DRIVERS = {"pyodbc": "tsql", "pymssql": "tsql", "psycopg2": "postgres", "psycopg": "postgres",
               "sqlite3": "sqlite"}
_DB_NAME = re.compile(r"^[\w .-]{1,100}$")
_FILE_PATH = re.compile(r"^(?:[a-zA-Z]:[\\/]|[^:]+$)")


def _connection(dialect: str, driver: str, call: ast.Call, values: dict) -> DatabaseConnection:
    raw = _value(_arg(call, "database"), values) or _value(_arg(call, "dbname"), values)
    arg = _value(_arg(call, "dsn", 0), values)
    if raw is None and isinstance(arg, str) and dialect != "sqlite":
        match = re.search(r"(?:^|[\s;])(?:Initial Catalog|database|dbname)\s*=\s*([^;\s]+)", arg, re.I)
        raw = match[1] if match else None
    return DatabaseConnection(driver=driver, dialect=dialect, database=raw if isinstance(raw, str) and _DB_NAME.fullmatch(raw) else None)


class PythonConnector:
    name = "python"
    extensions = (".py",)
    binary = False

    def parse(self, ctx: FileContext) -> ConnectorResult:
        tree = ast.parse(ctx.text, filename=ctx.path)
        return _Module(ctx, tree).parse()


class _Module:
    def __init__(self, ctx: FileContext, tree: ast.Module):
        self.ctx, self.tree = ctx, tree
        self.result = ConnectorResult()
        self.module = f"{ctx.source}/{PurePosixPath(ctx.path).with_suffix('')}"
        self.imports: dict[str, str] = {}
        for statement in ast.walk(tree):
            if isinstance(statement, ast.Import):
                self.imports.update({a.asname or a.name.split(".")[0]: a.name for a in statement.names})
            elif isinstance(statement, ast.ImportFrom) and statement.module:
                self.imports.update({a.asname or a.name: f"{statement.module}.{a.name}" for a in statement.names})

    def emit(self, kind, qualified, label, lo, hi, text) -> tuple[str, str]:
        nid = node_id("code", kind, qualified)
        pid = passage_id(self.ctx.source, self.ctx.commit, self.ctx.path, lo, hi)
        self.result.nodes.append(Node(id=nid, kind=kind, layer="code", name=label, source=self.ctx.source,
                                      path=self.ctx.path, passage_id=pid))
        self.result.passages.append(Passage(id=pid, source=self.ctx.source, path=self.ctx.path, layer="code",
                                            language="python", kind=kind, symbol=label, start_line=lo, end_line=hi,
                                            commit=self.ctx.commit, commit_date=self.ctx.commit_date,
                                            text=f"Python {kind} {label}\n{text}", node_id=nid))
        return nid, pid

    def parse(self) -> ConnectorResult:
        last = max(1, len(self.ctx.text.splitlines()))
        self.emit("script", self.module, str(PurePosixPath(self.ctx.path)), 1, last,
                  (ast.get_docstring(self.tree) or "") + "\n" + line_slice(self.ctx.text, 1, min(last, 30)))
        self.scope(self.tree.body, node_id("code", "script", self.module), self.module, {}, {})
        return self.result

    def scope(self, statements, parent, prefix, values, frames, conditional=False):
        for stmt in statements:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                qualified = f"{prefix}.{stmt.name}"
                kind = "python_class" if isinstance(stmt, ast.ClassDef) else "python_function"
                lo, hi = stmt.lineno, stmt.end_lineno or stmt.lineno
                nid, pid = self.emit(kind, qualified, stmt.name, lo, hi, line_slice(self.ctx.text, lo, min(hi, lo + 85)))
                self.result.edges.append(Edge(src=parent, dst=nid, type="contains", evidence=pid))
                local_values, local_frames = dict(values), dict(frames)
                if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    params = [*stmt.args.posonlyargs, *stmt.args.args, *stmt.args.kwonlyargs,
                              *([stmt.args.vararg] if stmt.args.vararg else []),
                              *([stmt.args.kwarg] if stmt.args.kwarg else [])]
                    for param in params:
                        local_values.pop(param.arg, None)
                        local_frames.pop(param.arg, None)
                self.scope(stmt.body, nid, qualified, local_values, local_frames, conditional)
                continue
            if isinstance(stmt, (ast.With, ast.AsyncWith)):
                for item in stmt.items:
                    bound = self.expr(item.context_expr, parent, values, frames, conditional)
                    if isinstance(bound, DatabaseConnection) and isinstance(item.optional_vars, ast.Name):
                        values[item.optional_vars.id] = bound
                self.scope(stmt.body, parent, prefix, values, frames, conditional)
                continue
            if isinstance(stmt, (ast.Assign, ast.AnnAssign, ast.Expr, ast.Return)):
                val = stmt.value
                frame = self.expr(val, parent, values, frames, conditional)
                targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target] if isinstance(stmt, ast.AnnAssign) else []
                for target in targets:
                    if isinstance(target, ast.Name):
                        if isinstance(frame, Frame):
                            frames[target.id] = frame
                        else:
                            frames.pop(target.id, None)
                        values[target.id] = frame if isinstance(frame, DatabaseConnection) else _value(val, values)
                    elif isinstance(target, (ast.Subscript, ast.Attribute)) and isinstance(target.value, ast.Name):
                        changed = frames.get(target.value.id)
                        if changed is not None:
                            changed.columns.clear()
                continue
            # Branches and loops are analysed conservatively and do not replace the outer bindings.
            for _, child in ast.iter_fields(stmt):
                if isinstance(child, ast.expr):
                    self.expr(child, parent, values, frames, True)
                elif isinstance(child, list):
                    self.scope([n for n in child if isinstance(n, ast.stmt)], parent, prefix, dict(values), dict(frames), True)
                    for nested in (n for n in child if isinstance(n, (ast.ExceptHandler, ast.match_case))):
                        self.scope(nested.body, parent, prefix, dict(values), dict(frames), True)

    def edge(self, owner: str, dst: str, edge_type: str, call: ast.Call, possible: bool = False) -> None:
        lo, hi = call.lineno, call.end_lineno or call.lineno
        pid = passage_id(self.ctx.source, self.ctx.commit, self.ctx.path, lo, hi)
        self.result.edges.append(Edge(src=owner, dst=dst, type=edge_type, evidence=pid,
                                      confidence="possible" if possible else "verified"))
        if not any(p.id == pid for p in self.result.passages):
            self.result.passages.append(Passage(id=pid, source=self.ctx.source, path=self.ctx.path, layer="code",
                                                language="python", kind="data_access", symbol=owner.split(":", 2)[-1],
                                                start_line=lo, end_line=hi, commit=self.ctx.commit,
                                                commit_date=self.ctx.commit_date, text=line_slice(self.ctx.text, lo, hi),
                                                node_id=owner))

    def asset(self, owner, call, name, kind, edge_type, possible):
        layer = "api" if kind == "external_endpoint" else "data"
        nid = node_id(layer, kind, f"{self.ctx.source}/{name}")
        pid = passage_id(self.ctx.source, self.ctx.commit, self.ctx.path, call.lineno, call.end_lineno or call.lineno)
        self.result.nodes.append(Node(id=nid, kind=kind, name=name, layer=layer, path=self.ctx.path,
                                      source=self.ctx.source, passage_id=pid))
        self.edge(owner, nid, edge_type, call, possible)
        return nid

    def expr(self, node, owner, values, frames, possible) -> Frame | DatabaseConnection | None:
        if isinstance(node, ast.Name):
            value = values.get(node.id)
            return value if isinstance(value, DatabaseConnection) else frames.get(node.id)
        if isinstance(node, ast.Call):
            return self.call(node, owner, values, frames, possible)
        if isinstance(node, ast.AST):
            for child in ast.iter_child_nodes(node):
                self.expr(child, owner, values, frames, possible)
        return None

    def call(self, call, owner, values, frames, possible) -> Frame | DatabaseConnection | None:
        name = _attr(call.func)
        root, _, tail = name.partition(".")
        qualified = self.imports.get(root, root) + (f".{tail}" if tail else "")
        receiver = self.expr(call.func.value, owner, values, frames, possible) if isinstance(call.func, ast.Attribute) else None
        method = call.func.attr if isinstance(call.func, ast.Attribute) else qualified.rsplit(".", 1)[-1]
        call_args = [self.expr(a, owner, values, frames, possible) for a in call.args]
        for kw in call.keywords:
            self.expr(kw.value, owner, values, frames, possible)
        if isinstance(receiver, Frame) and _value(_arg(call, "inplace"), values) is True:
            receiver.columns.clear()
            return None

        driver = qualified.split(".")[0]
        if method == "connect" and driver in _DB_DRIVERS:
            connection = _connection(_DB_DRIVERS[driver], driver, call, values)
            self.asset(owner, call, f"{driver} / {connection.database or 'database unspecified'}", "data_source", "connects_to",
                       possible or connection.database is None)
            return connection
        if method == "cursor" and isinstance(receiver, DatabaseConnection):
            return receiver

        connection = receiver if isinstance(receiver, DatabaseConnection) else _value(_arg(call, "con", 1), values)
        context = (replace(self.ctx, sql_dialect=connection.dialect, database=connection.database)
                   if isinstance(connection, DatabaseConnection) else self.ctx)
        if method in ("execute", "executemany", "read_sql", "read_sql_query"):
            query = _value(_arg(call, "sql", 0), values)
            if isinstance(query, str):
                try:
                    frame, writes, calls = _sql(query, context)
                except sqlglot.errors.SqlglotError:
                    frame, writes, calls = Frame(), set(), set()
                for target in frame.reads | set().union(*frame.columns.values()):
                    self.edge(owner, target, "reads", call, possible)
                for target in writes:
                    self.edge(owner, target, "writes", call, possible)
                for target in calls:
                    self.edge(owner, target, "calls", call, possible)
                if frame.reads or frame.columns or writes or calls:
                    return frame
            self.asset(owner, call, f"Unresolved SQL at {self.ctx.path}:{call.lineno}", "unresolved_source", "uses", True)
        elif method == "read_sql_table":
            self.read_table(call, owner, values, possible, context)
        elif method == "to_sql":
            self.write_table(call, owner, values, receiver if isinstance(receiver, Frame) else None, possible, context)
        elif method in _FILE_METHODS or qualified == "open":
            action, parameter = _FILE_METHODS.get(method, ("reads", "file"))
            path = _value(_arg(call, parameter, 0), values)
            if qualified == "open":
                mode = _value(_arg(call, "mode", 1), values) or "r"
                action = "writes" if isinstance(mode, str) and any(m in mode for m in "wax+") else "reads"
            label = path if isinstance(path, str) and _FILE_PATH.match(path) else None
            if label and len(label) <= 200:
                dst = self.asset(owner, call, label.replace("\\", "/"), "file", action, possible)
                return Frame(reads={dst}) if action == "reads" else None
            if path is None:
                self.asset(owner, call, f"Unresolved file at {self.ctx.path}:{call.lineno}", "unresolved_source", action, True)
        elif qualified.split(".")[0] in ("requests", "httpx", "urllib") and method in _HTTP_METHODS | {"urlopen"}:
            self.http(call, owner, values, method, possible)
        elif isinstance(receiver, Frame) and method == "rename":
            rename = _value(_arg(call, "columns"), values)
            if isinstance(rename, dict) and all(isinstance(v, str) for v in rename.values()) and not _value(_arg(call, "inplace"), values):
                keys = Counter(rename.get(k, k) for k in receiver.columns)
                return Frame({rename.get(k, k): v for k, v in receiver.columns.items() if keys[rename.get(k, k)] == 1},
                             set(receiver.reads))
        elif method == "merge":
            inputs = [f for f in (receiver, *call_args[:2]) if isinstance(f, Frame)]
            if len(inputs) == 2:
                return self.merge(inputs[0], inputs[1], _value(_arg(call, "on"), values))
        # An unknown dataframe operation may change the schema. Do not pass column mappings through it.
        return None

    @staticmethod
    def merge(left: Frame, right: Frame, on) -> Frame:
        keys = {on} if isinstance(on, str) else set(on) if isinstance(on, (list, tuple)) else set()
        columns = {k: v for k, v in left.columns.items() if k not in right.columns}
        columns.update({k: v for k, v in right.columns.items() if k not in left.columns})
        columns.update({k: left.columns[k] | right.columns[k] for k in keys if k in left.columns and k in right.columns})
        return Frame(columns=columns, reads=left.reads | right.reads)

    def table(self, call, values, ctx, read=False):
        name = _value(_arg(call, "table_name" if read else "name", 0), values)
        schema = _value(_arg(call, "schema"), values)
        if not isinstance(name, str) or not name:
            return None
        relation = ".".join(x for x in (schema, name) if isinstance(x, str) and x)
        return qualify(relation, ctx.database, ctx.sql_dialect)

    def read_table(self, call, owner, values, possible, ctx):
        table = self.table(call, values, ctx, read=True)
        if table:
            self.edge(owner, node_id("data", "table", table), "reads", call, possible)

    def write_table(self, call, owner, values, frame, possible, ctx):
        table = self.table(call, values, ctx)
        if not table:
            self.asset(owner, call, f"Unresolved SQL output at {self.ctx.path}:{call.lineno}", "unresolved_source", "writes", True)
            return
        self.edge(owner, node_id("data", "table", table), "writes", call, possible)
        if frame is None:
            return
        for col, sources in frame.columns.items():
            dst = node_id("data", "column", f"{table}.{col.lower()}")
            for source in sources:
                # Connectors emit a candidate edge from one existing column to another.
                self.result.edges.append(Edge(src=dst, dst=source, type="maps_to",
                                              evidence=passage_id(self.ctx.source, self.ctx.commit, self.ctx.path,
                                                                  call.lineno, call.end_lineno or call.lineno),
                                              confidence="possible" if possible or len(sources) > 1 else "verified"))

    def http(self, call, owner, values, method, possible):
        url = _value(_arg(call, "url", int(method == "request")), values)
        if isinstance(url, str):
            try:
                parsed = urlsplit(url)
            except ValueError:
                parsed = None
            if parsed and parsed.scheme in ("http", "https") and parsed.hostname:
                label = f"{parsed.scheme}://{parsed.hostname}{parsed.path}".rstrip("/")[:240]
                self.asset(owner, call, label, "external_endpoint", "calls", possible)
                return
        self.asset(owner, call, f"Unresolved HTTP endpoint at {self.ctx.path}:{call.lineno}",
                   "unresolved_source", "calls", True)
