"""Code checks between the specialists: do the graph and the database agree?

After each step, the data objects the step named or touched are looked up in both the dependency graph
and the sample database. A disagreement is a contradiction, and the supervisor replans to resolve it:

  missing_in_db     the graph knows a table, view or column of the sandbox's system; the database lacks it
  missing_in_graph  the database has a table or view the step used; the graph does not know it
  not_in_sandbox    the plan needs database facts about a system the sample database does not hold
                    (reported once per system, for the objects the question or the step's goal names)
"""

from __future__ import annotations

from eai.agents.context import AgentContext, object_names
from eai.agents.toolbox import Evidence

DATA_KINDS = ["table", "view", "column"]


def _graph_lookup(ctx: AgentContext, name: str) -> dict | None:
    """The graph's database table, view or column with exactly this name (schema or database prefix optional).
    Power BI tables and columns have the same kinds, so the layer must be 'data'."""
    q = name.lower()
    for hit in ctx.graph.search_nodes(name, 12, DATA_KINDS):
        n = (hit.get("name") or "").lower()
        if hit.get("layer") == "data" and (n == q or n.endswith("." + q)):
            return hit
    # Restored warehouse physical names retain their schema (Fact_Sale), while graph names
    # remain database.schema.table. Compare the approved metadata, not underscore guesses.
    from eai.sandbox import SandboxDB

    parts = name.lower().split('.')
    for cfg in ctx.settings.sandboxes(built_only=True).values():
        qualified = SandboxDB(cfg.database).qualified
        for logical, physical in qualified.items():
            suffix = ''
            if parts[-1] == physical.lower():
                pass
            elif len(parts) >= 2 and parts[-2] == physical.lower():
                suffix = '.' + parts[-1]
            else:
                continue
            target = logical + suffix
            allowed = set((cfg.warehouse or {}).get('sources', []))
            for hit in ctx.graph.search_nodes(target, 12, DATA_KINDS):
                raw = ctx.graph.graph.nodes[hit['id']]
                if (hit.get('layer') == 'data' and (hit.get('name') or '').lower().endswith('.' + target)
                        and (not allowed or raw.get('source') in allowed)):
                    return hit
    return None


def _in_sandbox(tables: dict[str, set[str]], node: dict) -> bool:
    parts = (node.get("name") or "").lower().split(".")
    if node.get("kind") == "column" and len(parts) >= 2:
        prefixed = "_".join(parts[-3:-1]).replace(" ", "_")  # a warehouse table: fact.sale is fact_sale
        return parts[-1] in (tables.get(parts[-2], set()) | tables.get(prefixed, set()))
    return parts[-1] in tables or "_".join(parts[-2:]).replace(" ", "_") in tables


def find_contradictions(ctx: AgentContext, state: dict, finding: dict) -> list[dict]:
    if not ctx.sandbox_catalogs:
        return []  # no sandbox built: nothing to compare against
    earlier = state.get("contradictions", [])
    known = {(c["kind"], c["subject"].lower()) for c in earlier}
    systems_reported = {c.get("system") for c in earlier if c["kind"] == "not_in_sandbox"}
    plan = state.get("plan", [])
    needs_data = finding["agent"] == "data_analyst" or any(
        s["agent"] == "data_analyst" and s["status"] == "pending" for s in plan)
    out: list[dict] = []

    def add(kind: str, subject: str, **detail) -> None:
        if (kind, subject.lower()) not in known:
            known.add((kind, subject.lower()))
            out.append({"kind": kind, "subject": subject, "step": finding["step"], **detail})

    facts = finding.get("facts", {})
    step_goal = next((s["goal"] for s in plan if s["id"] == finding["step"]), "")
    asked = object_names(state.get("question", ""), step_goal)  # what the user and the plan name
    touched = object_names(finding.get("text", "")) + list(facts.get("nodes", {}).values())
    checked: set[str] = set()
    for name, was_asked in [*((n, True) for n in asked), *((n, False) for n in touched)]:
        if not name or name.lower() in checked:
            continue
        checked.add(name.lower())
        node = _graph_lookup(ctx, name)
        if node is None:
            continue
        system = ctx.system_of(node["id"])
        box = ctx.sandbox_for(node["id"])
        if box is not None:
            if not _in_sandbox(ctx.sandbox_catalogs[box], node):
                add("missing_in_db", name, graph=f"{node['kind']} {node['id']} (from {node.get('path')})",
                    sandbox=f"no {node['kind']} named {node['name'].split('.')[-1]} in the {box} "
                            "sample database", system=box, node_id=node["id"])
        elif was_asked and needs_data and system and system not in systems_reported:
            systems_reported.add(system)
            source = ctx.graph.graph.nodes[node["id"]].get("source")
            add("not_in_sandbox", name, graph=f"{node['kind']} {node['id']} in the {system} system ({source})",
                sandbox=f"the sample databases hold {ctx.sandbox_system} ({', '.join(ctx.sandbox_sources())}) "
                        f"only, so they have no rows for {source}", system=system, node_id=node["id"])
    for table in facts.get("sandbox_used", []):
        holding = [s for s, tables in ctx.sandbox_catalogs.items() if table.lower() in tables]
        if holding and _graph_lookup(ctx, table) is None:
            add("missing_in_graph", table, graph="no table or view of that name in the dependency graph",
                sandbox=f"{table} exists in the {holding[0]} sample database", system=holding[0])
    return out


