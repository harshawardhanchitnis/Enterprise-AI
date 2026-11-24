"""Graph persistence (SQLite by default, PostgreSQL in Docker) and traversal with NetworkX.

``impact(x)`` answers "what breaks if I change x?": everything that reaches x by following
dependency edges backwards, then on through data lineage (a stored procedure or ETL data flow that
reads x makes whatever it *writes* depend on x too). ``dependencies(x)`` answers "what does x rely
on?", walking the same edges the other way, including whoever writes x.

When something depends on a whole table or view (a Power BI table reads a warehouse table, say),
the walk also enters that dependent's columns that are themselves used, so the measures and
visuals built on them are reached. Those steps are marked ``possible``: a change to the table does
not necessarily change every column.
"""

from __future__ import annotations

import heapq
import json
from itertools import count
from pathlib import Path

import networkx as nx
from sqlalchemy import JSON, Column, MetaData, String, Table, Text, create_engine, delete, insert, select

from eai.models import FLOW_EDGES, STRUCTURAL_EDGES, Edge, Node

_meta = MetaData()
nodes_t = Table(
    "nodes", _meta,
    Column("id", String(512), primary_key=True),
    Column("kind", String(64)),
    Column("layer", String(16)),
    Column("name", String(512)),
    Column("source", String(128)),
    Column("path", Text),
    Column("passage_id", Text),
    Column("props", JSON),
)
edges_t = Table(
    "edges", _meta,
    Column("src", String(512), primary_key=True),
    Column("dst", String(512), primary_key=True),
    Column("type", String(64), primary_key=True),
    Column("evidence", Text),
    Column("confidence", String(16)),
    Column("props", JSON),
)


