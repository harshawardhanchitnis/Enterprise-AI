"""OpenAPI connector: REST API specifications (OpenAPI 3 or Swagger 2, YAML or JSON).

A specification becomes:
  * one passage per operation (method and path): summary, description, tags, parameters, request
    body, responses, cited by the exact lines of that operation in the file;
  * one passage per schema in ``components.schemas`` (or ``definitions``): description, properties,
    the schemas it includes or refers to, and the operations that use it;
  * one overview passage for the API (title, version, servers, tags, operations);
  * graph nodes for the API, its operations and schemas, with ``uses`` edges from operations to the
    schemas they send or return and ``references`` edges between schemas.

Files are read with PyYAML's safe composer (no object construction) and refused above a size limit.
Only files named like a specification (``openapi.yml``, ``swagger.json``…) are claimed, and a file
without a top-level ``openapi`` or ``swagger`` key yields nothing.
"""

from __future__ import annotations

import yaml

from eai.connectors.base import FileContext, line_slice, node_id, passage_id, slugify
from eai.models import ConnectorResult, Edge, Node, Passage

METHODS = ("get", "put", "post", "delete", "patch", "head", "options", "trace")
MAX_BYTES = 10 * 1024 * 1024


def _child(node: yaml.Node | None, key: str) -> yaml.Node | None:
    if isinstance(node, yaml.MappingNode):
        for k, v in node.value:
            if isinstance(k, yaml.ScalarNode) and k.value == key:
                return v
    return None


def _items(node: yaml.Node | None):
    if isinstance(node, yaml.MappingNode):
        for k, v in node.value:
            if isinstance(k, yaml.ScalarNode):
                yield k, v


def _span(key: yaml.Node, value: yaml.Node, lines: list[str]) -> tuple[int, int]:
    """1-based inclusive line range of a mapping entry, without trailing blank or comment lines."""
    start = key.start_mark.line + 1
    # For a block mapping PyYAML puts the end mark at the start of the next token (the next key's line),
    # so the value's last line is the line before it; for a scalar or flow value the mark is on its own line.
    eline, ecol = value.end_mark.line, value.end_mark.column
    before_mark = lines[eline][:ecol] if eline < len(lines) else ""
    end = eline if not before_mark.strip() else eline + 1
    end = max(start, min(end, len(lines)))
    while end > start and (not lines[end - 1].strip() or lines[end - 1].lstrip().startswith("#")):
        end -= 1
    return start, end


def _refs(obj) -> list[str]:
    """Schema names referred to anywhere inside obj (``$ref: '#/components/schemas/Owner'`` -> Owner)."""
    found: list[str] = []

    def walk(o):
        if isinstance(o, dict):
            ref = o.get("$ref")
            if isinstance(ref, str) and ref.startswith("#/"):
                name = ref.rsplit("/", 1)[-1]
                if name not in found:
                    found.append(name)
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(obj)
    return found


def _headers(response: dict) -> str:
    """A response's headers, named in the operation summary (e.g. an ETag a client must send back)."""
    headers = response.get("headers") or {}
    if not isinstance(headers, dict) or not headers:
        return ""
    named = [f"{name} ({_one_line(h.get('description'))})" if isinstance(h, dict) and h.get("description") else str(name)
             for name, h in headers.items()]
    return " Headers: " + ", ".join(named) + "."


def _type_of(schema) -> str:
    if not isinstance(schema, dict):
        return "?"
    if "$ref" in schema:
        return schema["$ref"].rsplit("/", 1)[-1]
    if schema.get("type") == "array":
        return f"array of {_type_of(schema.get('items'))}"
    return schema.get("type") or ("object" if "properties" in schema else "?")


def _one_line(text) -> str:
    return " ".join(str(text or "").split())


