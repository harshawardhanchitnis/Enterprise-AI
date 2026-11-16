"""Bounded source excerpts and dependency proofs, without an LLM or expected answers."""

from __future__ import annotations

import re

STOP = set("the and for from this that what where which how does have with source sources explain table column code method data used comes shown calculated".split())


def terms(text: str) -> set[str]:
    expanded = text + " " + re.sub(r"([a-z])([A-Z])", r"\1 \2", text).replace("_", " ")
    return {s.lower() for s in re.findall(r"[A-Za-z_][A-Za-z_0-9]+", expanded) if len(s) > 2 and s.lower() not in STOP}


def named_assets(graph, question: str, sources: set[str] | None = None) -> list[str]:
    """Resolve uniquely named measures/methods/endpoints in the indexed graph; never guess an ID."""
    matches = {}
    for nid, node in graph.graph.nodes(data=True):
        if sources and node.get('source') not in sources:
            continue
        kind, name = node.get('kind'), node.get('name', '')
        bi_field = (kind == 'column' and node.get('layer') == 'bi' and
                    bool(re.search(r'\b(chart|visual|report|model|Power\s*BI)\b', question, re.I)))
        label = ((node.get('props') or {}).get('measure') or name.rsplit('.', 1)[-1].strip('[]')) if kind == 'measure' else (
            '.'.join(name.split('.')[-2:]) if kind == 'method' else name)
        if bi_field:
            label = name.rsplit('[', 1)[-1].rstrip(']')
        if not bi_field and kind not in {'measure', 'method', 'endpoint'} or len(label) < 3:
            continue
        found = re.search(r'(?<!\w)' + re.escape(label) + r'(?!\w)', question, re.I)
        if found:
            matches.setdefault(label.casefold(), []).append((found.start(), nid))
    return [values[0][1] for _, values in sorted(matches.items(), key=lambda pair: pair[1][0][0]) if len(values) == 1]


CHANGE_KINDS = {"column": 0, "field": 0, "measure": 1, "table": 2, "view": 2, "procedure": 3, "class": 3,
                "method": 4, "package": 4}


def _norm(text: str) -> str:
    return " " + re.sub(r"\s+", " ", re.sub(r"[\[\]`'\"(),?]", " ", text.lower())) + " "


def change_target(graph, question: str, sources: set[str] | None = None) -> str | None:
    """The object a change question is about ("if owners.telephone is renamed", "the [Is Salesperson] column of
    Dimension.Employee"), resolved from real graph names: its last name part must be written in the question,
    and every further part written there (table, schema) makes it more specific. None when it is ambiguous."""
    q = _norm(question)
    q_dots = _norm(question.replace(".", " "))
    scored = []
    for nid, node in graph.graph.nodes(data=True):
        kind = node.get("kind")
        if kind not in CHANGE_KINDS or (sources and node.get("source") not in sources):
            continue
        name = node.get("name") or ""
        parts = [p.strip() for p in re.sub(r"[\[\]]", ".", name.lower()).split(".") if p.strip()]
        if not parts or len(parts[-1]) < 3:
            continue
        leaf = parts[-1]
        if f" {leaf} " not in q_dots:
            continue
        ancestors = sum(1 for p in parts[:-1] if f" {p} " in q_dots)
        if not ancestors and (len(leaf) < 6 or (" " not in leaf and not re.search(r"[_A-Z]", name.split(".")[-1]))):
            continue  # a bare everyday word ("name", "date") names nothing by itself
        scored.append((-(1 + ancestors), CHANGE_KINDS[kind], -len(leaf), nid, leaf))
    if not scored:
        return None
    scored.sort()
    best = scored[0]
    rival = next((s for s in scored[1:] if s[:3] == best[:3] and s[4] != best[4]), None)
    return None if rival else best[3]


