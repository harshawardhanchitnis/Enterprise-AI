"""Scope-respecting named-asset searches and coverage for broad questions.

This composes the fixed hybrid baseline with metadata and existing graph evidence. A ranking of
"main" assets is a structural recommendation, never an assertion of official business importance.
"""

from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass

from eai.guides import GUIDE_SUFFIX
from eai.models import Passage
from eai.retrieval.hybrid import Hit, SearchResult

MAX_ASSETS = 40
MAX_PASSAGES = 64
_WORDS = {name: n for n, name in enumerate(("zero", "one", "two", "three", "four", "five", "six", "seven", "eight",
          "nine", "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen",
          "nineteen", "twenty"))}
_COUNT = re.compile(r"\b(\d{1,3}|" + "|".join(_WORDS) + r")\s+(?:(?:most|main|key|important|principal|primary|core|sql|server|database|semantic|model|warehouse|source|staging|transactional|fact|dimension|business|analytical)\s+){0,4}"
                    r"(tables?|views?|reports?|workspaces?|models?|measures?|procedures?)\b", re.I)
_LIST = re.compile(r"\b(?:list|enumerate|main|key|important|principal|primary|core|top|all|every)\b", re.I)
_RELATION = re.compile(r"\b(?:uses?|used by|feeds?|depends?|consumes?|reads?|writes?|upstream|downstream|sources? for|"
                       r"foreign keys?|points? to|references?|referenced by)\b", re.I)
_REVERSE = re.compile(r"\b(?:which|what|list|show)\b.*\breports?\b.*\b(?:uses?|consumes?|reads?|depend)|"
                      r"\b(?:affected|downstream|used by|feeds?|impact)\b", re.I)
# "We plan to rename X: what would stop working?", "If we delete the Y table, what breaks?": a change-impact
# question. Its evidence is what uses the named object, so discovery follows the graph downstream from it.
_CHANGE = re.compile(r"\b(?:renam\w*|delet\w*|drop(?:s|ped|ping)?|remov\w*|retir\w*|deprecat\w*)\b.*"
                     r"\b(?:break\w*|stop\w*|fail\w*|affect\w*|impact\w*|depend\w*|uses?)\b|"
                     r"\bwhat (?:would |will )?(?:break|stop working|fail)\b", re.I | re.S)
_OVERVIEW = re.compile(r"\b(?:overview|summari[sz]e|explain|describe|understand)\b.*\b(?:dataset|estate|system|database|project)\b", re.I)
# A question about a whole dataset rather than one object: the catalog gives the map.
_DATASET = re.compile(r"\b(?:dataset|database|schema|warehouse|data model|estate|tables|this data|the data|"
                      r"power\s*bi|presentation|dashboard|pipeline|architecture)\b", re.I)
PROFILE_KIND, CATALOG_KIND = "table_profile", "data_catalog"
# A source named "<system>-guide" is a curated onboarding guide: conventions, traps and definitions.
GUIDE_SECTIONS = 3
# Questions about conventions, definitions and traps, which a curated guide answers before any single object does.
_CONVENTION = re.compile(
    r"\b(?:conventions?|naming|prefix(?:es)?|onboard\w*|new (?:analyst|joiner|starter|hire|to)|first day|"
    r"where (?:do|should|can) (?:i|we) (?:start|begin)|get(?:ting)? started|start here|"
    r"which (?:table|view|object|source)s? (?:should|do|to|can) (?:i|we)?|traps?|gotchas?|pitfalls?|mistakes?|"
    r"common errors?|best practices?|cents|dollars|currency|units? of|defined|definitions?|difference between|"
    r"(?:doesn'?t|does not|don'?t|do not) match|wrong (?:number|total|figure)|who (?:owns|to ask|do i ask)|"
    r"owners?|stewards?|unverified|what is verified|grain)\b", re.I)
_KINDS = {"table": {"table"}, "view": {"view", "materialized_view"}, "report": {"report", "workspace_report"},
          "workspace": {"workspace"}, "model": {"model", "shared_model"}, "measure": {"measure"},
          "procedure": {"procedure"}}


@dataclass(frozen=True)
class EvidenceRequest:
    intent: str = "focused"
    asset: str | None = None
    count: int | None = None
    semantic: bool = False
    all_assets: bool = False


