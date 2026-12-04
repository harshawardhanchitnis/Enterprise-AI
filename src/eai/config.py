"""Loads the single versioned config file (config/settings.yaml) plus a few environment overrides.

Prompts, model IDs, sampling settings and retrieval parameters all live in that one file, as the
capstone's deployment requirement asks. Secrets (API keys) only ever come from the environment.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _project_root() -> Path:
    """The project folder holding config/, prompts/ and demo-estate/.

    EAI_HOME when set; else the source tree this module lives in, when it has the config (running from a
    checkout); else the working directory (an installed package, as in the Docker image)."""
    if os.environ.get("EAI_HOME"):
        return Path(os.environ["EAI_HOME"]).resolve()
    source_tree = Path(__file__).resolve().parents[2]
    if (source_tree / "config" / "settings.yaml").exists():
        return source_tree
    return Path.cwd()


PROJECT_ROOT = _project_root()
DEFAULT_CONFIG = PROJECT_ROOT / "config" / "settings.yaml"


@dataclass
class SourceConfig:
    name: str
    path: Path
    include: list[str] = field(default_factory=lambda: ["**/*"])
    exclude: list[str] = field(default_factory=list)
    sql_dialect: str = "postgres"
    database: str | None = None  # qualifies SQL names as database.schema.name (SQL Server projects)
    system: str = ""  # the application or estate this source belongs to; questions can be scoped to one


@dataclass
class RetrievalConfig:
    top_k: int = 8
    candidates: int = 30
    rrf_k: int = 60
    embedder: str = "fastembed"
    embed_model: str = "BAAI/bge-small-en-v1.5"
    reranker: str = "fastembed"
    rerank_model: str = "jinaai/jina-reranker-v1-turbo-en"
    rerank_top: int = 20
    rerank_strategy: str = "fuse"  # fuse: reranker votes in RRF with the hybrid ranking | replace: reranker order wins
    vector_store: str = "local"
    qdrant_url: str = "http://localhost:6333"
    collection: str = "passages"
    query_rewrite: bool = True
    auto_scope: bool = False  # guess a question's system when none is chosen (see retrieval/router.py)
    default_mode: str = "hybrid_rerank"


@dataclass
class LLMConfig:
    provider: str = "none"  # openrouter (free models only) | ollama | none
    model: str = ""  # OpenRouter: an exact ':free' model ID, pinned; OPENROUTER_MODEL overrides it
    fallback_models: list[str] = field(default_factory=list)  # verified ':free' IDs or openrouter/free
    # provider 'free': free models across providers, tried in order ('openrouter:<id>:free', 'gemini:<id>')
    models: list[str] = field(default_factory=list)
    base_url: str | None = None
    temperature: float = 0.1
    max_tokens: int = 900
    context_window: int = 16000
    retry_attempts: int = 2  # per model, for rate limits and outages; bounded to 3 in code
    model_verified_on: str | None = None  # date the pinned model was checked free in OpenRouter's catalogue
    # The source check (does each excerpt support its claim?) normally runs on the model that answered. A small
    # local model is a weak reviewer: on 14 answers from an outside review, qwen3.5:9b called 11 unsupported,
    # many of them correct. "provider:model" (gemini:..., openrouter:...:free, ollama:...) has another free model
    # do the review. Empty: the answering model reviews. EAI_REVIEW_MODEL overrides it. A hosted reviewer
    # receives the answer and its excerpts, so leave this empty when nothing may leave the machine.
    review_model: str = ""


@dataclass
class FilterDimension:
    table: str
    key: str
    label: str
    bindings: list[str] = field(default_factory=list)  # physical sandbox table.column targets


@dataclass
class SandboxConfig:
    """The read-only demo database agents may query (see eai/sandbox.py)."""

    database: Path = Path("data/sandbox/petclinic.db")
    system: str = "petclinic"
    scripts: list[Path] = field(default_factory=list)  # PostgreSQL scripts it is built from, in order
    max_rows: int = 200
    timeout_ms: int = 2000
    dialect: str = "postgres"  # the SQL dialect queries are read in (sqlglot name); SQLite also works
    # Built from a SQL Server backup instead of scripts (eai/sandbox_restore.py):
    backup: Path | None = None
    image: str | None = None  # SQL Server container image, pinned by digest
    db_name: str | None = None
    schemas: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)  # the indexed sources whose database it copies (empty: its system)
    # Selected tables of a second backup (the data warehouse), copied beside the transactional tables under
    # schema-prefixed names: {"backup": Path, "db_name": str, "tables": ["Fact.Sale", ...], "sources": [...]}
    warehouse: dict | None = None
    filter_dimensions: list[FilterDimension] = field(default_factory=list)


@dataclass
class AgentConfig:
    """Phase 2 multi-agent workflow, with Phase 3 control (approvals, hooks, audit)."""

    change_desk: Path = Path("data/change_desk.db")  # mock tracker: tickets filed after a person approves
    checkpoints: str = "sqlite:///data/checkpoints.db"  # overridden by EAI_CHECKPOINTS (PostgreSQL in Docker)
    max_replans: int = 2
    max_tool_calls: int = 4  # per specialist, per step
    max_revisions: int = 1  # verifier -> revise loops
    prompts: Path = Path("prompts/agents")
    control_db: Path = Path("data/control.db")  # action requests, their history, the tool audit log
    approval_key: Path = Path("data/approval.key")  # signs approvals; EAI_APPROVAL_SECRET overrides
    max_tool_calls_per_run: int = 40  # pre-tool budget hook
    max_queries_per_run: int = 12  # database queries per run
    # Fewer model calls (both off until measured on a frozen held-out set; see docs/accuracy-work.md):
    plan_simple_by_rules: bool = False  # one system, no ticket, one obvious specialist: skip the planning call
    model_verify: str = "always"  # "always", or "when_needed": skip the verifier call when every code check passes


@dataclass
class GuardConfig:
    """Phase 3 guardrails (eai/guard). Off unless the config turns them on (the shipped config does)."""

    enabled: bool = False
    input: bool = True  # refuse questions that try to change the assistant's instructions
    content: bool = True  # remove instructions hidden in passages and tool results before a model reads them
    output: bool = True  # redact secrets, drop links from nowhere, withhold answers that repeat a prompt
    classifier: bool = True  # use the local prompt-injection classifier when it has been downloaded
    model_dir: Path = Path("data/models/prompt-injection")
    input_threshold: float = 0.9
    content_threshold: float = 0.95
    # Links an answer may contain: a domain ("learn.microsoft.com", subdomains included) or a URL prefix
    # ("https://github.com/microsoft/"). Any other link is removed, even one copied from the evidence, since a
    # planted document can carry a phishing link (red-team I10).
    allowed_links: list[str] = field(default_factory=list)
    links_from_evidence: bool = False  # True restores the old rule: also keep any link found in the evidence


@dataclass
class MemoryConfig:
    """Phase 3 memory (eai/memory). Off unless the config turns it on (the shipped config does)."""

    enabled: bool = False
    store: str = "sqlite:///data/memory.db"  # EAI_MEMORY_STORE overrides (PostgreSQL in Docker)
    window_turns: int = 3  # turns kept verbatim; older ones fold into the running summary
    retention_days: int = 30  # conversations older than this are deleted


@dataclass
class ChecksConfig:
    """Code checks on written answers that catch made-up claims (eai/answer/names.py, claims.py, factcheck.py).
    EAI_CHECKS=off turns every one off (the before/after comparison does)."""

    names: bool = True  # backticked names the index, the question and the excerpts all lack
    quotes: bool = True  # the writer quotes the excerpt behind each claim; code checks the words are there
    numbers: bool = True  # every number must be in the question, an excerpt or a query result
    links: bool = True  # "X reads/loads/feeds Y" between graph objects needs a path in the graph
    factcheck: bool = True  # the local NLI model, when downloaded (`eai factcheck download`)
    factcheck_dir: Path = Path("data/models/factcheck")
    factcheck_contradiction: float = 0.9  # report a sentence its excerpts contradict at least this much ...
    factcheck_entailment: float = 0.5  # ... and entail less than this
    factcheck_serious: bool = False  # its findings fail the source check (off: shown as notes; see checks.py)
    abstain_below: float | None = None  # best reranker score under which the answer says the sources lack it
    self_consistency: bool = False  # hosted free models only: answer twice, flag claims the second leaves out

    def any(self) -> bool:
        return self.names or self.quotes or self.numbers or self.links or self.factcheck or self.self_consistency


@dataclass
class AuthConfig:
    """Phase 3 logins. Off unless the config turns it on (the shipped config/settings.yaml does)."""

    required: bool = False
    users_db: Path = Path("data/users.db")
    key: Path = Path("data/auth.key")  # signs session tokens; EAI_AUTH_SECRET overrides
    token_hours: float = 8.0
    # People may create their own account on the sign-in page, with signup_roles. Approver is left out on purpose:
    # anyone could otherwise make two accounts and approve their own change. Give it with `eai users roles`.
    allow_signup: bool = True
    signup_roles: tuple[str, ...] = ("developer", "data")


@dataclass
class Settings:
    config_path: Path
    version: int
    data_dir: Path
    index_dir: Path
    graph_db_url: str
    sources: list[SourceConfig]
    retrieval: RetrievalConfig
    llm: LLMConfig
    prompts: dict[str, Path]
    cors_origins: list[str]
    sandbox: SandboxConfig = field(default_factory=SandboxConfig)
    extra_sandboxes: list[SandboxConfig] = field(default_factory=list)
    agents: AgentConfig = field(default_factory=AgentConfig)
    auth: AuthConfig = field(default_factory=AuthConfig)
    guard: GuardConfig = field(default_factory=GuardConfig)
    memory: MemoryConfig = field(default_factory=MemoryConfig)
    checks: ChecksConfig = field(default_factory=ChecksConfig)
    answer_cache_days: float = 7.0  # saved answers to repeated first questions (eai/answer/cache.py); 0 = off

    def sandboxes(self, built_only: bool = False) -> dict[str, SandboxConfig]:
        """System name -> its read-only sample database: the PetClinic sandbox first, then the others."""
        out = {c.system: c for c in [self.sandbox, *self.extra_sandboxes]}
        return {k: c for k, c in out.items() if c.database.exists()} if built_only else out

    def systems(self) -> dict[str, list[str]]:
        """System name -> its source names, in config order."""
        out: dict[str, list[str]] = {}
        for s in self.sources:
            out.setdefault(s.system, []).append(s.name)
        return out

    def sources_for(self, systems: list[str] | None) -> set[str] | None:
        """Source names of the given systems; None (no filter) when no system is given."""
        if not systems:
            return None
        known = self.systems()
        unknown = [s for s in systems if s not in known]
        if unknown:
            raise KeyError(f"Unknown system(s) {unknown}. Known: {list(known)}")
        return {src for s in systems for src in known[s]}

    def source(self, name: str) -> SourceConfig:
        for s in self.sources:
            if s.name == name:
                return s
        raise KeyError(f"Unknown source '{name}'. Known: {[s.name for s in self.sources]}")


def _resolve(path: str | Path) -> Path:
    p = Path(path)
    return p if p.is_absolute() else (PROJECT_ROOT / p)


def load_dotenv(path: Path | None = None) -> None:
    """Minimal .env loader: KEY=VALUE lines; never overrides variables already set, never prints values.
    EAI_DOTENV names another file (the test suite points it at nothing, so it never sees real keys)."""
    path = path or Path(os.environ.get("EAI_DOTENV") or PROJECT_ROOT / ".env")
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _apply_model_overrides(llm: LLMConfig) -> None:
    """Environment overrides for the models; every value is checked again when the clients start.

    EAI_LLM_CHAIN replaces llm.models, and an explicit chain is used exactly as written. Otherwise
    OPENROUTER_MODEL and GEMINI_MODEL replace that provider's first entry in the configured chain. They
    also set llm.model for the single-provider settings."""
    explicit_chain = bool(os.environ.get("EAI_LLM_CHAIN", "").strip())
    if explicit_chain:
        llm.models = [m.strip() for m in os.environ["EAI_LLM_CHAIN"].split(",") if m.strip()]
    for provider, var in (("openrouter", "OPENROUTER_MODEL"), ("gemini", "GEMINI_MODEL")):
        value = os.environ.get(var, "").strip()
        if not value:
            continue
        if llm.provider == provider:
            llm.model = value
        if explicit_chain:
            continue
        for n, entry in enumerate(llm.models):
            if entry.split(":", 1)[0] == provider:
                llm.models[n] = f"{provider}:{value}"
                break
    if os.environ.get("OPENROUTER_FALLBACK_MODELS"):
        llm.fallback_models = [m.strip() for m in os.environ["OPENROUTER_FALLBACK_MODELS"].split(",") if m.strip()]
    if os.environ.get("EAI_BUDGET_LLM", "").strip():
        # An approved paid check: every model call of this process goes to that capped model (it must also be
        # listed in EAI_BUDGET_MODELS, with OPENROUTER_IITB_KEY set, or the client refuses it).
        llm.provider, llm.model, llm.review_model = "budget", os.environ["EAI_BUDGET_LLM"].strip(), ""


def _checks(raw: dict, data_dir: Path) -> ChecksConfig:
    switches = ("names", "quotes", "numbers", "links", "factcheck", "self_consistency")
    cfg = ChecksConfig(**{k: bool(raw[k]) for k in switches if k in raw},
                       factcheck_serious=bool(raw.get("factcheck_serious", False)),
                       factcheck_dir=_resolve(raw.get("factcheck_dir") or data_dir / "models" / "factcheck"),
                       factcheck_contradiction=float(raw.get("factcheck_contradiction", 0.9)),
                       factcheck_entailment=float(raw.get("factcheck_entailment", 0.5)),
                       abstain_below=None if raw.get("abstain_below") is None else float(raw["abstain_below"]))
    if os.environ.get("EAI_CHECKS", "").strip().lower() in ("0", "off", "false", "no"):
        for k in switches:
            setattr(cfg, k, False)
        cfg.abstain_below = None
    return cfg


def load_settings(path: str | Path | None = None) -> Settings:
    import yaml

    load_dotenv()
    config_path = Path(path or os.environ.get("EAI_CONFIG", DEFAULT_CONFIG))
    raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))

    paths = raw.get("paths", {})
    data_dir = _resolve(os.environ.get("EAI_DATA_DIR", paths.get("data_dir", "data")))
    index_dir = _resolve(os.environ.get("EAI_INDEX_DIR", paths.get("index_dir", "data/index")))
    graph_db_url = os.environ.get("DATABASE_URL") or paths.get("graph_db", "")
    if not graph_db_url:
        graph_db_url = f"sqlite:///{(data_dir / 'graph.db').as_posix()}"
    elif graph_db_url.startswith("sqlite:///") and not graph_db_url.startswith("sqlite:////"):
        rel = graph_db_url.removeprefix("sqlite:///")
        if not Path(rel).is_absolute():
            graph_db_url = f"sqlite:///{_resolve(rel).as_posix()}"

    sources = [
        SourceConfig(
            name=s["name"],
            path=_resolve(s["path"]),
            include=s.get("include", ["**/*"]),
            exclude=s.get("exclude", []),
            sql_dialect=s.get("sql_dialect", "postgres"),
            database=s.get("database"),
            system=s.get("system") or s["name"],
        )
        for s in raw.get("sources", [])
    ]

    retrieval = RetrievalConfig(**raw.get("retrieval", {}))
    if os.environ.get("EAI_QDRANT_URL"):
        retrieval.vector_store = "url"
        retrieval.qdrant_url = os.environ["EAI_QDRANT_URL"]
    if os.environ.get("EAI_EMBEDDER"):
        retrieval.embedder = os.environ["EAI_EMBEDDER"]
    if os.environ.get("EAI_RERANKER"):
        retrieval.reranker = os.environ["EAI_RERANKER"]

    llm = LLMConfig(**raw.get("llm", {}))
    if os.environ.get("EAI_LLM_PROVIDER"):
        llm.provider = os.environ["EAI_LLM_PROVIDER"]
    if os.environ.get("EAI_LLM_MODEL"):
        llm.model = os.environ["EAI_LLM_MODEL"]
    if os.environ.get("EAI_LLM_CONTEXT_WINDOW"):
        llm.context_window = int(os.environ["EAI_LLM_CONTEXT_WINDOW"])
    if os.environ.get("EAI_REVIEW_MODEL") is not None:
        llm.review_model = os.environ["EAI_REVIEW_MODEL"].strip()
    _apply_model_overrides(llm)

    prompts = {k: _resolve(v) for k, v in raw.get("prompts", {}).items()}
    cors = raw.get("api", {}).get("cors_origins", ["http://localhost:5173"])

    def sandbox_config(sb: dict, default_db: Path, default_system: str) -> SandboxConfig:
        return SandboxConfig(
            database=_resolve(sb.get("database") or default_db),
            system=sb.get("system", default_system),
            scripts=[_resolve(x) for x in sb.get("scripts", [])],
            max_rows=int(sb.get("max_rows", 200)),
            timeout_ms=int(sb.get("timeout_ms", 2000)),
            dialect=sb.get("dialect", "postgres"),
            backup=_resolve(sb["backup"]) if sb.get("backup") else None,
            image=sb.get("image"),
            db_name=sb.get("db_name"),
            schemas=list(sb.get("schemas", [])),
            sources=list(sb.get("sources", [])),
            warehouse={"backup": _resolve(wh["backup"]), "db_name": wh["db_name"], "tables": list(wh["tables"]),
                       "sources": list(wh.get("sources", []))} if (wh := sb.get("warehouse")) else None,
            filter_dimensions=[FilterDimension(**d) for d in sb.get("filter_dimensions", [])],
        )

    sandbox = sandbox_config(dict(raw.get("sandbox") or {}), data_dir / "sandbox" / "petclinic.db", "petclinic")
    extra_sandboxes = [sandbox_config(dict(x), data_dir / "sandbox" / f"{x['system']}.db", x["system"])
                       for x in raw.get("more_sandboxes") or []]
    ag = dict(raw.get("agents") or {})
    checkpoints = os.environ.get("EAI_CHECKPOINTS") or ag.get("checkpoints") or ""
    if not checkpoints:
        checkpoints = f"sqlite:///{(data_dir / 'checkpoints.db').as_posix()}"
    elif checkpoints.startswith("sqlite:///") and not Path(checkpoints.removeprefix("sqlite:///")).is_absolute():
        checkpoints = f"sqlite:///{_resolve(checkpoints.removeprefix('sqlite:///')).as_posix()}"
    agents = AgentConfig(
        change_desk=_resolve(ag.get("change_desk") or data_dir / "change_desk.db"),
        checkpoints=checkpoints,
        max_replans=int(ag.get("max_replans", 2)),
        max_tool_calls=int(ag.get("max_tool_calls", 4)),
        max_revisions=int(ag.get("max_revisions", 1)),
        prompts=_resolve(ag.get("prompts", "prompts/agents")),
        control_db=_resolve(ag.get("control_db") or data_dir / "control.db"),
        approval_key=_resolve(ag.get("approval_key") or data_dir / "approval.key"),
        max_tool_calls_per_run=int(ag.get("max_tool_calls_per_run", 40)),
        max_queries_per_run=int(ag.get("max_queries_per_run", 12)),
        plan_simple_by_rules=bool(ag.get("plan_simple_by_rules", False)),
        model_verify=str(ag.get("model_verify", "always")),
    )
    au = dict(raw.get("auth") or {})
    required = au.get("required", False)
    if os.environ.get("EAI_AUTH_REQUIRED"):
        required = os.environ["EAI_AUTH_REQUIRED"].strip().lower() in ("1", "true", "yes")
    gu = dict(raw.get("guard") or {})
    guard = GuardConfig(
        enabled=bool(gu.get("enabled", False)), input=bool(gu.get("input", True)), content=bool(gu.get("content", True)),
        output=bool(gu.get("output", True)), classifier=bool(gu.get("classifier", True)),
        model_dir=_resolve(gu.get("model_dir") or data_dir / "models" / "prompt-injection"),
        input_threshold=float(gu.get("input_threshold", 0.9)), content_threshold=float(gu.get("content_threshold", 0.95)),
        allowed_links=[str(a).strip() for a in gu.get("allowed_links", []) or [] if str(a).strip()],
        links_from_evidence=bool(gu.get("links_from_evidence", False)))
    if os.environ.get("EAI_GUARD"):  # on | off, for experiments
        guard.enabled = os.environ["EAI_GUARD"].strip().lower() in ("1", "on", "true", "yes")
    me = dict(raw.get("memory") or {})
    mem_store = os.environ.get("EAI_MEMORY_STORE") or me.get("store") or ""
    if not mem_store:
        mem_store = f"sqlite:///{(data_dir / 'memory.db').as_posix()}"
    elif mem_store.startswith("sqlite:///") and not Path(mem_store.removeprefix("sqlite:///")).is_absolute():
        mem_store = f"sqlite:///{_resolve(mem_store.removeprefix('sqlite:///')).as_posix()}"
    memory = MemoryConfig(enabled=bool(me.get("enabled", False)), store=mem_store,
                          window_turns=int(me.get("window_turns", 3)), retention_days=int(me.get("retention_days", 30)))
    if os.environ.get("EAI_MEMORY"):  # on | off, for the memory-on/off comparison
        memory.enabled = os.environ["EAI_MEMORY"].strip().lower() in ("1", "on", "true", "yes")
    auth = AuthConfig(required=bool(required), users_db=_resolve(au.get("users_db") or data_dir / "users.db"),
                      key=_resolve(au.get("key") or data_dir / "auth.key"),
                      token_hours=float(au.get("token_hours", 8)), allow_signup=bool(au.get("allow_signup", True)),
                      signup_roles=tuple(au.get("signup_roles", ["developer", "data"])))
    if os.environ.get("EAI_ALLOW_SIGNUP"):
        auth.allow_signup = os.environ["EAI_ALLOW_SIGNUP"].strip().lower() in ("1", "true", "yes")
    if os.environ.get("EAI_SIGNUP_ROLES"):  # comma-separated, e.g. developer,data
        auth.signup_roles = tuple(r.strip() for r in os.environ["EAI_SIGNUP_ROLES"].split(",") if r.strip())

    return Settings(
        config_path=config_path,
        version=int(raw.get("version", 1)),
        data_dir=data_dir,
        index_dir=index_dir,
        graph_db_url=graph_db_url,
        sources=sources,
        retrieval=retrieval,
        llm=llm,
        prompts=prompts,
        cors_origins=cors,
        sandbox=sandbox,
        extra_sandboxes=extra_sandboxes,
        agents=agents,
        auth=auth,
        guard=guard,
        memory=memory,
        checks=_checks(dict(raw.get("checks") or {}), data_dir),
        answer_cache_days=float(os.environ.get("EAI_ANSWER_CACHE_DAYS") or raw.get("api", {}).get("answer_cache_days", 7)),
    )