def excerpt(text: str, focus: str, size: int = 1400) -> str:
    """A real, contiguous source window, centred on the most informative matching region."""
    if len(text) <= size:
        return text
    words = terms(focus)
    low = text.lower()
    positions = [m.start() for w in sorted(words) for m in re.finditer(re.escape(w), low)][:600]
    if not positions:
        return text[:size] + "\n[excerpt truncated]"
    windows = [(max(0, min(pos - size // 3, len(text) - size))) for pos in positions]
    def score(start):
        part = low[start:start + size]
        return sum(min(part.count(w), 2) / max(1, low.count(w)) ** .5 for w in words)
    start = max(windows, key=score)
    # Preserve complete lines within the window; the original passage remains independently retrievable.
    start = text.rfind("\n", 0, start) + 1
    end = text.rfind("\n", start, start + size)
    if end <= start:
        end = start + size
    return ("[earlier source omitted]\n" if start else "") + text[start:end] + "\n[later source omitted]"


def inspect(graph, lookup, node_id: str, focus: str, limit: int = 24) -> dict:
    """Actual upstream paths with source text. Broad operational producer guesses are not expanded."""
    g = graph.graph
    root = g.nodes[node_id]
    walked = graph.dependencies(node_id, 12)
    selected = [{"id": node_id, **root, "depth": 0, "confidence": "verified", "via": []}, *walked]
    if root.get('kind') in {'class', 'field', 'table', 'column'} and re.search(r'\bquery\b|\busages?\b', focus, re.I):
        owner = node_id
        if root.get('kind') == 'field':
            owner = 'code:class:' + node_id.split(':', 2)[-1].rsplit('.', 1)[0]
        for usage in graph.impact(owner, 4):
            if usage.get('kind') != 'method':
                continue
            passage = lookup(usage.get('passage_id'))
            if passage and re.search(r'\bSELECT\b|createQuery|CriteriaBuilder|prepareStatement', passage.text, re.I):
                selected.append({**usage, 'usage': True})
    # A JPA entity's matching fields carry physical @Column names that its class excerpt may omit.
    wanted = terms(focus)
    for item in list(selected):
        if item.get("layer") == "code" and item.get("kind") == "class":
            for _, child, edge in g.out_edges(item["id"], data=True):
                nd = g.nodes[child]
                if edge["type"] == "contains" and nd.get("kind") == "field" and wanted & terms(nd.get("name", "")):
                    selected.append({"id": child, **nd, "depth": item.get("depth", 0) + 1,
                                     "confidence": item.get("confidence", "verified"), "via": []})
    def priority(n):
        kind = n.get("kind")
        business_method = kind == "method" and bool(re.search(
            r"(?:Service|Repository|Facade|Controller|Api|Handler|Manager|Client)(?:Impl)?\.", n["id"]))
        field_question = bool(re.search(r"\b(column|table|entity|mapping|stores?)\b", focus, re.I))
        return (n["id"] != node_id,
                0 if business_method or kind in {"endpoint", "measure"} or (field_question and kind == "field") else
                1 if kind in {"column", "procedure", "file", "data_flow", "package"} else
                2 if kind == "method" else 3,
                -len(wanted & terms(n.get("name", ""))), n.get("depth", 0))
    selected = sorted({n["id"]: n for n in selected}.values(), key=priority)
    field_names = " ".join(n.get("name", "").split(".")[-1] for n in selected if n.get("kind") == "column")
    items = []
    for item in selected[:limit]:
        pid = item.get("passage_id")
        passage = lookup(pid) if pid else None
        via = item.get("via", [])
        proof = [{"from": g.nodes[e["src"]].get("name"), "relation": e["type"],
                  "to": g.nodes[e["dst"]].get("name"), "confidence": e.get("confidence")} for e in via[-1:]]
        row = {k: item.get(k) for k in ("id", "name", "kind", "depth", "confidence", "passage_id")}
        row["via"] = proof
        row['usage'] = item.get('usage', False)
        if passage:
            kind = item.get('kind')
            focus_text = focus + ' ' + field_names if kind == 'procedure' else focus + ' ' + item.get('name', '').split('.')[-1]
            window = excerpt(passage.text, focus_text, 1500)
            declaration = next((line for line in passage.text.splitlines()
                                if line.startswith('JPA entity mapped to table:')), '')
            if kind == 'field':
                field = item.get('name', '').split('.')[-1]
                match = re.search(r'\b(?:private|protected|public)\b[^;\n]*\b' + re.escape(field) + r'\s*[;=]', passage.text)
                if match:
                    window = passage.text[max(0, match.start() - 260):match.end() + 80]
            row['declaration'] = declaration
            row.update(source=passage.source, path=passage.path, layer=passage.layer, symbol=passage.symbol,
                       start_line=passage.start_line, end_line=passage.end_line,
                       text=(declaration + '\n' if declaration else '') + window)
        items.append(row)
    return {"root": node_id, "focus": focus + ' ' + field_names, "items": items, "total": len(selected), "omitted": max(0, len(selected) - limit),
            "note": "Static dependency paths can branch. Possible links remain uncertain; paths do not establish runtime ordering. Source windows may be partial; retrieve a focused passage for more."}
