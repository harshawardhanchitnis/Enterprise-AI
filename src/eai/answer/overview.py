"""Use an indexed estate guide directly for a general overview when it has a layer summary."""

from __future__ import annotations

import re

from eai.models import Passage

_LAYER_HEADING = re.compile(r'\b(?:how the layers fit together|(?:data|architecture|dataset) layers|layer overview)\b', re.I)
_EXAMPLES_HEADING = re.compile(r'\b(?:examples to trace|(?:example|sample) data flows?|lineage examples)\b', re.I)
_SERVER_FREE = re.compile(r'\b(?:(?:needs?|requires?) no (?:SQL )?(?:server|database)|'
                          r'(?:does not|doesn.t) require (?:a )?(?:running )?(?:SQL )?(?:server|database))\b', re.I)


def is_bi_storage_question(question: str) -> bool:
    return bool(re.search(r'\b(?:Power\s*BI|PBIP|PBIX|TMDL)\b', question, re.I) and
                re.search(r'\b(?:refresh|embedded|imported)\b', question, re.I) and
                re.search(r'\b(?:server|stored|where|rows|snapshot|connection)\b', question, re.I))


def storage_guide(passage: Passage) -> bool:
    return (passage.kind == 'section' and passage.language == 'markdown' and
            bool(_SERVER_FREE.search(passage.text) and 'embedded' in passage.text.casefold() and
                 re.search(r'\bPower Query partitions?\b', passage.text, re.I)))


def render_bi_storage(question: str, handles: dict[str, Passage], scope: dict) -> str | None:
    if not is_bi_storage_question(question) or len(scope.get('systems') or []) != 1:
        return None
    if re.search(r'\b(?:how (?:do|can) (?:I|we)|configure|connect to|set up|latest|successful)\b', question, re.I):
        return None
    guides = {h: p for h, p in handles.items() if storage_guide(p)}
    if len(guides) != 1:
        return None
    handle, guide = next(iter(guides.items()))
    clauses = re.split(r'(?<=\.)\s+', guide.text.split('\n\n', 1)[-1])
    lines = [s.strip() for s in clauses if (('embedded' in s.casefold() and _SERVER_FREE.search(s)) or
                                             re.search(r'\bPower Query partitions?\b', s, re.I))]
    if len(lines) < 2 or any(len(s) > 460 for s in lines):
        return None
    return ('The guide describes an embedded snapshot in the supplied Power BI project.\n\n' +
            '\n\n'.join(f'{s.rstrip(".")} [{handle}].' for s in lines))


def render_documented_overview(question: str, discovery: dict, handles: dict[str, Passage], scope: dict) -> str | None:
    if discovery.get('intent') != 'overview' or len(scope.get('systems') or []) != 1:
        return None
    # Answer only general overview requests with this view. Named objects and specific questions use retrieval and review.
    if discovery.get('matched_candidates') or re.search(r'\b(?:count|how many|compare|date of|what is|which)\b', question, re.I):
        return None
    docs = {h: p for h, p in handles.items() if p.language == 'markdown' and p.kind == 'section'}
    layer = next(((h, p) for h, p in docs.items() if _LAYER_HEADING.search(p.symbol)), None)
    if not layer:
        return None
    layer_handle, guide = layer

    def same_file(p: Passage) -> bool:
        return (p.source, p.path) == (guide.source, guide.path)

    def body(p: Passage) -> str:
        return '\n'.join(line for line in p.text.split('\n\n', 1)[-1].splitlines()
                         if not line.lstrip().startswith('#')).strip()

    # Use source text as written so date qualifiers and distinctions between layers remain intact.
    sections = []
    intro = next(((h, p) for h, p in docs.items() if same_file(p) and p.start_line == 1), None)
    if intro and 0 < len(value := body(intro[1])) <= 700:
        sections.append(f'{value} [{intro[0]}]')
    summary = body(guide)
    if not summary or len(summary) > 2400:
        return None
    sections.append(f'### Dataset layers [{layer_handle}]\n\n{summary}')
    example = next(((h, p) for h, p in docs.items() if same_file(p) and _EXAMPLES_HEADING.search(p.symbol)), None)
    if example and 0 < len(value := body(example[1])) <= 2300:
        sections.append(f'### How records reach reports [{example[0]}]\n\n{value}')
    return '\n\n'.join(sections)
