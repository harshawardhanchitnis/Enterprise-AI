"""Java connector built on tree-sitter (real syntax trees, not regular expressions).

For each Java file it produces:
  * passages for every class/interface/enum/record and every method or constructor, with exact lines;
  * nodes for types, methods, fields and Spring HTTP endpoints;
  * edges: extends, implements, uses (field and constructor types, object creation), calls (method
    invocations on fields, parameters, locals or this), uses (method reads a field), handled_by
    (endpoint -> handler method), manages (Spring Data repository -> entity), contains (structure);
  * JPA facts (entity, table, fields and columns) that the graph builder links to SQL tables, because
    that link needs the SQL connector's output and inherited @MappedSuperclass fields.

Edges whose targets live in other files are emitted with the best qualified guess; the graph
builder resolves or downgrades them once every file has been parsed.
"""

from __future__ import annotations

import tree_sitter_java as tsjava
from tree_sitter import Language, Parser

from eai.connectors.base import FileContext, line_slice, node_id, passage_id
from eai.models import ConnectorResult, Edge, Node, Passage

_LANG = Language(tsjava.language())
_PARSER = Parser(_LANG)

TYPE_DECLS = {
    "class_declaration": "class",
    "interface_declaration": "interface",
    "enum_declaration": "enum",
    "record_declaration": "record",
}
MAPPING_ANNOTATIONS = {
    "GetMapping": "GET",
    "PostMapping": "POST",
    "PutMapping": "PUT",
    "DeleteMapping": "DELETE",
    "PatchMapping": "PATCH",
}
STEREOTYPES = {
    "RestController": "controller",
    "Controller": "controller",
    "Service": "service",
    "Repository": "repository",
    "Component": "component",
    "Configuration": "configuration",
    "Entity": "entity",
    "MappedSuperclass": "mapped_superclass",
    "SpringBootApplication": "application",
}
JPA_RELATIONS = {"OneToMany", "ManyToOne", "OneToOne", "ManyToMany"}
# java.lang and java.util names that never resolve to project code.
JDK_SIMPLE = {
    "String", "Integer", "Long", "Short", "Byte", "Double", "Float", "Boolean", "Character", "Object",
    "Number", "Void", "Math", "System", "Thread", "Exception", "RuntimeException", "Throwable",
    "IllegalArgumentException", "IllegalStateException", "Override", "Deprecated", "Iterable",
    "StringBuilder", "Class", "Enum", "Record", "CharSequence", "Comparable", "Runnable",
}
FULL_SOURCE_MAX_LINES = 150


def _text(n) -> str:
    return n.text.decode("utf-8", "replace") if n is not None else ""


def _lines(n) -> tuple[int, int]:
    return n.start_point[0] + 1, n.end_point[0] + 1


def _child(n, type_name: str):
    for c in n.children:
        if c.type == type_name:
            return c
    return None


def _simple(name: str) -> str:
    return name.rsplit(".", 1)[-1]


def _unquote(s: str) -> str:
    s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] == '"':
        return s[1:-1]
    return s


def _values(n) -> list[str]:
    if n is None:
        return []
    if n.type == "element_value_array_initializer":
        out: list[str] = []
        for c in n.named_children:
            out.extend(_values(c))
        return out
    return [_unquote(_text(n))]


def _annotations(modifiers) -> list[dict]:
    out: list[dict] = []
    if modifiers is None:
        return out
    for c in modifiers.children:
        if c.type == "marker_annotation":
            out.append({"name": _simple(_text(c.child_by_field_name("name"))), "args": {}})
        elif c.type == "annotation":
            args: dict[str, list[str]] = {}
            arg_list = c.child_by_field_name("arguments")
            if arg_list is not None:
                for a in arg_list.named_children:
                    if a.type == "element_value_pair":
                        args[_text(a.child_by_field_name("key"))] = _values(a.child_by_field_name("value"))
                    else:
                        args["value"] = _values(a)
            out.append({"name": _simple(_text(c.child_by_field_name("name"))), "args": args})
    return out


