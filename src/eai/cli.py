"""Command line: `eai ingest | search | impact | eval-retrieval | llm-select | c0-check | sandbox | mcp | agent | serve`."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from eai.config import PROJECT_ROOT, load_settings


def _print_table(rows: list[list[str]]) -> None:
    widths = [max(len(str(r[i])) for r in rows) for i in range(len(rows[0]))]
    for r in rows:
        print("  ".join(str(c).ljust(w) for c, w in zip(r, widths, strict=True)))


def cmd_ingest(args) -> int:
    from eai.ingest import run_ingest

    settings = load_settings(args.config)
    report = run_ingest(settings)
    print(f"Indexed {report.passages} passages, {report.nodes} graph nodes and {report.edges} edges "
          f"in {report.seconds}s with {report.embedder}.")
    print("By layer:", report.by_layer)
    for name, s in report.sources.items():
        print(f"  {name}: {s['files']} files {s['by_connector']}")
    print("Secrets redacted before indexing:", report.secrets or "none found")
    for where, err in report.errors:
        print(f"  ERROR {where}: {err}", file=sys.stderr)
    return 1 if report.errors else 0


def cmd_search(args) -> int:
    from eai.runtime import build_runtime

    rt = build_runtime(load_settings(args.config), llm=None,
                       reranker=None if args.mode in ("bm25", "vector", "hybrid") else "config")
    try:
        sources, how = rt.scope(args.query, [args.system] if args.system else None, args.auto_scope or None,
                                args.after)
        res = rt.retriever.search(args.query, args.k, args.mode, None if args.rewrite is None else args.rewrite,
                                  sources)
        where = ", ".join(how["systems"]) if how["systems"] else "all systems"
        print(f"mode={res.mode} rewritten={res.rewritten!r} scope={where} ({how['how']}"
              + (f": {how['reason']}" if how.get("reason") else "") + ")")
        rows = [["#", "score", "layer", "symbol", "location"]]
        for i, h in enumerate(res.hits, 1):
            rows.append([str(i), f"{h.score:.4f}", h.passage.layer, h.passage.symbol[-60:], h.passage.location()])
        _print_table(rows)
    finally:
        rt.close()
    return 0


def cmd_impact(args) -> int:
    from eai.graph import GraphStore

    g = GraphStore(load_settings(args.config).graph_db_url)
    matches = g.search_nodes(args.node, limit=5)
    if not matches:
        print(f"No graph node matches {args.node!r}")
        return 1
    target = matches[0]
    print(f"Impact of changing {target['id']} ({target['kind']}):")
    items = g.impact(target["id"], args.depth)
    if args.schema_only:
        items = [it for it in items if it["effect"] == "schema"]
    if not items:
        print("  nothing depends on it")
    for it in items:
        via = " <- ".join(step["type"] for step in it["via"])
        print(f"  [{it['depth']}] {it['effect']:<6} {it['kind']:<10} {it['name']:<60} {it['confidence']:<9} via {via}")
    schema = sum(it["effect"] == "schema" for it in items)
    print(f"{len(items)} affected: {schema} may break (schema), {len(items) - schema} see changed rows (data lineage)")
    return 0


def cmd_eval(args) -> int:
    from eai.eval.retrieval import evaluate, load_queries
    from eai.runtime import build_runtime

    rt = build_runtime(load_settings(args.config), llm=None)
    try:
        queries = load_queries(Path(args.queries))
        configs = [("bm25", False), ("bm25", True), ("vector", False), ("hybrid", False), ("hybrid", True)]
        if rt.retriever.reranker is not None:
            configs += [("hybrid_rerank", False), ("hybrid_rerank", True)]
        report = evaluate(rt.retriever, queries, configs, k=args.k,
                          systems=rt.settings.systems() if args.scope != "all" else None,
                          router=rt.router if args.scope == "routed" else None,
                          use_history=not args.ignore_history)
        report["scope"] = args.scope
        report["history"] = not args.ignore_history
    finally:
        rt.close()
    rows = [["config", f"recall@{args.k}", f"hit@{args.k}", "MRR"]]
    for r in report["results"]:
        rows.append([r["config"], str(r[f"recall@{args.k}"]), str(r[f"hit@{args.k}"]), str(r["mrr"])])
    described = {"all": "all systems", "labelled": "scoped to their labelled system",
                 "routed": "scoped to the system the router guesses (all when it abstains)"}
    print(f"{report['n_queries']} labelled queries, {described[args.scope]}")
    _print_table(rows)
    stem = Path(args.queries).stem.replace("_queries", "")
    name = f"{stem}-latest.json" if args.scope == "all" else f"{stem}-{args.scope}-latest.json"
    if args.scope == "routed" and args.ignore_history:
        name = name.replace("-latest", "-no-history-latest")
    out = Path(args.out) if args.out else PROJECT_ROOT / "eval" / "reports" / name
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"Report written to {out}")
    return 0


def _print_llm_report(report: dict, rows: list[dict] | None = None) -> None:
    spend = report.get("spend", {})
    if rows is not None:
        table = [["model", "answered", "citations valid", "cut off", "coverage", "seconds"]]
        for r in rows:
            if "refused" in r:
                table.append([r["model"], "refused", "-", "-", "-", "-"])
            else:
                table.append([r["model"], f"{r['answered']}/{r['of']}", str(r["all_citations_valid"]),
                              str(r["truncated"]), str(r["mean_coverage"]), str(r["mean_seconds"])])
        _print_table(table)
    used = spend.get("credits_used_during_run")
    print("Credits used during the run (key usage after minus before):",
          "unknown (could not read key usage)" if used is None else used)


def cmd_llm_select(args) -> int:
    from eai.eval.c0 import select_models, write_report
    from eai.runtime import build_runtime

    rt = build_runtime(load_settings(args.config), llm=None)
    try:
        report = select_models(rt, [m.strip() for m in args.candidates.split(",") if m.strip()],
                               args.questions.split(","), Path(args.queries))
    finally:
        rt.close()
    _print_llm_report(report, report["candidates"])
    print(f"Report written to {write_report(report, PROJECT_ROOT / 'eval' / 'reports' / 'llm-select-latest.json')}")
    return 0


def cmd_c0_check(args) -> int:
    from eai.eval.c0 import c0_check, write_report
    from eai.runtime import build_runtime

    rt = build_runtime(load_settings(args.config))
    try:
        report = c0_check(rt, args.questions.split(","), Path(args.queries))
    finally:
        rt.close()
    print(f"Pinned model: {report['pinned_model']}; served by: {', '.join(report['served_by'])}")
    print(f"Answered {report['answered']}/{report['of']}; with every citation valid: "
          f"{report['all_citations_valid']}/{report['answered']}; cut off by the token limit: {report['truncated']}; "
          f"mean coverage {report['mean_coverage']}; reported costs: {report['reported_costs']}")
    _print_llm_report(report)
    print(f"Report written to {write_report(report, PROJECT_ROOT / 'eval' / 'reports' / 'c0-latest.json')}")
    return 0


def cmd_sandbox_build(args) -> int:
    from eai.sandbox import build_sandbox

    cfg = load_settings(args.config).sandbox
    report = build_sandbox(cfg.database, cfg.scripts)
    print(f"Built the {cfg.system} sandbox at {report.database}: {report.statements} statements run, "
          f"{len(report.skipped)} left out ({', '.join(sorted(set(report.skipped))) or 'none'}).")
    _print_table([["table or view", "rows"], *([k, str(v)] for k, v in report.counts.items())])
    return 0


def cmd_mcp(args) -> int:
    """Serve one MCP server over stdio, for an IDE or another MCP client. Nothing else may go to stdout."""
    import logging

    from eai.mcp import build_server

    logging.basicConfig(stream=sys.stderr, level=logging.WARNING)
    build_server(args.server, load_settings(args.config)).run(transport="stdio", show_banner=False)
    return 0


def _show(event: dict) -> None:
    """One progress line per workflow event (flushed, so a watching script sees it at once)."""
    e = event.get("event")
    if e == "start":
        line = f"[start] thread {event['thread_id']}" + (f", resuming at {event['next']}" if event.get("resumed") else "")
    elif e == "plan":
        line = f"[plan] ({event['source']}) " + " | ".join(f"{s['id']} {s['agent']}: {s['goal'][:90]}" for s in event["steps"])
    elif e == "step":
        line = f"[step {event['step']}] {event['agent']}: {event['goal'][:120]}"
    elif e == "tool_result":
        line = f"    {event['tool']}({json.dumps(event['args'])[:100]}) -> {event['summary']}"
    elif e == "contradiction":
        line = f"[check] {event['kind']}: {event['subject']} (graph: {event['graph'][:80]}; database: {event['sandbox'][:80]})"
    elif e == "replan":
        line = f"[replan] ({event['how']}) added {[s['id'] + ' ' + s['agent'] for s in event['added']]}, dropped {event['dropped']}"
    elif e == "verify":
        line = f"[verify] passed={event['passed']} by {event['checked_by']}" + (f" problems={event['problems']}" if event["problems"] else "")
    elif e == "ticket":
        line = f"[ticket] {event.get('id') or event.get('error')}" + (f" ({event.get('status')})" if event.get("status") else "")
    elif e == "node_done":
        line = f"  done: {event['node']}"
    else:
        return
    print(line, flush=True)


def cmd_agent(args) -> int:
    """Run the agent team on a question, or resume a stopped run by its thread ID."""
    import asyncio
    import os

    from eai.agents import AgentService, ThreadError
    from eai.runtime import build_runtime

    settings = load_settings(args.config)
    rt = build_runtime(settings)

    async def go() -> dict:
        async with AgentService.open(settings, rt) as svc:
            armed = False
            stream = svc.stream(thread_id=args.resume, resume=True) if args.resume else \
                svc.stream(args.question, [args.system] if args.system else None, args.allow_actions, args.thread)
            async for event in stream:
                if armed:  # the node named by --crash-after is checkpointed; die like a killed process would
                    print(f"[crash] killing the process after '{args.crash_after}' (exit 137, no clean-up)", flush=True)
                    os._exit(137)
                _show(event)
                if args.crash_after and event.get("event") == "node_done" and event["node"] == args.crash_after:
                    armed = True
                if event.get("event") == "done":
                    return await svc.values(event["thread_id"])
        return {}

    try:
        state = asyncio.run(go())
    except ThreadError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    finally:
        rt.close()
    answer = state.get("answer") or {}
    print("\n" + (answer.get("text") or "(no answer)"))
    llm = answer.get("llm", {})
    print(f"\nverified={answer.get('verified')} replans={answer.get('replans')} tool calls={answer.get('tool_calls')} "
          f"model calls={llm.get('model_calls')} served by={llm.get('served_by')} "
          f"reported cost={llm.get('reported_cost_total')} (calls without cost information: "
          f"{llm.get('calls_without_cost_information')}) thread={state.get('thread_id')}")
    if args.out:
        Path(args.out).write_text(json.dumps(state, indent=2, default=str), encoding="utf-8")
        print(f"State written to {args.out}")
    return 0


def cmd_agent_graph(args) -> int:
    from eai.agents.graph import build_graph, mermaid

    text = mermaid(build_graph(ctx=None))
    out = Path(args.out)
    out.write_text("# Agent workflow (generated by `eai agent-graph`)\n\n```mermaid\n" + text + "\n```\n", encoding="utf-8")
    print(f"Wrote {out}")
    return 0


def cmd_agent_eval(args) -> int:
    import asyncio

    from eai.agents import AgentService
    from eai.eval.agents import compare, load_questions
    from eai.runtime import build_runtime

    settings = load_settings(args.config)
    rt = build_runtime(settings)
    questions = load_questions(Path(args.queries), [q for q in args.questions.split(",") if q] or None)

    async def go():
        async with AgentService.open(settings, rt) as svc:
            return await compare(svc, questions, tuple(c.strip().upper() for c in args.configs.split(",")))

    try:
        report = asyncio.run(go())
    finally:
        rt.close()
    rows = [["id", "config", "expected", "cites ok", "coverage", "verified", "replans", "tools", "model calls", "s"]]
    for r in report["results"]:
        rows.append([r["id"], r["config"], str(r["expected_found"]), str(r["citations_valid"]), str(r["coverage"]),
                     str(r["verified"]), str(r["replans"]), str(r["tool_calls"]), str(r["model_calls"]), str(r["seconds"])])
    _print_table(rows)
    print(json.dumps(report["summary"], indent=1))
    out = PROJECT_ROOT / "eval" / "reports" / "agents-latest.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(f"Report written to {out}")
    return 0


def cmd_serve(args) -> int:
    import uvicorn

    uvicorn.run("eai.api.main:app", host=args.host, port=args.port, reload=False)
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # a Windows console cannot print every character a model writes
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    parser = argparse.ArgumentParser(prog="eai", description="Enterprise AI Assistant")
    parser.add_argument("--config", default=None, help="path to settings.yaml")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("ingest", help="index every configured source").set_defaults(func=cmd_ingest)

    s = sub.add_parser("search", help="search the index")
    s.add_argument("query")
    s.add_argument("--k", type=int, default=8)
    s.add_argument("--mode", default=None, choices=["bm25", "vector", "hybrid", "hybrid_rerank"])
    s.add_argument("--rewrite", dest="rewrite", action="store_true", default=None)
    s.add_argument("--no-rewrite", dest="rewrite", action="store_false")
    s.add_argument("--system", default=None, help="search only this system (see config/settings.yaml)")
    s.add_argument("--auto-scope", action="store_true", help="let the router guess the system")
    s.add_argument("--after", action="append", default=[], metavar="QUESTION",
                   help="an earlier question in the conversation (repeat, oldest first); used with --auto-scope")
    s.set_defaults(func=cmd_search)

    i = sub.add_parser("impact", help="what depends on a code or data object")
    i.add_argument("node", help="node name or ID, for example owners.telephone")
    i.add_argument("--depth", type=int, default=8)
    i.add_argument("--schema-only", action="store_true", help="only what may break, not data lineage")
    i.set_defaults(func=cmd_impact)

    e = sub.add_parser("eval-retrieval", help="Recall@k on the labelled queries")
    e.add_argument("--queries", default=str(PROJECT_ROOT / "eval" / "retrieval_queries.jsonl"))
    e.add_argument("--k", type=int, default=5)
    e.add_argument("--out", default=None)
    e.add_argument("--scope", default="all", choices=["all", "labelled", "routed"],
                   help="all systems; each query's labelled system; or the system the router guesses")
    e.add_argument("--ignore-history", action="store_true",
                   help="route each question alone, ignoring the earlier questions a query file gives")
    e.set_defaults(func=cmd_eval)

    from eai.eval.c0 import DEFAULT_QUESTIONS

    default_queries = str(PROJECT_ROOT / "eval" / "retrieval_queries.jsonl")
    m = sub.add_parser("llm-select", help="compare free OpenRouter models on the same C0 questions")
    m.add_argument("--candidates", required=True,
                   help="comma-separated models: 'openrouter:<vendor/model:free>', 'gemini:<model>' "
                        "(a bare ':free' ID means OpenRouter)")
    m.add_argument("--questions", default=",".join(DEFAULT_QUESTIONS[:4]), help="comma-separated query IDs")
    m.add_argument("--queries", default=default_queries)
    m.set_defaults(func=cmd_llm_select)

    c = sub.add_parser("c0-check", help="Phase 1 gate: C0 answers with the pinned free model, citations checked")
    c.add_argument("--questions", default=",".join(DEFAULT_QUESTIONS), help="comma-separated query IDs")
    c.add_argument("--queries", default=default_queries)
    c.set_defaults(func=cmd_c0_check)

    b = sub.add_parser("sandbox", help="the read-only demo database the data tools query")
    b.add_argument("action", choices=["build"])
    b.set_defaults(func=cmd_sandbox_build)

    from eai.mcp.servers import SERVERS

    mc = sub.add_parser("mcp", help="serve one of the MCP tool servers over stdio")
    mc.add_argument("server", choices=SERVERS)
    mc.set_defaults(func=cmd_mcp)

    a = sub.add_parser("agent", help="Phase 2: ask the agent team (supervisor, specialists, verifier)")
    a.add_argument("question", nargs="?", default=None)
    a.add_argument("--system", default=None, help="limit the search to one system")
    a.add_argument("--allow-actions", action="store_true", help="let the Action agent draft a change ticket")
    a.add_argument("--thread", default=None, help="thread ID for the checkpoints (default: a new one)")
    a.add_argument("--resume", default=None, metavar="THREAD", help="continue a stopped run from its last checkpoint")
    a.add_argument("--crash-after", default=None, metavar="NODE",
                   help="demo: kill the process right after this node is checkpointed (e.g. impact_analyst)")
    a.add_argument("--out", default=None, help="write the final state as JSON")
    a.set_defaults(func=cmd_agent)

    ag = sub.add_parser("agent-graph", help="write the agent workflow as a Mermaid diagram")
    ag.add_argument("--out", default=str(PROJECT_ROOT / "docs" / "agent-graph.md"))
    ag.set_defaults(func=cmd_agent_graph)

    ae = sub.add_parser("agent-eval", help="compare C1 (one agent) with C2 (the team) on the same questions")
    ae.add_argument("--queries", default=str(PROJECT_ROOT / "eval" / "agent_queries.jsonl"))
    ae.add_argument("--questions", default="", help="comma-separated IDs (default: all)")
    ae.add_argument("--configs", default="C1,C2")
    ae.set_defaults(func=cmd_agent_eval)

    v = sub.add_parser("serve", help="run the API")
    v.add_argument("--host", default="127.0.0.1")
    v.add_argument("--port", type=int, default=8000)
    v.set_defaults(func=cmd_serve)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
