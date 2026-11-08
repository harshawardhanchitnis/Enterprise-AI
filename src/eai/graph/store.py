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

    def impact(self, nid: str, max_depth: int = 8) -> list[dict]:
        """Everything that depends on nid, directly or transitively (reverse traversal plus lineage)."""
        return self._walk(nid, max_depth, reverse=True)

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

    def _walk(self, start: str, max_depth: int, reverse: bool) -> list[dict]:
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
        heap: list = [(0, 0, next(seq), start, [], (True, False, True, True))]

        def push(n_possible: int, depth: int, nxt: str, path: list[dict], state: tuple) -> None:
            heapq.heappush(heap, (n_possible, depth, next(seq), nxt, path, state))

        expanded: set[tuple[str, tuple]] = set()
        while heap:
            n_possible, depth, _, cur, path, state = heapq.heappop(heap)
            whole, data_only, flows, expand = state
            # A node is reported once, through its best path, but walked on from once per way it is
            # affected: reached first through a foreign key (a dead end), it may later be reached by
            # data lineage, and its readers must not be lost.
            if (cur, state) in expanded:
                continue
            expanded.add((cur, state))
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
                    if (child, (False, data_only, True, True)) not in expanded:
                        step = {**self._edge(cur, child, data), "confidence": "possible"}
                        push(n_possible + 1, depth, child, [*path, step], (False, data_only, True, True))
            if depth >= max_depth:
                continue
            cur_whole = self._is_whole_container(cur)
            cur_function = g.nodes[cur].get("kind") == "function"
            steps: list[tuple[str, str, dict, str, tuple]] = []
            if reverse:
                for s, d, data in g.in_edges(cur, data=True):
                    t = data["type"]
                    if t in STRUCTURAL_EDGES:
                        continue
                    takes_data = t in self._DATA_EDGES or (t == "calls" and cur_function)
                    if data_only and not takes_data:
                        continue
                    steps.append((s, d, data, s, (whole and cur_whole, data_only, takes_data, t != "references")))
                if cur == start and g.nodes[cur].get("kind") == "column":
                    steps.extend(self._table_level_dependents(cur))
                if flows:
                    for s, d, data in g.out_edges(cur, data=True):
                        if data["type"] in FLOW_EDGES:
                            steps.append((s, d, data, d, (True, True, False, True)))
            else:
                for s, d, data in g.out_edges(cur, data=True):
                    t = data["type"]
                    if t not in STRUCTURAL_EDGES and (flows or t not in FLOW_EDGES):
                        steps.append((s, d, data, d, (False, False, True, True)))
                for s, d, data in g.in_edges(cur, data=True):  # whoever writes cur is upstream of it
                    if data["type"] in FLOW_EDGES:
                        steps.append((s, d, data, s, (False, False, False, True)))
            for s, d, data, nxt, nxt_state in steps:
                if (nxt, nxt_state) in expanded or nxt == start:
                    continue
                step = self._edge(s, d, data)
                push(n_possible + (step["confidence"] == "possible"), depth + 1, nxt, [*path, step], nxt_state)
        return out

    def _table_level_dependents(self, column: str) -> list[tuple[str, str, dict, str, tuple]]:
        """Dependents of a column's table that the graph only links at table level.

        Stored procedures and SSIS steps are read by a token scan that sees tables, not columns, so
        they never link to a column. Without this, asking about one column would silently leave
        them out. Anything that links to some column of the table (a view's column lineage, an
        entity's fields, a foreign key) is known not to use this one, unless it links to it directly.
        Steps added here are ``possible``.
        """
        g = self.graph
        out = []
        for parent, _, pdata in g.in_edges(column, data=True):
            if pdata["type"] != "contains" or not self._is_whole_container(parent):
                continue
            columns = {c for _, c, d in g.out_edges(parent, data=True) if d["type"] == "contains"}
            for s, d, data in g.in_edges(parent, data=True):
                t = data["type"]
                if t in STRUCTURAL_EDGES or self._links_any(s, columns):
                    continue
                step = {**data, "confidence": "possible"}
                out.append((s, d, step, s, (False, False, t in self._DATA_EDGES, t != "references")))
        return out

    def _links_any(self, node: str, targets: set[str]) -> bool:
        """Does node, or a part it contains (an entity's field, a view's or BI table's column), link to targets?"""
        g = self.graph
        owners = [node, *(c for _, c, d in g.out_edges(node, data=True) if d["type"] == "contains")]
        return any(d in targets for o in owners for _, d, data in g.out_edges(o, data=True)
                   if data["type"] not in STRUCTURAL_EDGES)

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