def _has_modifier(modifiers, word: str) -> bool:
    return modifiers is not None and any(c.type == word for c in modifiers.children)


def _type_refs(type_node) -> list[str]:
    """Simple or qualified names in a type, base first, then generic arguments."""
    if type_node is None:
        return []
    if type_node.type in ("type_identifier", "scoped_type_identifier"):
        return [_text(type_node)]
    out: list[str] = []
    stack = [type_node]
    while stack:
        n = stack.pop(0)
        if n.type in ("type_identifier", "scoped_type_identifier"):
            out.append(_text(n))
            continue
        stack.extend(n.named_children)
    return out


class _Resolver:
    def __init__(self, package: str, imports: dict[str, str]):
        self.package = package
        self.imports = imports

    def qualify(self, name: str) -> str | None:
        base = name.split("<", 1)[0].split("[", 1)[0].strip()
        if not base or base[0].islower() and "." not in base:
            return None  # primitives and keywords such as var
        if "." in base:
            head = base.split(".", 1)[0]
            if head in self.imports:  # Outer.Inner where Outer is imported
                return self.imports[head] + base[len(head):]
            return base
        if base in self.imports:
            return self.imports[base]
        if base in JDK_SIMPLE:
            return None
        return f"{self.package}.{base}" if self.package else base


