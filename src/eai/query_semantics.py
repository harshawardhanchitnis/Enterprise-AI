"""Source-qualified schema linking and conservative checks on generated warehouse SQL.

These checks validate dataset identity and declared join keys, not arbitrary business meaning.
They run before a query can become evidence. User/SQL identifiers are never executed as code here.
"""

from __future__ import annotations

import re

import sqlglot
from sqlglot import exp
from sqlglot.optimizer.scope import traverse_scope

from eai.sandbox import SandboxDB, SandboxError


def warehouse_tables(db: SandboxDB) -> set[str]:
    return {v.lower() for v in db.qualified.values()}


def domain(db: SandboxDB, question: str) -> str | None:
    if not db.qualified:
        return None
    # Exclusions such as "warehouse sale lines, not transactional invoices" do not request both domains.
    positive = re.split(r"\b(?:not(?!\s+only\b)|rather than|instead of)\b", question, maxsplit=1, flags=re.I)[0]
    warehouse = bool(re.search(r"\b(warehouse|dimensional|dimension|fact\s+table)\b|\bfact[._]", positive, re.I))
    transactional = bool(re.search(r"\b(oltp|transactional)\b", positive, re.I))
    return "warehouse" if warehouse and not transactional else "transactional" if transactional and not warehouse else None


def logical_names(db: SandboxDB) -> dict[str, str]:
    return {physical.lower(): logical for logical, physical in db.qualified.items()}


def qualify_table(db: SandboxDB, name: str) -> str:
    return db.sandbox_name(name).lower()


def declared_joins(graph, db: SandboxDB, sources: set[str] | None = None) -> list[tuple[str, str, str, str]]:
    if graph is None:
        return []
    names = {o["name"].lower(): o["name"] for o in db.objects()}
    result = []
    for source, target, edge in graph.graph.edges(data=True):
        if edge.get("type") != "references":
            continue
        a, b = graph.graph.nodes[source], graph.graph.nodes[target]
        if a.get("layer") != "data" or b.get("layer") != "data" or a.get("kind") != "column" or b.get("kind") != "column":
            continue
        if sources and (a.get("source") not in sources or b.get("source") not in sources):
            continue
        ap, bp = a.get("name", "").rsplit(".", 1), b.get("name", "").rsplit(".", 1)
        if len(ap) != 2 or len(bp) != 2:
            continue
        at, bt = qualify_table(db, ap[0]), qualify_table(db, bp[0])
        if at in names and bt in names:
            item = (names[at], ap[1], names[bt], bp[1])
            if item not in result:
                result.append(item)
    return result


def _connected(scope, base: dict[str, str], keys: set) -> set[str]:
    """The aliases of a scope that its equality predicates join to the first one through declared keys."""
    connected = set()
    for eq in scope.expression.find_all(exp.EQ):
        if eq.find_ancestor(exp.Select) is not scope.expression:
            continue
        left, right = eq.this, eq.expression
        if not isinstance(left, exp.Column) or not isinstance(right, exp.Column):
            continue
        a, b = base.get(left.table.lower()), base.get(right.table.lower())
        if not a or not b or left.table.lower() == right.table.lower():
            continue
        if frozenset(((a, left.name.lower()), (b, right.name.lower()))) in keys:
            connected.add(frozenset((left.table.lower(), right.table.lower())))
    reached = {next(iter(base))} if base else set()
    while True:
        more = reached | {a for edge in connected if edge & reached for a in edge}
        if more == reached:
            return reached
        reached = more


def _declared_joins_only(db: SandboxDB, tree, checked: str, joins) -> str:
    """Tables of a transactional database join only on keys the database declares: a join on anything else
    (or none, a cross join) multiplies rows into facts the data does not hold, such as a vet for every visit."""
    keys = {frozenset(((a.lower(), ca.lower()), (b.lower(), cb.lower()))) for a, ca, b, cb in joins}
    if not keys:
        return checked  # nothing declared for this database: nothing to hold the query to
    views = {o["name"].lower() for o in db.objects() if o.get("kind") == "view"}
    for scope in traverse_scope(tree):
        base = {alias.lower(): table.name.lower() for alias, table in scope.sources.items() if isinstance(table, exp.Table)}
        if len(base) < 2 or len(base) != len(scope.sources):
            continue  # one table, or a derived table whose key lineage is not checked here
        if any(j.args.get("using") for j in scope.expression.args.get("joins") or []):
            continue
        if set(base.values()) & views:
            continue  # a view carries no declared keys of its own: not judged
        reached = _connected(scope, base, keys)
        if len(reached) != len(base):
            used = set(base.values())
            allowed = "; ".join(f"{a}.{ca} = {b}.{cb}" for a, ca, b, cb in joins if a.lower() in used and b.lower() in used)
            raise SandboxError("unapproved_join", "These tables must join on the keys the database declares; "
                               + (f"declared keys between them: {allowed}." if allowed else
                                  "no declared key relates them, so the database does not link these records.")
                               + " If no declared key gives what the question asks for, the data does not hold it.")
    return checked


