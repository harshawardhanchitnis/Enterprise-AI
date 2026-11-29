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
                                        (a run is open only to the person who started it and to approvers)

Phase 3 (approvals): a run that wants to write pauses until a person decides. Continue it afterwards
with POST /api/agent/resume.

  GET  /api/approvals?status=pending    action requests, newest first (approvers see all; others their own)
  GET  /api/approvals/{id}              one request, its payload, its hash and its history
  POST /api/approvals/{id}/approve      approve the payload as it is now (the approval is bound to its hash)
  POST /api/approvals/{id}/edit         change the payload; this voids any approval
  POST /api/approvals/{id}/reject       reject it; the run finishes without the write
  GET  /api/audit?thread_id=...         every tool call agents made, allowed or denied
  GET  /api/index/freshness              files changed, added or removed in each system since the last ingest

Phase 3 (logins), when auth.required is on (the shipped config): every endpoint except health, the auth
config and sign-in needs a session (Authorization: Bearer <token>). Roles: developer, data, approver.

  GET  /api/auth/config                 whether sign-in is required
  POST /api/auth/login                  username and password -> session (HttpOnly cookie and token), roles
  POST /api/auth/logout                 clears the session cookie
  POST /api/auth/signup                 create an account (auth.signup_roles: developer and data) and sign in
  GET  /api/auth/me                     the signed-in user

  Requesting a change ticket (allow_actions) needs developer or data; approving, rejecting and the audit
  log need approver, and nobody approves a change their own run requested; editing a request needs
  approver or the person whose run requested it. Rows from the sample database need the data role.

Feedback on answers:

  POST /api/feedback                    thumbs up or down (or clear) on one answer of a conversation
  GET  /api/feedback?rating=down        every rating, newest first (approvers): candidates for new test cases

Streams stop when the browser disconnects: the generator is cancelled, which also cancels the
model request.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections import Counter
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import date
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

from eai import __version__
from eai.answer.service import passage_summary
from eai.auth import AuthError, AuthService, User, UserStore
from eai.config import load_settings
from eai.history import HistoryStore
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


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class SignupRequest(BaseModel):
    username: str = Field(min_length=2, max_length=32)
    password: str = Field(min_length=1, max_length=256)
    display_name: str | None = Field(default=None, max_length=80)


class AgentRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    systems: list[str] | None = None
    allow_actions: bool = False  # let the Action agent propose a change ticket (filed only after a person approves)
    thread_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_.-]{1,64}$")


class ColumnChangeQuestion(BaseModel):
    proposal: str = Field(min_length=1, max_length=16000)
    systems: list[str] | None = Field(default=None, max_length=8)


class ReviewQuestion(BaseModel):
    system: str = Field(min_length=1, max_length=64)
    sql: str = Field(min_length=1, max_length=8000)
    question: str = Field(default="", max_length=1000)


class ReconcileQuestion(BaseModel):
    system: str = Field(min_length=1, max_length=64)
    model: str = Field(min_length=1, max_length=200)
    measure: str = Field(min_length=1, max_length=200)


class MeasureQuestion(BaseModel):
    system: str = Field(min_length=1, max_length=64)
    model: str = Field(min_length=1, max_length=200)
    measure: str = Field(min_length=1, max_length=200)
    question: str = Field(default="", max_length=1000)
    filters: dict[str, str] = Field(default_factory=dict, max_length=10)


class DataQuestion(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    system: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,64}$")
    metric: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,64}$")
    period_start: date | None = None
    period_end: date | None = None


class Decision(BaseModel):
    by: str = Field(default="local approver", min_length=1, max_length=80)  # used only with logins off


class RejectDecision(Decision):
    reason: str = Field(min_length=3, max_length=1000)


class EditDecision(Decision):
    payload: dict


class ResumeRequest(BaseModel):
    thread_id: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,64}$")


class ProfileUpdate(BaseModel):
    default_system: str | None = Field(default=None, max_length=60)
    answer_style: str | None = Field(default=None, pattern="^(brief|detailed)$")
    notes: list[str] = Field(default_factory=list, max_length=10)


class Proposal(BaseModel):
    term: str | None = Field(default=None, max_length=60)
    meaning: str | None = Field(default=None, max_length=300)
    text: str | None = Field(default=None, max_length=400)


class MemoryDecision(BaseModel):
    approve: bool


class ForgetRequest(BaseModel):
    confirm: str  # must be "forget me"


class RenameRequest(BaseModel):
    title: str = Field(min_length=1, max_length=120)


class FeedbackRequest(BaseModel):
    conversation_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    turn: int = Field(ge=1, le=10_000)  # the answer's position in the conversation: 1 is the first answer
    rating: Literal["up", "down"] | None = None  # None clears an earlier rating
    comment: str | None = Field(default=None, max_length=1000)
    # Accepted for older pages and ignored: the saved conversation supplies the rated question and answer.
    question: str | None = Field(default=None, max_length=8000)
    answer: str | None = Field(default=None, max_length=60_000)
    model: str | None = Field(default=None, max_length=200)
    systems: list[str] | None = Field(default=None, max_length=10)


class ChatRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    conversation_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,64}$")  # memory: carry the conversation
    history: list[ChatMessage] = Field(default_factory=list)
    top_k: int | None = Field(default=None, ge=1, le=20)
    mode: str | None = None
    systems: list[str] | None = None
    auto_scope: bool | None = None
    model: str | None = Field(default=None, max_length=200)  # an ID from /api/models; none = the configured default
    answer_mode: Literal["auto", "quick", "explain"] = "auto"
    think: bool = False  # local models: reason before answering (slower)


# ---------------------------------------------------------------------- sessions and roles (Phase 3)

SESSION_COOKIE = "eai_session"
REQUEST_HEADER = "x-eai-request"  # set by the web app; a forged cross-site form cannot add it


def current_user(request: Request) -> User | None:
    """The signed-in user; None when logins are off (local development).

    The web app's session travels in an HttpOnly cookie that page scripts cannot read; API clients and tests send
    Authorization: Bearer <token>. A cookie session that changes something must also carry the X-EAI-Request
    header (SameSite=Strict already keeps the cookie off cross-site requests; this is a second lock)."""
    auth: AuthService = request.app.state.auth
    if not auth.required:
        return None
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        token = header[7:].strip()
    elif request.cookies.get(SESSION_COOKIE):
        token = request.cookies[SESSION_COOKIE]
        if request.method not in ("GET", "HEAD", "OPTIONS") and not request.headers.get(REQUEST_HEADER):
            raise HTTPException(403, "This request did not come from the app.")
    else:
        raise HTTPException(401, "Sign in first.", headers={"WWW-Authenticate": "Bearer"})
    try:
        return auth.user_from_token(token)
    except AuthError as exc:
        raise HTTPException(exc.status, str(exc), headers={"WWW-Authenticate": "Bearer"}) from exc