class OpenApiConnector:
    name = "openapi"
    extensions = ("openapi.yml", "openapi.yaml", "openapi.json", "swagger.yml", "swagger.yaml", "swagger.json")
    binary = False

    def parse(self, ctx: FileContext) -> ConnectorResult:
        result = ConnectorResult()
        if len(ctx.text.encode("utf-8", errors="ignore")) > MAX_BYTES:
            raise ValueError(f"{ctx.path} is larger than {MAX_BYTES} bytes; refused")
        root = yaml.compose(ctx.text, Loader=yaml.SafeLoader)
        spec = yaml.safe_load(ctx.text)
        if not isinstance(spec, dict) or not ({"openapi", "swagger"} & set(spec)):
            return result
        lines = ctx.text.splitlines()
        info = spec.get("info") or {}
        title = _one_line(info.get("title")) or ctx.path
        version = _one_line(info.get("version"))
        api_key = f"{ctx.source}/{slugify(title)}"
        api_id = node_id("api", "spec", api_key)
        servers = [s.get("url") for s in spec.get("servers") or [] if isinstance(s, dict) and s.get("url")]
        if spec.get("swagger"):
            servers = servers or [f"{spec.get('host', '')}{spec.get('basePath', '')}"]
        about = f"API: {title}" + (f" {version}" if version else "") + (f" (server {servers[0]})" if servers else "")

        schemas = spec.get("components", {}).get("schemas") if isinstance(spec.get("components"), dict) else None
        schemas = schemas if isinstance(schemas, dict) else (spec.get("definitions") or {})
        schema_nodes = _child(_child(root, "components"), "schemas") or _child(root, "definitions")
        used_by: dict[str, list[str]] = {}
        operations: list[str] = []

        for path_key, path_node in _items(_child(root, "paths")):
            path = path_key.value
            item = (spec.get("paths") or {}).get(path) or {}
            for method_key, method_node in _items(path_node):
                method = method_key.value.lower()
                if method not in METHODS:
                    continue
                op = item.get(method_key.value) or {}
                label = f"{method.upper()} {path}"
                operations.append(f"{label}: {_one_line(op.get('summary'))}".rstrip(": "))
                op_id = node_id("api", "operation", f"{api_key}/{label}")
                start, end = _span(method_key, method_node, lines)
                pid = passage_id(ctx.source, ctx.commit, ctx.path, start, end)
                params = [*(item.get("parameters") or []), *(op.get("parameters") or [])]
                body = op.get("requestBody") or {}
                responses = op.get("responses") or {}
                refs = _refs({"p": params, "b": body, "r": responses})
                head = [f"OPENAPI OPERATION {label}", about]
                if op.get("operationId") or op.get("summary"):
                    head.append(f"Operation: {op.get('operationId') or ''} {('- ' + _one_line(op.get('summary'))) if op.get('summary') else ''}".strip())
                if op.get("description"):
                    head.append(f"Description: {_one_line(op['description'])}")
                if op.get("tags"):
                    head.append("Tags: " + ", ".join(map(str, op["tags"])))
                if params:
                    head.append("Parameters: " + "; ".join(
                        f"{p.get('name')} ({p.get('in')}, {_type_of(p.get('schema') or p)}"
                        f"{', required' if p.get('required') else ''}): {_one_line(p.get('description'))}"
                        for p in params if isinstance(p, dict) and p.get("name")))
                for media, content in (body.get("content") or {}).items():
                    head.append(f"Request body: {_type_of((content or {}).get('schema'))} ({media})")
                if responses:
                    head.append("Responses: " + "; ".join(
                        f"{code} {next((_type_of((c or {}).get('schema')) for c in (r.get('content') or {}).values()), '')}"
                        f" {_one_line(r.get('description'))}{_headers(r)}".replace("  ", " ")
                        for code, r in responses.items() if isinstance(r, dict)))
                if op.get("deprecated"):
                    head.append("Deprecated: yes")
                result.passages.append(self._passage(ctx, pid, start, end, "operation", f"{title} {label}",
                                                     head, line_slice(ctx.text, start, end), op_id))
                result.nodes.append(Node(id=op_id, kind="operation", layer="api", name=label, source=ctx.source,
                                         path=ctx.path, passage_id=pid,
                                         props={"api": title, "operation_id": op.get("operationId"),
                                                "method": method.upper(), "path": path}))
                result.edges.append(Edge(src=api_id, dst=op_id, type="contains", evidence=pid))
                for name in refs:
                    if name in schemas:
                        result.edges.append(Edge(src=op_id, dst=node_id("api", "schema", f"{api_key}/{name}"),
                                                 type="uses", evidence=pid))
                        used_by.setdefault(name, []).append(label)

        for name_key, schema_node in _items(schema_nodes):
            name = name_key.value
            schema = schemas.get(name) or {}
            sid = node_id("api", "schema", f"{api_key}/{name}")
            start, end = _span(name_key, schema_node, lines)
            pid = passage_id(ctx.source, ctx.commit, ctx.path, start, end)
            parts = [schema, *(schema.get("allOf") or [])] if isinstance(schema, dict) else []
            props, required = [], set()
            for part in parts:
                if isinstance(part, dict):
                    required |= set(part.get("required") or [])
                    for prop, ps in (part.get("properties") or {}).items():
                        props.append((prop, ps))
            head = [f"OPENAPI SCHEMA {name}", about]
            if isinstance(schema, dict) and schema.get("description"):
                head.append(f"Description: {_one_line(schema['description'])}")
            includes = [_type_of(p) for p in (schema.get("allOf") or []) if isinstance(p, dict) and "$ref" in p]
            if includes:
                head.append("Includes: " + ", ".join(includes))
            if props:
                head.append("Properties: " + "; ".join(
                    f"{prop} ({_type_of(ps)}{', required' if prop in required else ''}"
                    f"{', read-only' if isinstance(ps, dict) and ps.get('readOnly') else ''}): "
                    f"{_one_line(ps.get('description') if isinstance(ps, dict) else '')}" for prop, ps in props))
            if schema.get("enum") if isinstance(schema, dict) else None:
                head.append("Values: " + ", ".join(map(str, schema["enum"])))
            if used_by.get(name):
                head.append("Used by: " + ", ".join(used_by[name]))
            result.passages.append(self._passage(ctx, pid, start, end, "schema", f"{title} schema {name}", head,
                                                 line_slice(ctx.text, start, end), sid))
            result.nodes.append(Node(id=sid, kind="schema", layer="api", name=name, source=ctx.source,
                                     path=ctx.path, passage_id=pid, props={"api": title}))
            result.edges.append(Edge(src=api_id, dst=sid, type="contains", evidence=pid))
            for ref in _refs(schema):
                if ref != name and ref in schemas:
                    result.edges.append(Edge(src=sid, dst=node_id("api", "schema", f"{api_key}/{ref}"),
                                             type="references", evidence=pid))

        top_key = next((k for k, _ in _items(root) if k.value in ("info", "openapi", "swagger")), None)
        start = top_key.start_mark.line + 1 if top_key else 1
        info_node = _child(root, "info")
        end = max(start, info_node.end_mark.line) if info_node is not None else start
        pid = passage_id(ctx.source, ctx.commit, ctx.path, start, end)
        head = [f"OPENAPI SPECIFICATION {title}", about,
                f"Format: {'OpenAPI ' + str(spec['openapi']) if spec.get('openapi') else 'Swagger ' + str(spec['swagger'])}"]
        if info.get("description"):
            head.append(f"Description: {_one_line(info['description'])}")
        if spec.get("tags"):
            head.append("Tags: " + ", ".join(str(t.get("name")) for t in spec["tags"] if isinstance(t, dict)))
        head.append(f"Operations ({len(operations)}): " + "; ".join(operations))
        head.append(f"Schemas ({len(schemas)}): " + ", ".join(schemas))
        result.passages.append(self._passage(ctx, pid, start, end, "api", title, head,
                                             line_slice(ctx.text, start, end), api_id))
        result.nodes.append(Node(id=api_id, kind="spec", layer="api", name=title, source=ctx.source, path=ctx.path,
                                 passage_id=pid, props={"version": version, "servers": servers}))
        return result

    @staticmethod
    def _passage(ctx, pid, start, end, kind, symbol, head: list[str], body: str, node: str) -> Passage:
        return Passage(id=pid, source=ctx.source, path=ctx.path, layer="api", language="openapi", kind=kind,
                       symbol=symbol, start_line=start, end_line=end, commit=ctx.commit,
                       commit_date=ctx.commit_date, text="\n".join(head) + "\n\n" + body, node_id=node)
