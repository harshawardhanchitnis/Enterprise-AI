"""Resolve an inline architecture request to one configured estate."""

import re

_DIAGRAM = re.compile(r"\b(?:diagram|flowchart|draw|visuali[sz]e)\b", re.I)
_FOLLOWUP = re.compile(r"(?:can|could|would) you (?:generate|draw|show|make) (?:one|it|that)\??|"
                       r"(?:generate|draw|show|make) (?:one|it|that)[.!]?", re.I)


# Questions whose answer is a set of connected objects: a diagram helps even when nobody asked for one.
_CONNECTED = re.compile(
    r"\b(?:flows?|lineage|pipelines?|depend\w*|feeds?|fed|upstream|downstream|comes? from|sources? of|loads?|loaded|"
    r"populat\w+|consum\w+|reads? from|writes? to|relationships?|related|joins?|what breaks|impact\w*|"
    r"end[- ]to[- ]end|architecture|connect\w*|uses?|used by|data from)\b", re.I)


def wants_picture(question: str) -> bool:
    """True when the question is about how objects connect, so a checked diagram is drawn without being asked."""
    return bool(_CONNECTED.search(question))


def requested(question: str, earlier: list[str]) -> bool:
    return bool(_DIAGRAM.search(question) or (
        earlier and _FOLLOWUP.fullmatch(question.strip()) and _DIAGRAM.search(earlier[-1])))


def resolve_system(runtime, question: str, earlier: list[str], selected: list[str] | None) -> str | None:
    known = runtime.settings.systems()
    if selected:
        return selected[0] if len(selected) == 1 else None
    for item in [question, *reversed(earlier)]:
        named = [name for name in known if re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", item, re.I)]
        if named:
            return named[0] if len(named) == 1 else None
    if len(known) == 1:
        return next(iter(known))
    if runtime.router is not None:
        return runtime.router.route_conversation(question, earlier).system
    return None


def named_systems(runtime, question: str) -> list[str]:
    return [name for name in runtime.settings.systems()
            if re.search(rf'(?<![\w-]){re.escape(name)}(?![\w-])', question, re.I)]


def unknown_named_system(runtime, question: str) -> str | None:
    """Recognize an explicit unknown estate identifier without treating everyday prose as a name."""
    if named_systems(runtime, question):
        return None
    generic = set('this that the current selected complete whole entire full same sample example synthetic source sql '
                  'our my your a an dataset system estate project data database tables with and its is ai bi ml crm erp'.split())
    patterns = [r'\b(?:dataset|system|estate)\s+(?:(?:called|named)\s+)?[`\"\']?([A-Za-z][\w-]*)',
                r'\b([A-Za-z][\w-]*)\s+(?:dataset|system|estate)\b']
    known = {s.casefold() for s in runtime.settings.systems()}
    for pattern in patterns:
        for match in re.finditer(pattern, question, re.I):
            name = match[1]
            if name.casefold() not in known | generic and (name[0].isupper() or re.search(r'[_\d]', name)):
                return name
    return None


def diagram_target(runtime, question: str, system: str, earlier: list[str] | None = None) -> str | None:
    """A unique explicitly named indexed asset, scoped to the diagram's estate."""
    sources = runtime.settings.sources_for([system])
    matches = []
    for nid, node in runtime.graph.graph.nodes(data=True):
        if node.get('source') not in sources or node.get('kind') in {'column', 'field', 'script', 'doc'}:
            continue
        name = node.get('name', '')
        for alias in [name, '.'.join(name.split('.')[-2:])]:
            if len(alias) >= 4 and re.search(r'(?<![\w.])' + re.escape(alias) + r'(?![\w.])', question, re.I):
                matches.append((len(alias), nid))
    if not matches:
        if earlier and _FOLLOWUP.fullmatch(question.strip()):
            return diagram_target(runtime, earlier[-1], system)
        return None
    best = max(score for score, _ in matches)
    ids = {nid for score, nid in matches if score == best}
    return next(iter(ids)) if len(ids) == 1 else None
