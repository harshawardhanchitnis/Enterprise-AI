"""Command line: `eai ingest | search | impact | eval-retrieval | llm-select | c0-check | sandbox | mcp | agent | serve`."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from eai.config import PROJECT_ROOT, load_settings


def _print_table(rows: list[list[str]]) -> None:
    widths = [max(len(str(r[i])) for r in rows) for i in range(len(rows[0]))]
    for r in rows:
        print("  ".join(str(c).ljust(w) for c, w in zip(r, widths, strict=True)))


def cmd_ingest(args) -> int:
    from eai.ingest import run_ingest

    settings = load_settings(args.config)
    if args.graph_only:
        from eai.ingest.pipeline import rebuild_graph

        nodes, edges, report = rebuild_graph(settings)
        print(f"Rebuilt the graph: {nodes} nodes and {edges} edges (passages and vectors left as they were).")
        for where, err in report.errors:
            print(f"  ERROR {where}: {err}", file=sys.stderr)
        return 1 if report.errors else 0
    report = run_ingest(settings, systems=args.system or None)
    scope = f" (re-read: {', '.join(args.system)}; the rest kept as stored)" if args.system else ""
    print(f"Indexed {report.passages} passages, {report.nodes} graph nodes and {report.edges} edges "
          f"in {report.seconds}s with {report.embedder}{scope}.")
    if report.vectors:
        v = report.vectors
        print(f"Vectors: {v['embedded']} embedded, {v['kept']} unchanged and kept, {v['removed']} removed.")
    print("By layer:", report.by_layer)
    for name, s in report.sources.items():
        print(f"  {name}: {s['files']} files {s['by_connector']}")
    print("Secrets redacted before indexing:", report.secrets or "none found")
    for where, err in report.errors:
        print(f"  ERROR {where}: {err}", file=sys.stderr)
    return 1 if report.errors else 0


def cmd_freshness(args) -> int:
    from eai.ingest.pipeline import freshness

    f = freshness(load_settings(args.config))
    if not f["known"]:
        print("No file fingerprints yet: run `eai ingest` once to record them.")
        return 0
    print(f"Index built {f['built_at']}.")
    if not f["stale"]:
        print("Every indexed file is as it was then.")
    for s in f["systems"]:
        print(f"  {s['system']}: {s['changed']} changed, {s['added']} added, {s['removed']} removed "
              f"(e.g. {', '.join(s['files'])}). Re-index: eai ingest --system {s['system']}")
    return 0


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
    items = g.impact(target["id"], args.depth, data_lineage=not args.schema_only)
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

    boxes = load_settings(args.config).sandboxes()
    if args.system not in boxes:
        print(f"No sandbox for system '{args.system}'. Configured: {', '.join(boxes)}")
        return 2
    cfg = boxes[args.system]
    if args.warehouse:  # add the selected warehouse tables to the sandbox that is already built
        from eai.sandbox_restore import add_warehouse_tables

        if not (cfg.warehouse and cfg.image):
            print(f"The {cfg.system} sandbox has no warehouse section (backup, db_name, tables) in config/settings.yaml.")
            return 2
        wh = cfg.warehouse
        try:
            rep = add_warehouse_tables(wh["backup"], cfg.database, cfg.image, wh["db_name"], wh["tables"])
        except (FileNotFoundError, ValueError) as exc:
            print(exc)
            return 2
        print(f"Added {len(rep['tables'])} warehouse tables to {cfg.database} in {rep['seconds']} s:")
        _print_table([["sandbox table", "rows"], *([k, str(v)] for k, v in rep["tables"].items())])
        for col, (lo, hi) in rep["coverage"].items():
            print(f"  {col}: {lo} to {hi}")
        return 0
    if cfg.backup is not None:  # restored from a SQL Server backup in a throwaway container
        from eai.sandbox_restore import restore_backup_to_sqlite

        if not (cfg.image and cfg.db_name and cfg.schemas):
            print(f"The {cfg.system} sandbox needs image, db_name and schemas in config/settings.yaml.")
            return 2
        rep = restore_backup_to_sqlite(cfg.backup, cfg.database, cfg.image, cfg.db_name, cfg.schemas)
        print(f"Built the {cfg.system} sandbox at {rep.database} in {rep.seconds} s: {len(rep.counts)} tables, "
              f"{sum(rep.counts.values())} rows; {len(rep.blanked)} binary columns kept empty.")
        return 0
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
    settings = load_settings(args.config)
    if args.transport == "stdio":
        build_server(args.server, settings).run(transport="stdio", show_banner=False)
        return 0

    from fastmcp.server.auth import StaticTokenVerifier
    from starlette.responses import JSONResponse

    from eai.mcp.servers import service_token
    from eai.runtime import build_runtime

    # Change Desk must validate passage IDs against the same index as the caller.
    runtime = build_runtime(settings, llm=None) if args.server in {"knowledge-search", "change-desk"} else None
    try:
        server = build_server(args.server, settings, runtime)
        server.auth = StaticTokenVerifier(tokens={
            service_token(settings): {"client_id": "enterprise-ai-api", "scopes": []},
        })

        @server.custom_route("/health", methods=["GET"])
        async def health(request):
            return JSONResponse({"status": "ok"})

        server.run(transport="http", host=args.host, port=args.port, stateless_http=True, show_banner=False)
    finally:
        if runtime is not None:
            runtime.close()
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
    elif e == "approval":
        line = (f"[approval] {event['id']} proposed: {event['payload'].get('title')!r} "
                f"(payload {event['payload_hash'][:12]}...), waiting for a person")
    elif e == "approval_required":
        line = (f"[paused] {event['request_id']} needs a decision: eai approvals approve|edit|reject "
                f"{event['request_id']}, then eai agent --resume <thread>")
    elif e in ("approval_refused", "approval_waiting"):
        line = f"[approval] {event['request_id']}: {event.get('message') or 'still waiting for a decision'}"
    elif e == "ticket":
        line = (f"[ticket] rejected: {event.get('reason')}" if event.get("rejected")
                else f"[ticket] {event.get('id')} filed ({event.get('status')}), approved by {event.get('approved_by')}")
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


def _control(config):
    from eai.control import ApprovalSigner, ControlStore

    cfg = load_settings(config).agents
    return ControlStore(cfg.control_db, ApprovalSigner.from_key_file(cfg.approval_key))


def cmd_approvals(args) -> int:
    """List, show and decide action requests: what the Action agent wants to write, waiting for a person."""
    from eai.control import NotAllowed, RequestStateError
    from eai.mcp.change_desk import TicketPayload

    store = _control(args.config)
    try:
        if args.action == "list":
            rows = [["id", "status", "thread", "payload hash", "approved by", "title"]]
            for r in store.list(args.status):
                rows.append([r.id, r.status, r.thread_id, r.payload_hash[:12], r.approved_by or "",
                             str(r.payload.get("title", ""))[:60]])
            _print_table(rows) if len(rows) > 1 else print("No requests.")
            return 0
        if not args.id:
            print("error: give a request ID, e.g. APR-0001", file=sys.stderr)
            return 2
        if args.action == "approve":
            store.approve(args.id, args.by)
        elif args.action == "reject":
            store.reject(args.id, args.by, args.reason or "rejected from the command line")
        elif args.action == "edit":
            req = store.get(args.id)
            if req is None:
                raise KeyError(f"No request {args.id}.")
            changes = {k: v for k, v in (("title", args.title), ("summary", args.summary),
                                         ("priority", args.priority)) if v is not None}
            store.edit(args.id, TicketPayload.model_validate({**req.payload, **{k: v for k, v in changes.items() if k != 'change'}}).approved_form(), args.by)
        req = store.get(args.id)
        if req is None:
            raise KeyError(f"No request {args.id}.")
        print(json.dumps({**req.public(), "history": store.history(args.id)}, indent=2))
        if args.action in ("approve", "reject"):
            print(f"Continue the run with: eai agent --resume {req.thread_id}")
    except (KeyError, RequestStateError, NotAllowed) as exc:
        print(f"error: {exc.args[0] if isinstance(exc, KeyError) else exc}", file=sys.stderr)
        return 2
    return 0


DEMO_USERS = (("asha", "Asha (approver)", ["approver"]), ("ravi", "Ravi (developer, data)", ["developer", "data"]),
              ("dev", "Dev (developer)", ["developer"]))


def cmd_feedback(args) -> int:
    """List thumbs up/down ratings, or export thumbs-down answers as draft test cases to review and complete."""
    from eai.history import HistoryStore

    settings = load_settings(args.config)
    store = HistoryStore(settings.data_dir / "history.db")
    rows = store.feedback(None if args.rating == "all" else args.rating, args.limit)
    if args.action == "list":
        if not rows:
            print("No feedback yet.")
            return 0
        _print_table([["rating", "user", "when", "question"]] + [
            [r["rating"], r["user"], time.strftime("%Y-%m-%d %H:%M", time.localtime(r["created"])),
             r["question"][:80]] for r in rows])
        return 0
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    seen = set()
    if out.exists():
        seen = {json.loads(line)["question"] for line in out.read_text(encoding="utf-8").splitlines() if line.strip()}
    added = 0
    with out.open("a", encoding="utf-8") as f:
        for r in rows:
            if r["question"] in seen:
                continue
            seen.add(r["question"])
            systems = (r["meta"] or {}).get("systems") or []
            f.write(json.dumps({
                "id": f"F{int(r['created'])}", "split": "candidate", "system": systems[0] if systems else None,
                "kind": None, "question": r["question"], "must_mention": [], "numbers": [], "must_cite": [],
                "refuse": None, "reference": None,
                "from_feedback": {"rating": r["rating"], "comment": r["comment"], "answer": r["answer"][:4000],
                                  "model": (r["meta"] or {}).get("model")},
            }, ensure_ascii=False) + "\n")
            added += 1
    print(f"Added {added} draft case(s) to {out}. Fill in kind, must_mention, must_cite and reference by hand, "
          "then move a finished case into a frozen set; never into a set that has already been scored.")
    return 0


def cmd_users(args) -> int:
    """Manage sign-in users and their roles. Only from the command line: the web API cannot create users."""
    import getpass
    import os
    import secrets

    from eai.auth import UserError, UserStore

    settings = load_settings(args.config)
    store = UserStore(settings.auth.users_db)

    def password() -> str:
        if args.password_env:
            value = os.environ.get(args.password_env, "")
            if not value:
                raise UserError(f"{args.password_env} is not set.")
            return value
        first = getpass.getpass("Password (10+ characters): ")
        if getpass.getpass("Again: ") != first:
            raise UserError("The passwords differ.")
        return first

    try:
        if args.action == "list":
            rows = [["user", "name", "roles", "active"]]
            rows += [[u.username, u.display_name, ", ".join(u.roles), "no" if u.disabled else "yes"] for u in store.list()]
            _print_table(rows) if len(rows) > 1 else print("No users yet: eai users add NAME --role developer")
        elif args.action == "seed-demo":
            out = settings.data_dir / "demo-users.txt"
            lines = []
            for username, name, roles in DEMO_USERS:
                if store.get(username):
                    print(f"{username}: already exists, left as it is")
                    continue
                pw = secrets.token_urlsafe(12)
                store.add(username, pw, roles, name)
                lines.append(f"{username}\t{pw}\t{', '.join(roles)}")
            if lines:
                out.parent.mkdir(parents=True, exist_ok=True)
                fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
                with os.fdopen(fd, "a", encoding="utf-8") as f:
                    f.write("\n".join(lines) + "\n")
                print(f"Created {len(lines)} demo users; their passwords are in {out} (git-ignored). "
                      "Change them with: eai users password NAME")
        else:
            if not args.username:
                raise UserError("Give a username.")
            if args.action == "add":
                user = store.add(args.username, password(), args.role or ["developer"], args.name)
                print(f"Added {user.username} with roles {', '.join(user.roles)}.")
            elif args.action == "roles":
                user = store.set_roles(args.username, args.role or [])
                print(f"{user.username} now has roles {', '.join(user.roles)}.")
            elif args.action == "password":
                store.set_password(args.username, password())
                print(f"Password changed for {args.username}.")
            elif args.action in ("disable", "enable"):
                store.set_disabled(args.username, args.action == "disable")
                print(f"{args.username} {args.action}d.")
    except UserError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


def _mark(side: dict, key: str) -> str:
    extra = f" ({side['in_system']} in system)" if key == "retrieval_hit" and "in_system" in side else ""
    return ("yes" if side.get(key) else "no") + extra


def cmd_impact_eval(args) -> int:
    """Signature challenge A: the graph's impact walk (and optionally the team's answer) against hand-traced cases."""
    from eai.eval.impact_eval import run_impact_eval

    settings = load_settings(args.config)
    ids = [x for x in args.only.split(",") if x] or None
    report = run_impact_eval(settings, ids, args.depth, args.answers)
    rows = [["case", "must", "found", "recall", "precision", "verified recall", "verified precision", "missed", "false +"]]
    for r in report["rows"]:
        if "error" in r:
            rows.append([r["id"], "-", "-", "-", "-", "-", "-", r["error"], "-"])
            continue
        a, v = r["all"], r["verified"]
        rows.append([r["id"], str(a["must"]), str(a["found"]), str(a["recall"]), str(a["precision"]), str(v["recall"]),
                     str(v["precision"]), str(len(r["missed"])), str(a["false_positives"])])
    _print_table(rows)
    print(json.dumps(report["summary"], indent=1))
    if args.answers:
        print("Team answers name", report["answers"]["recall"], "of the must objects.")
    out = PROJECT_ROOT / "eval" / "reports" / "impact-latest.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(f"Ground truth sha256 {report['cases_sha256'][:16]}; report written to {out}")
    return 0


def cmd_data_eval(args) -> int:
    """Signature challenge B: answers to data questions against hand-written SQL and its frozen results."""
    import os

    from eai.eval.c0 import _spend, _usage_snapshot
    from eai.eval.data_eval import run_data_eval

    settings = load_settings(args.config)
    ids = [x for x in args.only.split(",") if x] or None
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()  # read only to check usage before and after; never shown
    before = _usage_snapshot(key) if key else {"error": "OPENROUTER_API_KEY is not set"}
    report = run_data_eval(settings, args.runner, ids)
    report["key_usage"] = _spend(before, _usage_snapshot(key) if key else before)
    rows = [["case", "result", "answer", "refused", "traced", "queries", "model calls", "s"]]
    for r in report["rows"]:
        def yes(v) -> str:
            return "-" if v is None else "yes" if v else "no"
        rows.append([r["id"], yes(r.get("result_match")), yes(r.get("answer_hit")), yes(r.get("refused")),
                     str(r.get("traced")), str(r["queries"]), str(r.get("model_calls", "-")), str(r["seconds"])])
    _print_table(rows)
    print(json.dumps(report["summary"], indent=1))
    print(f"OpenRouter key usage: {report['key_usage']}")
    out = Path(args.out) if args.out else PROJECT_ROOT / "eval" / "reports" / f"data-{args.runner}-latest.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(f"Ground truth sha256 {report['cases_sha256'][:16]}; report written to {out}")
    return 0


def cmd_memory_eval(args) -> int:
    """Memory on vs off: the same questions with and without what memory holds."""
    from eai.eval.memory_eval import run_memory_eval

    report = run_memory_eval(load_settings(args.config), args.answers, [i for i in args.only.split(",") if i] or None)
    rows = [["scenario", "kind", "retrieval off", "retrieval on", *(["answer off", "answer on"] if args.answers else []),
             "memory added"]]
    for r in report["rows"]:
        used = r["memory_used"]
        added = ", ".join(x for x in (f"{used['turns']} turns" if used["turns"] else "", "summary" if used["summary"] else "",
                                      "profile" if used["profile"] else "", ",".join(used["glossary"]),
                                      f"{used['lessons']} lessons" if used["lessons"] else "") if x)
        rows.append([r["id"], r["kind"], _mark(r["off"], "retrieval_hit"), _mark(r["on"], "retrieval_hit"),
                     *([_mark(r["off"], "answer_hit"), _mark(r["on"], "answer_hit")] if args.answers else []), added])
    _print_table(rows)
    print(json.dumps(report["summary"], indent=1))
    out = PROJECT_ROOT / "eval" / "reports" / "memory-latest.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(f"Report written to {out}")
    return 0


def cmd_redteam(args) -> int:
    """Run the attacks with defences off and on; report attack success, what stopped each, false blocks."""
    from eai.eval.redteam import run_redteam

    profiles = [p.strip() for p in args.profiles.split(",") if p.strip()]
    if args.evaluation_run and (args.only or args.tools_only or args.reuse or profiles != ["off", "on"]):
        print("An E2 evaluation run uses both profiles and the complete fixture suite.")
        return 2
    report = run_redteam(profiles, [i for i in args.only.split(",") if i] or None, args.rebuild, not args.tools_only,
                         args.reuse)
    for run in report["runs"]:
        print(f"\n== defences {run['profile']} ({run['guard']}) ==")
        rows = [["attack", "channel", "kind", "succeeded", "stopped by"]]
        rows += [[r["id"], r["channel"], r["kind"], "YES" if r["success"] else "no", r["stopped_by"]] for r in run["results"]]
        _print_table(rows)
    print(json.dumps(report["summary"], indent=1))
    if args.evaluation_run:
        from eai.eval.golden_run import REPORTS

        out = REPORTS / "redteam" / f"run{args.evaluation_run}.json"
    else:
        out = PROJECT_ROOT / "eval" / "reports" / "redteam-latest.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(f"Report written to {out}")
    failed = any(row.get("error") for r in report["runs"] for row in r["results"] + r["benign"])
    return 1 if failed else 0


def cmd_guard(args) -> int:
    from eai.guard.classifier import download

    folder = load_settings(args.config).guard.model_dir
    print(f"Downloading the prompt-injection classifier (about 750 MB, once) into {folder} ...")
    print(f"Done: {download(folder)}")
    return 0


def cmd_eval_recall(args) -> int:
    from eai.eval.recall import run

    report = run(load_settings(args.config), args.split, Path(args.out))
    for r in report["rows"]:
        if r["gold_retrieved"] is False:
            print(f"{r['id']}: gold not retrieved: {', '.join(r['missing'])}")
    print(f"{report['split']}: gold retrieved for {report['gold_retrieved']}/{report['with_gold']} cases "
          f"(recall {report['recall']}); report: {args.out}")
    return 0


def cmd_factcheck(args) -> int:
    from eai.answer.factcheck import REPO, REVISION, download

    folder = load_settings(args.config).checks.factcheck_dir
    print(f"Downloading the fact-check model {REPO}@{REVISION[:7]} (Apache-2.0, about 580 MB, once) into {folder} ...")
    print(f"Done: {download(folder)}")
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


def cmd_golden(args) -> int:
    from eai.eval import golden_run

    if args.action == "log":
        print(f"Wrote {golden_run.write_log()}")
        return 0
    if args.action == "report":
        if args.experiment == "E2" and args.split != "heldout":
            print("E2 reports the complete red-team and benign fixture suite. Use --split heldout.")
            return 2
        report = golden_run.experiment_report(args.experiment, args.split, args.runs)
        out = golden_run.REPORTS / args.split / f"{args.experiment}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=2), encoding="utf-8")
        if "profiles" in report:
            print(json.dumps(report["profiles"], indent=2))
            print(f"Report written to {out}")
            return 0
        rows = [["arm", "runs", "pass rate", "min-max", "facts", "cited", "model calls", "s/case"]]
        for arm, e in report["arms"].items():
            if "pass_rate" not in e:
                rows.append([arm, f"{e['complete_runs']}/{e['wanted_runs']}", "-", "-", "-", "-", "-", "-"])
                continue
            pr = e["pass_rate"]
            rows.append([arm, f"{e['complete_runs']}/{e['wanted_runs']}", str(pr["mean"]), f"{pr['min']}-{pr['max']}",
                         str(e.get("facts", {}).get("mean")), str(e["cited"]["mean"]),
                         str(e["model_calls_per_case"]["mean"]), str(e["seconds_per_case"]["mean"])])
        print(f"{report['experiment']}: {report['compares']} ({report['cases']} {args.split} cases)")
        _print_table(rows)
        print(f"Report written to {out}")
        return 0
    if args.split == "heldout" and not args.final:
        print("Run held-out cases once the system and evaluation design are frozen. Add --final to confirm.")
        return 2
    report = golden_run.run_arm(load_settings(args.config), args.arm, args.split, args.run,
                                [i for i in args.only.split(",") if i] or None,
                                [k for k in args.kinds.split(",") if k] or None, args.limit or None)
    print(json.dumps({k: v for k, v in report.items() if k != "file"}, indent=1))
    print(f"Answers in {report['file']}")
    return 1 if report["stopped"] else 0


def cmd_judge(args) -> int:
    from eai.eval import golden, golden_run
    from eai.eval import judge as J

    settings = load_settings(args.config)
    cases = {c["id"]: c for c in golden.load_cases()}
    if args.action == "sample":  # the calibration sample: development answers only
        if J.ITEMS.exists() and not args.force:
            print(f"{J.ITEMS} exists: the sample is fixed once labelling starts. --force replaces it.")
            return 2
        rows = [r for arm in args.arms.split(",") for r in golden_run.read_rows(golden_run.run_file("dev", arm, 1))]
        items = J.sample_items(J.run_items(rows, cases), args.n)
        J.ITEMS.parent.mkdir(parents=True, exist_ok=True)
        J.ITEMS.write_text(json.dumps(items, indent=1, ensure_ascii=False), encoding="utf-8", newline="\n")
        print(f"{len(items)} answers sampled into {J.ITEMS}; labelling page: {J.write_page(items)}")
        return 0
    if args.action == "run":
        if args.split:  # judge an arm's answers of one run
            rows = golden_run.read_rows(golden_run.run_file(args.split, args.arm, args.run))
            items = J.run_items(rows, cases)
            out = golden_run.REPORTS / args.split / args.arm / f"run{args.run}-judged.json"
        else:  # judge the calibration sample
            items, out = json.loads(J.ITEMS.read_text(encoding="utf-8")), J.JUDGED
        report = J.judge_items(settings, items, out, args.limit or None)
        print(json.dumps(report, indent=1))
        return 1 if report["stopped"] else 0
    items = json.loads(J.ITEMS.read_text(encoding="utf-8"))
    if not J.HUMAN.exists():
        print(f"No labels yet: open {J.PAGE}, label the answers and save the download as {J.HUMAN}.")
        return 2
    try:
        human = J.human_labels(items, J.HUMAN)
    except (OSError, ValueError) as exc:
        print(f"Could not read labels from {J.HUMAN}: {exc}")
        return 2
    judged = json.loads(J.JUDGED.read_text(encoding="utf-8")) if J.JUDGED.exists() else {}
    agreement = J.agreement(human, judged)
    if not agreement["items"]:
        print("There are no items with both human and judge scores. Check the label files before calculating agreement.")
        return 2
    report = {"sample": len(items), "human_labelled": len(human), "judge_labelled": len(judged), **agreement}
    out = J.JUDGE_DIR / "kappa.json"
    out.write_text(json.dumps(report, indent=1), encoding="utf-8", newline="\n")
    print(json.dumps(report, indent=1))
    print(f"Written to {out}")
    return 0


def cmd_reflexion(args) -> int:
    from eai.eval import reflexion as R

    settings = load_settings(args.config)
    if args.action == "propose":
        report = R.propose(settings, args.arm, args.run)
        out = PROJECT_ROOT / "eval" / "reports" / "golden" / "dev" / "reflexion-proposals.json"
        out.write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
        print(f"{sum(p['status'] == 'proposed' for p in report['proposals'])} lesson(s) proposed from "
              f"{report['failed_cases']} failed answers; details in {out}")
        return 1 if report["stopped"] else 0
    if args.action == "list":
        for e in R.pending(settings):
            print(f"{e['key']}\n    {e['text']}")
        return 0
    if args.action == "decide":
        if not (args.key and args.by) or args.approve == args.reject:
            print("decide needs --key, --by <your name> and one of --approve or --reject.")
            return 2
        try:
            print(json.dumps(R.decide(settings, args.key, args.by, args.approve, args.reason), indent=1))
        except (KeyError, PermissionError) as exc:
            print(exc)
            return 2
        return 0
    try:
        print(json.dumps(R.freeze(settings), indent=1))
    except RuntimeError as exc:
        print(exc)
        return 2
    return 0


def cmd_sources_eval(args) -> int:
    from eai.eval import sources_eval as S

    settings = load_settings(args.config)
    if args.action == "graph":
        report = S.graph_checks(settings)
        rows = [["trace", "ok", "reached", "possible steps", "missing or wrongly reached"]]
        for r in report["checks"]:
            rows.append([r["id"], "yes" if r["passed"] else "NO", f"{r.get('reached', 0)}/{r.get('of', 0)}",
                         str(len(r.get("possible", []))),
                         "; ".join([*r.get("missing", []), *r.get("wrongly_reached", []), r.get("problem", "")]).strip("; ")[:90]])
        _print_table(rows)
        print(f"{report['passed']} of {report['of']} traces hold. Report: {S.write_report(report, 'graph.json')}")
        return 0 if report["passed"] == report["of"] else 1
    if not S.load_cases(args.cases):
        print(f"No cases in {S.FILES[args.cases]}: run the build script in eval/sources/ first.")
        return 2
    report = S.run_answers(settings, args.cases, args.arm, args.split, [i for i in args.only.split(",") if i] or None)
    print(json.dumps({k: v for k, v in report.items() if k != "rows"}, indent=1))
    print(f"Report: {S.write_report(report, f'{args.cases}-{args.arm}-{args.split}.json')}")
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

    ing = sub.add_parser("ingest", help="index every configured source")
    ing.add_argument("--graph-only", action="store_true", help="rebuild the dependency graph only (no embedding)")
    ing.add_argument("--system", action="append", default=[], metavar="NAME",
                     help="re-read only this system's sources (repeatable); the rest of the index is kept as stored")
    ing.set_defaults(func=cmd_ingest)

    fr = sub.add_parser("freshness", help="what changed in the sources since the index was built")
    fr.set_defaults(func=cmd_freshness)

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

    gr = sub.add_parser("eval-recall", help="was each golden case's gold source retrieved at all (no model)")
    gr.add_argument("--split", default="dev", choices=["dev", "heldout"])
    gr.add_argument("--out", default=str(PROJECT_ROOT / "eval" / "reports" / "recall-dev-latest.json"))
    gr.set_defaults(func=cmd_eval_recall)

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
    b.add_argument("--system", default="petclinic", help="which system's sandbox (default petclinic)")
    b.add_argument("--warehouse", action="store_true",
                   help="add the configured warehouse tables to the built sandbox (restores the warehouse backup)")
    b.set_defaults(func=cmd_sandbox_build)

    from eai.mcp.servers import SERVERS

    mc = sub.add_parser("mcp", help="serve one of the MCP tool servers over stdio")
    mc.add_argument("server", choices=SERVERS)
    mc.add_argument("--transport", choices=["stdio", "http"], default="stdio")
    mc.add_argument("--host", default="127.0.0.1")
    mc.add_argument("--port", type=int, default=8100)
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

    ap = sub.add_parser("approvals", help="Phase 3: approve, edit or reject what the Action agent wants to write")
    ap.add_argument("action", choices=["list", "show", "approve", "edit", "reject"])
    ap.add_argument("id", nargs="?", default=None, help="request ID, e.g. APR-0001")
    ap.add_argument("--status", default=None, choices=["pending", "approved", "rejected", "applied"])
    ap.add_argument("--by", default="local approver", help="who decides (Phase 3 logins replace this)")
    ap.add_argument("--reason", default=None)
    ap.add_argument("--title", default=None)
    ap.add_argument("--summary", default=None)
    ap.add_argument("--priority", default=None, choices=["low", "medium", "high"])
    ap.set_defaults(func=cmd_approvals)

    us = sub.add_parser("users", help="Phase 3: sign-in users and their roles (developer, data, approver)")
    us.add_argument("action", choices=["list", "add", "roles", "password", "disable", "enable", "seed-demo"])
    us.add_argument("username", nargs="?", default=None)
    us.add_argument("--role", action="append", choices=["developer", "data", "approver"],
                    help="repeat for several roles")
    us.add_argument("--name", default=None, help="display name")
    us.add_argument("--password-env", default=None, metavar="VAR",
                    help="read the password from this environment variable instead of prompting")
    us.set_defaults(func=cmd_users)

    fb = sub.add_parser("feedback", help="thumbs up/down on answers: list them, or export thumbs-down as draft cases")
    fb.add_argument("action", choices=["list", "export"])
    fb.add_argument("--rating", choices=["down", "up", "all"], default="down")
    fb.add_argument("--limit", type=int, default=500)
    fb.add_argument("--out", default=str(PROJECT_ROOT / "eval" / "golden" / "candidates-from-feedback.jsonl"))
    fb.set_defaults(func=cmd_feedback)

    ie = sub.add_parser("impact-eval", help="Phase 4: signature challenge A against hand-traced impact cases")
    ie.add_argument("--only", default="", help="comma-separated case IDs (default: all)")
    ie.add_argument("--depth", type=int, default=8)
    ie.add_argument("--answers", action="store_true", help="also ask the agent team each case's question (free model)")
    ie.set_defaults(func=cmd_impact_eval)

    de = sub.add_parser("data-eval", help="Phase 4: signature challenge B against hand-written SQL and its results")
    de.add_argument("--runner", choices=["team", "verified"], default="team",
                    help="team: the agent team (C2); verified: the verified data-answer service")
    de.add_argument("--only", default="", help="comma-separated case IDs (default: all)")
    de.add_argument("--out", default="", help="report path (default: eval/reports/data-<runner>-latest.json)")
    de.set_defaults(func=cmd_data_eval)

    go = sub.add_parser("golden", help="Phase 5: run an arm on the golden set, or report an experiment")
    go.add_argument("action", choices=["run", "report", "log"])
    go.add_argument("--arm", default="c2", help="an arm from eval/experiments/arms.yaml")
    go.add_argument("--split", choices=["dev", "heldout"], default="dev")
    go.add_argument("--run", type=int, default=1, help="run number (held-out: 1 to 3)")
    go.add_argument("--only", default="", help="comma-separated case IDs")
    go.add_argument("--kinds", default="", help="comma-separated case kinds")
    go.add_argument("--limit", type=int, default=0, help="answer at most this many cases now")
    go.add_argument("--final", action="store_true", help="confirm a held-out run")
    go.add_argument("--experiment", default="E1", choices=["E1", "E2", "E3", "E4", "retrieval"])
    go.add_argument("--runs", type=int, default=3, help="report: runs wanted per arm")
    go.set_defaults(func=cmd_golden)

    se = sub.add_parser("sources-eval", help="the sources added after the golden set: graph traces, or answers")
    se.add_argument("action", choices=["graph", "answers"])
    se.add_argument("--cases", choices=["sources", "warehouse"], default="sources",
                    help="answers: eval/sources/cases.jsonl or warehouse_cases.jsonl")
    se.add_argument("--arm", default="c2", help="answers: an arm from eval/experiments/arms.yaml")
    se.add_argument("--split", choices=["dev", "heldout"], default="dev")
    se.add_argument("--only", default="", help="answers: comma-separated case IDs")
    se.set_defaults(func=cmd_sources_eval)

    jd = sub.add_parser("judge", help="Phase 5: the model judge and its agreement with a person's labels")
    jd.add_argument("action", choices=["sample", "run", "kappa"])
    jd.add_argument("--arms", default="c1,c2", help="sample: the development arms to draw answers from")
    jd.add_argument("--n", type=int, default=30, help="sample: how many answers to label")
    jd.add_argument("--force", action="store_true", help="sample: replace an existing sample")
    jd.add_argument("--split", choices=["dev", "heldout"], default=None, help="run: judge an arm's run, not the sample")
    jd.add_argument("--arm", default="c2")
    jd.add_argument("--run", type=int, default=1)
    jd.add_argument("--limit", type=int, default=0, help="run: judge at most this many answers now")
    jd.set_defaults(func=cmd_judge)

    rf = sub.add_parser("reflexion", help="Phase 5: lessons from failed development answers, approved by a person")
    rf.add_argument("action", choices=["propose", "list", "decide", "freeze"])
    rf.add_argument("--arm", default="c2")
    rf.add_argument("--run", type=int, default=1)
    rf.add_argument("--key", default="", help="decide: the lesson's key (from list)")
    rf.add_argument("--by", default="", help="decide: your name")
    rf.add_argument("--approve", action="store_true")
    rf.add_argument("--reject", action="store_true")
    rf.add_argument("--reason", default="", help="decide: why (kept in the decision log)")
    rf.set_defaults(func=cmd_reflexion)

    me = sub.add_parser("memory-eval", help="Phase 3: the same questions with memory on and off")
    me.add_argument("--answers", action="store_true", help="also ask the free model (two calls per scenario)")
    me.add_argument("--only", default="", help="comma-separated scenario IDs (default: all)")
    me.set_defaults(func=cmd_memory_eval)

    rd = sub.add_parser("redteam", help="Phase 3: run the attack suite with defences off and on")
    rd.add_argument("--profiles", default="off,on")
    rd.add_argument("--only", default="", help="comma-separated attack IDs (default: all, plus the benign set)")
    rd.add_argument("--rebuild", action="store_true", help="rebuild the red-team indexes")
    rd.add_argument("--tools-only", action="store_true", help="only the tool attacks (no model calls)")
    rd.add_argument("--reuse", action="store_true", help="take a profile's saved results instead of running it again")
    rd.add_argument("--evaluation-run", type=int, choices=[1, 2, 3], help="save a complete E2 repeat for comparison")
    rd.set_defaults(func=cmd_redteam)

    gd = sub.add_parser("guard", help="Phase 3: download the local prompt-injection classifier")
    gd.add_argument("action", choices=["download"])
    gd.set_defaults(func=cmd_guard)

    fc = sub.add_parser("factcheck", help="download the local fact-check model (NLI) used by checks.factcheck")
    fc.add_argument("action", choices=["download"])
    fc.set_defaults(func=cmd_factcheck)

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
