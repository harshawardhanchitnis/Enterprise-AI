"""Rename a database column across the estate: a patch a person approves, applied to a sandbox copy and checked.

The patch is made by code, not by a model:
  * SQL, in every .sql file of the column's system (each in its source's dialect): the table's definition,
    inserts, updates, indexes, ALTERs and foreign keys, and the queries and views that read the table by name or
    alias. A view that selected the column keeps its output name (``o.phone_number AS telephone``), so whatever
    reads the view (metrics, Power BI tables, measures and visuals) needs no change.
  * Java: the JPA field mapped to the column gets ``@Column(name = "<new>")``. The field and its getters keep
    their names, so templates and callers need no change.
  * Anything else that reads the column directly is listed for a person; nothing is guessed.

``apply_plan`` copies the sources the patch touches to ``data/changes/<ticket>/``, commits a baseline, applies
exactly the approved edits on a branch (each file must still have the hash it had when the patch was approved,
and the edit must come out the same), then checks the result: the dependency graph re-parsed from the copy, the
sample database rebuilt from the changed scripts, and nothing left to rename. The original sources are never
written.
"""

from __future__ import annotations

import dataclasses
import difflib
import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path

IDENT = r"[A-Za-z_][A-Za-z0-9_$]*"

# What a person writes to ask for a rename; the new name is the one after "to".
_ASKS = [
    re.compile(rf"\brename\s+(?:the\s+)?(?:column\s+)?`?(?P<table>{IDENT}(?:\.{IDENT})?)\.(?P<column>{IDENT})`?\s+"
               rf"(?:column\s+)?(?:to|as|into)\s+`?(?:{IDENT}\.)*(?P<new>{IDENT})`?", re.I),
    re.compile(rf"\brename\s+(?:the\s+)?`?(?P<column>{IDENT})`?\s+column\s+(?:in|of|on)\s+(?:the\s+)?"
               rf"`?(?P<table>{IDENT}(?:\.{IDENT})?)`?(?:\s+table)?\s+(?:to|as|into)\s+`?(?:{IDENT}\.)*(?P<new>{IDENT})`?",
               re.I),
    re.compile(rf"\balter\s+table\s+`?(?P<table>{IDENT}(?:\.{IDENT})?)`?\s+rename\s+(?:column\s+)?`?(?P<column>{IDENT})`?"
               rf"\s+to\s+`?(?P<new>{IDENT})`?", re.I),
]

# Words that can follow a table name without being its alias.
_NOT_ALIAS = {"on", "where", "left", "right", "inner", "outer", "full", "cross", "join", "group", "order", "limit",
              "using", "natural", "union", "except", "intersect", "having", "window", "set", "values", "select",
              "returning", "lateral", "with", "for", "offset", "fetch"}
_SKIP = re.compile(r"'(?:[^']|'')*'|--[^\n]*|/\*.*?\*/", re.S)  # string literals and comments
_LEAD = re.compile(r"\A(?:\s+|--[^\n]*(?:\n|\Z)|/\*.*?\*/)*", re.S)
_COPY_IGNORE = shutil.ignore_patterns(".git", "target", "build", "node_modules", ".gradle", ".idea", "__pycache__",
                                      ".mvn", "*.class", "*.jar")


class ChangeError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def find_rename(text: str) -> tuple[str, str, str] | None:
    """(table, column, new name) when the text asks to rename a column to a named new column."""
    for rx in _ASKS:
        m = rx.search(text or "")
        if m and m["column"].lower() != m["new"].lower():
            return m["table"], m["column"], m["new"]
    return None


# ------------------------------------------------------------------------------------------------ SQL

def _name(name: str) -> str:
    """An identifier, bare or quoted ("x", [x])."""
    n = re.escape(name)
    return rf'(?:\[{n}\]|"{n}"|{n})'


def _quoted_like(matched: str, new: str) -> str:
    if matched.startswith('"'):
        return f'"{new}"'
    if matched.startswith("["):
        return f"[{new}]"
    return new


def _skips(text: str) -> list[tuple[int, int]]:
    return [(m.start(), m.end()) for m in _SKIP.finditer(text)]


def _inside(pos: int, spans: list[tuple[int, int]]) -> bool:
    return any(a <= pos < b for a, b in spans)


