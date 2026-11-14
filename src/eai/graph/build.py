"""Turns raw connector output into one consistent graph across code, data and docs.

Steps:
  1. merge duplicate nodes (overloaded methods share one method node);
  2. resolve edges whose targets were guessed by a connector (same-package guesses, unqualified
     table names, methods inherited from a supertype), downgrading to ``possible`` when the
     target can only be resolved to its class;
  3. drop edges into third-party libraries that carry no project knowledge (keeping extends and
     implements, whose targets become ``external`` nodes);
  4. link JPA entities and fields to SQL tables and columns, including fields inherited from
     @MappedSuperclass classes and Spring Boot's default camelCase -> snake_case column names.
The model never decides any of this: it is plain, tested code, as the capstone's first rule asks.
"""

from __future__ import annotations

import re
from collections import defaultdict

from eai.connectors.base import node_id, snake_case
from eai.models import Edge, Node

KEEP_EXTERNAL = {"extends", "implements", "manages"}
SINGULAR_TO_MANY = {"OneToMany", "ManyToMany"}


def build_graph(nodes: list[Node], edges: list[Edge], facts: list[dict]) -> tuple[list[Node], list[Edge]]:
    by_id: dict[str, Node] = {}
    for n in nodes:
        if n.id not in by_id:
            by_id[n.id] = n

    classes_by_simple: dict[str, list[str]] = defaultdict(list)
    # name suffixes ("city", "dimension.city", "dw.dimension.city") -> table/view or routine ids
    relations_by_suffix: dict[str, list[str]] = defaultdict(list)
    routines_by_suffix: dict[str, list[str]] = defaultdict(list)
    bi_measures: dict[tuple[str, str], list[str]] = defaultdict(list)  # (model, measure name) -> ids
    for n in by_id.values():
        if n.layer == "code" and n.kind in ("class", "interface", "enum", "record"):
            classes_by_simple[n.name].append(n.id)
        if n.layer == "data" and n.kind in ("table", "view", "procedure", "function"):
            index = relations_by_suffix if n.kind in ("table", "view") else routines_by_suffix
            parts = n.name.split(".")
            for i in range(len(parts)):
                index[".".join(parts[i:])].append(n.id)
        if n.layer == "bi" and n.kind == "measure":
            bi_measures[(n.props.get("model"), n.props.get("measure"))].append(n.id)

    def resolve_bi_ref(rest: str) -> str | None:
        """model/Table|Name -> the measure or column it names; a bare [Name] is a measure anywhere in the model."""
        model, _, tail = rest.partition("/")
        table, _, name = tail.partition("|")
        if table:
            for kind in ("measure", "column"):
                cand = node_id("bi", kind, f"{model}/{table}.{name}")
                if cand in by_id:
                    return cand
        cands = bi_measures.get((model, name), [])
        return cands[0] if len(cands) == 1 else None

    def resolve_class(qualified: str) -> str | None:
        cid = node_id("code", "class", qualified)
        if cid in by_id:
            return cid
        cands = classes_by_simple.get(qualified.rsplit(".", 1)[-1], [])
        return cands[0] if len(cands) == 1 else None

    def _resolve_data(name: str, kinds: tuple[str, ...], index: dict[str, list[str]]) -> str | None:
        """Exact name; else the one object whose qualified name ends with it (schema.name matches
        db.schema.name); a qualified name that matches nothing is not guessed further."""
        for kind in kinds:
            rid = node_id("data", kind, name)
            if rid in by_id:
                return rid
        cands = index.get(name, [])
        if not cands and name.count(".") == 2:  # db.schema.name from another database's point of view
            cands = index.get(name.split(".", 1)[1], [])
        if not cands and name.startswith("public."):  # PostgreSQL's default schema, as Power Query names it
            for kind in kinds:
                rid = node_id("data", kind, name.removeprefix("public."))
                if rid in by_id:
                    return rid
        return cands[0] if len(cands) == 1 else None

    def resolve_relation(name: str) -> str | None:
        return _resolve_data(name, ("table", "view"), relations_by_suffix)

    def resolve_routine(name: str) -> str | None:
        return _resolve_data(name, ("procedure", "function"), routines_by_suffix)

    resolved: dict[tuple[str, str, str], Edge] = {}

    def keep(e: Edge, dst: str, confidence: str | None = None) -> None:
        if e.src not in by_id or dst == e.src:
            return
        key = (e.src, dst, e.type)
        conf = confidence or e.confidence
        if key in resolved:
            if resolved[key].confidence == "possible" and conf == "verified":
                resolved[key].confidence = "verified"
            return
        resolved[key] = Edge(src=e.src, dst=dst, type=e.type, evidence=e.evidence, confidence=conf, props=e.props)

    # Pass 1: type hierarchy, so inherited methods can be found in pass 2.
    supertypes: dict[str, list[str]] = defaultdict(list)
    rest: list[Edge] = []
    for e in edges:
        if e.type not in KEEP_EXTERNAL:
            rest.append(e)
            continue
        qualified = e.dst.split(":", 2)[2]
        target = resolve_class(qualified)
        if target is None:
            target = node_id("code", "external", qualified)
            if target not in by_id:
                by_id[target] = Node(id=target, kind="external", layer="code", name=qualified.rsplit(".", 1)[-1],
                                     source="external", props={"qualified": qualified})
        keep(e, target)
        if e.type in ("extends", "implements"):
            supertypes[e.src].append(target)

    def find_member(class_id: str, name: str, kind: str = "method", seen: set[str] | None = None) -> str | None:
        """A method or field of the class, or the nearest supertype that declares it."""
        seen = seen or set()
        if class_id in seen:
            return None
        seen.add(class_id)
        qualified = class_id.split(":", 2)[2]
        mid = node_id("code", kind, f"{qualified}.{name}")
        if mid in by_id:
            return mid
        for sup in supertypes.get(class_id, []):
            found = find_member(sup, name, kind, seen)
            if found:
                return found
        return None

    def find_method(class_id: str, name: str) -> str | None:
        return find_member(class_id, name, "method")

    def find_property(class_id: str, prop: str) -> str | None:
        """A JavaBeans property: its field, else its getter (getX, isX)."""
        cap = prop[:1].upper() + prop[1:]
        return (find_member(class_id, prop, "field") or find_member(class_id, f"get{cap}")
                or find_member(class_id, f"is{cap}"))

    # Pass 2: everything else.
    for e in rest:
        if e.dst in by_id:
            keep(e, e.dst)
            continue
        _, kind, rest_id = e.dst.split(":", 2)
        if kind == "class":
            target = resolve_class(rest_id)
            if target:
                keep(e, target)
        elif kind == "method":
            type_q, _, mname = rest_id.rpartition(".")
            cls = resolve_class(type_q)
            if cls:
                method = find_method(cls, mname)
                if method:
                    declared = node_id("code", "class", method.split(":", 2)[2].rpartition(".")[0])
                    if declared != cls:  # an inherited method: keep the class it was called on
                        e = e.model_copy(update={"props": {**(e.props or {}), "receiver": cls}})
                    keep(e, method)
                else:  # inherited from a library type (for example Spring Data's findById)
                    keep(e, cls, "possible")
        elif kind == "field" and e.dst.startswith("code:"):  # a property named by a template (Owner.lastName)
            type_q, _, prop = rest_id.rpartition(".")
            cls = resolve_class(type_q)
            target = find_property(cls, prop) if cls else None
            if target:
                declared = node_id("code", "class", target.split(":", 2)[2].rpartition(".")[0])
                if declared != cls:  # an inherited property: keep the class the template used it on
                    e = e.model_copy(update={"props": {**(e.props or {}), "receiver": cls}})
                keep(e, target)
        elif kind in ("table", "view"):
            target = resolve_relation(rest_id)
            if target:
                keep(e, target)
        elif kind in ("procedure", "function") and e.dst.startswith("data:"):
            target = resolve_routine(rest_id)
            if target:
                keep(e, target)
        elif kind == "column" and e.dst.startswith("data:"):
            table, _, col = rest_id.rpartition(".")
            rel = resolve_relation(table)
            if rel:
                cid = node_id("data", "column", f"{by_id[rel].name}.{col}")
                if cid in by_id:
                    keep(e, cid)
        elif kind == "ref":
            target = resolve_bi_ref(rest_id)
            if target:
                keep(e, target)
        # unresolved fields or methods on library types carry no project knowledge: dropped

    _link_jpa(facts, by_id, resolve_relation, keep)
    _link_derived_queries(by_id, resolved, find_property, keep)
    _link_serialized(by_id, resolved, supertypes, keep)
    return list(by_id.values()), list(resolved.values())


