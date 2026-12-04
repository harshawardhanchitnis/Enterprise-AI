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


# ------------------------------------------------------------------ does the query's shape fit the question?
# A query can run, and every number in the answer can trace to its rows, while it still answers a different
# question: "how many pets does each owner have" cut to one owner by LIMIT 1, or "the total across all rows"
# computed under the WHERE that belongs to another part of the question. These checks look only at the
# question's wording and the query's top level; when one fails, the model gets a repair round.
_NUMBER = r"(?:\d+|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty)"
_SUPERLATIVE = r"(?:most|highest|largest|biggest|greatest|lowest|smallest|fewest|least|best|worst|top)"
_EACH = re.compile(r"\b(?:each|every|per)\b|\bfor all\b|\bbroken down\b|\bbreakdown\b", re.I)
_STATED_N = re.compile(rf"\b(?:top|first|last|bottom)\s+{_NUMBER}\b|\b{_NUMBER}\s+(?:\w+\s+){{0,3}}?(?:the\s+)?{_SUPERLATIVE}\b",
                       re.I)
_WHOLE_TABLE = re.compile(r"\b(?:across|over|for|in|of)\s+(?:all|every)\s+(?:the\s+)?(?:rows?|records?|lines?)\b"
                          r"|\b(?:whole|entire)\s+(?:table|dataset|data set)\b|\ball\s+(?:the\s+)?rows\b", re.I)
_ASKS_SUPERLATIVE = re.compile(rf"\b{_SUPERLATIVE}\b|\bmaximum\b|\bminimum\b", re.I)


def _limit(select: exp.Expression) -> int | None:
    limit = select.args.get("limit")
    value = limit.expression if limit is not None else None
    return int(value.this) if isinstance(value, exp.Literal) and str(value.this).isdigit() else None


def shape_problem(tree: exp.Expression, question: str) -> str | None:
    """Why the query cannot be the answer to this question, or None. Looks only at the outermost SELECT."""
    if not question or not isinstance(tree, exp.Select):
        return None
    n = _limit(tree)
    if n is not None and _EACH.search(question) and not _STATED_N.search(question):
        return (f"The question asks about each item, but LIMIT {n} keeps only {n} row{'s' if n != 1 else ''}. "
                "Return one row per item; if the question also asks which is highest, order the rows instead "
                "of cutting them.")
    where = tree.args.get("where")
    aggregates = [s for s in tree.selects if s.find(exp.AggFunc)]
    if where is not None and len(aggregates) >= 2 and _WHOLE_TABLE.search(question):
        return ("The question asks for a total across all rows as well as a filtered figure, but this WHERE "
                "clause filters every column. Leave the overall total unfiltered and compute the filtered figure "
                "with a condition inside its aggregate, for example SUM(CASE WHEN ... THEN 1 ELSE 0 END).")
    return None


def tie_probe(sql: str, question: str) -> tuple[str, int] | None:
    """For a superlative question answered with ORDER BY ... LIMIT 1: the same query with LIMIT 2, and the index
    of the ordering column in its result. Two equal values there mean LIMIT 1 hid a tie. None when it does not
    apply or the ordering column is not in the result."""
    if not _ASKS_SUPERLATIVE.search(question or "") or _STATED_N.search(question or ""):
        return None
    try:
        tree = sqlglot.parse_one(sql, read="sqlite")
    except sqlglot.errors.SqlglotError:
        return None
    order = tree.args.get("order") if isinstance(tree, exp.Select) else None
    if order is None or _limit(tree) != 1 or not order.expressions:
        return None
    key = order.expressions[0].this
    index = None
    if isinstance(key, exp.Literal) and str(key.this).isdigit():
        index = int(key.this) - 1
    else:
        wanted = key.sql(dialect="sqlite").lower()
        for i, sel in enumerate(tree.selects):
            inner = sel.this if isinstance(sel, exp.Alias) else sel
            if wanted in (sel.alias_or_name.lower(), inner.sql(dialect="sqlite").lower()):
                index = i
                break
    if index is None or not 0 <= index < len(tree.selects):
        return None
    return tree.limit(2).sql(dialect="sqlite"), index


def tie_problem(rows: list[list], index: int) -> str | None:
    if len(rows) >= 2 and rows[0][index] is not None and rows[0][index] == rows[1][index]:
        return (f"Several rows tie for the top value ({rows[0][index]}), and LIMIT 1 keeps only one of them. "
                "Return every row with that value, for example WHERE the value equals a subquery's MAX, "
                "or order the rows without cutting them.")
    return None


def validate(db: SandboxDB, sql: str, question: str = "", joins=()) -> str:
    """Return checked SQLite SQL; reject domain substitution and unknown warehouse key joins.

    CTEs/subqueries are inspected in their own scopes. A warehouse join through a derived table is
    rejected if its base-key lineage is not directly resolvable; users can rewrite with declared keys.
    """
    checked = db.check(sql)
    tree = sqlglot.parse_one(checked, read="sqlite")
    problem = shape_problem(tree, question)
    if problem:
        raise SandboxError("wrong_shape", problem)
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
