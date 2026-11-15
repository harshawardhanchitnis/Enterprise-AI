"""Run the existing application on loopback with isolated synthetic data for browser verification.

This is a test configuration of eai.api.main.create_app and the normal built web client.
It uses no LLM and no external account, and does not change the main index/database/auth settings.
"""

import argparse
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import uvicorn
from starlette.staticfiles import StaticFiles

from eai.api.main import create_app
from eai.config import PROJECT_ROOT, load_settings
from eai.ingest import run_ingest
from eai.retrieval.embed import HashEmbedder
from eai.runtime import build_runtime
from eai.sandbox import build_sandbox


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18741)
    parser.add_argument("--all-sources", action="store_true", help="Use the existing full index and built sandboxes")
    parser.add_argument("--work-dir", type=Path, default=PROJECT_ROOT / "data/verification" / ("browser-" + uuid4().hex[:8]))
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("Choose a non-privileged local port between 1024 and 65535.")
    args.work_dir.mkdir(parents=True, exist_ok=False)
    here = args.work_dir.resolve()

    def sqlite(name):
        return "sqlite:///" + (here / name).as_posix()

    source = load_settings()
    cfg = replace(source, data_dir=here, index_dir=here / "index", graph_db_url=sqlite("graph.db"),
        sources=[s for s in source.sources if s.system == "commerceops"],
        sandbox=replace(source.sandboxes()["commerceops"], database=here / "warehouse.db"), extra_sandboxes=[],
        retrieval=replace(source.retrieval, embedder="hash", reranker="none", vector_store="local"),
        llm=replace(source.llm, provider="none"),
        auth=replace(source.auth, required=False, key=here / "auth.key", users_db=here / "users.db"),
        agents=replace(source.agents, checkpoints=sqlite("checkpoints.db"), change_desk=here / "desk.db",
                       control_db=here / "control.db", approval_key=here / "approval.key"),
        memory=replace(source.memory, enabled=False), guard=replace(source.guard, classifier=False))
    if args.all_sources:
        cfg = replace(cfg, data_dir=source.data_dir, index_dir=source.index_dir, graph_db_url=source.graph_db_url,
                      sources=source.sources, sandbox=source.sandbox, extra_sandboxes=source.extra_sandboxes,
                      retrieval=source.retrieval)
        runtime = build_runtime(cfg, llm=None, reranker=None)
    else:
        build_sandbox(cfg.sandbox.database, cfg.sandbox.scripts)
        result = run_ingest(cfg, embedder=HashEmbedder())
        if result.errors:
            raise RuntimeError(str(result.errors))
        runtime = build_runtime(cfg, embedder=HashEmbedder(), llm=None, reranker=None)
    app = create_app(runtime)
    app.mount("/", StaticFiles(directory=PROJECT_ROOT / "apps/web/dist", html=True))
    print(f"Existing app, isolated test configuration: http://127.0.0.1:{args.port}; data: {here}", flush=True)
    try:
        uvicorn.run(app, host="127.0.0.1", port=args.port)
    finally:
        runtime.close()
        runtime.graph.engine.dispose()


if __name__ == "__main__":
    main()