_GETTER = re.compile(r"^(?:get|is)[A-Z]")


def _link_serialized(by_id, resolved, supertypes, keep, depth: int = 2) -> None:
    """A @ResponseBody endpoint sends its return value as JSON: Spring writes every getter of the returned type
    (inherited ones too), and of the project types those getters return, down `depth` levels. Renaming a
    property renames a field of that JSON, so the handler depends on those getters."""
    returns: dict[str, list[str]] = defaultdict(list)
    members: dict[str, list[str]] = defaultdict(list)
    for e in resolved.values():
        if e.type == "returns":
            returns[e.src].append(e.dst)
        elif e.type == "contains" and e.dst.startswith("code:method:"):
            members[e.src].append(e.dst)

    def ancestors(cls: str) -> list[str]:
        out, todo = [], [cls]
        while todo:
            for sup in supertypes.get(todo.pop(), []):
                if sup not in out:
                    out.append(sup)
                    todo.append(sup)
        return out

    def getters(cls: str) -> list[str]:
        return [m for c in [cls, *ancestors(cls)] for m in members.get(c, [])
                if _GETTER.match(m.rsplit(".", 1)[-1]) and str((by_id[m].props or {}).get("signature", "")).endswith("()")]

    for mid, node in list(by_id.items()):
        if node.kind != "method" or not (node.props or {}).get("response_body"):
            continue
        todo, seen = [(t, 0) for t in returns.get(mid, [])], set()
        while todo:
            cls, level = todo.pop()
            if cls in seen or cls not in by_id:
                continue
            seen.add(cls)
            for g in getters(cls):
                declared = node_id("code", "class", g.split(":", 2)[2].rpartition(".")[0])
                props = {"via": "json", **({"receiver": cls} if declared != cls else {})}
                keep(Edge(src=mid, dst=g, type="serializes", evidence=node.passage_id, props=props), g, "verified")
                if level < depth:
                    todo += [(r, level + 1) for r in returns.get(g, [])]