class GraphStore:
    def __init__(self, url: str):
        if url.startswith("sqlite:///"):
            Path(url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
        self.engine = create_engine(url)
        _meta.create_all(self.engine)
        self._g: nx.MultiDiGraph | None = None

    # ------------------------------------------------------------ persistence
    def replace_all(self, nodes: list[Node], edges: list[Edge]) -> None:
        with self.engine.begin() as conn:
            conn.execute(delete(edges_t))
            conn.execute(delete(nodes_t))
            if nodes:
                conn.execute(insert(nodes_t), [n.model_dump() for n in nodes])
            if edges:
                conn.execute(insert(edges_t), [e.model_dump() for e in edges])
        self._g = None

    @property
    def graph(self) -> nx.MultiDiGraph:
        if self._g is None:
            g = nx.MultiDiGraph()
            with self.engine.connect() as conn:
                for row in conn.execute(select(nodes_t)).mappings():
                    g.add_node(row["id"], **{k: v for k, v in row.items() if k != "id"})
                for row in conn.execute(select(edges_t)).mappings():
                    g.add_edge(row["src"], row["dst"], key=row["type"], type=row["type"],
                               evidence=row["evidence"], confidence=row["confidence"], props=row["props"] or {})
            self._g = g
        return self._g

    def stats(self) -> dict:
        g = self.graph
        kinds: dict[str, int] = {}
        for _, data in g.nodes(data=True):
            kinds[data.get("kind", "?")] = kinds.get(data.get("kind", "?"), 0) + 1
        etypes: dict[str, int] = {}
        for _, _, data in g.edges(data=True):
            etypes[data["type"]] = etypes.get(data["type"], 0) + 1
        return {"nodes": g.number_of_nodes(), "edges": g.number_of_edges(), "node_kinds": kinds, "edge_types": etypes}

    # ---------------------------------------------------------------- queries
    def node(self, nid: str) -> dict | None:
        g = self.graph
        if nid not in g:
            return None
        return {"id": nid, **g.nodes[nid],
                "out": [self._edge(nid, d, data) for _, d, data in g.out_edges(nid, data=True)],
                "in": [self._edge(s, nid, data) for s, _, data in g.in_edges(nid, data=True)]}

    def search_nodes(self, query: str, limit: int = 20, kinds: list[str] | None = None) -> list[dict]:
        q = query.lower().strip()
        scored = []
        for nid, data in self.graph.nodes(data=True):
            if kinds and data.get("kind") not in kinds:
                continue
            name = (data.get("name") or "").lower()
            if q == name or nid.lower().endswith(":" + q) or nid.lower().endswith("." + q):
                rank = 0
            elif name.endswith(q) or q in name:
                rank = 1
            elif q in nid.lower():
                rank = 2
            else:
                continue
            scored.append((rank, len(nid), nid, data))
        scored.sort()
        return [{"id": nid, **{k: data.get(k) for k in ("kind", "layer", "name", "path", "passage_id")}}
                for _, _, nid, data in scored[:limit]]

    def impact(self, nid: str, max_depth: int = 8, data_lineage: bool = False) -> list[dict]:
        """What may break if nid changes: everything that depends on it, directly or transitively.

        data_lineage=True also follows the data: whatever reads nid and writes a table changes that table's
        rows, and readers of those rows see the change (effect "data"). A rename or a dropped column changes
        no rows, so the default answers "what may break" only."""
        return self._walk(nid, max_depth, reverse=True, lineage=data_lineage)

    def dependencies(self, nid: str, max_depth: int = 8) -> list[dict]:
        return self._walk(nid, max_depth, reverse=False)

    _WHOLE_KINDS = frozenset({"table", "view"})

    def _is_whole_container(self, nid: str) -> bool:
        nd = self.graph.nodes[nid]
        return nd.get("layer") in ("data", "bi") and nd.get("kind") in self._WHOLE_KINDS

    def _used_parts(self, nid: str, data_only: bool = False):
        """Contained parts (columns, measures) that something else depends on (reads, when data_only)."""
        g = self.graph
        for _, child, data in g.out_edges(nid, data=True):
            if data["type"] != "contains":
                continue
            uses = [dd["type"] for _, _, dd in g.in_edges(child, data=True) if dd["type"] not in STRUCTURAL_EDGES]
            if any(t in self._DATA_EDGES for t in uses) if data_only else uses:
                yield child, data

    # Edges through which a dependent takes in data from what it depends on.
    _DATA_EDGES = frozenset({"reads", "uses", "maps_to"})

    def _walk(self, start: str, max_depth: int, reverse: bool, lineage: bool = True) -> list[dict]:
        """Best-first walk: a node is reported through its path with the fewest ``possible`` steps,
        then the fewest steps, so a verified chain always wins over a guessed one.

        Impact distinguishes two ways of being affected:
          * schema: x itself changes, so anything that reads, writes, calls or maps to it may break,
            and so may whatever depends on those in turn; a foreign key is one hop (the table holding
            the key is affected, tables that reference that table are not);
          * data: something that *reads* x (or calls x, when x is a function) and *writes* a table
            changes that table's rows; from there the change travels only to readers of the rows,
            never to other writers or to foreign keys. A procedure run with EXEC does not pass its
            data on, since it does its own writing.
        """
        g = self.graph
        if start not in g:
            return []
        done: set[str] = set()
        out: list[dict] = []
        seq = count()
        # state: (whole, data_only, flows, expand)
        #   whole: affected as a whole object (enter its used columns); data_only: affected through its
        #   rows only; flows: lineage continues into what it writes; expand: walk on from it at all
        # scope: the entity whose mapping the walk entered through an inherited field (a @MappedSuperclass
        #   field such as NamedEntity.name, mapped once per entity). Calls made on an unrelated sibling
        #   entity (pet.getName() when the walk came in through PetType's mapping) are not followed.
        heap: list = [(0, 0, next(seq), start, [], (True, False, True, True), None)]

        def push(n_possible: int, depth: int, nxt: str, path: list[dict], state: tuple, scope: str | None) -> None:
            heapq.heappush(heap, (n_possible, depth, next(seq), nxt, path, state, scope))

        expanded: set[tuple[str, tuple, str | None]] = set()
        while heap:
            n_possible, depth, _, cur, path, state, scope = heapq.heappop(heap)
            whole, data_only, flows, expand = state
            # A node is reported once, through its best path, but walked on from once per way it is
            # affected: reached first through a foreign key (a dead end), it may later be reached by
            # data lineage, and its readers must not be lost.
            if (cur, state, scope) in expanded:
                continue
            expanded.add((cur, state, scope))
            first = cur not in done
            done.add(cur)
            if cur != start and first:
                nd = g.nodes[cur]
                out.append({"id": cur, "kind": nd.get("kind"), "layer": nd.get("layer"), "name": nd.get("name"),
                            "path": nd.get("path"), "passage_id": nd.get("passage_id"), "depth": depth,
                            "confidence": "possible" if n_possible else "verified",
                            "effect": "data" if data_only else "schema", "via": path})
            if not expand:
                continue
            # Enter a whole object's used columns to reach what uses them: always for a schema change;
            # for changed rows only in Power BI, where columns lead on to measures and visuals (in SQL,
            # the readers of a table are already linked to the table itself).
            if reverse and whole and self._is_whole_container(cur) and (not data_only or g.nodes[cur].get("layer") == "bi"):
                for child, data in self._used_parts(cur, data_only):
                    if (child, (False, data_only, True, True), scope) not in expanded:
                        step = {**self._edge(cur, child, data), "confidence": "possible"}
                        push(n_possible + 1, depth, child, [*path, step], (False, data_only, True, True), scope)
            if depth >= max_depth:
                continue
            cur_whole = self._is_whole_container(cur)
            cur_function = g.nodes[cur].get("kind") == "function"
            steps: list[tuple[str, str, dict, str, tuple]] = []
            # A SQL routine reached through what its body reads or writes must change inside, but its callers
            # depend on its interface (parameters, result), which stays: they are not affected. Its readers
            # (an SSIS source consuming its result set) still are, and so are callers of the changed routine.
            body_only = cur != start and g.nodes[cur].get("layer") == "data" and \
                g.nodes[cur].get("kind") in ("procedure", "function")
            # A table or view changed only in part (one of its columns, reached through a column's lineage): what
            # reads the whole object may not use that column. A metric that reads analytics.v_owner_contacts for
            # owner_id and telephone is exposed to a change of its city column, but not shown to depend on it.
            part_changed = cur != start and cur_whole and not whole and not data_only
            changed = (g.nodes[start].get("name") or start).split(".")[-1].lower()
            if reverse:
                for s, d, data in g.in_edges(cur, data=True):
                    t = data["type"]
                    if t in STRUCTURAL_EDGES:
                        continue
                    takes_data = t in self._DATA_EDGES or (t == "calls" and cur_function)
                    if data_only and not takes_data:
                        continue
                    if t == "calls" and body_only and not data_only:
                        continue
                    if part_changed and data.get("confidence", "verified") == "verified"                             and not self._uses_column(s, data, changed):
                        data = {**data, "confidence": "possible"}
                    steps.append((s, d, data, s, (whole and cur_whole, data_only, takes_data, t != "references")))
                if cur == start and g.nodes[cur].get("kind") == "column":
                    steps.extend(self._table_level_dependents(cur))
                if flows and lineage:
                    for s, d, data in g.out_edges(cur, data=True):
                        if data["type"] in FLOW_EDGES:
                            steps.append((s, d, data, d, (True, True, False, True)))
            else:
                only = self._sources_for(cur, path)
                for s, d, data in g.out_edges(cur, data=True):
                    t = data["type"]
                    if only is not None and t == "reads" and g.nodes[d].get("layer") == "data" \
                            and g.nodes[d].get("name") not in only:
                        continue  # this routine reads it for another table it loads, not for the one walked from
                    if t not in STRUCTURAL_EDGES and (flows or t not in FLOW_EDGES):
                        steps.append((s, d, data, d, (False, False, True, True)))
                for s, d, data in g.in_edges(cur, data=True):  # whoever writes cur is upstream of it
                    if data["type"] in FLOW_EDGES:
                        steps.append((s, d, data, s, (False, False, False, True)))
                nd = g.nodes[cur]
                if nd.get("layer") == "data" and nd.get("kind") == "column":
                    # A table column is filled by whatever writes its table. Loaders (a procedure, an SSIS data
                    # flow) are linked to the table, not to each column, so which of them fills this column is
                    # not established: possible.
                    for table, _, contains in g.in_edges(cur, data=True):
                        if contains["type"] != "contains":
                            continue
                        for s, d, data in g.in_edges(table, data=True):
                            if data["type"] in FLOW_EDGES:
                                steps.append((s, d, {**data, "confidence": "possible"}, s, (False, False, False, True)))
            for s, d, data, nxt, nxt_state in steps:
                nxt_scope = scope
                props = data.get("props") or {}
                inherited = s.split(":", 2)[-1].rpartition(".")[0] != props.get("entity")
                if reverse and data["type"] == "maps_to" and props.get("entity") and nxt == s and inherited:
                    nxt_scope = f"code:class:{props['entity']}"  # an inherited field, as this entity maps it
                receiver = props.get("receiver")  # a call, or a template's property, on an inherited member
                if reverse and scope and receiver and not self._related(receiver, scope):
                    continue
                if (nxt, nxt_state, nxt_scope) in expanded or nxt == start:
                    continue
                step = self._edge(s, d, data)
                push(n_possible + (step["confidence"] == "possible"), depth + 1, nxt, [*path, step], nxt_state,
                     nxt_scope)
        return out

    def _supertypes(self, cls: str) -> set[str]:
        g, out, todo = self.graph, set(), [cls]
        while todo:
            c = todo.pop()
            for _, sup, data in g.out_edges(c, data=True):
                if data["type"] in ("extends", "implements") and sup not in out:
                    out.add(sup)
                    todo.append(sup)
        return out

    def _related(self, a: str, b: str) -> bool:
        """Can a value typed a also be a b? (the same class, or one extends the other)"""
        return a == b or a in self._supertypes(b) or b in self._supertypes(a)

    def _table_level_dependents(self, column: str) -> list[tuple[str, str, dict, str, tuple]]:
        """Dependents of a column's table that the graph only links at table level.

        Stored procedures and SSIS steps are read by a token scan that sees tables, not columns, so
        they never link to a column. Without this, asking about one column would silently leave
        them out. Anything that links to some column of the table (a view's column lineage, an
        entity's fields, a foreign key) is known not to use this one, unless it links to it directly.
        So is scanned code that never names the column (its edge lists the names the code uses) and takes
        no whole rows (no SELECT *, no INSERT without a column list). Steps added here are ``possible``.
        """
        g = self.graph
        out = []
        short = (g.nodes[column].get("name") or column).split(".")[-1].lower()
        for parent, _, pdata in g.in_edges(column, data=True):
            if pdata["type"] != "contains" or not self._is_whole_container(parent):
                continue
            columns = {c for _, c, d in g.out_edges(parent, data=True) if d["type"] == "contains"}
            for s, d, data in g.in_edges(parent, data=True):
                t = data["type"]
                if t in STRUCTURAL_EDGES or self._links_any(s, columns):
                    continue
                props = data.get("props") or {}
                if "idents" in props and not props.get("star") and short not in props["idents"]:
                    continue  # the code reads the table but never names this column
                step = {**data, "confidence": "possible"}
                out.append((s, d, step, s, (False, False, t in self._DATA_EDGES, t != "references")))
        return out

    def _uses_column(self, reader: str, edge: dict, short: str) -> bool:
        """Does a reader of a whole table or view use the column named short? Its edge lists the names its query
        uses (a metric, a scanned routine), or it holds a column of that name (a Power BI table importing the view)."""
        props = edge.get("props") or {}
        if "idents" in props:
            return bool(props.get("star")) or short in props["idents"]
        g = self.graph
        return any(d["type"] == "contains" and c.rsplit(".", 1)[-1].lower() == short
                   for _, c, d in g.out_edges(reader, data=True))

    def _links_any(self, node: str, targets: set[str]) -> bool:
        """Does node, or a part it contains (an entity's field, a view's or BI table's column), link to targets?"""
        g = self.graph
        owners = [node, *(c for _, c, d in g.out_edges(node, data=True) if d["type"] == "contains")]
        if any(d in targets for o in owners for _, d, data in g.out_edges(o, data=True)
               if data["type"] not in STRUCTURAL_EDGES):
            return True
        # an entity's inherited fields (from a @MappedSuperclass) map its columns on its behalf
        if g.nodes[node].get("kind") == "class":
            qualified = node.split(":", 2)[-1]
            return any(data["type"] == "maps_to" and (data.get("props") or {}).get("entity") == qualified
                       for t in targets for _, _, data in g.in_edges(t, data=True))
        return False

    def _sources_for(self, writer: str, path: list[dict]) -> set[str] | None:
        """When the walk reached a routine as the writer of one table, the names of what that statement reads
        (recorded by the SQL connector for routines with several loading statements); None: no restriction."""
        if not path or path[-1]["type"] != "writes" or path[-1]["src"] != writer:
            return None
        for data in (self.graph.get_edge_data(writer, path[-1]["dst"]) or {}).values():
            sources = (data.get("props") or {}).get("sources")
            if data["type"] == "writes" and sources:
                return set(sources)
        return None

    @staticmethod
    def _edge(s: str, d: str, data: dict) -> dict:
        return {"src": s, "dst": d, "type": data["type"], "evidence": data.get("evidence"),
                "confidence": data.get("confidence", "verified")}

    def export_json(self) -> str:
        g = self.graph
        return json.dumps({
            "nodes": [{"id": n, **{k: v for k, v in d.items() if k != "props"}} for n, d in g.nodes(data=True)],
            "edges": [self._edge(s, d, data) for s, d, data in g.edges(data=True)],
        })
