"""Use the exact recorded fields for aggregate questions about a full snapshot."""

from __future__ import annotations

import re
from decimal import Decimal

from eai.models import Passage

_FIELD = re.compile(r'^([a-z][a-z0-9_]*):\s*"?(-?\d+(?:\.\d+)?)"?$', re.M)


def render_snapshot_totals(question: str, handles: dict[str, Passage], scope: dict) -> str | None:
    if len(scope.get('systems') or []) != 1 or not re.search(r'\b(?:full|entire|overall)\b.*\bsnapshot\b', question, re.I):
        return None
    if re.search(r'\b(?:where|except|excluding|formula|derived|why|compare|by region|by month|only)\b|\b20\d\d\b', question, re.I):
        return None
    words = set(re.findall(r'[a-z0-9]+', question.casefold()))
    found: dict[str, tuple[Decimal, str]] = {}
    for handle, passage in handles.items():
        if passage.kind != 'validation_snapshot' or not passage.symbol.endswith(' > reference_totals'):
            continue
        for key, value in _FIELD.findall(passage.text):
            terms = set(key.removesuffix('_usd').split('_'))
            if not terms <= words:
                continue
            number = Decimal(value)
            if key in found and number != found[key][0]:
                return None
            found.setdefault(key, (number, handle))
    if not found:
        return None
    if re.search(r'\band\b', question, re.I) and len(found) < 2:
        return None
    lines = ['Recorded totals for the full snapshot', '']
    for key, (value, handle) in found.items():
        label = key.removesuffix('_usd').replace('_', ' ').capitalize()
        shown = f'${value:,.2f} USD' if key.endswith('_usd') else f'{value:,f}'
        lines.append(f'- **{label}** is {shown} [{handle}].')
    return '\n'.join(lines)
