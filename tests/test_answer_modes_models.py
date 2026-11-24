"""Answer length modes, the per-question model choice, the answer shown before its review, calculations answered
from the sample data, and the estate-wide data-flow view."""

from __future__ import annotations

import json
from types import SimpleNamespace

import networkx as nx
import pytest
from fastapi.testclient import TestClient

from eai import data_answers
from eai.answer import diagram as diagrams
from eai.answer.modes import is_calculation, resolve
from eai.api.main import create_app
from eai.llm import choices as choices_module
from eai.llm.choices import ModelRegistry
from eai.llm.client import OllamaLLM
from eai.models import Edge, Node, Passage
from eai.runtime import build_runtime

PINNED = "openrouter:nvidia/nemotron-3-ultra-550b-a55b:free"
GEMINI = "gemini:gemini-3.5-flash-lite"


def test_auto_mode_is_quick_for_lookups_and_full_for_explanations():
    assert resolve("auto", "What is the grain of bi.v_sales?") == "quick"
    assert resolve(None, "Which column holds the order status?") == "quick"
    assert resolve("auto", "Explain how sales move from the source tables to Power BI") == "explain"
    assert resolve("auto", "dw.fact_sale_line", {"intent": "inventory"}) == "explain"
    assert resolve("auto", "tables", {"requested_count": 5}) == "explain"
    assert resolve("auto", " ".join(["word"] * 30)) == "explain"
    # An explicit choice always wins.
    assert resolve("quick", "Explain everything in depth") == "quick"
    assert resolve("explain", "What is the grain of bi.v_sales?") == "explain"


def test_only_questions_over_rows_are_calculations():
    assert is_calculation("How many completed orders were there in March 2025?")
    assert is_calculation("What is the total net sales by region?")
    assert is_calculation("Which plan has the highest average order value?")
    assert not is_calculation("How many tables are in the warehouse?")  # counts the estate's objects
    assert not is_calculation("Which view feeds the Sales Performance page?")
    # Questions about what a view counts or how a measure is built are definitions, not calculations.
    assert not is_calculation("In bi.v_sales_month_region, which order status is included and is the count of rows, "
                              "customers, or distinct orders?")
    assert not is_calculation("What is the denominator of the average resolution time?")


def _settings(models):
    return SimpleNamespace(llm=SimpleNamespace(models=models, provider="free", base_url=None, retry_attempts=1))


@pytest.fixture
def registry(monkeypatch):
    monkeypatch.setattr(choices_module, "ollama_models", lambda base, timeout=1.5: ["qwen3.5:9b"])
    for var in ("OPENROUTER_API_KEY", "GEMINI_API_KEY", "GEMINI_FREE_TIER_CONFIRMED"):
        monkeypatch.delenv(var, raising=False)
    return ModelRegistry(_settings([PINNED, GEMINI, "openrouter:openrouter/free"]), None)


def test_choices_list_the_default_local_and_free_models_and_refuse_others(registry):
    listed = {c.id: c for c in registry.choices()}
    assert list(listed) == ["default", "ollama:qwen3.5:9b", PINNED, GEMINI, "openrouter:openrouter/free"]
    assert listed["default"].available and listed["ollama:qwen3.5:9b"].local and listed["ollama:qwen3.5:9b"].reasoning
    assert not listed[PINNED].available and "OPENROUTER_API_KEY is not set" in listed[PINNED].reason
    assert "random free model" in listed["openrouter:openrouter/free"].label
    with pytest.raises(KeyError, match="Unknown model"):
        registry.get("openai:gpt-4o")  # never listed, so never built
    with pytest.raises(KeyError, match="not available"):
        registry.get(PINNED)
    local = registry.get("ollama:qwen3.5:9b", think=True)
    assert isinstance(local, OllamaLLM) and local.think and local.name == "qwen3.5:9b"
    assert registry.get("ollama:qwen3.5:9b", think=True) is local  # one client per choice
    assert registry.get(None) is None and registry.get("default") is None  # the configured default


