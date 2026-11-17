"""Conservative equality checks for named dimension values registered by a dataset."""

import json
import re
from dataclasses import dataclass

import sqlglot
from sqlglot import exp
from sqlglot.optimizer.scope import build_scope

from eai.config import FilterDimension
from eai.sandbox import SandboxDB, SandboxError


@dataclass(frozen=True)
class NamedFilter:
    dimension: FilterDimension
    key: int | str
    label: str

    def instruction(self) -> str:
        targets = ', '.join(self.dimension.bindings)
        return f'{json.dumps(self.label)} maps to {json.dumps(self.key)}. Filter on one of: {targets}.'


def resolve(db: SandboxDB, question: str, dimensions: list[FilterDimension]) -> list[NamedFilter]:
    found = []
    catalog = {o['name'].casefold(): {c['name'].casefold() for c in o['columns']} for o in db.objects()} if dimensions else {}
    for dimension in dimensions:
        bindings = [b.casefold().rsplit('.', 1) for b in dimension.bindings]
        if not bindings or any(len(b) != 2 or b[1] not in catalog.get(b[0], set()) for b in bindings):
            raise SandboxError('filter_config', f'Invalid named filter bindings for {dimension.table}.')
        matches = [NamedFilter(dimension, key, label) for key, label in db.filter_values(
            dimension.table, dimension.key, dimension.label) if isinstance(key, (str, int)) and isinstance(label, str)
            and label.strip() and re.search(rf'(?<!\w){re.escape(label)}(?!\w)', question, re.IGNORECASE)]
        if len(matches) > 1 or any(m.label.casefold() == prior.label.casefold() for m in matches for prior in found):
            raise SandboxError('ambiguous_filter', 'The question matches multiple lookup values for a named filter.')
        if any(re.search(rf'\b(?:without|except|excluding|not(?: in)?)\s+(?:the\s+)?{re.escape(m.label)}\b',
                         question, re.IGNORECASE) for m in matches):
            raise SandboxError('unsupported_filter', 'Named filter verification supports inclusion, not exclusion.')
        found.extend(matches)
    return found


def conjuncts(node):
    if isinstance(node, exp.Paren):
        return conjuncts(node.this)
    if isinstance(node, exp.And):
        return [*conjuncts(node.left), *conjuncts(node.right)]
    return [node] if node is not None else []


def verify(db: SandboxDB, checked: str, filters: list[NamedFilter]) -> None:
    if not filters:
        return
    tree = sqlglot.parse_one(checked, read='sqlite')
    scope = build_scope(tree)
    selected = scope.selected_sources if scope and isinstance(tree, exp.Select) else {}
    tables = {alias.casefold(): node.name.casefold() for alias, (_, node) in selected.items() if isinstance(node, exp.Table)}
    if len(set(tables.values())) != len(tables):
        raise SandboxError('missing_named_filter', 'Use one alias per table to verify the requested named filters.')
    catalog = {o['name'].casefold(): {c['name'].casefold() for c in o['columns']} for o in db.objects()}

    def field(expr):
        if not isinstance(expr, exp.Column):
            return None
        if expr.table:
            return f'{tables[expr.table.casefold()]}.{expr.name.casefold()}' if expr.table.casefold() in tables else None
        matches = [table for table in tables.values() if expr.name.casefold() in catalog.get(table, set())]
        if len(matches) == 1 and len(tables) == len(selected):
            return f'{matches[0]}.{expr.name.casefold()}'
        return None

    where = tree.args.get('where')
    clauses = conjuncts(where.this if where else None)
    equality = [(c.left, c.right) for c in clauses if isinstance(c, exp.EQ)]
    join_equality = [(c.left, c.right) for j in tree.args.get('joins', []) for c in conjuncts(j.args.get('on'))
                     if isinstance(c, exp.EQ)]
    fields = [(field(a), field(b)) for a, b in join_equality + equality]
    literals = [(field(a), b.to_py()) for left, right in equality for a, b in ((left, right), (right, left))
                if isinstance(b, exp.Literal)]
    for expected in filters:
        d = expected.dimension
        bindings = set(b.casefold() for b in d.bindings)
        key, label = f'{d.table}.{d.key}'.casefold(), f'{d.table}.{d.label}'.casefold()
        joined = any((a == key and b in bindings) or (b == key and a in bindings) for a, b in fields)
        relevant = [value for name, value in literals if name in bindings or (joined and name == key)]
        labels = [value for name, value in literals if joined and name == label]
        if ((relevant or labels) and all(v == expected.key for v in relevant)
                and all(v == expected.label for v in labels)):
            continue
        raise SandboxError('missing_named_filter',
                           f'The query must enforce the requested named filter. {expected.instruction()}')
