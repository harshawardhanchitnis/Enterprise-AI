"""Static dbt metadata and lineage. No Jinja, SQL or dbt macros are executed."""

from __future__ import annotations

import csv
import re
from pathlib import PurePosixPath

import sqlglot
import yaml
from sqlglot import exp
from sqlglot.lineage import lineage
from sqlglot.optimizer.qualify import qualify

from eai.connectors.base import FileContext, node_id, passage_id
from eai.models import ConnectorResult, Edge, Node, Passage

_TEMPLATE = re.compile(r"\{\{.*?\}\}|\{%.*?%\}|\{#.*?#\}", re.S)
_STRING = r"""(['"])([\w.-]+)\1"""
_CALL = re.compile(r"(ref|source)\s*\((.*?)\)", re.S)
_SAFE_CONFIG = re.compile(r"config\s*\(.*\)", re.S)


def resource(source: str, kind: str, name: str) -> str:
    return node_id("data", f"dbt_{kind}", f"{source}/{name}")


def column(owner: str, name: str) -> str:
    return node_id("data", "column", f"{owner.split(':', 2)[-1]}.{name.casefold()}")


def _call(expression: str) -> tuple[str, str] | None:
    """Resolve only literal local refs and literal source(namespace, table) calls."""
    match = _CALL.fullmatch(expression.strip())
    if match is None:
        return None
    kind, args = match.groups()
    parts = [re.fullmatch(_STRING, part.strip()) for part in args.split(",")]
    if any(part is None for part in parts):
        return None
    names = [part.group(2) for part in parts]
    if kind == "ref" and len(names) == 1:
        return "ref", names[0]
    if kind == "source" and len(names) == 2:
        return "source", ".".join(names)
    return None


def _static_sql(text: str) -> tuple[str | None, dict[str, tuple[str, str, int]], bool]:
    """Replace literal references with relation tokens; skip column inference through opaque templates."""
    calls: dict[str, tuple[str, str, int]] = {}
    opaque, control = False, False

    def substitute(match):
        nonlocal opaque, control
        tag = match.group()
        body = tag[2:-2].strip().strip("-").strip()
        blanks = "\n" * tag.count("\n")
        if tag.startswith("{#"):
            return blanks
        if tag.startswith("{{"):
            call = _call(body)
            if call:
                token = f"_eai_dbt_relation_{len(calls)}"
                calls[token] = (*call, text.count("\n", 0, match.start()) + 1)
                return token + blanks
            if _SAFE_CONFIG.fullmatch(body):
                return blanks
        if tag.startswith("{%"):
            control = True
        opaque = True
        return blanks

    rendered = _TEMPLATE.sub(substitute, text)
    return (None if opaque else rendered), calls, control


def _members(mapping, key):
    if isinstance(mapping, yaml.MappingNode):
        for k, value in mapping.value:
            if k.value == key:
                return value
    return None


def _items(mapping, key):
    node = _members(mapping, key)
    return node.value if isinstance(node, yaml.SequenceNode) else []


def _span(node):
    start = node.start_mark.line + 1
    end = node.end_mark.line + bool(node.end_mark.column)
    return start, max(start, end)