def _paren_end(text: str, open_at: int) -> int:
    """Index of the ')' that closes the '(' at open_at (or len(text))."""
    depth = 0
    for i in range(open_at, len(text)):
        if text[i] == "(":
            depth += 1
        elif text[i] == ")":
            depth -= 1
            if depth == 0:
                return i
    return len(text)


def _select_regions(code: str) -> list[tuple[int, int]]:
    """(start, end) of each SELECT list: from after SELECT to its FROM at the same depth."""
    out = []
    for m in re.finditer(r"\bSELECT\b(?:\s+DISTINCT\b)?", code, re.I):
        depth, i = 0, m.end()
        while i < len(code):
            ch = code[i]
            if ch == "(":
                depth += 1
            elif ch == ")":
                if depth == 0:
                    break
                depth -= 1
            elif depth == 0 and code[i:i + 4].upper() == "FROM" and not (code[i - 1].isalnum() or code[i - 1] == "_") \
                    and not (i + 4 < len(code) and (code[i + 4].isalnum() or code[i + 4] == "_")):
                break
            i += 1
        out.append((m.end(), i))
    return out


def _whole_item(code: str, start: int, end: int, region: tuple[int, int]) -> bool:
    """True when code[start:end] is a whole SELECT-list item with no alias of its own."""
    rs, re_ = region
    before = code[rs:start]
    if before.count("(") != before.count(")"):
        return False
    lead = before.rstrip()
    if lead and not lead.endswith(","):
        return False
    return re.match(r"\s*(?:,|\Z)", code[end:re_]) is not None


def _rewrite_statement(stmt: str, table: str, column: str, new: str) -> str:
    lead = _LEAD.match(stmt).end()
    code = stmt
    skips = _skips(code)
    tbl = rf'(?:(?:\[{IDENT}\]|"{IDENT}"|{IDENT})\.)?{_name(table)}(?![\w"\]])'
    col = _name(column)
    edits: dict[tuple[int, int], str] = {}

    def bare_in(lo: int, hi: int, keep_output: list[tuple[int, int]] | None = None) -> None:
        for m in re.finditer(rf'(?<![\w."\]\[]){col}(?![\w"\]])', code[lo:hi], re.I):
            s, e = lo + m.start(), lo + m.end()
            if _inside(s, skips) or re.search(r"\bAS\s*$", code[max(0, s - 8):s], re.I):
                continue  # inside a string or comment, or an output name (AS telephone): leave it
            text = _quoted_like(m.group(0), new)
            for region in keep_output or []:
                if region[0] <= s < region[1] and _whole_item(code, s, e, region):
                    text += f" AS {m.group(0)}"
            edits[(s, e)] = text

    def in_parens_after(rx: str) -> None:
        for m in re.finditer(rx, code, re.I | re.S):
            if _inside(m.start(), skips):
                continue
            open_at = m.end() - 1
            bare_in(open_at + 1, _paren_end(code, open_at))

    body = code[lead:]
    if re.match(rf"(?:CREATE\s+(?:\w+\s+)*TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?|ALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?){tbl}",
                body, re.I):
        bare_in(lead, len(code))  # the table's own definition: every mention of the column is the column
    else:
        in_parens_after(rf"\bINSERT\s+INTO\s+{tbl}\s*\(")
        in_parens_after(rf"\bON\s+{tbl}\s*(?:USING\s+\w+\s*)?\(")  # CREATE INDEX ... ON owners (telephone)
        upd = re.match(rf"UPDATE\s+{tbl}\s+(?:AS\s+)?(?:{IDENT}\s+)?SET\b", body, re.I)
        relations = [m for m in re.finditer(rf'\b(?:FROM|JOIN)\s+(?P<rel>(?:(?:"?{IDENT}"?)\.)?"?{IDENT}"?)'
                                            rf'(?:\s+(?:AS\s+)?(?P<alias>{IDENT}))?', code, re.I)
                     if not _inside(m.start(), skips)]
        ours = [m for m in relations if m["rel"].strip('"').split(".")[-1].strip('"').lower() == table.lower()]
        quals = {table}
        for m in ours:
            quals.add(m["rel"].replace('"', ""))
            if m["alias"] and m["alias"].lower() not in _NOT_ALIAS:
                quals.add(m["alias"])
        if upd:
            alias = re.match(rf"UPDATE\s+{tbl}\s+(?:AS\s+)?(?P<a>{IDENT})\s+SET\b", body, re.I)
            if alias and alias["a"].lower() not in _NOT_ALIAS:
                quals.add(alias["a"])
        regions = _select_regions(code)
        if ours or upd:
            for q in sorted(quals, key=len, reverse=True):
                qrx = r"\.".join(_name(p) for p in q.split("."))
                for m in re.finditer(rf'(?<![\w."\]])(?P<q>{qrx})\s*\.\s*(?P<c>{col})(?![\w"\]])', code, re.I):
                    if _inside(m.start(), skips):
                        continue
                    s, e = m.start("c"), m.end("c")
                    text = _quoted_like(m["c"], new)
                    for region in regions:
                        if region[0] <= m.start() < region[1] and _whole_item(code, m.start(), m.end(), region):
                            text += f" AS {m['c']}"
                    edits[(s, e)] = text
            only_ours = (relations and all(m in ours for m in relations)) or (upd and not relations)
            if only_ours:  # one relation, so an unqualified name can only be its column
                bare_in(lead, len(code), regions)
        in_parens_after(rf"\bREFERENCES\s+{tbl}\s*\(")
    if not edits:
        return stmt
    out = code
    for (s, e), text in sorted(edits.items(), reverse=True):
        out = out[:s] + text + out[e:]
    return out