_DERIVED = re.compile(r"^(?:find|read|get|query|search|stream|count|exists|delete|remove)\w*?By([A-Z]\w*)$")
_DERIVED_SPLIT = re.compile(r"(?<=[a-z0-9])(?:And|Or)(?=[A-Z])")
_DERIVED_OPS = sorted(["StartingWith", "EndingWith", "NotContaining", "Containing", "AllIgnoreCase", "IgnoreCase",
                       "Between", "LessThanEqual", "LessThan", "GreaterThanEqual", "GreaterThan", "After", "Before",
                       "IsNotNull", "NotNull", "IsNull", "Null", "NotIn", "In", "IsTrue", "True", "IsFalse", "False",
                       "NotLike", "Like", "IsNotEmpty", "IsEmpty", "Not", "Is", "Equals"], key=len, reverse=True)


def _link_derived_queries(by_id, resolved, find_property, keep) -> None:
    """Spring Data derives a repository method's query from its name (findByLastNameStartingWith reads the
    managed entity's lastName), so the method depends on that property: renaming it breaks the method."""
    managed = {e.src: e.dst for e in resolved.values() if e.type == "manages" and e.dst in by_id}
    for mid, node in list(by_id.items()):
        if node.kind != "method" or not mid.startswith("code:method:"):
            continue
        owner, _, mname = mid.split(":", 2)[2].rpartition(".")
        entity = managed.get(node_id("code", "class", owner))
        m = _DERIVED.match(mname)
        if not entity or not m:
            continue
        for piece in _DERIVED_SPLIT.split(m.group(1).split("OrderBy")[0]):
            changed = True
            while changed:
                changed = False
                for op in _DERIVED_OPS:
                    if piece.endswith(op) and len(piece) > len(op):
                        piece, changed = piece[: -len(op)], True
                        break
            target = find_property(entity, piece[:1].lower() + piece[1:])
            if target:
                keep(Edge(src=mid, dst=target, type="uses", evidence=node.passage_id, props={"via": "derived query"}),
                     target, "verified")


def _link_jpa(facts, by_id, resolve_relation, keep) -> None:
    jpa = {f["class"]: f for f in facts if f.get("type") == "jpa_class"}

    def table_of(cls: str) -> str | None:
        f = jpa.get(cls)
        if not f or not f["entity"]:
            return None
        return resolve_relation((f["table"] or snake_case(f["name"])).lower())

    for cls, fact in jpa.items():
        if not fact["entity"]:
            continue
        table_id = table_of(cls)
        if table_id is None:
            continue
        class_id = node_id("code", "class", cls)
        explicit = bool(fact["table"])
        keep(Edge(src=class_id, dst=table_id, type="maps_to", evidence=fact["evidence"]), table_id,
             "verified" if explicit else "possible")
        table_name = by_id[table_id].name

        # Own fields plus those inherited from @MappedSuperclass ancestors.
        chain, sup = [fact], fact.get("superclass")
        while sup and sup in jpa and jpa[sup]["mapped_superclass"]:
            chain.append(jpa[sup])
            sup = jpa[sup].get("superclass")

        for owner in chain:
            for f in owner["fields"]:
                rel = f["relation"]
                if rel in SINGULAR_TO_MANY:
                    if rel == "OneToMany" and f["join_column"] and f["targets"]:
                        target_table = table_of(f["targets"][0])
                        if target_table:
                            col = node_id("data", "column", f"{by_id[target_table].name}.{f['join_column'].lower()}")
                            if col in by_id:
                                keep(Edge(src=f["field_node"], dst=col, type="maps_to", evidence=owner["evidence"],
                                          props={"entity": cls}), col, "verified")
                    continue
                if rel in ("ManyToOne", "OneToOne"):
                    col_name, explicit_col = (f["join_column"] or snake_case(f["name"]) + "_id"), bool(f["join_column"])
                else:
                    col_name, explicit_col = (f["column"] or snake_case(f["name"])), bool(f["column"])
                col = node_id("data", "column", f"{table_name}.{col_name.lower()}")
                if col in by_id:
                    keep(Edge(src=f["field_node"], dst=col, type="maps_to", evidence=owner["evidence"],
                              props={"entity": cls, "naming": "explicit" if explicit_col else "default"}),
                         col, "verified")