class JavaConnector:
    name = "java"
    extensions = (".java",)
    binary = False

    def parse(self, ctx: FileContext) -> ConnectorResult:
        source_bytes = ctx.text.encode("utf-8")
        tree = _PARSER.parse(source_bytes)
        root = tree.root_node
        result = ConnectorResult()

        package = ""
        imports: dict[str, str] = {}
        for c in root.named_children:
            if c.type == "package_declaration":
                ident = next((x for x in c.named_children if x.type in ("scoped_identifier", "identifier")), None)
                package = _text(ident)
            elif c.type == "import_declaration":
                if any(x.type == "static" for x in c.children) or any(x.type == "asterisk" for x in c.children):
                    continue
                ident = next((x for x in c.named_children if x.type in ("scoped_identifier", "identifier")), None)
                if ident is not None:
                    q = _text(ident)
                    imports[_simple(q)] = q
        resolver = _Resolver(package, imports)

        for c in root.named_children:
            if c.type in TYPE_DECLS:
                self._parse_type(c, None, resolver, ctx, result)
        return result

    # ------------------------------------------------------------------ types
    def _parse_type(self, decl, outer: str | None, res: _Resolver, ctx: FileContext, result: ConnectorResult):
        kind = TYPE_DECLS[decl.type]
        name = _text(decl.child_by_field_name("name"))
        qualified = f"{outer}.{name}" if outer else (f"{res.package}.{name}" if res.package else name)
        modifiers = _child(decl, "modifiers")
        anns = _annotations(modifiers)
        ann_names = [a["name"] for a in anns]
        start, end = _lines(decl)
        cid = node_id("code", "class", qualified)
        pid = passage_id(ctx.source, ctx.commit, ctx.path, start, end)
        stereotype = next((STEREOTYPES[a] for a in ann_names if a in STEREOTYPES), None)
        body = decl.child_by_field_name("body")

        edges: list[Edge] = []
        supertypes: list[tuple[str, list[str]]] = []

        superclass = decl.child_by_field_name("superclass")
        if superclass is not None:
            for t in superclass.named_children:
                refs = _type_refs(t)
                if refs:
                    supertypes.append(("extends", refs))
        for container_type, edge_type in (("super_interfaces", "implements"), ("extends_interfaces", "extends")):
            container = _child(decl, container_type)
            if container is None:
                continue
            type_list = _child(container, "type_list") or container
            for t in type_list.named_children:
                refs = _type_refs(t)
                if refs:
                    supertypes.append((edge_type, refs))

        superclass_q: str | None = None
        for edge_type, refs in supertypes:
            target = res.qualify(refs[0])
            if target is None:
                continue
            if edge_type == "extends" and kind == "class":
                superclass_q = target
            edges.append(Edge(src=cid, dst=node_id("code", "class", target), type=edge_type, evidence=pid,
                              props={"hint": _simple(refs[0])}))
            # Spring Data: interface OwnerRepository extends JpaRepository<Owner, Integer>
            if _simple(refs[0]).endswith("Repository") and len(refs) > 1:
                entity = res.qualify(refs[1])
                if entity:
                    edges.append(Edge(src=cid, dst=node_id("code", "class", entity), type="manages",
                                      evidence=pid, props={"hint": _simple(refs[1])}))

        # Fields (and record components) first, so methods can resolve receivers and field reads.
        fields: dict[str, dict] = {}
        if decl.type == "record_declaration":
            params = decl.child_by_field_name("parameters")
            for p in params.named_children if params is not None else []:
                fname = _text(p.child_by_field_name("name"))
                refs = _type_refs(p.child_by_field_name("type"))
                fields[fname] = {"refs": refs, "annotations": [], "static": False, "line": _lines(p)[0]}
        if body is not None:
            for member in body.named_children:
                if member.type != "field_declaration":
                    continue
                fmods = _child(member, "modifiers")
                refs = _type_refs(member.child_by_field_name("type"))
                for d in member.children:
                    if d.type == "variable_declarator":
                        fname = _text(d.child_by_field_name("name"))
                        fields[fname] = {
                            "refs": refs,
                            "annotations": _annotations(fmods),
                            "static": _has_modifier(fmods, "static"),
                            "line": _lines(member)[0],
                            "lines": _lines(member),
                        }

        entity_table = None
        if "Entity" in ann_names:
            table_ann = next((a for a in anns if a["name"] == "Table"), None)
            entity_table = (table_ann["args"].get("name") or [None])[0] if table_ann else name
        for fname, f in fields.items():
            fid = node_id("code", "field", f"{qualified}.{fname}")
            fpid = pid
            # An annotated field (validation, mapping, injection) gets its own small passage: inside the long class
            # passage its rules lose the ranking to the short getter and setter passages.
            if f["annotations"] and not f["static"] and f.get("lines"):
                fstart, fend = f["lines"]
                fpid = passage_id(ctx.source, ctx.commit, ctx.path, fstart, fend)
                head = [f"JAVA FIELD {qualified}.{fname}", f"Class: {qualified}", f"File: {ctx.path}",
                        "Annotations: " + ", ".join("@" + a["name"] for a in f["annotations"]),
                        f"Type: {f['refs'][0] if f['refs'] else '?'}"]
                if entity_table:
                    head.append(f"Field of the JPA entity {name} (table {entity_table})")
                result.passages.append(Passage(
                    id=fpid, source=ctx.source, path=ctx.path, layer="code", language="java", kind="field",
                    symbol=f"{qualified}.{fname}", start_line=fstart, end_line=fend, commit=ctx.commit,
                    commit_date=ctx.commit_date, text="\n".join(head) + "\n\n" + line_slice(ctx.text, fstart, fend),
                    node_id=fid))
            result.nodes.append(Node(id=fid, kind="field", layer="code", name=f"{name}.{fname}", source=ctx.source,
                                     path=ctx.path, passage_id=fpid,
                                     props={"line": f["line"], "type": f["refs"][0] if f["refs"] else None,
                                            "class_passage": pid}))
            edges.append(Edge(src=cid, dst=fid, type="contains", evidence=pid))
            for ref in f["refs"]:
                target = res.qualify(ref)
                if target:
                    edges.append(Edge(src=fid, dst=node_id("code", "class", target), type="uses", evidence=pid,
                                      props={"hint": _simple(ref)}))

        # Spring class-level request mapping prefix.
        prefix = ""
        for a in anns:
            if a["name"] == "RequestMapping":
                vals = a["args"].get("value") or a["args"].get("path") or [""]
                prefix = vals[0]

        methods: list[dict] = []
        declared: dict[str, int] = {}  # method name -> how many overloads were declared so far
        if body is not None:
            for member in body.named_children:
                if member.type in ("method_declaration", "constructor_declaration"):
                    mname = name if member.type == "constructor_declaration" else _text(member.child_by_field_name("name"))
                    declared[mname] = declared.get(mname, 0) + 1
                    methods.append(self._parse_method(member, qualified, name, prefix, fields, res, ctx, result, cid,
                                                      rest="RestController" in ann_names, overload=declared[mname]))
                elif member.type in TYPE_DECLS:
                    self._parse_type(member, qualified, res, ctx, result)

        # Type passage: full source when small, otherwise a structured summary plus the opening lines.
        header = [f"JAVA {kind.upper()} {qualified}", f"File: {ctx.path}"]
        if anns:
            header.append("Annotations: " + ", ".join("@" + a for a in ann_names))
        sup = [f"{t} {_simple(r[0])}" for t, r in supertypes]
        if sup:
            header.append("Supertypes: " + ", ".join(sup))
        table = None
        if "Entity" in ann_names:
            table_ann = next((a for a in anns if a["name"] == "Table"), None)
            table = (table_ann["args"].get("name") or [None])[0] if table_ann else None
            header.append(f"JPA entity mapped to table: {table or name}")
        if methods:
            header.append("Methods: " + ", ".join(m["signature"] for m in methods))
        n_lines = end - start + 1
        body_text = line_slice(ctx.text, start, end if n_lines <= FULL_SOURCE_MAX_LINES else start + 59)
        result.passages.append(Passage(
            id=pid, source=ctx.source, path=ctx.path, layer="code", language="java", kind=kind,
            symbol=qualified, start_line=start, end_line=end, commit=ctx.commit, commit_date=ctx.commit_date,
            text="\n".join(header) + "\n\n" + body_text, node_id=cid,
        ))
        result.nodes.append(Node(id=cid, kind=kind, layer="code", name=name, source=ctx.source, path=ctx.path,
                                 passage_id=pid,
                                 props={"qualified": qualified, "annotations": ann_names, "stereotype": stereotype}))
        result.edges.extend(edges)

        if "Entity" in ann_names or "MappedSuperclass" in ann_names:
            result.facts.append(self._jpa_fact(qualified, name, anns, ann_names, superclass_q, fields, res, pid, table))

    # ---------------------------------------------------------------- methods
    def _parse_method(self, m, cls_q: str, cls_name: str, prefix: str, fields: dict, res: _Resolver,
                      ctx: FileContext, result: ConnectorResult, cid: str, rest: bool = False,
                      overload: int = 1) -> dict:
        """overload: 1 for the first method of this name in the class, 2 for the second, and so on. The first
        keeps the plain ID (Class.name); each later overload gets its own node (Class.name~2), so its body,
        its endpoint and its lines are not merged into the first one's."""
        is_ctor = m.type == "constructor_declaration"
        mname = cls_name if is_ctor else _text(m.child_by_field_name("name"))
        mods = _child(m, "modifiers")
        anns = _annotations(mods)
        start, end = _lines(m)
        base_mid = node_id("code", "method", f"{cls_q}.{mname}")
        mid = base_mid if overload == 1 else f"{base_mid}~{overload}"
        pid = passage_id(ctx.source, ctx.commit, ctx.path, start, end)

        params: dict[str, list[str]] = {}
        param_types: list[str] = []
        plist = m.child_by_field_name("parameters")
        for p in plist.named_children if plist is not None else []:
            if p.type in ("formal_parameter", "spread_parameter"):
                pname_node = p.child_by_field_name("name")
                if pname_node is None:  # spread_parameter: name sits in a variable_declarator
                    vd = _child(p, "variable_declarator")
                    pname_node = vd.child_by_field_name("name") if vd is not None else None
                ptype = p.child_by_field_name("type") or next(
                    (x for x in p.named_children if x.type.endswith("type") or x.type == "type_identifier"), None)
                refs = _type_refs(ptype)
                params[_text(pname_node)] = refs
                param_types.append(_text(ptype) if ptype is not None else "?")
        signature = f"{mname}({', '.join(param_types)})"

        edges: list[Edge] = [Edge(src=cid, dst=mid, type="contains", evidence=pid)]
        for refs in params.values():
            for ref in refs:
                target = res.qualify(ref)
                if target:
                    edges.append(Edge(src=mid, dst=node_id("code", "class", target),
                                      type="injects" if is_ctor else "uses", evidence=pid,
                                      props={"hint": _simple(ref)}))

        # What it returns (project types only): a getter's value type, or what a @ResponseBody endpoint sends as JSON.
        for ref in [] if is_ctor else _type_refs(m.child_by_field_name("type")):
            target = res.qualify(ref)
            if target:
                edges.append(Edge(src=mid, dst=node_id("code", "class", target), type="returns", evidence=pid,
                                  props={"hint": _simple(ref)}))
        response_body = rest or any(a["name"] == "ResponseBody" for a in anns)

        # Spring endpoints.
        endpoints: list[str] = []
        for a in anns:
            http_methods: list[str] = []
            if a["name"] in MAPPING_ANNOTATIONS:
                http_methods = [MAPPING_ANNOTATIONS[a["name"]]]
            elif a["name"] == "RequestMapping":
                http_methods = [v.rsplit(".", 1)[-1] for v in a["args"].get("method", [])] or ["ANY"]
            if not http_methods:
                continue
            paths = a["args"].get("value") or a["args"].get("path") or [""]
            for http in http_methods:
                for p in paths:
                    full = "/" + "/".join(s.strip("/") for s in (prefix, p) if s and s.strip("/"))
                    label = f"{http} {full}"
                    eid = node_id("code", "endpoint", label)
                    endpoints.append(label)
                    result.nodes.append(Node(id=eid, kind="endpoint", layer="code", name=label, source=ctx.source,
                                             path=ctx.path, passage_id=pid, props={"http": http, "path": full}))
                    edges.append(Edge(src=eid, dst=mid, type="handled_by", evidence=pid))
                    edges.append(Edge(src=cid, dst=eid, type="contains", evidence=pid))

        body = m.child_by_field_name("body")
        if body is not None:
            edges.extend(self._body_edges(body, mid, cls_q, params, fields, res, pid))

        header = [f"JAVA {'CONSTRUCTOR' if is_ctor else 'METHOD'} {cls_q}.{signature}", f"Class: {cls_q}",
                  f"File: {ctx.path}"]
        if anns:
            header.append("Annotations: " + ", ".join("@" + a["name"] for a in anns))
        if endpoints:
            header.append("HTTP endpoints: " + ", ".join(endpoints))
        result.passages.append(Passage(
            id=pid, source=ctx.source, path=ctx.path, layer="code", language="java",
            kind="constructor" if is_ctor else "method", symbol=f"{cls_q}.{mname}", start_line=start, end_line=end,
            commit=ctx.commit, commit_date=ctx.commit_date,
            text="\n".join(header) + "\n\n" + line_slice(ctx.text, start, end), node_id=mid,
        ))
        result.nodes.append(Node(id=mid, kind="method", layer="code", name=f"{cls_name}.{mname}", source=ctx.source,
                                 path=ctx.path, passage_id=pid,
                                 props={"signature": signature, "params": len(param_types),
                                        **({"overload_of": base_mid} if overload > 1 else {}),
                                        **({"response_body": True} if response_body and endpoints else {})}))
        result.edges.extend(edges)
        return {"name": mname, "signature": signature}

    def _body_edges(self, body, mid: str, cls_q: str, params: dict, fields: dict, res: _Resolver, pid: str):
        locals_: dict[str, list[str]] = {}
        stack = [body]
        nodes = []
        while stack:
            n = stack.pop()
            nodes.append(n)
            stack.extend(n.named_children)
        for n in nodes:
            if n.type == "local_variable_declaration":
                refs = _type_refs(n.child_by_field_name("type"))
                for d in n.children:
                    if d.type == "variable_declarator":
                        locals_[_text(d.child_by_field_name("name"))] = refs
            elif n.type == "enhanced_for_statement":
                locals_[_text(n.child_by_field_name("name"))] = _type_refs(n.child_by_field_name("type"))

        def receiver_type(obj) -> str | None:
            if obj is None or obj.type == "this":
                return cls_q
            if obj.type == "identifier":
                ident = _text(obj)
                for scope in (locals_, params):
                    if ident in scope:
                        refs = scope[ident]
                        return res.qualify(refs[0]) if refs else None
                if ident in fields:
                    refs = fields[ident]["refs"]
                    return res.qualify(refs[0]) if refs else None
                if ident[:1].isupper():
                    return res.qualify(ident)
                return None
            if obj.type == "field_access" and _text(obj.child_by_field_name("object")) == "this":
                fname = _text(obj.child_by_field_name("field"))
                if fname in fields and fields[fname]["refs"]:
                    return res.qualify(fields[fname]["refs"][0])
            return None

        edges: dict[tuple, Edge] = {}

        def add(dst: str, etype: str, **props):
            key = (dst, etype, props.get("args"))  # calls with different argument counts may be different overloads
            # a call to its own name may be to another overload; the graph builder drops a true self-call
            if key not in edges and (dst != mid or etype == "calls"):
                edges[key] = Edge(src=mid, dst=dst, type=etype, evidence=pid, props=props)

        for n in nodes:
            if n.type == "method_invocation":
                target_type = receiver_type(n.child_by_field_name("object"))
                name = _text(n.child_by_field_name("name"))
                if target_type:
                    args = n.child_by_field_name("arguments")
                    add(node_id("code", "method", f"{target_type}.{name}"), "calls", hint=_simple(target_type),
                        args=len(args.named_children) if args is not None else 0)
            elif n.type == "object_creation_expression":
                for ref in _type_refs(n.child_by_field_name("type"))[:1]:
                    target = res.qualify(ref)
                    if target:
                        add(node_id("code", "class", target), "uses", hint=_simple(ref))
            elif n.type == "field_access" and _text(n.child_by_field_name("object")) == "this":
                fname = _text(n.child_by_field_name("field"))
                if fname in fields:
                    add(node_id("code", "field", f"{cls_q}.{fname}"), "uses")
            elif n.type == "identifier":
                ident = _text(n)
                if ident not in fields or ident in locals_ or ident in params:
                    continue
                parent = n.parent
                if parent is None:
                    continue
                if parent.type == "method_invocation" and parent.child_by_field_name("name") == n:
                    continue
                if parent.type == "field_access" and parent.child_by_field_name("field") == n:
                    continue  # this.x is handled above; other.x is not our field
                if parent.type in ("variable_declarator", "formal_parameter"):
                    continue
                add(node_id("code", "field", f"{cls_q}.{ident}"), "uses")
        return list(edges.values())

    # -------------------------------------------------------------------- JPA
    def _jpa_fact(self, qualified, name, anns, ann_names, superclass_q, fields, res, pid, table) -> dict:
        out_fields = []
        for fname, f in fields.items():
            if f["static"]:
                continue
            fanns = {a["name"]: a["args"] for a in f["annotations"]}
            if "Transient" in fanns:
                continue
            relation = next((r for r in JPA_RELATIONS if r in fanns), None)
            column = (fanns.get("Column", {}).get("name") or [None])[0]
            join_column = (fanns.get("JoinColumn", {}).get("name") or [None])[0]
            targets = [q for q in (res.qualify(r) for r in f["refs"][1:] or f["refs"][:1]) if q]
            out_fields.append({
                "name": fname,
                "field_node": node_id("code", "field", f"{qualified}.{fname}"),
                "column": column,
                "relation": relation,
                "join_column": join_column,
                "targets": targets,
                "is_id": "Id" in fanns,
            })
        return {
            "type": "jpa_class",
            "class": qualified,
            "name": name,
            "entity": "Entity" in ann_names,
            "mapped_superclass": "MappedSuperclass" in ann_names,
            "table": table,
            "superclass": superclass_q,
            "evidence": pid,
            "fields": out_fields,
        }
