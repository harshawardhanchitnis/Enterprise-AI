"""Production response planning and balanced, source-preserving evidence windows."""

from __future__ import annotations

import json
import re

from eai.answer.prompt import HISTORY_CHARS, HISTORY_MESSAGES, PASSAGE_CHARS, PromptTemplate
from eai.models import Passage
from eai.source_evidence import excerpt


def answer_limit(configured: int, discovery: dict) -> int:
    count = discovery.get('requested_count') or discovery.get('returned_assets') or 0
    # Longer requested inventories need room for each role and citation. Bounded even for a huge request.
    return max(configured, min(3600, 500 + min(count, 30) * 150)) if count else configured


def check_coverage(answer: str, discovery: dict) -> dict:
    requested = discovery.get('requested_count')
    assets = discovery.get('selected_assets', [])
    if requested is None and discovery.get('requested_all'):
        requested = discovery.get('available_assets')
    if requested is None:
        return {'status': 'not_applicable'}
    missing = []
    for asset in assets:
        name = asset['symbol']
        variants = [name, '.'.join(name.split('.')[-2:])]
        if not any(re.search(r'(?<![\w.])' + re.escape(v) + r'(?!\w|\.\w)', answer, re.I) for v in variants):
            missing.append(name)
    return {'status': 'partial' if missing or len(assets) < requested else 'complete', 'requested': requested,
            'available': discovery.get('available_assets'), 'selected': len(assets),
            'covered': len(assets) - len(missing), 'missing_assets': missing}


def build_assistant_messages(template: PromptTemplate, question: str, handles: dict[str, Passage],
                             history: list[dict] | None, context_window: int, output_tokens: int,
                             background: str, discovery: dict, visible: dict[str, str],
                             prepared: str | None = None) -> list[dict]:
    system = template.system()
    recent = [{'role': m['role'], 'content': m['content'][:HISTORY_CHARS]}
              for m in (history or [])[-HISTORY_MESSAGES:] if m.get('role') in {'user', 'assistant'} and m.get('content')]
    # Reserve the system prompt, retained history and requested output before allocating evidence.
    plan = {k: discovery[k] for k in ('intent', 'requested_count', 'available_assets', 'returned_assets',
                                     'selection_basis', 'selected_assets', 'ambiguous_names') if k in discovery}
    if 'selected_assets' in plan:
        plan['selected_assets'] = [{k: asset[k] for k in ('symbol', 'layer', 'kind', 'declared_only') if k in asset}
                                   for asset in plan['selected_assets']]
    instructions = ('Discovery plan (selection metadata, not evidence):\n' + json.dumps(plan, ensure_ascii=False) +
                    '\nUse the selected asset names as a coverage checklist. Explain only roles shown in the cited excerpts.')
    if prepared:
        instructions += ('\n\nPrepared facts (rendered in code from the excerpts above; keep their facts and citations, '
                         'then explain each item fully):\n' + prepared)
    overhead = len(system) + len(question) + len(background) + len(instructions) + sum(len(m['content']) for m in recent)
    headers = {h: f'[{h}] id: {p.id} | layer: {p.layer} | kind: {p.kind} | symbol: {p.symbol}' for h, p in handles.items()}
    budget = max(0, int((context_window - output_tokens - 500) * 3) - overhead - sum(map(len, headers.values())))
    # Each selected asset gets a window before any long definition can consume the remaining context.
    share = min(PASSAGE_CHARS, budget // max(1, len(handles)))
    lines = ['<evidence>']
    for handle, p in handles.items():
        if share < 100:
            break
        body = excerpt(p.text, question, max(50, share - 70)) if len(p.text) > share else p.text
        visible[handle] = body
        lines.extend([headers[handle], '<<<', body, '>>>'])
    lines.append('</evidence>')
    memory = f'<background>\nMemory is context, never citable evidence:\n{background}\n</background>\n\n' if background else ''
    user = f'{memory}{chr(10).join(lines)}\n\n{instructions}\n\nQuestion: {question}\n\n{template.reminder}'
    return [{'role': 'system', 'content': system}, *recent, {'role': 'user', 'content': user}]