def sql_rename(text: str, table: str, column: str, new: str, dialect: str = "postgres") -> str:
    """The script with every reference to table.column renamed (see the module docstring)."""
    from eai.connectors.sql import split_statements

    table = table.split(".")[-1]
    parts, pos = [], 0
    for stmt, _a, _b in split_statements(text, dialect):
        i = text.find(stmt, pos)
        if i < 0:
            continue
        pos = i + len(stmt)
        if column.lower() in stmt.lower():
            changed = _rewrite_statement(stmt, table, column, new)
            if changed != stmt:
                parts.append((i, pos, changed))
    for i, j, changed in reversed(parts):
        text = text[:i] + changed + text[j:]
    return text


# ------------------------------------------------------------------------------------------------ Java

def java_rename(text: str, field: str, column: str, new: str) -> str:
    """Map the JPA field to the new column name; the field keeps its name."""
    eol = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines(keepends=True)
    decl = re.compile(rf"^(?P<indent>[ \t]*)(?:(?:private|protected|public|final|static|transient|volatile)\s+)*"
                      rf"[\w.<>\[\], ?]+\s+{re.escape(field)}\s*[=;]")
    at = next((i for i, line in enumerate(lines) if decl.match(line)), None)
    if at is None:
        return text
    indent = decl.match(lines[at])["indent"]
    j = at - 1
    while j >= 0 and lines[j].strip().startswith("@"):
        j -= 1
    for k in range(j + 1, at):
        m = re.search(r"@Column\b(?P<args>\s*\((?P<inner>[^)]*)\))?", lines[k])
        if not m:
            continue
        if m["args"] is None:
            lines[k] = lines[k][:m.start()] + f'@Column(name = "{new}")' + lines[k][m.end():]
        elif re.search(r"\bname\s*=", m["inner"]):
            lines[k] = re.sub(r'\bname\s*=\s*"[^"]*"', f'name = "{new}"', lines[k], count=1)
        else:
            inner = m["inner"].strip()
            args = f'name = "{new}"' + (f", {inner}" if inner else "")
            lines[k] = lines[k][:m.start()] + f"@Column({args})" + lines[k][m.end():]
        return "".join(lines)
    lines.insert(at, f'{indent}@Column(name = "{new}"){eol}')
    out = "".join(lines)
    if not re.search(r"^import\s+(?:jakarta|javax)\.persistence\.(?:Column|\*)\s*;", out, re.M):
        pkg = "javax" if re.search(r"^import\s+javax\.persistence\.", out, re.M) else "jakarta"
        last = list(re.finditer(rf"^import\s+{pkg}\.persistence\.[^\n]*\n", out, re.M)) or \
            list(re.finditer(r"^import\s+[^\n]*\n", out, re.M))
        cut = last[-1].end() if last else 0
        out = out[:cut] + f"import {pkg}.persistence.Column;{eol}" + out[cut:]
    return out


# ------------------------------------------------------------------------------------------------ the plan

