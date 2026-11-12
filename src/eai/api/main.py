"""FastAPI gateway. Phase 1 endpoints:

  GET  /api/health                      liveness
  GET  /api/status                      index, graph and model status
  POST /api/search                      hybrid search (any mode), for the retrieval playground and tests
  POST /api/chat                        baseline C0 answer, streamed as Server-Sent Events
  GET  /api/passage?id=...              one passage by its ID (citations open this)
  GET  /api/graph/search?q=...          find graph nodes by name
  GET  /api/graph/node?id=...           a node with its incoming and outgoing edges
  GET  /api/graph/impact?id=...         what depends on a node ("what breaks if I change it?")
  GET  /api/graph/dependencies?id=...   what a node depends on

Phase 2 (the agent team, see eai/agents):

  POST /api/agent                       ask the team; Server-Sent Events: start, plan, step, tool_call,
                                        tool_result, finding, contradiction, replan, draft, verify, ticket,
                                        answer, done (and node_done after every checkpointed node)
  POST /api/agent/resume                continue a stopped run from its last checkpoint, by thread ID
  GET  /api/agent/state?thread_id=...   a run's saved state: plan, findings, trace, answer, next node

Streams stop when the browser disconnects: the generator is cancelled, which also cancels the
model request.
"""

from __future__ import annotations

import json
from collections import Counter
from contextlib import AsyncExitStack, asynccontextmanager

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

from eai import __version__
from eai.answer.service import passage_summary
from eai.config import load_settings
from eai.retrieval.hybrid import MODES
from eai.runtime import Runtime, build_runtime


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    top_k: int | None = Field(default=None, ge=1, le=50)
    mode: str | None = None
    rewrite: bool | None = None
    systems: list[str] | None = None  # scope the search to these systems (see /api/status); default all
    auto_scope: bool | None = None  # guess the system when none is given; default from the config
    context: list[str] = Field(default_factory=list, max_length=20)  # earlier questions, oldest first


class ChatMessage(BaseModel):
    role: str
    content: str = Field(max_length=8000)


class AgentRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    systems: list[str] | None = None
    allow_actions: bool = False  # let the Action agent draft a change ticket (a draft only; nothing is applied)
    thread_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_.-]{1,64}$")


class ResumeRequest(BaseModel):
    thread_id: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,64}$")


class ChatRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    history: list[ChatMessage] = Field(default_factory=list)
    top_k: int | None = Field(default=None, ge=1, le=20)
    mode: str | None = None
    systems: list[str] | None = None
    auto_scope: bool | None = None