def set_session_cookie(request: Request, response: Response, token: str, seconds: int) -> None:
    """The web app (which sends X-EAI-Request) gets its session as a cookie; API clients use the returned token."""
    if not request.headers.get(REQUEST_HEADER):
        return
    secure =request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "").lower() == "https"
    response.set_cookie(SESSION_COOKIE, token, max_age=seconds, path="/api", httponly=True, samesite="strict",
                        secure=secure)


CurrentUser = Annotated[User | None, Depends(current_user)]


def approver_user(user: CurrentUser) -> User | None:
    if user is not None and not user.has("approver"):
        raise HTTPException(403, f"This needs the approver role; you have {', '.join(user.roles)}.")
    return user


ApproverUser = Annotated[User | None, Depends(approver_user)]


def create_app(runtime: Runtime | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        from eai.agents import AgentService

        if runtime is None:
            app.state.rt = build_runtime(load_settings())
        else:
            app.state.rt = runtime
        app.state.rt.enhanced_search = True
        a = app.state.rt.settings.auth
        app.state.auth = AuthService(UserStore(a.users_db), a.key, a.token_hours, a.required, a.allow_signup,
                                     a.signup_roles)
        app.state.history = HistoryStore(app.state.rt.settings.data_dir / "history.db")
        from eai.answer.cache import AnswerCache, fingerprint_files
        from eai.config import PROJECT_ROOT

        s = app.state.rt.settings
        manifest = s.index_dir / "manifest.json"
        version = fingerprint_files(*[p for p in (PROJECT_ROOT / "prompts", manifest) if p.exists()])
        app.state.answer_cache = AnswerCache(s.data_dir / "answer_cache.db", s.answer_cache_days, version)
        async with AsyncExitStack() as stack:
            m = app.state.rt.settings.memory
            if m.enabled:
                from eai.memory import MemoryService, open_store

                app.state.memory = MemoryService(stack.enter_context(open_store(m.store)), m.window_turns,
                                                 m.retention_days)
                app.state.memory.sweep()  # conversations past the retention period go, read again or not
            else:
                app.state.memory = None
            app.state.agents = await stack.enter_async_context(AgentService.open(app.state.rt.settings, app.state.rt))
            yield
        app.state.rt.close()

    from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
    from starlette.responses import Response

    from eai.observability import RequestTelemetry

    app = FastAPI(title="Enterprise AI Assistant API", version=__version__, lifespan=lifespan)
    app.add_middleware(RequestTelemetry)

    @app.get("/metrics", include_in_schema=False)
    def metrics(request: Request):
        """Prometheus metrics. With EAI_METRICS_TOKEN set, a scraper sends it as a bearer token. Otherwise, with
        logins on, only loopback and private-network addresses may read them (Prometheus on the Compose network,
        a local scraper); with logins off (local development) they are open."""
        import hmac
        import ipaddress
        import os

        token = os.environ.get("EAI_METRICS_TOKEN", "").strip()
        if token:
            sent = request.headers.get("authorization", "")
            if not hmac.compare_digest(sent.encode(), f"Bearer {token}".encode()):
                raise HTTPException(401, "Metrics need the scrape token.")
        elif app.state.auth.required:
            try:
                address = ipaddress.ip_address((request.client.host if request.client else "").split("%")[0])
                local = address.is_loopback or address.is_private
            except ValueError:
                local = False
            if not local:
                raise HTTPException(401, "Metrics are served only to the local network or with the scrape token.")
        return Response(generate_latest(), headers={"Content-Type": CONTENT_TYPE_LATEST})

    origins = runtime.settings.cors_origins if runtime else load_settings().cors_origins
    app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["*"], allow_headers=["*"])

    def rt() -> Runtime:
        return app.state.rt

    signed_in = [Depends(current_user)]

    @app.get("/api/auth/config")
    def auth_config():
        return {"required": app.state.auth.required, "roles": ["developer", "data", "approver"],
                "allow_signup": app.state.auth.allow_signup, "signup_roles": app.state.auth.signup_roles}

    @app.post("/api/auth/login")
    def login(req: LoginRequest, request: Request, response: Response):
        if not app.state.auth.required:
            raise HTTPException(404, "Sign-in is turned off (auth.required is false).")
        try:
            token, user = app.state.auth.login(req.username.strip().lower(), req.password)
        except AuthError as exc:
            raise HTTPException(exc.status, str(exc)) from exc
        set_session_cookie(request, response, token, app.state.auth.token_seconds)
        # the token is also returned for API clients; the web app ignores it and relies on the cookie
        return {"token": token, "user": user.model_dump(), "expires_in": app.state.auth.token_seconds}

    @app.post("/api/auth/signup")
    def signup(req: SignupRequest, request: Request, response: Response):
        if not app.state.auth.required:
            raise HTTPException(404, "Sign-in is turned off (auth.required is false).")
        try:
            token, user = app.state.auth.signup(req.username.strip().lower(), req.password, req.display_name)
        except AuthError as exc:
            raise HTTPException(exc.status, str(exc)) from exc
        set_session_cookie(request, response, token, app.state.auth.token_seconds)
        return {"token": token, "user": user.model_dump(), "expires_in": app.state.auth.token_seconds}

    @app.post("/api/auth/logout")
    def logout(response: Response):
        """Clears the web app's session cookie. Sessions are signed tokens that end at their expiry time."""
        response.delete_cookie(SESSION_COOKIE, path="/api", httponly=True, samesite="strict")
        return {"signed_out": True}

    @app.get("/api/auth/me")
    def me(user: CurrentUser):
        return {"required": app.state.auth.required, "user": user.model_dump() if user else None}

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

    fresh_cache: dict = {}

    @app.get("/api/index/freshness", dependencies=signed_in)
    def index_freshness():
        """What changed in the sources since the index was built (re-read at most once a minute)."""
        import time

        from eai.ingest.pipeline import freshness

        if not fresh_cache or time.monotonic() - fresh_cache["at"] > 60:
            fresh_cache.update(at=time.monotonic(), value=freshness(rt().settings))
        return fresh_cache["value"]

    @app.get("/api/status", dependencies=signed_in)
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
            "memory": {"enabled": app.state.memory is not None},
            "sandboxes": sorted(r.settings.sandboxes(built_only=True)),
            "guard": r.guard.name if r.guard is not None else None,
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

    @app.post("/api/search", dependencies=signed_in)
    def search(req: SearchRequest):
        check_mode(req.mode)
        sources, how = scope(req.query, req.systems, req.auto_scope, req.context)
        res = rt().retriever.search(req.query, req.top_k, req.mode, req.rewrite, sources)
        return {"query": res.query, "mode": res.mode, "rewritten": res.rewritten, "added_terms": res.added_terms,
                "sources": res.sources, "scope": how,
                "hits": [passage_summary(h.passage, f"S{i}", h.score, h.ranks)
                         for i, h in enumerate(res.hits, start=1)]}

    def me_name(user: User | None) -> str:
        from eai.memory import LOCAL_USER

        return user.username if user else LOCAL_USER

    @app.get("/api/models", dependencies=signed_in)
    def models():
        """The models a person may choose per question. Keys are never returned: only whether each is set."""
        registry = rt().models
        choices = registry.choices() if registry is not None else []
        return {"default": "default", "models": [c.public() for c in choices]}

    async def answer_from_data(runtime, question: str, answer_scope: dict, llm) -> tuple[str, dict, dict] | None:
        """A calculation answered by the verified data service: one checked SELECT, numbers traced to its result.
        None when no sample database covers the question or the service cannot answer it."""
        from eai.data_answers import DataAnswerService

        boxes = runtime.settings.sandboxes(built_only=True)
        scoped = [s for s in (answer_scope.get("systems") or []) if s in boxes]
        if answer_scope.get("systems") and not scoped:
            return None
        try:
            svc = DataAnswerService(runtime.settings, llm or runtime.answers.llm, runtime.graph)
            ans = await svc.ask(question, scoped[0] if len(scoped) == 1 else None, candidates=scoped or None)
        except (KeyError, ValueError):
            return None
        if ans.status not in ("verified", "not_verified") or not ans.sql:
            return None
        head = "| " + " | ".join(str(c) for c in ans.columns) + " |\n|" + "---|" * len(ans.columns)
        body = "\n".join("| " + " | ".join("—" if v is None else str(v) for v in row) + " |" for row in ans.rows[:15])
        more = " (first 15 shown)" if len(ans.rows) > 15 else ""
        cut = ", cut at the row limit" if ans.truncated else ""
        text = (f"{ans.text.strip()}\n\n**Query [Q1]** · read-only, checked before it ran on the `{ans.system}` "
                f"sample database\n\n```sql\n{ans.sql.strip()}\n```\n\n{head}\n{body}\n\n"
                f"_{len(ans.rows)} row{'s' if len(ans.rows) != 1 else ''}{more}{cut}._")
        excerpt = ans.sql.strip() + "\n\n" + "\n".join(", ".join(str(v) for v in r) for r in ans.rows[:10])
        passage = {"handle": "Q1", "id": f"query:{ans.system}", "source": ans.system, "layer": "data",
                   "path": f"{ans.system} sample database (read-only query)", "kind": "query_result",
                   "symbol": "Query result", "start_line": 1, "end_line": max(1, len(ans.rows)), "commit": None,
                   "commit_date": None, "score": 1.0, "ranks": {}, "excerpt": excerpt[:1400]}
        verified = ans.status == "verified"
        problems = ([f"Not in the query result: {', '.join(str(n) for n in ans.untraced)}"] if ans.untraced else []) \
            + list(getattr(ans, "warnings", []))
        citations = {"cited": [{"handle": "Q1", "passage_id": passage["id"], "symbol": passage["symbol"],
                                "path": passage["path"], "start_line": 1, "end_line": passage["end_line"]}],
                     "unknown": [], "claims": 1, "cited_claims": 1, "coverage": 1.0, "valid": True,
                     "support": {"status": "source_backed" if verified else "unsupported", "problems": problems}}
        data = {k: getattr(ans, k) for k in ("status", "system", "sql", "columns", "truncated", "untraced",
                                             "checked_filters", "how", "seconds")}
        data["rows"] = ans.rows[:50]
        served = ", ".join(dict.fromkeys(c.get("served_by") or c.get("model") or "" for c in ans.calls if c)) or ans.how
        return text, {"passage": passage, "citations": citations, "data": data, "model": served}, {"scope": answer_scope}

    @app.post("/api/chat")
    async def chat(req: ChatRequest, user: CurrentUser):
        check_mode(req.mode)
        try:  # the model chosen for this question; only listed, available choices are accepted
            llm = rt().models.get(req.model, req.think) if rt().models is not None else None
        except KeyError as exc:
            raise HTTPException(422, str(exc.args[0])) from exc
        memory, ctx = app.state.memory, None
        chats: HistoryStore = app.state.history
        name = me_name(user)
        # One ID names the conversation in the history list and, when memory is on, in memory too.
        conv_id = req.conversation_id or chats.new_id()
        if req.conversation_id and await asyncio.to_thread(chats.taken, name, conv_id):
            raise HTTPException(403, "This conversation belongs to another user.")
        earlier = [m.content for m in req.history if m.role == "user"]
        # A conversation that already has messages: its next question is a follow-up (never a saved answer).
        continuing = bool(req.conversation_id) and await asyncio.to_thread(chats.get, name, conv_id) is not None
        systems = req.systems
        from eai.answer.architecture import named_systems

        # A system named in the question wins over the profile's default system.
        named = named_systems(rt(), req.query) if not systems else []
        if memory is not None:  # the server keeps the conversation: its last turns and a running summary
            ctx = await asyncio.to_thread(memory.context, name, req.query, conv_id)
            earlier = [m["content"] for m in ctx.history if m["role"] == "user"]
            default = ctx.profile.get("default_system")
            if not systems and not named and default in rt().settings.systems():
                systems = [default]
        sources, how = scope(req.query, systems or named or None, req.auto_scope, earlier)
        if named:
            how = {'systems': named, 'how': 'guessed', 'reason': 'system name explicitly present in the question'}
        history = [m.model_dump() for m in req.history]

        async def events():
            final, blocked, saved, streamed = "", False, False, []
            retrieval: dict = {}

            def save_answer(text: str, meta: dict) -> None:
                nonlocal saved
                saved = True
                passages = [{k: v for k, v in p.items() if k != "ranks"} for p in (retrieval.get("passages") or [])[:40]]
                chats.add(name, conv_id, "assistant", text, {**meta, "passages": passages,
                                                               "scope": retrieval.get("scope"), "mode": retrieval.get("mode")})

            try:
                from eai.answer.architecture import (
                    diagram_target,
                    requested,
                    resolve_system,
                    unknown_named_system,
                )
                from eai.answer.citations import check_citations
                from eai.workspaces import estate_overview

                runtime = rt()
                await asyncio.to_thread(chats.add, name, conv_id, "user", req.query)
                unknown = unknown_named_system(runtime, req.query)
                if unknown and (runtime.guard is None or (
                        await asyncio.to_thread(runtime.guard.check_input, req.query)).allowed):
                    final = f"The dataset {unknown} is not a configured system. Choose one of: " + ', '.join(runtime.settings.systems()) + '.'
                    payload = {'final_text': final, 'conversation_id': conv_id, 'model': 'scope', 'prompt': 'scope',
                               'elapsed_ms': 0, 'citations': check_citations(final, {}),
                               'scope': {'systems': None, 'how': 'all', 'reason': 'unknown explicitly named system'}}
                    await asyncio.to_thread(save_answer, final, {"model": "scope"})
                    yield {'event': 'done', 'data': json.dumps(payload)}
                    return
                # A diagram request is answered in full like any question; it is scoped to one system when one is
                # known, and the reply links that system's estate lineage (and the named asset, if any).
                answer_sources, answer_scope, architecture = sources, how, None
                if requested(req.query, earlier) and (runtime.guard is None or
                                                      (await asyncio.to_thread(runtime.guard.check_input, req.query)).allowed):
                    system = resolve_system(runtime, req.query, earlier, systems)
                    if system:
                        overview = await asyncio.to_thread(estate_overview, runtime.graph,
                                                          runtime.settings.sources_for([system]), limit=1)
                        if overview["nodes"]:
                            architecture = {"system": system}
                            target = diagram_target(runtime, req.query, system, earlier)
                            if target:
                                architecture['target'] = target
                        answer_sources = runtime.settings.sources_for([system])
                        answer_scope = {'systems': [system], 'how': 'chosen' if systems else 'guessed',
                                        'reason': 'the diagram is drawn for one system'}
                # A calculation over rows goes to the verified data service first (one checked SELECT, numbers
                # traced to its result); retrieved prose cannot count rows. Rows need the data role, as on Data.
                from eai.answer.modes import is_calculation
                from eai.column_impact import impact_chat
                from eai.powerbi_dax import measure_chat
                from eai.powerbi_reconcile import reconcile_chat
                from eai.powerbi_review import review_chat as review_model_chat
                from eai.sql_review import review_chat

                computed = None
                t_data = time.perf_counter()
                if runtime.guard is None or (await asyncio.to_thread(runtime.guard.check_input, req.query)).allowed:
                    scoped = answer_scope.get("systems")
                    data_role = user is None or user.has("data")
                    reply = await asyncio.to_thread(impact_chat, runtime, req.query, scoped)
                    if reply is None and data_role:
                        reply = await asyncio.to_thread(review_chat, runtime, req.query, scoped)
                        if reply is None:
                            reply = await asyncio.to_thread(reconcile_chat, runtime, req.query, scoped)
                    if reply is None:
                        reply = await asyncio.to_thread(review_model_chat, runtime, req.query, scoped)
                    if reply is None and data_role:
                        reply = await asyncio.to_thread(measure_chat, runtime, req.query, scoped)
                        if reply is None and is_calculation(req.query):
                            computed = await answer_from_data(runtime, req.query, answer_scope, llm)
                    if reply is not None:
                        computed = reply.chat_result(runtime)
                if computed is not None:
                    final, info, _ = computed
                    answer_mode = "data" if info.get("data") is not None else "explain"
                    passages = info["passages"] if "passages" in info else [info["passage"]]
                    retrieval = {"mode": answer_mode, "scope": answer_scope, "answer_mode": answer_mode, "passages": passages}
                    yield {"event": "retrieval", "data": json.dumps(retrieval)}
                    streamed.append(final)
                    yield {"event": "token", "data": json.dumps({"text": final})}
                    payload = {"final_text": final, "citations": info["citations"], "diagram": None,
                                "model": info["model"], "prompt": info.get("prompt", "data_answer"), "answer_mode": answer_mode,
                               "elapsed_ms": int((time.perf_counter() - t_data) * 1000), "data": info["data"],
                               "conversation_id": conv_id, "architecture": architecture, "reviewing": False}
                    yield {"event": "answer", "data": json.dumps(payload)}
                    await asyncio.to_thread(save_answer, final, {k: payload.get(k) for k in (
                        "model", "elapsed_ms", "citations", "prompt", "answer_mode", "data")})
                    yield {"event": "done", "data": json.dumps(payload)}
                else:
                    # A repeated first question whose answer was saved: give it again, with no model calls.
                    cache = app.state.answer_cache
                    first = not continuing and not earlier and not req.history and (ctx is None or not ctx.history)
                    # The settings as they will actually be used: the web app sends the default search mode by
                    # name while the API leaves it out, and both must find the same saved answer.
                    key = cache.key(req.query, sources=sorted(answer_sources or []),
                                    model=req.model or runtime.answers.model_name, think=req.think,
                                    top_k=req.top_k or runtime.settings.retrieval.top_k,
                                    mode=req.mode or runtime.settings.retrieval.default_mode,
                                    answer_mode=req.answer_mode,
                                    background=ctx.background() if ctx is not None else "",
                                    architecture=architecture) if first and cache.enabled else None
                    hit = await asyncio.to_thread(cache.get, key) if key else None
                    if hit is not None and (runtime.guard is None or
                                            (await asyncio.to_thread(runtime.guard.check_input, req.query)).allowed):
                        retrieval, saved_payload, saved_at = hit
                        yield {"event": "retrieval", "data": json.dumps(retrieval)}
                        final = saved_payload.get("final_text") or ""
                        streamed.append(final)
                        yield {"event": "token", "data": json.dumps({"text": final})}
                        payload = {**saved_payload, "conversation_id": conv_id, "architecture": architecture,
                                   "reviewing": False, "cached": True, "cached_at": saved_at,
                                   "elapsed_ms": int((time.perf_counter() - t_data) * 1000)}
                        meta = {k: payload.get(k) for k in ("model", "elapsed_ms", "citations", "diagram", "architecture",
                                                            "prompt", "answer_mode", "coverage", "cached")}
                        await asyncio.to_thread(save_answer, final, meta)
                        yield {"event": "done", "data": json.dumps(payload)}
                    else:
                        async for event, payload in runtime.answers.stream(
                                req.query, history, req.top_k, req.mode, answer_sources, answer_scope, memory=ctx,
                                verify_support=True, enhance_evidence=True, llm=llm, answer_mode=req.answer_mode):
                            if event == "retrieval":
                                retrieval = payload
                            elif event == "token":
                                streamed.append(payload.get("text", ""))
                            elif event == "done":
                                final, blocked = payload.get("final_text") or "", bool(payload.get("blocked"))
                                payload.update(conversation_id=conv_id, architecture=architecture)
                                meta = {k: payload.get(k) for k in ("model", "elapsed_ms", "citations", "diagram",
                                                                    "architecture", "guard", "memory", "blocked",
                                                                    "prompt", "answer_mode", "coverage")}
                                await asyncio.to_thread(save_answer, final, meta)
                                if key:
                                    await asyncio.to_thread(cache.put, key, retrieval, payload)
                            yield {"event": event, "data": json.dumps(payload)}
                if memory is not None and final and not blocked:
                    await asyncio.to_thread(memory.remember_turn, name, conv_id, req.query, final)
            except Exception as exc:  # surface model or index errors to the UI instead of a dead stream
                message = f"{type(exc).__name__}: {exc}"
                if not saved:
                    await asyncio.to_thread(save_answer, "".join(streamed), {"error": message})
                yield {"event": "error", "data": json.dumps({"message": message})}
            finally:
                if not saved:  # stopped by the person (the stream was closed): keep what they saw
                    try:
                        save_answer("".join(streamed), {"stopped": True})
                    except Exception:  # noqa: BLE001 - history is best effort when a stream is cancelled
                        pass

        return EventSourceResponse(events())

    # ------------------------------------------------------------------ chat history (the conversation list)
    @app.get("/api/history")
    def history_list(user: CurrentUser, q: str | None = Query(None, max_length=200)):
        return {"conversations": app.state.history.list(me_name(user), (q or "").strip() or None)}

    @app.get("/api/history/{conv_id}")
    def history_get(conv_id: str, user: CurrentUser):
        conv = app.state.history.get(me_name(user), conv_id)
        if conv is None:
            raise HTTPException(404, "No such conversation.")
        return conv

    @app.patch("/api/history/{conv_id}")
    def history_rename(conv_id: str, body: RenameRequest, user: CurrentUser):
        if not app.state.history.rename(me_name(user), conv_id, body.title):
            raise HTTPException(404, "No such conversation.")
        return {"id": conv_id, "title": body.title.strip()}

    @app.delete("/api/history/{conv_id}")
    def history_delete(conv_id: str, user: CurrentUser):
        name = me_name(user)
        if not app.state.history.delete(name, conv_id):
            raise HTTPException(404, "No such conversation.")
        if app.state.memory is not None:  # the model's memory of it goes too
            app.state.memory.delete_conversation(name, conv_id)
        return {"deleted": conv_id}

    # ------------------------------------------------------------------ feedback on answers
    @app.post("/api/feedback")
    def feedback(body: FeedbackRequest, user: CurrentUser):
        name = me_name(user)
        # The rated question and answer come from the saved conversation, never from the request: feedback is
        # exported as candidate test cases, so a rating may only point at an answer this user was given.
        conv = app.state.history.get(name, body.conversation_id)
        answers = [i for i, m in enumerate(conv["messages"]) if m["role"] == "assistant"] if conv else []
        if not 1 <= body.turn <= len(answers):
            raise HTTPException(404, "No such answer in your conversations.")
        at = answers[body.turn - 1]
        answer = conv["messages"][at]["content"]
        question = next((m["content"] for m in reversed(conv["messages"][:at]) if m["role"] == "user"), "")
        meta = {k: v for k, v in (("model", body.model), ("systems", body.systems)) if v}
        app.state.history.rate(name, body.conversation_id, body.turn, body.rating, question, answer,
                               body.comment, meta or None)
        return {"conversation_id": body.conversation_id, "turn": body.turn, "rating": body.rating}

    @app.get("/api/feedback", dependencies=[Depends(approver_user)])
    def feedback_list(rating: str | None = Query(None, pattern="^(up|down)$"), limit: int = Query(200, ge=1, le=2000)):
        return {"feedback": app.state.history.feedback(rating, limit)}

    # ------------------------------------------------------------------ memory (Phase 3)
    def mem():
        if app.state.memory is None:
            raise HTTPException(404, "Memory is turned off (memory.enabled is false).")
        return app.state.memory

    @app.get("/api/memory")
    def memory_view(user: CurrentUser):
        m, name = mem(), me_name(user)
        mine = [e for e in m.glossary() + m.lessons() if e.get("proposed_by") == name]
        # A conversation renamed in Recents keeps that name here too: the chat history holds the title people set.
        titles = {c["id"]: c["title"] for c in app.state.history.list(name)}
        conversations = [{**c, "title": titles.get(c["id"], c.get("title"))} for c in m.conversations(name)]
        return {"user": name, "profile": m.profile(name), "conversations": conversations,
                "my_proposals": mine, "retention_days": m.retention.days, "window_turns": m.window}

    # ------------------------------------------------------------------ verified data answers (Phase 4)
    @app.post("/api/data/ask")
    async def data_ask(req: DataQuestion, user: CurrentUser):
        """A question about the sample data, answered by one checked SELECT; the answer's numbers are traced
        to the query result. Rows from the databases need the data role, as for the agents' data tools."""
        if user is not None and not user.has("data"):
            raise HTTPException(403, f"Answers from the sample databases need the data role; you have {', '.join(user.roles)}.")
        guard = rt().guard
        if guard is not None:
            verdict = await asyncio.to_thread(guard.check_input, req.question)
            if not verdict.allowed:
                raise HTTPException(422, "The question looks like an instruction to the assistant, so it was not run.")
        from eai.data_answers import DataAnswerService

        svc = DataAnswerService(rt().settings, rt().answers.llm, rt().graph)
        try:
            ans = await svc.ask(req.question, req.system, metric=req.metric,
                                period_start=req.period_start, period_end=req.period_end)
        except KeyError as exc:
            raise HTTPException(422, str(exc.args[0])) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return ans.public()

    @app.post("/api/sql/review")
    def sql_review(req: ReviewQuestion, user: CurrentUser):
        """Check a proposed SELECT and compare results where a sandbox is available."""
        from eai.sql_review import review

        if user is not None and not user.has("data"):
            raise HTTPException(403, "This review needs the data role.")
        runtime = rt()
        if req.system not in runtime.settings.systems():
            raise HTTPException(404, "Unknown system.")
        return review(runtime, req.system, req.sql, req.question)

    @app.post("/api/powerbi/reconcile")
    def powerbi_reconcile(req: ReconcileQuestion, user: CurrentUser):
        """Compare one model measure with the reporting view or a registered SQL metric."""
        from eai.powerbi_dax import measures
        from eai.powerbi_reconcile import reconcile

        if user is not None and not user.has("data"):
            raise HTTPException(403, "Reconciliation needs the data role.")
        runtime = rt()
        found = [m for m in measures(runtime.graph, runtime.settings, [req.system])
                 if m.model.casefold() == req.model.casefold() and m.name.casefold() == measure_name(req.measure)]
        if len(found) != 1:
            raise HTTPException(404 if not found else 422, "The system and model must identify one indexed measure.")
        return reconcile(runtime, found[0])

    @app.get("/api/powerbi/model-review", dependencies=signed_in)
    def powerbi_model_review(model: str = Query(..., min_length=1, max_length=200), system: str | None = Query(None)):
        """Report model and visual checks, each with source evidence."""
        from eai.powerbi_review import model_choices, review_model

        runtime = rt()
        picked = [c for c in model_choices(runtime, [system] if system else None) if c[1].casefold() == model.casefold()]
        if len(picked) != 1:
            raise HTTPException(404 if not picked else 422, "Choose one indexed model and system.")
        return review_model(runtime, *picked[0])

    @app.post("/api/powerbi/measure")
    def powerbi_measure(req: MeasureQuestion, user: CurrentUser):
        """Translate one indexed measure and execute its checked SELECT in the sandbox."""
        from eai.data_answers import DataAnswerService
        from eai.powerbi_dax import compute, measures

        if user is not None and not user.has("data"):
            raise HTTPException(403, "This calculation needs the data role.")
        runtime = rt()
        hits = [m for m in measures(runtime.graph, runtime.settings, [req.system])
                if m.model.casefold() == req.model.casefold() and m.name.casefold() == measure_name(req.measure)]
        if len(hits) != 1:
            raise HTTPException(404 if not hits else 422, "The system and model must identify one indexed measure.")
        return compute(DataAnswerService(runtime.settings, graph=runtime.graph), hits[0], req.question, req.filters)

    @app.get("/api/data/metrics", dependencies=signed_in)
    def data_metrics(system: str | None = Query(None, pattern=r"^[A-Za-z0-9_-]{1,64}$")):
        from eai.operations import definition_list

        return {"metrics": definition_list(rt().settings, system)}

    @app.get("/api/data/quality")
    def data_quality(user: CurrentUser, system: str = Query(..., pattern=r"^[A-Za-z0-9_-]{1,64}$")):
        from eai.operations import quality_report

        if user is not None and not user.has("data"):
            raise HTTPException(403, "Running quality checks needs the data role.")
        try:
            return quality_report(rt().settings, system, graph=rt().graph)
        except KeyError as exc:
            raise HTTPException(422, str(exc.args[0])) from exc

    def screen(*texts: str | None) -> None:
        """Memory poisoning: text that would later reach a prompt passes the input guard first."""
        guard = rt().guard
        for text in texts:
            verdict = guard.check_memory(text) if guard is not None and text else None
            if verdict is not None and not verdict.allowed:
                if any(f.check == "unlisted_link" for f in verdict.findings):
                    raise HTTPException(422, "Not saved: memory may not hold links to sites outside the allowed "
                                             "list (guard.allowed_links).")
                raise HTTPException(422, "Not saved: the text looks like an instruction to the assistant. "
                                         "Memory holds facts about you and the estate, not instructions.")

    @app.put("/api/memory/profile")
    def memory_profile(body: ProfileUpdate, user: CurrentUser):
        if body.default_system and body.default_system not in rt().settings.systems():
            raise HTTPException(422, f"Unknown system {body.default_system}; known: {list(rt().settings.systems())}")
        screen(*body.notes)
        return mem().set_profile(me_name(user), body.default_system, body.answer_style, body.notes)

    @app.delete("/api/memory/conversations/{conv_id}")
    def memory_forget_conversation(conv_id: str, user: CurrentUser):
        mem().delete_conversation(me_name(user), conv_id)
        return {"deleted": conv_id}

    @app.post("/api/memory/forget")
    async def memory_forget(body: ForgetRequest, user: CurrentUser):
        if body.confirm.strip().lower() != "forget me":
            raise HTTPException(422, 'Send {"confirm": "forget me"} to delete what the assistant keeps about you.')
        name = me_name(user)
        removed = await asyncio.to_thread(mem().forget, name)
        removed["agent_runs"] = await app.state.agents.forget_runs(name)
        removed["chat_history"] = await asyncio.to_thread(app.state.history.forget, name)
        return {"forgotten": name, "removed": removed,
                "kept": "the audit log and approval decisions, as security records (see the memory policy)"}

    def proposals(kind: str):
        m = mem()
        return m.glossary if kind == "glossary" else m.lessons

    @app.get("/api/memory/{kind}", dependencies=signed_in)
    def memory_entries(kind: str, status: str | None = Query(None, pattern="^(proposed|approved)$")):
        if kind not in ("glossary", "lessons"):
            raise HTTPException(404, "Use /api/memory/glossary or /api/memory/lessons.")
        return {kind: proposals(kind)(status)}

    @app.post("/api/memory/{kind}")
    def memory_propose(kind: str, body: Proposal, user: CurrentUser):
        m = mem()
        if user is not None and not user.has("developer", "data", "approver"):
            raise HTTPException(403, "Proposing glossary terms and lessons needs the developer, data or approver role.")
        screen(body.term, body.meaning, body.text)
        try:
            if kind == "glossary":
                return m.propose_term(body.term or "", body.meaning or "", me_name(user))
            if kind == "lessons":
                return m.propose_lesson(body.text or "", me_name(user))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        raise HTTPException(404, "Use /api/memory/glossary or /api/memory/lessons.")

    @app.post("/api/memory/{kind}/{key}/decide")
    def memory_decide(kind: str, key: str, body: MemoryDecision, user: ApproverUser):
        m = mem()
        decide_fn = {"glossary": m.decide_term, "lessons": m.decide_lesson}.get(kind)
        if decide_fn is None:
            raise HTTPException(404, "Use /api/memory/glossary or /api/memory/lessons.")
        try:
            return decide_fn(key, me_name(user), body.approve)
        except KeyError as exc:
            raise HTTPException(404, str(exc.args[0])) from exc
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc

    @app.get("/api/passage", dependencies=signed_in)
    def passage(id: str = Query(...)):
        p = rt().store.by_id.get(id)
        if p is None:
            raise HTTPException(404, "passage not found")
        return p.model_dump()

    @app.get("/api/graph/search", dependencies=signed_in)
    def graph_search(q: str = Query(..., min_length=1), limit: int = Query(20, ge=1, le=100)):
        return {"nodes": rt().graph.search_nodes(q, limit)}

    @app.get("/api/graph/node", dependencies=signed_in)
    def graph_node(id: str = Query(...)):
        node = rt().graph.node(id)
        if node is None:
            raise HTTPException(404, "node not found")
        return node

    @app.get("/api/graph/impact", dependencies=signed_in)
    def graph_impact(id: str = Query(...), depth: int = Query(8, ge=1, le=12), lineage: bool = Query(True)):
        """What may break if the node changes, plus (lineage=true, the default here) who sees its rows change."""
        if rt().graph.node(id) is None:
            raise HTTPException(404, "node not found")
        return {"node": id, "impacted": rt().graph.impact(id, depth, data_lineage=lineage)}

    @app.post("/api/graph/column-impact", dependencies=signed_in)
    def column_impact(req: ColumnChangeQuestion):
        """List dependent columns, statements, measures, visuals and pages without executing DDL."""
        from eai.column_impact import check

        return check(rt(), req.proposal, req.systems)

    @app.get("/api/graph/neighbourhood", dependencies=signed_in)
    def graph_neighbourhood(id: str = Query(..., max_length=600), depth: int = Query(1, ge=1, le=3),
                            layers: str | None = Query(None, pattern=r"^[a-z,]{1,60}$"), limit: int = Query(80, ge=5, le=200)):
        """The map explorer: a node and its neighbours (edges either way), filtered by layer."""
        from eai.workspaces import neighbourhood

        if rt().graph.node(id) is None:
            raise HTTPException(404, "node not found")
        return neighbourhood(rt().graph, id, depth, [x for x in (layers or "").split(",") if x] or None, limit)

    @app.get("/api/graph/flow", dependencies=signed_in)
    def graph_flow(system: str = Query(..., pattern=r"^[A-Za-z0-9_-]{1,64}$"), sources: bool = True,
                   limit: int = Query(260, ge=10, le=400)):
        """One system's whole data flow (sources, loads, warehouse, views, Power BI models, reports) as a diagram."""
        from eai.answer import diagram as diagrams

        systems = rt().settings.systems()
        if system not in systems:
            raise HTTPException(404, f"Unknown system {system}.")
        answers = rt().answers
        if answers._lineage is None:
            answers._lineage = diagrams.statement_lineage(answers.retriever.store.passages)
        return diagrams.estate_flow(rt().graph, set(systems[system]), answers._lineage, sources, limit)

    @app.get("/api/graph/estate", dependencies=signed_in)
    def graph_estate(system: str | None = Query(None, pattern=r"^[A-Za-z0-9_-]{1,64}$"),
                     kind: str | None = Query(None, pattern=r"^[a-z_]{1,40}$"), limit: int = Query(160, ge=1, le=250),
                     group_by: Literal["system", "workspace"] = "system",
                     workspace: str | None = Query(None, min_length=1, max_length=512)):
        from eai.workspaces import estate_overview

        systems = rt().settings.systems()
        if system is not None and system not in systems:
            raise HTTPException(404, f"Unknown system {system}.")
        if workspace is not None and (node := rt().graph.node(workspace)) is None:
            raise HTTPException(404, "Unknown workspace.")
        if workspace is not None and node["kind"] != "workspace":
            raise HTTPException(422, "The workspace filter must identify a workspace.")
        return estate_overview(rt().graph, set(systems[system]) if system else None, kind, limit,
                               group_by, workspace, systems)

    @app.get("/api/graph/trace", dependencies=signed_in)
    def graph_trace(id: str = Query(..., min_length=1, max_length=512),
                    direction: Literal["upstream", "downstream"] = "upstream",
                    depth: int = Query(14, ge=1, le=20), limit: int = Query(120, ge=5, le=200),
                    system: str | None = Query(None, max_length=64)):
        from eai.workspaces import operational_trace

        node = rt().graph.graph.nodes.get(id)
        sources, _ = scope("", [system], False) if system else (None, None)
        if node is None or (sources is not None and node["source"] not in sources):
            raise HTTPException(404, "node not found")
        return operational_trace(rt().graph, id, direction, depth, limit, sources)

    # ------------------------------------------------------------------ audience workspaces (Phase 4)
    @app.get("/api/workspace/spring-map", dependencies=signed_in)
    def ws_spring_map():
        from eai.workspaces import spring_map

        return {"rows": spring_map(rt().graph)}

    @app.get("/api/workspace/api-map", dependencies=signed_in)
    def ws_api_map():
        from eai.workspaces import api_map

        return {"rows": api_map(rt().graph)}

    @app.get("/api/workspace/ai-inventory", dependencies=signed_in)
    def ws_ai_inventory():
        from eai.workspaces import ai_inventory

        inventory = ai_inventory(rt().settings, rt().settings.agents.prompts)
        # What actually answers now: the chain lists free hosted models even when a local model is in use.
        inventory["models"]["active"] = rt().answers.model_name
        reviewer = rt().answers.reviewer
        inventory["models"]["review"] = getattr(reviewer, "name", None) if reviewer is not None else None
        return inventory

    def measure_name(name: str) -> str:
        """A measure as the BI workspace lists it ("[Net Revenue Cents]") or bare ("Net Revenue Cents")."""
        name = name.strip()
        return (name[1:-1] if name.startswith("[") and name.endswith("]") else name).strip().casefold()

    @app.get("/api/workspace/bi-models", dependencies=signed_in)
    def ws_bi_models():
        from eai.workspaces import bi_models

        return {"models": bi_models(rt().graph, rt().store.by_id.get)}

    @app.get("/api/workspace/schema", dependencies=signed_in)
    def ws_schema(system: str = Query(..., pattern=r"^[A-Za-z0-9_-]{1,64}$")):
        from eai.workspaces import schema

        if system not in rt().settings.systems():
            raise HTTPException(404, f"No system {system}.")
        return {"system": system, "sample_database": system in rt().settings.sandboxes(built_only=True),
                "objects": schema(rt().settings, rt().graph, system)}

    @app.get("/api/graph/dependencies", dependencies=signed_in)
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
    async def agent(req: AgentRequest, user: CurrentUser):
        if req.allow_actions and user is not None and not user.has("developer", "data"):
            raise HTTPException(403, "Requesting a change ticket needs the developer or data role.")
        if req.systems:
            try:
                rt().settings.sources_for(req.systems)
            except KeyError as exc:
                raise HTTPException(422, str(exc.args[0])) from exc
        background = ""
        if app.state.memory is not None:  # profile, approved glossary and lessons: background for the planner and writer
            ctx = await asyncio.to_thread(app.state.memory.context, me_name(user), req.question, None)
            background = ctx.background()
            if rt().guard is not None and background:  # screened like evidence before the planner reads it
                background = rt().guard.clean(background)[0]
        return agent_events(app.state.agents.stream(req.question, req.systems, req.allow_actions, req.thread_id,
                                                    user=user, background=background))

    def may_open_run(user: User | None, thread_id: str) -> bool:
        """A run is opened or continued only by the person who started it, or by an approver.

        With logins off there is no one to tell apart. Someone else's run answers 404, like a run that does not
        exist, so thread IDs cannot be probed."""
        if user is None or user.has("approver"):
            return True
        owner = control().run_user(thread_id)
        return owner is not None and owner[0] == user.username

    @app.post("/api/agent/resume", dependencies=signed_in)
    async def agent_resume(req: ResumeRequest, user: CurrentUser):
        if not may_open_run(user, req.thread_id):
            raise HTTPException(404, "no run with that thread ID")
        return agent_events(app.state.agents.stream(thread_id=req.thread_id, resume=True))

    @app.get("/api/agent/state", dependencies=signed_in)
    async def agent_state(user: CurrentUser, thread_id: str = Query(..., pattern=r"^[A-Za-z0-9_.-]{1,64}$")):
        if not may_open_run(user, thread_id):
            raise HTTPException(404, "no run with that thread ID")
        values = await app.state.agents.values(thread_id)
        if not values.get("question"):
            raise HTTPException(404, "no run with that thread ID")
        keep = ("question", "systems", "plan", "plan_source", "findings", "contradictions", "replans", "trace",
                "tool_events", "answer", "ticket", "approval", "next", "thread_id")
        return {k: values.get(k) for k in keep}

    # ------------------------------------------------------------------ approvals (Phase 3)
    def control():
        return app.state.agents.ctx.control

    def request_view(rid: str, user: User | None = None) -> dict:
        req = control().get(rid)
        if req is None or not may_see_request(user, req):
            raise HTTPException(404, f"No request {rid}.")
        return {**req.public(), "history": control().history(rid)}

    def may_see_request(user: User | None, req) -> bool:
        """Approvers see every change request; anyone else only the requests their own runs made."""
        return user is None or user.has("approver") or req.requested_by == user.username

    def decide(fn):
        from eai.control import NotAllowed, RequestStateError

        try:
            return fn()
        except KeyError as exc:
            raise HTTPException(404, str(exc.args[0])) from exc
        except NotAllowed as exc:
            raise HTTPException(403, str(exc)) from exc
        except RequestStateError as exc:
            raise HTTPException(409, str(exc)) from exc

    def who(user: User | None, d: Decision) -> str:
        """The person deciding: the signed-in user; the typed name only with logins off."""
        return user.username if user else d.by

    @app.get("/api/approvals", dependencies=signed_in)
    def approvals(user: CurrentUser, status: str | None = Query(None, pattern="^(pending|approved|rejected|applied)$"),
                  thread_id: str | None = Query(None, pattern=r"^[A-Za-z0-9_.-]{1,64}$")):
        return {"requests": [r.public() for r in control().list(status, thread_id) if may_see_request(user, r)]}

    @app.get("/api/approvals/{rid}", dependencies=signed_in)
    def approval(rid: str, user: CurrentUser):
        return request_view(rid, user)

    @app.post("/api/approvals/{rid}/approve")
    def approve(rid: str, d: Decision, user: ApproverUser):
        decide(lambda: control().approve(rid, who(user, d)))
        return request_view(rid)

    @app.post("/api/approvals/{rid}/edit")
    def edit(rid: str, d: EditDecision, user: CurrentUser):
        from pydantic import ValidationError

        from eai.mcp.change_desk import TicketPayload

        req = control().get(rid)
        if req is None or not may_see_request(user, req):  # someone else's request reads as missing, as on GET
            raise HTTPException(404, f"No request {rid}.")
        if user is not None and not user.has("approver") and user.username != req.requested_by:
            raise HTTPException(403, "Editing a request needs the approver role, or must be your own run's request.")
        if req.tool != "file_ticket":
            raise HTTPException(422, f"Requests for {req.tool} cannot be edited here.")
        try:
            # the patch itself is made by code and cannot be edited here: reject the request and ask again instead
            edits = {k: v for k, v in d.payload.items() if k != "change"}
            payload = TicketPayload.model_validate({**req.payload, **edits}).approved_form()
        except ValidationError as exc:
            raise HTTPException(422, f"The edited ticket is not valid: {exc.error_count()} problems, "
                                     f"{exc.errors()[0]['loc']}: {exc.errors()[0]['msg']}") from exc
        decide(lambda: control().edit(rid, payload, who(user, d)))
        return request_view(rid)

    @app.post("/api/approvals/{rid}/reject")
    def reject(rid: str, d: RejectDecision, user: ApproverUser):
        decide(lambda: control().reject(rid, who(user, d), d.reason))
        return request_view(rid)

    @app.get("/api/audit", dependencies=[Depends(approver_user)])
    def audit(thread_id: str | None = Query(None, pattern=r"^[A-Za-z0-9_.-]{1,64}$"),
              limit: int = Query(200, ge=1, le=1000)):
        return {"calls": control().audit_log(thread_id, limit)}

    return app


app = create_app()