class DbtConnector:
    name = "dbt"
    extensions = (".sql", ".yml", ".yaml", ".csv")
    binary = False

    def parse(self, ctx: FileContext) -> ConnectorResult:
        path = PurePosixPath(ctx.path)
        result = ConnectorResult()

        def passage(kind, symbol, start, end, nid, body=None):
            pid = passage_id(ctx.source, ctx.commit, ctx.path, start, end)
            if any(p.id == pid for p in result.passages):
                # YAML inline declarations can share a line. Keep the syntax and a unique citation ID.
                pid += f":{kind}:{symbol}"
            if body is None:
                body = "\n".join(ctx.text.splitlines()[start - 1:end])
            result.passages.append(Passage(
                id=pid, source=ctx.source, path=ctx.path, layer="data", language=path.suffix[1:], kind=kind,
                symbol=symbol, start_line=start, end_line=end, commit=ctx.commit, commit_date=ctx.commit_date,
                node_id=nid, text=f"DBT {kind} {symbol}\nFile: {ctx.path}\n\n{body}",
            ))
            return pid

        def add(kind, name, start, end, props=None, body=None):
            nid = resource(ctx.source, kind, name)
            pid = passage(kind, name, start, end, nid, body)
            result.nodes.append(Node(id=nid, kind=f"dbt_{kind}", layer="data", name=name, source=ctx.source,
                                     path=ctx.path, passage_id=pid, props=props or {}))
            return nid, pid

        def add_column(owner, relation, name, start, end, pid=None):
            nid = column(owner, name)
            pid = pid or passage("column", f"{relation}.{name}", start, end, nid)
            result.nodes.append(Node(id=nid, kind="column", layer="data", name=f"{relation}.{name}",
                                     source=ctx.source, path=ctx.path, passage_id=pid, props={"dbt_owner": owner}))
            result.edges.append(Edge(src=owner, dst=nid, type="contains", evidence=pid))
            return nid

        if path.suffix == ".sql":
            if not ctx.text.strip():
                return result
            kind = "test" if path.parts[0] == "tests" else "model"
            nid, pid = add(kind, path.stem, 1, len(ctx.text.splitlines()))
            sql, calls, control = _static_sql(ctx.text)
            result.facts.append({"type": "dbt_sql", "id": nid, "pid": pid, "calls": calls,
                                 "opaque_control": control, "sql": sql if kind == "model" else None,
                                 "dialect": ctx.sql_dialect})
        elif path.suffix == ".csv":
            # Read the header only. Rows never enter the index.
            header = next(csv.reader(ctx.text.splitlines()[:1]), [])
            if header:
                nid, pid = add("seed", path.stem, 1, 1, body=ctx.text.splitlines()[0])
                for field in dict.fromkeys(header):
                    if field.strip():
                        add_column(nid, path.stem, field.strip(), 1, 1, pid)
        elif path.suffix in (".yml", ".yaml"):
            syntax = yaml.compose(ctx.text, Loader=yaml.SafeLoader)
            if path.name in ("dbt_project.yml", "dbt_project.yaml"):
                name = _members(syntax, "name")
                if isinstance(name, yaml.ScalarNode):
                    add("project", name.value, 1, len(ctx.text.splitlines()))
                return result

            def tests(entry, owner, field=None):
                for test_list in ("tests", "data_tests"):
                    for test in _items(entry, test_list):
                        if isinstance(test, yaml.ScalarNode):
                            test_name, settings = test.value, None
                        elif isinstance(test, yaml.MappingNode) and len(test.value) == 1:
                            test_name, settings = test.value[0][0].value, test.value[0][1]
                        else:
                            continue
                        start, end = _span(test)
                        name = f"{owner.split(':', 2)[-1]}/{field or '_model'}/{test_name}@{ctx.path}:{start}"
                        tid, pid = add("test", name, start, end, {"test": test_name})
                        target = column(owner, field) if field else owner
                        result.edges.append(Edge(src=tid, dst=target, type="tests", evidence=pid))
                        args = _members(settings, "arguments") or settings
                        to = _members(args, "to")
                        if isinstance(to, yaml.ScalarNode) and (call := _call(to.value)):
                            result.facts.append({"type": "dbt_test_ref", "id": tid, "pid": pid, "call": call,
                                                 "line": to.start_mark.line + 1})

            def properties(entry, owner, relation):
                tests(entry, owner)
                for field in _items(entry, "columns"):
                    name = _members(field, "name")
                    if isinstance(name, yaml.ScalarNode):
                        add_column(owner, relation, name.value, *_span(field))
                        tests(field, owner, name.value)

            for source in _items(syntax, "sources"):
                namespace = _members(source, "name")
                if not isinstance(namespace, yaml.ScalarNode):
                    continue
                for table in _items(source, "tables"):
                    name = _members(table, "name")
                    if isinstance(name, yaml.ScalarNode):
                        relation = f"{namespace.value}.{name.value}"
                        nid, _ = add("source", relation, *_span(table), {"namespace": namespace.value})
                        properties(table, nid, relation)
            for group, kind in (("models", "model"), ("seeds", "seed")):
                for entry in _items(syntax, group):
                    name = _members(entry, "name")
                    if isinstance(name, yaml.ScalarNode):
                        owner = resource(ctx.source, kind, name.value)
                        passage("properties", name.value, *_span(entry), owner)
                        properties(entry, owner, name.value)
            for test in _items(syntax, "unit_tests"):
                name, model = _members(test, "name"), _members(test, "model")
                if isinstance(name, yaml.ScalarNode) and isinstance(model, yaml.ScalarNode):
                    tid, pid = add("test", f"{name.value}@{ctx.path}", *_span(test), {"test": "unit"})
                    result.edges.append(Edge(src=tid, dst=resource(ctx.source, "model", model.value),
                                             type="tests", evidence=pid))
        return result