def create_app(runtime: Runtime | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        from eai.agents import AgentService

        if runtime is None:
            app.state.rt = build_runtime(load_settings())
        else:
            app.state.rt = runtime
        async with AsyncExitStack() as stack:
            app.state.agents = await stack.enter_async_context(AgentService.open(app.state.rt.settings, app.state.rt))
            yield
        app.state.rt.close()

    app = FastAPI(title="Enterprise AI Assistant API", version=__version__, lifespan=lifespan)
    origins = runtime.settings.cors_origins if runtime else load_settings().cors_origins
    app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["*"], allow_headers=["*"])

    def rt() -> Runtime:
        return app.state.rt

    def check_mode(mode: str | None) -> None:
        if mode is not None and mode not in MODES:
            raise HTTPException(422, f"mode must be one of {list(MODES)}")

    def scope(question: str, systems: list[str] | None, auto: bool | None,
              earlier: list[str] | None = None) -> tuple[set[str] | None, dict]:
        try:
            return rt().scope(question, systems, auto, earlier)
        except KeyError as exc:
            raise HTTPException(422, str(exc.args[0])) from exc

    @app.get("/api/health")
    def health():
        return {"status": "ok", "version": __version__}

    @app.get("/api/status")
    def status():
        r = rt()
        cfg = r.settings.retrieval
        return {
            "version": __version__,
            "config_version": r.settings.version,
            "index": {
                "passages": len(r.store),
                "by_layer": dict(Counter(p.layer for p in r.store.passages)),
                "vectors": r.retriever.vectors.count() if r.retriever.vectors else 0,
                "built_at": r.manifest.get("built_at"),
                "sources": r.manifest.get("sources", {}),
            },
            "systems": r.settings.systems(),
            "graph": r.graph.stats(),
            "retrieval": {
                "modes": list(MODES),
                "default_mode": cfg.default_mode,
                "embedder": r.retriever.embedder.name if r.retriever.embedder else None,
                "reranker": r.retriever.reranker.name if r.retriever.reranker else None,
                "query_rewrite": cfg.query_rewrite,
                "auto_scope": cfg.auto_scope,
            },
            "llm": {"provider": r.settings.llm.provider, "model": r.answers.model_name},
        }

    @app.post("/api/search")
    def search(req: SearchRequest):
        check_mode(req.mode)
        sources, how = scope(req.query, req.systems, req.auto_scope, req.context)
        res = rt().retriever.search(req.query, req.top_k, req.mode, req.rewrite, sources)
        return {"query": res.query, "mode": res.mode, "rewritten": res.rewritten, "added_terms": res.added_terms,
                "sources": res.sources, "scope": how,
                "hits": [passage_summary(h.passage, f"S{i}", h.score, h.ranks)
                         for i, h in enumerate(res.hits, start=1)]}

    @app.post("/api/chat")
    async def chat(req: ChatRequest):
        check_mode(req.mode)
        earlier = [m.content for m in req.history if m.role == "user"]
        sources, how = scope(req.query, req.systems, req.auto_scope, earlier)
        history = [m.model_dump() for m in req.history]

        async def events():
            try:
                async for name, payload in rt().answers.stream(req.query, history, req.top_k, req.mode, sources, how):
                    yield {"event": name, "data": json.dumps(payload)}
            except Exception as exc:  # surface model or index errors to the UI instead of a dead stream
                yield {"event": "error", "data": json.dumps({"message": f"{type(exc).__name__}: {exc}"})}

        return EventSourceResponse(events())

    @app.get("/api/passage")
    def passage(id: str = Query(...)):
        p = rt().store.by_id.get(id)
        if p is None:
            raise HTTPException(404, "passage not found")
        return p.model_dump()

    @app.get("/api/graph/search")
    def graph_search(q: str = Query(..., min_length=1), limit: int = Query(20, ge=1, le=100)):
        return {"nodes": rt().graph.search_nodes(q, limit)}

    @app.get("/api/graph/node")
    def graph_node(id: str = Query(...)):
        node = rt().graph.node(id)
        if node is None:
            raise HTTPException(404, "node not found")
        return node

    @app.get("/api/graph/impact")
    def graph_impact(id: str = Query(...), depth: int = Query(8, ge=1, le=12)):
        if rt().graph.node(id) is None:
            raise HTTPException(404, "node not found")
        return {"node": id, "impacted": rt().graph.impact(id, depth)}

    @app.get("/api/graph/dependencies")
    def graph_dependencies(id: str = Query(...), depth: int = Query(8, ge=1, le=12)):
        if rt().graph.node(id) is None:
            raise HTTPException(404, "node not found")
        return {"node": id, "dependencies": rt().graph.dependencies(id, depth)}

    def agent_events(run):
        async def events():
            from eai.agents import ThreadError
            from eai.llm.free_only import FreeModelError

            try:
                async for event in run:
                    yield {"event": event.pop("event"), "data": json.dumps(event, default=str)}
            except ThreadError as exc:
                yield {"event": "error", "data": json.dumps({"message": str(exc)})}
            except FreeModelError as exc:  # a free-only check stopped the run: say so, never retry on a paid model
                yield {"event": "error", "data": json.dumps({"message": f"Stopped by the free-only guard: {exc}"})}
            except Exception as exc:
                yield {"event": "error", "data": json.dumps({"message": f"{type(exc).__name__}: {exc}"})}
        return EventSourceResponse(events())

    @app.post("/api/agent")
    async def agent(req: AgentRequest):
        if req.systems:
            try:
                rt().settings.sources_for(req.systems)
            except KeyError as exc:
                raise HTTPException(422, str(exc.args[0])) from exc
        return agent_events(app.state.agents.stream(req.question, req.systems, req.allow_actions, req.thread_id))

    @app.post("/api/agent/resume")
    async def agent_resume(req: ResumeRequest):
        return agent_events(app.state.agents.stream(thread_id=req.thread_id, resume=True))

    @app.get("/api/agent/state")
    async def agent_state(thread_id: str = Query(..., pattern=r"^[A-Za-z0-9_.-]{1,64}$")):
        values = await app.state.agents.values(thread_id)
        if not values.get("question"):
            raise HTTPException(404, "no run with that thread ID")
        keep = ("question", "systems", "plan", "plan_source", "findings", "contradictions", "replans", "trace",
                "tool_events", "answer", "ticket", "next", "thread_id")
        return {k: values.get(k) for k in keep}

    return app


app = create_app()