def cite_contradictions(ctx: AgentContext, state: dict, found: list[dict]) -> dict:
    """Make each contradiction citable: the graph node's passage and the database's catalog become evidence.
    Returns the new evidence entries; each contradiction gets its handles under 'cites'."""
    ev = Evidence(state.get("evidence"), ctx.lookup)
    for c in found:
        cites = []
        node = ctx.graph.graph.nodes.get(c.get("node_id") or "", {})
        if node.get("passage_id") and (h := ev.handle(node["passage_id"], None, "check")):
            cites.append(h)
        box = c.get("system") if c.get("system") in ctx.sandbox_catalogs else None
        if c["kind"] == "missing_in_graph" and box and (
                h := ev.handle(f"sandbox:{box}:table-{c['subject']}", None, "check")):
            cites.append(h)
        for name in [box] if box else list(ctx.sandbox_catalogs):
            listed = "; ".join(sorted(ctx.sandbox_catalogs[name]))
            catalog = {"source": "data-sandbox", "path": f"sandbox/{name}", "layer": "data", "kind": "catalog",
                       "symbol": name, "start_line": 0, "end_line": 0,
                       "text": f"The {name} sample database holds these tables and views: {listed}"[:1500]}
            cites.append(ev.handle(f"sandbox:catalog:{name}", catalog, "check"))
        c["cites"] = cites
    return ev.new


def describe(c: dict) -> str:
    cites = "".join(f"[{h}]" for h in c.get("cites", []))
    return (f"The tools disagree about `{c['subject']}` ({c['kind']}): the graph has {c['graph']}; in the database, "
            f"{c['sandbox']}{' ' + cites if cites else ''}")


def _mentions(goal: str, subject: str) -> bool:
    g = goal.lower()
    return subject.lower() in g or subject.split(".")[-1].lower() in g


def rules_replan(c: dict, plan: list[dict]) -> tuple[list[dict], list[dict]]:
    """Steps that resolve one contradiction, and the pending steps it makes pointless (by rules)."""
    subject, system = c["subject"], c.get("system")
    if c["kind"] == "not_in_sandbox":
        drop = [s for s in plan if s["status"] == "pending" and s["agent"] == "data_analyst" and _mentions(s["goal"], subject)]
        graph_done = any(s["agent"] == "impact_analyst" and s["status"] != "dropped" and _mentions(s["goal"], subject)
                         for s in plan)
        steps = [] if graph_done else [{"agent": "impact_analyst", "goal": (
            f"Use the dependency graph instead of the database for `{subject}` in {system}: what reads, writes and "
            f"depends on it (the sample database does not hold {system})")}]
        return steps, drop
    if c["kind"] == "missing_in_db":
        return [{"agent": "code_analyst", "goal": f"Find where `{subject}` is defined (SQL scripts, migrations, "
                 f"entities) to explain why the graph has it but the sample database does not"}], []
    return [{"agent": "code_analyst", "goal": f"Find where the table `{subject}` is created or used in the code and SQL, "
             f"to explain why the database has it but the dependency graph does not"}], []