def _read(path: Path) -> str:
    return path.read_bytes().decode("utf-8")


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _edit(source: str, path: str, kind: str, before: str, after: str, **extra) -> dict:
    diff = list(difflib.unified_diff(before.splitlines(), after.splitlines(), f"a/{source}/{path}",
                                     f"b/{source}/{path}", lineterm="", n=1))
    return {"source": source, "path": path, "kind": kind, "before_sha": _sha(before), "after_sha": _sha(after),
            "added": sum(1 for d in diff if d.startswith("+") and not d.startswith("+++")),
            "removed": sum(1 for d in diff if d.startswith("-") and not d.startswith("---")),
            "diff": "\n".join(diff), **extra}


def _system_of(settings, source: str) -> str:
    return next((s.system or s.name for s in settings.sources if s.name == source), source)


def column_node(graph, table: str, column: str, systems: list[str] | None = None, settings=None) -> tuple[str, dict]:
    want = f"{table}.{column}".lower()
    hits = [(nid, d) for nid, d in graph.graph.nodes(data=True)
            if d.get("kind") == "column" and d.get("layer") == "data"
            and (str(d.get("name", "")).lower() == want or str(d.get("name", "")).lower().endswith("." + want))]
    if systems and settings is not None:
        hits = [h for h in hits if _system_of(settings, h[1].get("source", "")) in systems] or hits
    if not hits:
        raise ChangeError("unknown_column", f"No column {table}.{column} in the indexed estate.")
    exact = [h for h in hits if str(h[1].get("name", "")).lower() == want]
    if len(exact or hits) > 1:
        names = ", ".join(sorted(str(h[1].get("name")) for h in hits))
        raise ChangeError("ambiguous_column", f"{table}.{column} matches more than one column: {names}.")
    return (exact or hits)[0]


def plan_rename(settings, graph, table: str, column: str, new: str, systems: list[str] | None = None) -> dict:
    """The patch for renaming table.column to new, file by file, with what it leaves to a person."""
    from eai.ingest.crawler import iter_files

    if not re.fullmatch(IDENT, new):
        raise ChangeError("bad_name", f"'{new}' is not a valid column name.")
    nid, node = column_node(graph, table, column, systems, settings)
    full = str(node.get("name"))
    table_name, column = full.rsplit(".", 1)
    if any(d.get("kind") == "column" and str(d.get("name", "")).lower() == f"{table_name}.{new}".lower()
           for _, d in graph.graph.nodes(data=True)):
        raise ChangeError("name_taken", f"{table_name} already has a column named {new}.")
    system = _system_of(settings, node.get("source", ""))
    impact = graph.impact(nid)
    # the column's system, plus any source a dependent lives in (a view over the table can sit in another source)
    reached = {(d.get("passage_id") or "").split("@")[0] for d in impact}
    sources = {s.name: s for s in settings.sources if (s.system or s.name) == system or s.name in reached}
    files: list[dict] = []
    for s in sources.values():
        if not s.path.exists():
            continue
        # every SQL script in the folder, indexed or not: PetClinic also ships H2 and MySQL schemas, and a rename
        # that skipped them would break those profiles
        for rel in iter_files(s.path, ["**/*.sql"], s.exclude):
            before = _read(s.path / rel)
            if column.lower() not in before.lower():
                continue
            after = sql_rename(before, table_name, column, new, s.sql_dialect)
            if after != before:
                files.append(_edit(s.name, rel, "sql", before, after, dialect=s.sql_dialect))
    handled = {(f["source"], f["path"]) for f in files}
    manual = []
    for d in impact:
        if d.get("depth") != 1:
            continue
        src = (d.get("passage_id") or "").split("@")[0] or node.get("source", "")
        key = (src, d.get("path"))
        if key in handled:
            continue
        if d.get("layer") == "code" and d.get("kind") == "field" and src in sources and d.get("path"):
            path = sources[src].path / d["path"]
            field = str(d.get("name", "")).rsplit(".", 1)[-1]
            before = _read(path)
            after = java_rename(before, field, column, new)
            if after != before:
                files.append(_edit(src, d["path"], "java", before, after, field=field))
                handled.add(key)
                continue
        if key not in handled:
            manual.append({"id": d.get("id"), "name": d.get("name"), "kind": d.get("kind"), "source": src,
                           "path": d.get("path"), "why": "reads the column directly; not changed automatically"})
    return {"kind": "rename_column", "system": system, "column_id": nid, "table": table_name, "column": column,
            "new_name": new, "files": files, "manual": manual, "sources": sorted(sources),
            "dependents": [d["id"] for d in impact],
            "kept_names": sum(1 for d in impact if (d.get("depth") or 0) >= 2),
            "note": ("Views keep their output column name and the Java field keeps its name, so what reads them "
                     "(metrics, Power BI, templates, callers) needs no change.")}