def validate(db: SandboxDB, sql: str, question: str = "", joins=()) -> str:
    """Return checked SQLite SQL; reject domain substitution and unknown warehouse key joins.

    CTEs/subqueries are inspected in their own scopes. A warehouse join through a derived table is
    rejected if its base-key lineage is not directly resolvable; users can rewrite with declared keys.
    """
    checked = db.check(sql)
    tree = sqlglot.parse_one(checked, read="sqlite")
    # A descriptive field name establishes this distinction without guessing a currency or
    # interpreting opaque names such as "gross". Subtracting the tax explicitly is allowed.
    excluding = bool(re.search(r"\b(excluding|before|without|pre[- ]?)\s*tax\b", question, re.I))
    including = bool(re.search(r"\b(including|after|with)\s+tax\b", question, re.I))
    if excluding and not including:
        for agg in tree.find_all(exp.Sum, exp.Avg):
            names = {c.name.lower().replace('_', ' ') for c in agg.find_all(exp.Column)}
            if 'total including tax' in names and 'total excluding tax' not in names and not (
                    'tax amount' in names and any(agg.find_all(exp.Sub))):
                raise SandboxError('wrong_metric', 'Sales excluding tax cannot be SUM(Total Including Tax). '
                                   'Use Total Excluding Tax, or subtract the tax amount explicitly.')
    ware = warehouse_tables(db)
    if not ware:
        return _declared_joins_only(db, tree, checked, joins)
    requested = domain(db, question)
    actual = {t.name.lower() for scope in traverse_scope(tree) for t in scope.tables
              if isinstance(scope.sources.get(t.alias_or_name), exp.Table)}
    wrong = actual - ware if requested == "warehouse" else actual & ware if requested == "transactional" else set()
    if wrong:
        raise SandboxError("wrong_dataset", f"The question requests {requested} data, but the query uses {sorted(wrong)}. "
                           f"Warehouse tables: {sorted(ware)}. Transactional IDs and row counts are different.")
    keys = {frozenset(((a.lower(), ca.lower()), (b.lower(), cb.lower()))) for a, ca, b, cb in joins}
    for scope in traverse_scope(tree):
        base = {alias.lower(): table.name.lower() for alias, table in scope.sources.items() if isinstance(table, exp.Table)}
        used = set(base.values())
        if not used & ware or not scope.expression.args.get("joins"):
            continue
        if used - ware:
            raise SandboxError("unapproved_join", "A query joins warehouse surrogate keys to transactional tables. "
                               "Use the matching warehouse dimension and its declared key.")
        if len(base) != len(scope.sources):
            raise SandboxError("unapproved_join", "Warehouse join-key lineage through a derived table is unresolved. "
                               "Join base tables on their declared keys before aggregating.")
        connected = set()
        for eq in scope.expression.find_all(exp.EQ):
            if eq.find_ancestor(exp.Select) is not scope.expression:
                continue
            left, right = eq.this, eq.expression
            if not isinstance(left, exp.Column) or not isinstance(right, exp.Column):
                continue
            a, b = base.get(left.table.lower()), base.get(right.table.lower())
            if not a or not b or left.table.lower() == right.table.lower():
                continue
            key = frozenset(((a, left.name.lower()), (b, right.name.lower())))
            if key in keys:
                connected.add(frozenset((left.table.lower(), right.table.lower())))
        # Every alias must connect to the others through actual declared key predicates.
        reached = {next(iter(base))} if base else set()
        while True:
            more = reached | {a for edge in connected if edge & reached for a in edge}
            if more == reached:
                break
            reached = more
        if len(reached) != len(base):
            allowed = "; ".join(f"{a}.{ca} = {b}.{cb}" for a, ca, b, cb in joins if a.lower() in ware and b.lower() in ware)
            raise SandboxError("unapproved_join", "Warehouse tables must join using declared keys. "
                               + (f"Approved keys: {allowed}" if allowed else "No declared key was available; do not guess one."))
    return checked