def test_choices_say_whether_a_key_is_set_but_never_carry_it(registry, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test-not-a-real-key")
    monkeypatch.setenv("GEMINI_API_KEY", "gm-test-not-a-real-key")
    listed = {c.id: c for c in registry.choices()}
    assert listed[PINNED].available
    # A Gemini key alone is not enough: its free tier must be confirmed.
    assert not listed[GEMINI].available and "free tier is not confirmed" in listed[GEMINI].reason
    public = json.dumps([c.public() for c in registry.choices()])
    assert "not-a-real-key" not in public


class FakeLLM:
    name = "fake-model"

    async def stream(self, messages, temperature, max_tokens):
        for t in ["Phones are in ", "`customers.phone` [S1].\n", "Sources: [S1]"]:
            yield t


def _events(response) -> list[tuple[str, dict]]:
    events, name = [], None
    for line in response.iter_lines():
        if line.startswith("event:"):
            name = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            events.append((name, json.loads(line.split(":", 1)[1].strip())))
    return events


def test_the_answer_is_shown_before_its_review_and_unknown_models_are_refused(indexed):
    settings, _ = indexed
    rt = build_runtime(settings, reranker=None, llm=FakeLLM())
    with TestClient(create_app(rt)) as client:
        models = client.get("/api/models").json()
        assert models["default"] == "default" and models["models"][0]["id"] == "default"
        assert all("key" not in m for m in models["models"])
        refused = client.post("/api/chat", json={"query": "where are phones?", "model": "openai:gpt-4o"})
        assert refused.status_code == 422
        with client.stream("POST", "/api/chat", json={"query": "where are customer phones stored?",
                                                      "answer_mode": "quick"}) as response:
            events = _events(response)
    names = [n for n, _ in events]
    assert names.index("answer") < names.index("done") and names[-1] == "done"
    answer = dict(events)["answer"]
    assert answer["answer_mode"] == "quick" and "customers.phone" in answer["final_text"]
    assert events[-1][1]["answer_mode"] == "quick"


def test_a_calculation_is_answered_by_the_data_service_with_its_query(indexed, monkeypatch):
    settings, _ = indexed
    asked = []

    async def ask(self, question, system=None, candidates=None):
        asked.append(question)
        return SimpleNamespace(status="verified", sql="SELECT COUNT(*) AS orders FROM orders", columns=["orders"],
                               rows=[[20]], truncated=False, text="There were 20 orders [Q1].", system="shop",
                               untraced=[], checked_filters=[], how="model", seconds=0.1, calls=[])

    monkeypatch.setattr(data_answers.DataAnswerService, "ask", ask)
    rt = build_runtime(settings, reranker=None, llm=FakeLLM())
    with TestClient(create_app(rt)) as client, client.stream(
            "POST", "/api/chat", json={"query": "How many orders were placed last month?"}) as response:
        events = _events(response)
    done = events[-1][1]
    assert asked == ["How many orders were placed last month?"]
    assert events[0][1]["mode"] == "data" and done["answer_mode"] == "data"
    assert "SELECT COUNT(*) AS orders FROM orders" in done["final_text"] and "| 20 |" in done["final_text"]
    assert done["citations"]["support"]["status"] == "source_backed" and done["data"]["rows"] == [[20]]


class Graph:
    def __init__(self, nodes, edges):
        self.graph = nx.MultiDiGraph()
        for n in nodes:
            self.graph.add_node(n.id, **n.model_dump())
        for e in edges:
            self.graph.add_edge(e.src, e.dst, key=e.type, **e.model_dump())


def _flow_estate():
    def table(name, kind="table"):
        return Node(id=f"data:{kind}:shop.{name}", kind=kind, layer="data", name=f"shop.{name}", source="shop-sql")

    nodes = [table("src.orders"), table("src.order_lines"), table("dw.fact_sales"), table("bi.v_sales", "view"),
             Node(id="bi:table:Shop/Sales", kind="table", layer="bi", name="Sales", source="shop-bi"),
             Node(id="bi:model:Shop", kind="model", layer="bi", name="Shop model", source="shop-bi"),
             Node(id="bi:report:Shop", kind="report", layer="bi", name="Shop report", source="shop-bi"),
             Node(id="data:table:other.x", kind="table", layer="data", name="other.x", source="other-sql")]
    edges = [Edge(src="data:view:shop.bi.v_sales", dst="data:table:shop.dw.fact_sales", type="reads"),
             Edge(src="bi:table:Shop/Sales", dst="data:view:shop.bi.v_sales", type="snapshot_of"),
             Edge(src="bi:model:Shop", dst="bi:table:Shop/Sales", type="contains"),
             Edge(src="bi:report:Shop", dst="bi:model:Shop", type="uses")]
    load = Passage(id="p-load", source="shop-sql", path="load.sql", layer="data", language="sql", kind="statement",
                   symbol="load.sql", start_line=1, end_line=3,
                   text="SQL INSERT in load.sql\n\nINSERT INTO dw.fact_sales (id, amount) SELECT l.id, l.amount "
                        "FROM src.order_lines l JOIN src.orders o ON o.id = l.order_id")
    return Graph(nodes, edges), diagrams.statement_lineage([load])


def test_estate_flow_draws_one_systems_whole_flow_from_indexed_edges():
    graph, lineage = _flow_estate()
    flow = diagrams.estate_flow(graph, {"shop-sql", "shop-bi"}, lineage)
    labels = {(e["src"].split(":")[-1], e["dst"].split(":")[-1]): e["label"] for e in flow["edges"]}
    assert labels[("shop.src.orders", "shop.dw.fact_sales")] == "loads"
    assert labels[("shop.dw.fact_sales", "shop.bi.v_sales")] == "read by"
    assert labels[("shop.bi.v_sales", "Shop/Sales")] == "imported as"
    assert labels[("Shop/Sales", "Shop")] == "in model" and labels[("Shop", "Shop")] == "used by"
    assert all(e["status"] == "confirmed" for e in flow["edges"]) and not flow["truncated"]
    assert "data:table:other.x" not in {n["id"] for n in flow["nodes"]}  # another system's object
    without = diagrams.estate_flow(graph, {"shop-sql", "shop-bi"}, lineage, include_sources=False)
    assert "data:table:shop.src.orders" not in {n["id"] for n in without["nodes"]}
    cut = diagrams.estate_flow(graph, {"shop-sql", "shop-bi"}, lineage, limit=3)
    assert cut["truncated"] and cut["total"] == 7 and len(cut["nodes"]) == 3


def test_estate_flow_draws_dbt_sources_seeds_and_models():
    def dbt(kind, name):
        return Node(id=f"data:dbt_{kind}:jaffle/{name}", kind=f"dbt_{kind}", layer="data", name=name, source="jaffle")

    nodes = [dbt("source", "raw.orders"), dbt("seed", "country_codes"), dbt("model", "orders_cleaned"),
             dbt("model", "order_stats"), dbt("test", "assert_positive")]
    edges = [Edge(src="data:dbt_model:jaffle/orders_cleaned", dst="data:dbt_source:jaffle/raw.orders", type="reads"),
             Edge(src="data:dbt_model:jaffle/orders_cleaned", dst="data:dbt_seed:jaffle/country_codes", type="reads",
                  confidence="possible"),
             Edge(src="data:dbt_model:jaffle/order_stats", dst="data:dbt_model:jaffle/orders_cleaned", type="reads"),
             Edge(src="data:dbt_test:jaffle/assert_positive", dst="data:dbt_model:jaffle/order_stats", type="tests")]
    flow = diagrams.estate_flow(Graph(nodes, edges), {"jaffle"}, {})
    found = {(e["src"].split("/")[-1], e["dst"].split("/")[-1]): e["status"] for e in flow["edges"]}
    assert found == {("raw.orders", "orders_cleaned"): "confirmed", ("country_codes", "orders_cleaned"): "unconfirmed",
                     ("orders_cleaned", "order_stats"): "confirmed"}
    assert flow["confirmed"] == 2 and "data:dbt_test:jaffle/assert_positive" not in {n["id"] for n in flow["nodes"]}


def test_the_data_service_gets_the_guides_traps_and_conventions(tmp_path):
    from eai.config import SourceConfig
    from eai.guides import sql_notes

    guide = ["# Shop guide (draft)", "", "Intro.", "", "## Naming conventions", "Prefixes.", "",
             "## Traps that change the answer", "Lines are not orders.", "", "## Who to ask", "Nobody.", ""]
    (tmp_path / "shop.md").write_text("\n".join(guide), encoding="utf-8")
    settings = SimpleNamespace(sources=[SourceConfig(name="shop-guide", path=tmp_path, include=["*.md"], system="shop"),
                                        SourceConfig(name="shop-sql", path=tmp_path, include=["*.md"], system="shop")])
    notes = sql_notes(settings, "shop")
    assert "Lines are not orders." in notes and "Prefixes." in notes and "Nobody." not in notes
    assert sql_notes(settings, "other") == ""


def test_a_separate_review_model_checks_the_sources_and_is_named(indexed, monkeypatch):
    # llm.review_model: a stronger free model can check a small local model's answers (outside review, Nov 2026).
    from eai.config import LLMConfig
    from eai.llm.client import OllamaLLM, make_reviewer

    assert make_reviewer(LLMConfig(provider="ollama", model="qwen3.5:9b")) is None
    assert isinstance(make_reviewer(LLMConfig(provider="ollama", review_model="ollama:qwen3.5:9b")), OllamaLLM)

    class Reviewer:
        name = "review-model"
        seen: list = []

        async def complete(self, messages, temperature, max_tokens):
            self.seen.append(messages)
            self.last_call = {"served_by": "review-model"}
            return '{"supported": true, "problems": []}'

    settings, _ = indexed
    rt = build_runtime(settings, reranker=None, llm=FakeLLM())
    rt.answers.reviewer = Reviewer()
    with TestClient(create_app(rt)) as client, client.stream(
            "POST", "/api/chat", json={"query": "where are customer phones stored?", "answer_mode": "quick"}) as response:
        events = _events(response)
    support = events[-1][1]["citations"]["support"]
    assert Reviewer.seen and support == {"status": "supported", "problems": [], "reviewed_by": "review-model"}


def test_review_model_comes_from_the_config_or_the_environment(monkeypatch):
    from eai.config import load_settings

    monkeypatch.delenv("EAI_REVIEW_MODEL", raising=False)
    assert load_settings().llm.review_model == ""
    monkeypatch.setenv("EAI_REVIEW_MODEL", "gemini:gemini-3.5-flash-lite")
    assert load_settings().llm.review_model == "gemini:gemini-3.5-flash-lite"