def plan_summary(plan: dict) -> str:
    files = plan.get("files", [])
    lines = [f"Patch (applied to a sandbox copy after approval): rename {plan['table']}.{plan['column']} to "
             f"{plan['new_name']} in {len(files)} file{'s' if len(files) != 1 else ''}:"]
    lines += [f"- {f['source']}/{f['path']} (+{f['added']} -{f['removed']})" for f in files]
    if plan.get("manual"):
        lines.append("Left for a person: " + "; ".join(f"{m['name']} ({m['path']})" for m in plan["manual"]))
    return "\n".join(lines)


# ------------------------------------------------------------------------------------------------ apply + check

def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


def _redo(plan: dict, f: dict, text: str) -> str:
    if f["kind"] == "sql":
        return sql_rename(text, plan["table"], plan["column"], plan["new_name"], f.get("dialect", "postgres"))
    return java_rename(text, f["field"], plan["column"], plan["new_name"])


def _check(name: str, passed: bool | None, detail: str) -> dict:
    return {"name": name, "status": "skipped" if passed is None else ("passed" if passed else "failed"),
            "detail": detail}


def _check_graph(settings, plan: dict, copies: dict[str, Path], base: Path) -> dict:
    from eai.graph import GraphStore, build_graph
    from eai.ingest.pipeline import collect, source_systems

    scanned = set(plan.get("sources") or [])
    sub = [dataclasses.replace(s, path=copies.get(s.name, s.path)) for s in settings.sources
           if (s.system or s.name) == plan["system"] or s.name in scanned]
    sub_settings = dataclasses.replace(settings, sources=sub)
    raw, _report = collect(sub_settings)
    nodes, edges = build_graph(raw.nodes, raw.edges, raw.facts, source_systems(sub_settings))
    store = GraphStore(f"sqlite:///{(base / 'graph.db').as_posix()}")
    store.replace_all(nodes, edges)
    g = store.graph
    want = f"{plan['table']}.{plan['new_name']}".lower()
    new_id = next((n for n, d in g.nodes(data=True) if d.get("kind") == "column" and d.get("layer") == "data"
                   and str(d.get("name", "")).lower() == want), None)
    old_gone = plan["column_id"] not in g
    reached = {d["id"] for d in store.impact(new_id)} if new_id else set()
    expected = set(plan["dependents"])
    missing = sorted(expected - reached)
    detail = (f"{plan['table']}.{plan['new_name']} {'found' if new_id else 'NOT found'}; "
              f"{plan['table']}.{plan['column']} {'gone' if old_gone else 'STILL present'}; "
              f"{len(expected) - len(missing)} of {len(expected)} dependents still reached from the new column")
    if missing:
        detail += f" (not reached: {', '.join(missing[:5])})"
    return _check("Re-parsed graph", bool(new_id) and old_gone and not missing, detail)


def _check_database(settings, plan: dict, copies: dict[str, Path], base: Path) -> dict:
    from eai.sandbox import SandboxDB, SandboxError, build_sandbox

    cfg = settings.sandboxes().get(plan["system"])
    if cfg is None or not cfg.scripts:
        return _check("Sample database", None, f"No sample database is built from scripts for {plan['system']}.")
    srcs = {s.name: s for s in settings.sources}
    scripts = []
    for script in cfg.scripts:
        path = Path(script)
        for name, copy in copies.items():
            try:
                path = copy / path.resolve().relative_to(srcs[name].path.resolve())
                break
            except ValueError:
                continue
        scripts.append(path)
    db_path = base / "sandbox.db"
    try:
        build_sandbox(db_path, scripts)
        db = SandboxDB(db_path, dialect=cfg.dialect)
        n = db.select(f"SELECT COUNT({plan['new_name']}) AS n FROM {plan['table']}").rows[0][0]
        try:
            db.select(f"SELECT {plan['column']} FROM {plan['table']}")
            old_gone = False
        except SandboxError:
            old_gone = True
        views = [d.split(":", 2)[-1] for d in plan["dependents"] if d.startswith("data:view:")]
        counts = {v: db.select(f"SELECT COUNT(*) AS n FROM {v}").rows[0][0] for v in views}
    except (SandboxError, ValueError, OSError) as exc:
        return _check("Sample database", False, f"Rebuilding the sample database from the changed scripts failed: {exc}")
    detail = (f"rebuilt from the changed scripts; {plan['table']}.{plan['new_name']} has {n} non-empty values; "
              f"the old name is {'gone' if old_gone else 'STILL there'}")
    if counts:
        detail += "; views still answer: " + ", ".join(f"{v} ({c} rows)" for v, c in counts.items())
    return _check("Sample database", old_gone, detail)


