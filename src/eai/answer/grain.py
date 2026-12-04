"""Answer a declared row-grain question with its matching schema evidence."""

from __future__ import annotations

import re

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from eai.models import Passage

_REPEAT = re.compile(r'\bcan (?:a|one|the same) ([a-z_][\w ]{0,30}?) (?:appear|occur|repeat)\b', re.I)


def _same_system(left: Passage, right: Passage, systems: dict[str, str] | None) -> bool:
    return not systems or systems.get(left.source, left.source) == systems.get(right.source, right.source)


def render_grain(question: str, handles: dict[str, Passage], systems: dict[str, str] | None = None) -> str | None:
    if not re.search(r'\b(?:row grain|grain of)\b', question, re.I):
        return None
    dictionaries = [(h, p) for h, p in handles.items() if p.kind == 'asset_dictionary'
                    and re.search(r'(?<![\w.])' + re.escape(p.symbol) + r'(?!\w|\.\w)', question, re.I)]
    if len(dictionaries) != 1:
        return None
    handle, dictionary = dictionaries[0]
    grain = re.search(r'^Row grain:\s*(.{1,350})$', dictionary.text, re.M)
    if grain is None or not (description := grain[1].strip().rstrip('.')):
        return None
    answer = f'`{dictionary.symbol}` has the documented grain **{description[0].lower() + description[1:]}** [{handle}].'
    repeat = _REPEAT.search(question)
    if not repeat:
        return answer if question.count('?') <= 1 else None

    parent = repeat[1].casefold().replace(' ', '_')
    column = parent if parent.endswith('_id') else parent + '_id'
    definitions = [(h, p) for h, p in handles.items() if p.kind == 'table' and p.layer == 'data'
                   and _same_system(p, dictionary, systems) and (
        p.symbol.casefold() == dictionary.symbol.casefold() or p.symbol.casefold().endswith('.' + dictionary.symbol.casefold()))]
    if len(definitions) != 1:
        return None
    ddl_handle, table = definitions[0]
    source = table.text.split('\n\n', 1)[-1].strip()
    schema = None
    for dialect in ('tsql', 'postgres', 'sqlite'):
        try:
            statement = sqlglot.parse_one(source, read=dialect)
        except SqlglotError:
            continue
        if isinstance(statement, exp.Create) and isinstance(statement.this, exp.Schema):
            schema = statement.this
            break
    if schema is None:
        return None
    columns = {c.name.casefold(): c for c in schema.expressions if isinstance(c, exp.ColumnDef)}
    if column not in columns:
        return None
    primary = [c.name for c in columns.values() if any(c.find_all(exp.PrimaryKeyColumnConstraint))]
    for constraint in schema.find_all(exp.PrimaryKey):
        primary.extend(c.name for c in constraint.expressions)
    # Consult the table's UNIQUE constraints too. If any are complicated, use the regular answer pipeline.
    def is_unique(constraint) -> bool:
        owner = constraint.find_ancestor(exp.ColumnDef)
        if owner is not None:
            return owner.name.casefold() == column
        fields = constraint.this.expressions if isinstance(constraint.this, exp.Schema) else constraint.expressions
        return len(fields) == 1 and fields[0].name.casefold() == column

    if not primary or len(primary) != 1 or primary[0].casefold() == column or any(
            is_unique(c) for c in schema.find_all(exp.UniqueColumnConstraint)):
        return None
    return (f'{answer}\n\nYes. The table definition uses `{primary[0]}` as its primary key and does not declare '
            f'`{columns[column].name}` unique. Multiple rows can share the same `{columns[column].name}` when '
            f'they have different `{primary[0]}` values [{ddl_handle}].')


def render_foreign_keys(question: str, handles: dict[str, Passage], systems: dict[str, str] | None = None) -> str | None:
    if not re.search(r'\bforeign keys?\b', question, re.I) or re.search(r'\b(?:change|impact|drop|rename|delete|add)\b', question, re.I):
        return None

    def explicitly_named(p: Passage) -> bool:
        names = (p.symbol, '.'.join(p.symbol.split('.')[-2:]))
        return any(re.search(r'(?<![\w.])' + re.escape(name) + r'(?!\w|\.\w)', question, re.I) for name in names)

    tables = [(h, p) for h, p in handles.items() if p.kind == 'table' and p.layer == 'data' and explicitly_named(p)]
    if len(tables) != 1:
        return None
    handle, table = tables[0]
    keys = re.search(r'^Foreign keys: (.+)$', table.text, re.M)
    if keys is None:
        return None
    name = '.'.join(table.symbol.split('.')[-2:])
    rows = []
    for key in keys[1].split('; '):
        local, sep, target = key.partition(' -> ')
        if not sep or not local or not target:
            return None
        rows.append(f'- `{local}` references `{target}` [{handle}].')
    intro = f'The definition of `{name}` declares these foreign keys [{handle}].'
    matches = [(h, p) for h, p in handles.items() if p.kind == 'asset_dictionary' and _same_system(p, table, systems) and (
        table.symbol.casefold() == p.symbol.casefold() or table.symbol.casefold().endswith('.' + p.symbol.casefold()))]
    if len(matches) == 1:
        doc_handle, dictionary = matches[0]
        role = re.search(r'^(?:Description|Row grain):\s*(.{1,350})$', dictionary.text, re.M)
        if role and (value := role[1].strip().rstrip('.')):
            intro = f'`{name}` is documented as {value[0].lower() + value[1:]} [{doc_handle}].\n\n' + intro
    return intro + '\n\n' + '\n'.join(rows)