def link_dbt(facts, nodes, keep) -> None:
    """Resolve model/source/seed references, then propagate unambiguous SQL column mappings."""
    sql_facts = [fact for fact in facts if fact.get("type") == "dbt_sql"]
    schemas: dict[str, dict[str, str]] = {}
    for n in nodes.values():
        if owner := n.props.get("dbt_owner"):
            schemas.setdefault(owner, {})[n.name.rsplit(".", 1)[-1].casefold()] = n.id

    def target(src, kind, name):
        source = nodes[src].source
        kinds = ("model", "seed") if kind == "ref" else ("source",)
        candidates = [rid for k in kinds if (rid := resource(source, k, name)) in nodes]
        return candidates[0] if len(candidates) == 1 else None

    def dependency(src, dst, pid, line, confidence="verified"):
        label = "tests" if nodes[src].kind == "dbt_test" else "reads"
        keep(Edge(src=src, dst=dst, type=label, evidence=pid, confidence=confidence,
                  props={"call_line": line}), dst)

    for fact in facts:
        if fact.get("type") == "dbt_test_ref":
            if dst := target(fact["id"], *fact["call"]):
                dependency(fact["id"], dst, fact["pid"], fact["line"])

    queries = {}
    for fact in sql_facts:
        src, aliases = fact["id"], {}
        for token, (kind, name, line) in fact["calls"].items():
            dst = target(src, kind, name)
            if dst:
                aliases[token] = dst
                confidence = "possible" if fact["opaque_control"] and nodes[src].kind == "dbt_model" else "verified"
                dependency(src, dst, fact["pid"], line, confidence)
        if fact["sql"] and len(aliases) == len(fact["calls"]):
            queries[src] = (fact, aliases)

    done, visiting = set(), set()

    def propagate(src):
        if src in done or src in visiting or src not in queries:
            return
        visiting.add(src)
        fact, aliases = queries[src]
        for dst in set(aliases.values()):
            propagate(dst)
        try:
            statements = sqlglot.parse(fact["sql"], read=fact["dialect"])
            if len(statements) != 1 or not isinstance(statements[0], exp.Query):
                return
            schema = {token: {name: "UNKNOWN" for name in schemas.get(dst, {})}
                      for token, dst in aliases.items()}
            query = qualify(statements[0], dialect=fact["dialect"], schema=schema, validate_qualify_columns=False)
            projections = [p.alias_or_name.casefold() for p in query.selects if p.alias_or_name and not p.is_star]
            n = nodes[src]
            for name in dict.fromkeys(projections):
                if projections.count(name) != 1:
                    continue
                nid = column(src, name)
                nodes.setdefault(nid, Node(id=nid, kind="column", layer="data", name=f"{n.name}.{name}",
                                          source=n.source, path=n.path, passage_id=fact["pid"],
                                          props={"dbt_owner": src}))
                schemas.setdefault(src, {})[name] = nid
                keep(Edge(src=src, dst=nid, type="contains", evidence=fact["pid"]), nid)
                try:
                    leaves = [item for item in lineage(name, query, schema=schema, dialect=fact["dialect"]).walk()
                              if not item.downstream]
                except (sqlglot.errors.SqlglotError, ValueError):
                    continue
                resolved = []
                for leaf in leaves:
                    if not isinstance(leaf.expression, exp.Table):
                        break
                    dst = aliases.get(leaf.expression.name)
                    leaf_name = leaf.name.rsplit(".", 1)[-1].strip('"`[]').casefold()
                    if dst is None or leaf_name not in schemas.get(dst, {}):
                        break
                    resolved.append(schemas[dst][leaf_name])
                else:
                    for dest in dict.fromkeys(resolved):
                        keep(Edge(src=nid, dst=dest, type="reads", evidence=fact["pid"],
                                  props={"level": "column"}), dest)
        except (sqlglot.errors.SqlglotError, ValueError):
            pass  # model references and source text are still indexed
        finally:
            visiting.remove(src)
            done.add(src)

    for src in queries:
        propagate(src)