def apply_plan(settings, plan: dict, ticket_id: str, root: Path | None = None) -> dict:
    """Apply the approved plan to a sandbox copy and check it. Idempotent: a second call returns the first result."""
    from eai.config import PROJECT_ROOT

    base = (root or settings.data_dir / "changes") / ticket_id
    result_file = base / "result.json"
    if result_file.exists():
        return json.loads(result_file.read_text(encoding="utf-8"))
    base.mkdir(parents=True, exist_ok=True)
    srcs = {s.name: s for s in settings.sources}
    branch = f"change/{ticket_id}"
    git = shutil.which("git") is not None
    copies: dict[str, Path] = {}
    checks: list[dict] = []
    commits: dict[str, str] = {}
    problems: list[str] = []
    try:
        for name in dict.fromkeys(f["source"] for f in plan.get("files", [])):
            copy = base / name
            if copy.exists():
                shutil.rmtree(copy)
            shutil.copytree(srcs[name].path, copy, ignore=_COPY_IGNORE)
            copies[name] = copy
            if git:
                _git(copy, "init", "-q")
                _git(copy, "config", "user.name", "Enterprise AI sandbox")
                _git(copy, "config", "user.email", "sandbox@localhost")
                _git(copy, "config", "core.autocrlf", "false")
                _git(copy, "add", "-A")
                _git(copy, "commit", "-q", "-m", "Baseline: the sources as indexed")
                _git(copy, "checkout", "-q", "-b", branch)
        for f in plan.get("files", []):
            path = copies[f["source"]] / f["path"]
            before = _read(path)
            if _sha(before) != f["before_sha"]:
                problems.append(f"{f['path']} changed since the patch was approved")
                continue
            after = _redo(plan, f, before)
            if _sha(after) != f["after_sha"]:
                problems.append(f"{f['path']}: the edit no longer comes out as approved")
                continue
            path.write_bytes(after.encode("utf-8"))
        checks.append(_check("Approved edits applied exactly", not problems,
                             "; ".join(problems) or f"{len(plan.get('files', []))} files, each matching its approved hash"))
        if git:
            for name, copy in copies.items():
                _git(copy, "add", "-A")
                _git(copy, "commit", "-q", "-m", f"Rename {plan['table']}.{plan['column']} to {plan['new_name']} ({ticket_id})")
                commits[name] = _git(copy, "rev-parse", "--short", "HEAD")
        checks.append(_check_graph(settings, plan, copies, base))
        checks.append(_check_database(settings, plan, copies, base))
        left = [f"{f['source']}/{f['path']}" for f in plan.get("files", [])
                if _redo(plan, f, _read(copies[f["source"]] / f["path"])) != _read(copies[f["source"]] / f["path"])]
        checks.append(_check("Nothing left to rename", not left,
                             "no reference to the old name remains in the changed files" if not left
                             else f"still to rename in: {', '.join(left)}"))
        if any(f["kind"] == "java" for f in plan.get("files", [])):
            checks.append(_check("Java compiled", None, "Not run: the sandbox has no build tools for the Java "
                                                        "project; the JPA mapping was checked by re-parsing."))
    except Exception as exc:  # noqa: BLE001 - reported as a failed check, never raised into the run
        checks.append(_check("Apply", False, f"{type(exc).__name__}: {exc}"))
    try:
        where = base.resolve().relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        where = base.as_posix()
    result = {"ticket": ticket_id, "ok": all(c["status"] != "failed" for c in checks), "where": where,
              "branch": branch if git and commits else None, "commits": commits,
              "files_changed": len(plan.get("files", [])) - len(problems), "checks": checks,
              "manual": plan.get("manual", []),
              "change": f"rename {plan['table']}.{plan['column']} to {plan['new_name']}"}
    result_file.write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result