def analyze_question(query: str) -> EvidenceRequest:
    """Requested counts constrain asset coverage, not the number of unrelated text chunks."""
    count = _COUNT.search(query)
    noun = re.search(r"\b(tables?|views?|reports?|workspaces?|models?|measures?|procedures?)\b", query, re.I)
    asset = count[2].lower().removesuffix("s") if count else noun[1].lower().removesuffix("s") if noun else None
    # A count can describe the whole inventory or just the targets of a relationship.
    # Explanatory suffixes such as "and explain their uses" do not constrain the list.
    relationship_query = re.split(r'\band\s+(?:explain|describe)\b', query, maxsplit=1, flags=re.I)[0]
    relationship = _RELATION.search(relationship_query)
    if asset and (count or _LIST.search(query)) and not relationship:
        requested = (_WORDS[count[1].lower()] if count[1].lower() in _WORDS else int(count[1])) if count else None
        return EvidenceRequest("inventory", asset, requested,
                               bool(re.search(r"\b(?:semantic|power\s*bi|model)\s+tables?\b", query, re.I)),
                               requested is None and bool(re.search(r"\b(?:all|every)\b", query, re.I)))
    return EvidenceRequest("overview" if _OVERVIEW.search(query) else "focused")


def _normal(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[\[\]`\"']", "", text)).casefold().strip()


def _aliases(passage: Passage) -> set[str]:
    symbol = _normal(passage.symbol)
    aliases = {symbol}
    if "/" in symbol:
        aliases.add(symbol.rsplit("/", 1)[-1])
    if ">" in symbol:
        aliases.add(symbol.split(">", 1)[0].strip())
    if passage.kind in {"measure", "metric_dictionary"}:
        measure = re.search(r"\[([^]]+)\]$", passage.symbol)
        if measure:
            aliases.add(_normal(measure[1]))
    if passage.layer in {"data", "code"} or passage.kind == 'asset_dictionary':
        parts = symbol.split(".")
        aliases.update(".".join(parts[-n:]) for n in (1, 2) if len(parts) >= n)
    return {a for a in aliases if len(a) >= 3 and a not in {"table", "view", "model", "report", "data", "all"}}


def _mentioned(query: str, passage: Passage) -> bool:
    # A short suffix must not match the tail of an explicitly qualified different name.
    return any(re.search(rf"(?<![\w.]){re.escape(alias)}(?!\w)", query) for alias in _aliases(passage))


def _eligible(p: Passage, request: EvidenceRequest) -> bool:
    if not request.asset or p.kind not in _KINDS[request.asset]:
        return False
    if request.asset in {"table", "view", "procedure"}:
        return p.layer == ("bi" if request.semantic and request.asset == "table" else "data")
    return p.layer == "bi"


def _identity(p: Passage, graph=None) -> tuple:
    if graph is not None and p.node_id and p.node_id in graph.graph and graph.graph.nodes[p.node_id].get('source') == p.source:
        return ('graph', p.node_id)
    return p.source, p.layer, _normal(p.symbol)


def _declared_kind(p: Passage) -> str | None:
    if p.kind != 'asset_dictionary':
        return None
    match = re.match(r'Declared SQL (table|view)\b', p.text, re.I)
    return match[1].lower() if match else None


def _logical_match(definition: Passage, dictionary: Passage) -> bool:
    full, logical = _normal(definition.symbol), _normal(dictionary.symbol)
    return full == logical or full.endswith('.' + logical)


def _dictionary_for(passage: Passage, dictionaries: list[Passage], definitions: list[Passage]) -> Passage | None:
    # Never silently join a dictionary to an overloaded name across databases or sources.
    matches = [d for d in dictionaries if _logical_match(passage, d)
               and len({_identity(p) for p in definitions if _logical_match(p, d)}) == 1]
    return min(matches, key=lambda p: p.id) if matches else None


def _metric_dictionary_for(passage: Passage, dictionaries: list[Passage], definitions: list[Passage]) -> Passage | None:
    def names_match(definition, dictionary):
        full, logical = _normal(definition.symbol), _normal(dictionary.symbol)
        return full == logical or full.endswith('/' + logical)

    matches = [d for d in dictionaries if names_match(passage, d)
               and len({_identity(p) for p in definitions if names_match(p, d)}) == 1]
    return min(matches, key=lambda p: p.id) if matches else None


def is_guide(p: Passage) -> bool:
    return p.kind == "section" and p.source.endswith(GUIDE_SUFFIX)


def is_convention_question(query: str) -> bool:
    return bool(_CONVENTION.search(query))


def _graph_signals(passage: Passage, graph, sources) -> tuple[int, list[str], int | None]:
    if graph is None or not passage.node_id or passage.node_id not in graph.graph:
        return 0, [], None
    from eai.workspaces import operational_trace

    trace = operational_trace(graph, passage.node_id, "downstream", depth=12, limit=100, sources=sources)
    dependents = {n["id"] for n in trace["nodes"] if n["id"] != passage.node_id}
    reports = sorted({n["name"] for n in trace["nodes"] if n["kind"] in {"report", "workspace_report", "visual", "measure"}})
    # Count steps only on edges admitted by the operational trace. Reversing writes is part of that
    # traversal, so use this admitted subgraph rather than unscoped graph reachability or file-wide SQL.
    bi = {n['id'] for n in trace['nodes'] if n['layer'] == 'bi' and n['kind'] in {'table', 'report', 'measure', 'visual'}}
    adjacent = {}
    for edge in trace['edges']:
        adjacent.setdefault(edge['src'], set()).add(edge['dst'])
        adjacent.setdefault(edge['dst'], set()).add(edge['src'])
    queue, seen = deque([(passage.node_id, 0)]), {passage.node_id}
    while queue:
        node, distance = queue.popleft()
        if node in bi:
            return len(dependents), reports, distance
        for neighbor in adjacent.get(node, set()) - seen:
            seen.add(neighbor)
            queue.append((neighbor, distance + 1))
    return len(dependents), reports, None


def _canonical_inventory(assets: list[Passage], graph, by_id: dict[str, Passage], sources) -> tuple[list[Passage], dict[str, list[str]]]:
    """A service report/model plus its exported definition are one inventory item.

    Separate workspace instances remain distinct even when they reuse a single local definition.
    Only explicit, scope-admitted ``using_definition`` links establish this identity.
    """
    if graph is None:
        return assets, {}
    g = graph.graph
    by_node = {p.node_id: p for p in assets if p.node_id in g and g.nodes[p.node_id].get('source') == p.source}
    hidden, support = set(), {}
    for owner in assets:
        expected = {'workspace_report': 'report', 'shared_model': 'model'}.get(owner.kind)
        if not expected or owner.node_id not in by_node:
            continue
        for _, target, edge in g.out_edges(owner.node_id, data=True):
            definition = by_node.get(target)
            if edge.get('type') != 'using_definition' or definition is None or definition.kind != expected:
                continue
            if sources is not None and (owner.source not in sources or definition.source not in sources):
                continue
            hidden.add(definition.id)
            support.setdefault(owner.id, []).append(definition.id)
            if edge.get('evidence') in by_id and edge['evidence'] != owner.id:
                support[owner.id].append(edge['evidence'])
    return [p for p in assets if p.id not in hidden], support


# "How is X cleaned / transformed / derived / calculated / loaded?": the answer is in the statement that writes X.
_TRANSFORM = re.compile(r"\b(?:clean(?:s|ed|ing)?|transform\w*|deriv\w*|calculat\w*|comput\w*|repair\w*|fix(?:es|ed)?|"
                        r"convert\w*|normali[sz]\w*|handl(?:e|es|ed|ing)|populat\w*|load(?:s|ed|ing)?|split\w*|"
                        r"decod\w*|standardi[sz]\w*|dedup\w*|trim\w*|cast\w*)\b", re.I)


_LOADS_ROWS = re.compile(r"\b(?:insert\s+into|merge\s+into|merge\s|select\s[\s\S]*?\binto\b|update\s+\S+\s+set\b)", re.I)


def _writers(passage: Passage, graph, by_id: dict[str, Passage], sources, limit: int = 2) -> list[str]:
    """The excerpts of the statements that write a table or view (its load), most specific first."""
    if graph is None or not passage.node_id or passage.node_id not in graph.graph:
        return []
    g, found = graph.graph, []
    for src, _dst, edge in g.in_edges(passage.node_id, data=True):
        pid = edge.get("evidence")
        if (edge.get("type") == "writes" and pid in by_id and pid != passage.id and pid not in found
                and (sources is None or g.nodes[src].get("source") in sources)):
            found.append(pid)
    # A statement that inserts or merges rows holds the rules; one that only empties the table does not.
    loads = [pid for pid in found if _LOADS_ROWS.search(by_id[pid].text) or by_id[pid].kind == "data_flow"]
    return sorted(loads, key=lambda pid: (by_id[pid].kind == "data_flow", by_id[pid].end_line - by_id[pid].start_line,
                                          pid))[:limit]


def _related_evidence(passage: Passage, graph, by_id: dict[str, Passage], sources, limit: int = 3) -> list[str]:
    """Select actual edge-evidence excerpts, including writers, consumers and quality rules."""
    if graph is None or not passage.node_id or passage.node_id not in graph.graph:
        return []
    from eai.workspaces import operational_trace

    g = graph.graph
    priority = {'checks': 0, 'writes': 1, 'reads': 2, 'uses': 2}
    candidates = []
    for src, _dst, edge in g.in_edges(passage.node_id, data=True):
        if edge.get('type') in priority and (sources is None or g.nodes[src].get('source') in sources):
            candidates.append((0, priority[edge['type']], edge))
    for direction in ('upstream', 'downstream'):
        trace = operational_trace(graph, passage.node_id, direction, depth=4, limit=60, sources=sources)
        for edge in trace['edges']:
            if edge['type'] in priority:
                candidates.append((1, priority[edge['type']], edge))
    ordered = sorted(candidates, key=lambda item: (item[0], item[1],
                             by_id[item[2]['evidence']].kind != 'view' if item[2].get('evidence') in by_id else True,
                             item[2].get('evidence') or ''))
    # Reserve one slot per role before filling spare capacity: several checks must not displace the load.
    heads = [next((item for item in ordered if item[1] == group and item[2].get('evidence') in by_id
                   and item[2]['evidence'] != passage.id), None) for group in (0, 1, 2)]
    found = []
    for _, _, edge in [*(item for item in heads if item is not None), *ordered]:
        pid = edge.get('evidence')
        if pid in by_id and pid != passage.id and pid not in found:
            found.append(pid)
            if len(found) >= limit:
                break
    return found


SAME_FILE = 3  # search hits from one file before other files get a turn
ROUTINES = {"procedure", "function"}


def _callees(passage: Passage, graph, by_id: dict[str, Passage], sources, limit: int = 1) -> list[str]:
    """Passages of the database routines a retrieved step calls (an ETL task's stored procedure)."""
    if graph is None or not passage.node_id or passage.node_id not in graph.graph:
        return []
    g = graph.graph
    found = []
    for _src, dst, edge in g.out_edges(passage.node_id, data=True):
        node = g.nodes[dst]
        pid = node.get("passage_id")
        if edge.get("type") in {"calls", "executes"} and node.get("kind") in ROUTINES and pid in by_id \
                and (sources is None or node.get("source") in sources) and pid not in found:
            found.append(pid)
            if len(found) >= limit:
                break
    return found


PART_HITS = 3  # search hits kept per part of a question with several parts
_PART_SPLIT = re.compile(
    r"\?\s+|;\s+|,?\s+and\s+(?=(?:how|what|which|who|whose|where|when|why|under what|in what|at what)\b)|"
    r",\s+(?=(?:how|what|which|who|whose|where|when|why|under what|in what|at what)\b)", re.I)
_DISTINCT = re.compile(r"[\w.]*[A-Za-z][\w]*(?:[._][\w]+)+|\b[A-Z][a-z]+[A-Z]\w*|\b[A-Z]{2,}\w*|(?<=[a-z] )[A-Z][a-z]+\b")


def question_parts(query: str) -> list[str]:
    """The separate asks of a question ("How does X work, and what does Y return?" -> two parts), each carrying the
    question's distinctive names (CamelCase, dotted, underscored or capitalised words) so a later part that only
    says "it" still searches the right objects. One part when the question asks one thing."""
    pieces = [p.strip(" ?.,;") for p in _PART_SPLIT.split(query) if p and p.strip(" ?.,;")]
    pieces = [p for p in pieces if len(p.split()) >= 4]
    if len(pieces) < 2:
        return [query]
    names = list(dict.fromkeys(m.group().strip(".") for m in _DISTINCT.finditer(query)))
    return [" ".join([p] + [n for n in names if n.lower() not in p.lower()]) for p in pieces[:4]]


def discover(retriever, query: str, top_k: int | None, mode: str | None, rewrite: bool | None,
             sources: set[str] | None, graph=None) -> SearchResult:
    from eai.answer.overview import is_bi_storage_question, storage_guide

    plan = analyze_question(query)
    budget = top_k or retriever.cfg.top_k
    base = retriever.search(query, min(max(budget * 3, 24), MAX_PASSAGES), mode, rewrite, sources)
    scoped = [p for p in retriever.store.passages if sources is None or p.source in sources]
    by_id = {p.id: p for p in scoped}
    ranked = {hit.passage.id: hit for hit in base.hits if hit.passage.id in by_id}
    systems = retriever.system_of_source

    def same_system(p: Passage, other: Passage) -> bool:
        return not systems or systems.get(p.source, p.source) == systems.get(other.source, other.source)

    output: list[Hit] = []
    seen = set()

    def add(passage, reason):
        if passage.id in seen or passage.id not in by_id or len(output) >= MAX_PASSAGES:
            return
        seen.add(passage.id)
        original = ranked.get(passage.id)
        ranks = {**(original.ranks if original else {}), reason: len(output) + 1}
        output.append(Hit(passage, original.score if original else 0.0, ranks))

    normalized = _normal(query)
    named = [p for p in scoped if p.kind not in {"column", "relationship", "section", "snapshot_binding",
                                                  PROFILE_KIND, CATALOG_KIND}
             and _mentioned(normalized, p)]
    # Generated at ingest (eai/catalog.py): one profile per table or view, and catalog passages per system.
    profiles = {(p.source, _normal(p.symbol)): p for p in scoped if p.kind == PROFILE_KIND}
    catalog = [p for p in scoped if p.kind == CATALOG_KIND]

    def profile_of(p: Passage) -> Passage | None:
        return profiles.get((p.source, _normal(p.symbol))) if p.layer == "data" and p.kind in {"table", "view"} else None

    def add_catalog(parts: tuple[str, ...]) -> None:
        # Unscoped: only the systems the best search hits come from, not every configured system.
        wanted = None if sources is not None else {systems.get(h.passage.source, h.passage.source) for h in base.hits[:6]}
        for c in catalog:
            if wanted is not None and systems.get(c.source, c.source) not in wanted:
                continue
            if any(c.path.split("/")[-1].startswith(part) for part in parts):
                add(c, "catalog")

    from eai.source_evidence import terms

    hit_order = {hit.passage.id: n for n, hit in enumerate(base.hits)}
    query_terms = terms(query)

    def guide_sections(limit: int) -> list[Passage]:
        # Unscoped: only the guides of systems the best other search hits come from; a guide never selects itself.
        wanted = None if sources is not None else {systems.get(h.passage.source, h.passage.source)
                                                   for h in [h for h in base.hits if not is_guide(h.passage)][:6]}
        candidates = [p for p in scoped if is_guide(p) and (wanted is None or systems.get(p.source, p.source) in wanted)]
        overlap = {p.id: len(query_terms & terms(p.text)) for p in candidates}
        # Sections the search ranked come first in its order; the rest must share words with the question.
        useful = [p for p in candidates if p.id in hit_order or overlap[p.id] > 0]
        return sorted(useful, key=lambda p: (p.id not in hit_order, hit_order.get(p.id, 0), -overlap[p.id], p.id))[:limit]

    if is_convention_question(query):
        for p in guide_sections(GUIDE_SECTIONS):
            add(p, "guide")
    if catalog and (plan.intent in {"inventory", "overview"} and plan.asset in {None, "table", "view"} or
                    (not named and _DATASET.search(query))):
        add_catalog(("overview", "central"))
    selected = []
    available = None
    if plan.intent == "inventory":
        definitions = {}
        for p in scoped:
            if _eligible(p, plan):
                identity = _identity(p, graph)
                # The source definition, rather than a duplicate enriched/generated passage, anchors the asset.
                if identity not in definitions or p.start_line > 0 >= definitions[identity].start_line:
                    definitions[identity] = p
        assets = list(definitions.values())
        assets, canonical_support = _canonical_inventory(assets, graph, by_id, sources)
        dictionaries = [p for p in scoped if p.kind == "asset_dictionary"]
        if plan.asset in {'table', 'view'} and not plan.semantic:
            existing = [p for p in scoped if p.layer == 'data' and p.kind in {'table', 'view'}]
            declared = {}
            for p in dictionaries:
                if _declared_kind(p) == plan.asset and not any(_logical_match(d, p) and same_system(p, d) for d in existing):
                    declared.setdefault(_identity(p), p)
            assets += list(declared.values())
        available = len(assets)
        signals = {p.id: _graph_signals(p, graph, sources) for p in assets}
        assets.sort(key=lambda p: (signals[p.id][2] if signals[p.id][2] is not None else 9999,
                                  -len(signals[p.id][1]), -signals[p.id][0],
                                  -ranked.get(p.id, Hit(p, 0)).score, _normal(p.symbol)))
        amount = min(plan.count if plan.count is not None else available if plan.all_assets else max(budget, 10), MAX_ASSETS)
        for p in assets[:amount]:
            declared_only = p.kind == 'asset_dictionary'
            dictionary = None if declared_only else _dictionary_for(p, [d for d in dictionaries if same_system(p, d)],
                                                                     [d for d in definitions.values() if same_system(p, d)])
            primary = dictionary or p
            evidence_ids = [primary.id] + ([p.id] if primary.id != p.id else [])
            evidence_ids += [pid for pid in canonical_support.get(p.id, []) if pid not in evidence_ids]
            if declared_only:
                evidence_ids += [d.id for d in dictionaries if d.id != p.id and _identity(d) == _identity(p)]
            profile = profile_of(p)
            if profile is not None:
                # The profile already joins the DDL, dictionary, load and downstream use: it leads the evidence.
                evidence_ids.insert(0, profile.id)
                add(profile, "table_profile")
            add(primary, "inventory")
            selected.append({"symbol": p.symbol, "source": p.source, "layer": 'data' if declared_only else p.layer,
                             "kind": _declared_kind(p) if declared_only else p.kind, "declared_only": declared_only,
                             "evidence_ids": evidence_ids,
                             "dependency_count": signals[p.id][0], "downstream_bi": signals[p.id][1],
                             "bi_distance": signals[p.id][2],
                             "definition_aliases": [by_id[pid].symbol for pid in canonical_support.get(p.id, [])
                                                    if pid in by_id and by_id[pid].kind in {'report', 'model'}]})
        # All primary descriptions come first so a context budget cannot remove the tenth table.
        for asset in selected:
            if by_id.get(asset["evidence_ids"][0], None) is not None and by_id[asset["evidence_ids"][0]].kind == PROFILE_KIND:
                continue  # profiled: its definition, load and readers are summarised already
            for pid in asset["evidence_ids"][1:]:
                add(by_id[pid], "definition")
        # DDL identifies a table; its exact load statement, view join and check explain its role.
        for p, asset in zip(assets[:amount], selected, strict=True):
            if profile_of(p) is not None:
                continue
            related = _related_evidence(p, graph, by_id, sources)
            for pid in related:
                add(by_id[pid], 'inventory_relationship')
                if pid not in asset['evidence_ids']:
                    asset['evidence_ids'].append(pid)
        # Include useful overview prose and explicit metric definitions after the requested inventory.
        for hit in base.hits:
            if hit.passage.layer == "doc" and hit.passage.kind not in {"asset_dictionary", "metric_dictionary"}:
                add(hit.passage, "context")
                if len(output) >= min(MAX_PASSAGES, amount * 2 + 3):
                    break
    else:
        if is_bi_storage_question(query):
            for guide in [p for p in scoped if storage_guide(p)][:3]:
                add(guide, 'storage_guide')
        if re.search(r'\bsnapshot\b', query, re.I) and re.search(r'\b(?:total|totals|full|overall|how many)\b', query, re.I):
            for recorded in [p for p in scoped if p.kind == 'validation_snapshot' and
                             re.search(r'\b(?:reference|snapshot)[_ ]totals\b', p.symbol, re.I)][:3]:
                add(recorded, 'snapshot_totals')
        # Explicitly named assets survive semantic and lexical re-ranking.
        named_ranked = sorted(named, key=lambda p: (
                not bool(re.search(rf"(?<![\w.]){re.escape(_normal(p.symbol))}(?!\w)", normalized)),
                p.kind in {"report_page", "relationship", "column"}, -len(_normal(p.symbol)), p.id))
        transform_question = bool(_TRANSFORM.search(query))
        for p in named_ranked[:max(budget, 8)]:
            add(p, "named_asset")
            if transform_question and p.layer == "data" and p.kind in {"table", "view"}:
                # The statement that loads the table holds the cleaning rules; a profile only summarises them.
                for pid in _writers(p, graph, by_id, sources):
                    add(by_id[pid], "load_statement")
            if profile_of(p) is not None:
                add(profile_of(p), "table_profile")
            if p.layer == "data":
                dictionary = _dictionary_for(p, [d for d in scoped if d.kind == "asset_dictionary" and same_system(p, d)],
                                             [d for d in scoped if d.layer == "data" and d.kind in {"table", "view"}
                                              and same_system(p, d)])
                if dictionary:
                    add(dictionary, "asset_description")
            elif p.layer == 'bi' and p.kind == 'measure':
                dictionary = _metric_dictionary_for(p, [d for d in scoped if d.kind == 'metric_dictionary' and same_system(p, d)],
                                                    [d for d in scoped if d.layer == 'bi' and d.kind == 'measure'
                                                     and same_system(p, d)])
                if dictionary:
                    add(dictionary, 'metric_description')
        if any(p.kind in {'measure', 'metric_dictionary', 'view'} for p in named_ranked):
            # A guide's traps and definitions are metric rules too: they say which filter or grain gives the number.
            rules = [p for p in scoped if p.kind == 'section' and
                     re.search(r'\b(?:metric rules|business definitions|metric definitions)\b', p.symbol, re.I)
                     or is_guide(p) and re.search(r'\b(?:traps?|definitions?)\b', p.symbol, re.I)]
            relevant_rules = sorted((p for p in rules if query_terms & terms(p.text)),
                                    key=lambda p: (-len(query_terms & terms(p.text)), p.id))
            for doc in relevant_rules[:2]:
                add(doc, 'metric_rules')
        change_question = bool(_CHANGE.search(query))
        trace_question = bool(re.search(r'\b(?:lineage|impact|trace|downstream|upstream|feeds?|consumes?|dependency)\b',
                                        query, re.I) or _REVERSE.search(query) or change_question)
        sql_view_question = (plan.intent == 'focused' and not trace_question and
                             not re.search(r'\b(?:Power\s*BI|report|model|DAX)\b', query, re.I) and
                             any(p.kind == 'view' and p.layer == 'data' for p in named_ranked))
        if change_question:
            # What breaks if X changes: first the definitions that name X (relationships, measures, views, procedures,
            # model files), then the wider graph neighbourhood below. A name is distinctive enough to search for when
            # it has two words, an underscore, a dot or an inner capital ("Pet Types", "InvoiceLines", "v_sales").
            def short(p: Passage) -> str:
                return re.split(r"[/\\]", p.symbol)[-1].split(".")[-1].strip()

            wanted_names = {short(p) for p in named_ranked[:3]}
            wanted_names = {n for n in wanted_names if len(n) >= 5 and re.search(r"[\s_.]|[a-z][A-Z]", n)}
            order = {"relationship": 0, "measure": 1, "view": 2, "procedure": 3, "model": 4, "table": 5, "report": 6}
            refs = [q for q in scoped if q.id not in seen and q.kind not in {PROFILE_KIND, CATALOG_KIND, "section"}
                    and any(re.search(rf"(?<![\w]){re.escape(n)}(?![\w])", q.text, re.I) for n in wanted_names)]
            for ref in sorted(refs, key=lambda q: (order.get(q.kind, 9), q.id))[:6]:
                add(ref, "reference")
        if graph is not None:
            from eai.workspaces import operational_trace

            direction = "downstream" if _REVERSE.search(query) or change_question else "upstream"
            graph_evidence: dict[str, Passage] = {}
            nearby: dict[str, Passage] = {}
            for p in named_ranked[:6 if trace_question else 3]:
                if p.node_id and p.node_id in graph.graph:
                    trace = operational_trace(graph, p.node_id, direction, depth=12 if trace_question else 4,
                                              limit=80 if trace_question else 32, sources=sources)
                    for edge in trace['edges']:
                        pid = edge.get('evidence')
                        if edge['type'] in {'writes', 'reads', 'uses'} and pid in by_id and pid not in seen:
                            graph_evidence[pid] = by_id[pid]
                    neighbors = [by_id[n["passage_id"]] for n in trace["nodes"] if n.get("passage_id") in by_id]
                    neighbors.sort(key=lambda p: (p.kind not in {"report", "workspace_report", "measure", "table", "view"}, p.id))
                    for neighbor in neighbors[:max(budget, 10)]:
                        if not sql_view_question or neighbor.layer != 'bi':
                            nearby.setdefault(neighbor.id, neighbor)
            wanted = query_terms
            supporting = sorted(graph_evidence.values(), key=lambda p: (
                -len(wanted & terms(p.text)), p.id))
            for related in [p for p in supporting if p.id not in seen][:4]:
                add(related, 'graph_relationship')
            for neighbor in [p for p in nearby.values() if p.id not in seen][:20 if trace_question else 5]:
                add(neighbor, 'graph_neighbor')
        if plan.intent == "overview":
            # Begin with prose context, then reserve coverage for each represented layer.
            doc_candidates = [hit.passage for hit in base.hits if hit.passage.layer == "doc"]
            doc_candidates += [p for p in scoped if p.layer == "doc"]
            guide = next((p for p in doc_candidates if p.kind == 'section' and re.search(
                r'\b(?:how the layers fit together|(?:data|architecture|dataset) layers|layer overview)\b', p.symbol, re.I)), None)
            if guide is not None:
                companions = [p for p in doc_candidates if p.source == guide.source and p.path == guide.path and (
                    p.start_line == 1 or re.search(r'\b(?:examples to trace|(?:example|sample) data flows?|lineage examples)\b', p.symbol, re.I))]
                doc_candidates = [guide, *companions, *doc_candidates]
            doc_seen = set()
            for p in doc_candidates:
                if p.id not in doc_seen:
                    add(p, "overview")
                    doc_seen.add(p.id)
                if len(doc_seen) >= 3:
                    break
            for layer in ("data", "bi", "etl", "code", "api", "ai"):
                candidates = [h.passage for h in base.hits if h.passage.layer == layer]
                candidates += [p for p in scoped if p.layer == layer]
                identities = set()
                for p in candidates:
                    if _identity(p) not in identities:
                        add(p, "layer_coverage")
                        identities.add(_identity(p))
                    if len(identities) >= 3:
                        break
        final_budget = min(MAX_PASSAGES, max(budget, len(output), 16 if named else budget))
        # A question with several asks: each ask gets its own search and its best few hits, so the evidence for a
        # later part is not crowded out by the first one ("how does the load work, and what happens to X?").
        parts = question_parts(query) if plan.intent != "inventory" else [query]
        if len(parts) > 1:
            final_budget = min(MAX_PASSAGES, final_budget + PART_HITS * len(parts))
            for part in parts:
                part_hits = retriever.search(part, max(budget, PART_HITS * 2), mode, rewrite, sources).hits
                taken = 0
                for hit in part_hits:
                    if taken >= PART_HITS or len(output) >= final_budget:
                        break
                    if hit.passage.id in seen or hit.passage.id not in by_id:
                        continue
                    if sql_view_question and hit.passage.layer == 'bi':
                        continue
                    add(hit.passage, "question_part")
                    taken += 1
        # Fill with the search hits. One file gives at most SAME_FILE of them before other files get a turn (eight
        # near-identical steps of one ETL package must not crowd out everything else), and a retrieved step brings
        # the database routine it calls: the step says that it runs it, the routine says what it does.
        per_file: dict[tuple[str, str], int] = {}
        deferred: list[Passage] = []
        for hit in base.hits:
            if len(output) >= final_budget:
                break
            if sql_view_question and hit.passage.layer == 'bi':
                continue
            key = (hit.passage.source, hit.passage.path)
            if hit.passage.id not in seen and per_file.get(key, 0) >= SAME_FILE:
                deferred.append(hit.passage)
                continue
            if hit.passage.id not in seen:
                per_file[key] = per_file.get(key, 0) + 1
            add(hit.passage, "hybrid")
            for pid in _callees(hit.passage, graph, by_id, sources):
                if len(output) < final_budget:
                    add(by_id[pid], "callee")
        for p in deferred:
            if len(output) >= final_budget:
                break
            add(p, "hybrid")

    exact_candidates = [p for p in named if p.kind in {'table', 'view', 'report', 'workspace', 'procedure', 'measure', 'class', 'method'}]
    exact_candidates += [p for p in named if _declared_kind(p) and not any(
        d.layer == 'data' and d.kind in {'table', 'view'} and _logical_match(d, p) for d in exact_candidates)]
    aliases = {alias for p in exact_candidates for alias in _aliases(p)
               if re.search(rf"(?<![\w.]){re.escape(alias)}(?!\w)", normalized)}
    ambiguous = [alias for alias in sorted(aliases)
                 if len({_identity(p, graph) for p in exact_candidates if alias in _aliases(p)}) > 1]
    discovery = {"intent": plan.intent, "asset_type": plan.asset, "requested_count": plan.count,
                 "requested_all": plan.all_assets,
                 "available_assets": available, "returned_assets": len(selected), "selected_assets": selected,
                 "matched_assets": sorted({p.symbol for p in named}),
                 "matched_candidates": [{"symbol": p.symbol, "source": p.source, "layer": p.layer, "kind": p.kind,
                                          "node_id": p.node_id} for p in exact_candidates],
                 "ambiguous_names": ambiguous,
                 "selection_basis": "Shortest supported trace to BI assets, then indexed graph dependencies, report/measure use and retrieval relevance. "
                                    "This is a structural recommendation, not an official business ranking. "
                                    "Assets marked declared_only come from dictionary declarations without a parsed SQL definition.",
                 "coverage_limited": plan.intent == "inventory" and (
                     (plan.count is not None and len(selected) < plan.count) or (plan.all_assets and available > len(selected))),
                 "catalog_subset": plan.intent == "inventory" and available > len(selected),
                 "evidence_passages": len(output)}
    return SearchResult(query=base.query, mode=base.mode, rewritten=base.rewritten, added_terms=base.added_terms,
                        hits=output, sources=base.sources, discovery=discovery, best_rerank=base.best_rerank)
