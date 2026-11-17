import json

from fastapi.testclient import TestClient

from eai.answer.citations import check_citations
from eai.answer.prompt import PromptTemplate, build_messages
from eai.api.main import create_app
from eai.config import PROJECT_ROOT
from eai.models import Passage
from eai.runtime import build_runtime


def _p(pid: str, symbol: str) -> Passage:
    return Passage(id=pid, source="s", path="x.sql", layer="data", language="sql", kind="table", symbol=symbol,
                   start_line=1, end_line=3, text=f"SQL TABLE {symbol}")


def test_citations_flag_unknown_handles_and_coverage():
    handles = {"S1": _p("a", "customers"), "S2": _p("b", "orders")}
    out = check_citations("Customers live in `customers` [S1]. Totals come from a made-up place [S7].\n"
                          "Sources: [S1][S7]", handles)
    assert [c["handle"] for c in out["cited"]] == ["S1"]
    assert out["unknown"] == ["S7"] and out["valid"] is False
    assert out["coverage"] == 1.0


def test_prompt_has_six_slots_and_fenced_evidence():
    tpl = PromptTemplate.load(PROJECT_ROOT / "prompts" / "answer_c0.yaml")
    system = tpl.system()
    for slot in ("# Role", "# Context", "# Task", "# Constraints", "# Format", "# Examples"):
        assert slot in system
    msgs = build_messages(tpl, "Where are customers?", {"S1": _p("a", "customers")},
                          [{"role": "user", "content": "hi"}, {"role": "tool", "content": "ignored"}], 16000)
    assert [m["role"] for m in msgs] == ["system", "user", "user"]
    assert "<evidence>" in msgs[-1]["content"] and "[S1] id: a" in msgs[-1]["content"]
    assert msgs[-1]["content"].rstrip().endswith(tpl.reminder)


class FakeLLM:
    name = "fake-model"

    async def stream(self, messages, temperature, max_tokens):
        for t in ["Phones are in ", "`customers.phone` [S1]. ", "Also [S999].\nSources: [S1]"]:
            yield t


def _sse_events(response) -> list[tuple[str, dict]]:
    events, name = [], None
    for line in response.iter_lines():
        if line.startswith("event:"):
            name = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            events.append((name, json.loads(line.split(":", 1)[1].strip())))
    return events


def test_api_status_search_and_graph(indexed):
    settings, report = indexed
    rt = build_runtime(settings, reranker=None, llm=None)
    with TestClient(create_app(rt)) as client:
        assert client.get("/api/health").json()["status"] == "ok"
        status = client.get("/api/status").json()
        assert status["index"]["passages"] == report.passages
        assert status["llm"]["model"] == "extractive-fallback"
        hits = client.post("/api/search", json={"query": "customer phone", "mode": "bm25"}).json()["hits"]
        assert hits and hits[0]["handle"] == "S1"
        assert client.post("/api/search", json={"query": "x", "mode": "nope"}).status_code == 422
        assert status["systems"]["docs"] == ["docs"]
        scoped = client.post("/api/search", json={"query": "customer phone", "systems": ["docs"]}).json()
        assert scoped["sources"] == ["docs"] and all(h["layer"] == "doc" for h in scoped["hits"])
        assert scoped["scope"] == {"systems": ["docs"], "how": "chosen"}
        unscoped = client.post("/api/search", json={"query": "customer phone"}).json()
        assert unscoped["scope"]["how"] == "all" and unscoped["sources"] is None  # auto_scope is off by default
        auto = client.post("/api/search", json={"query": "customer phone", "auto_scope": True}).json()
        assert auto["scope"]["how"] in ("guessed", "all") and "reason" in auto["scope"]
        assert client.post("/api/search", json={"query": "x", "systems": ["nope"]}).status_code == 422
        passage = client.get("/api/passage", params={"id": hits[0]["id"]}).json()
        assert passage["id"] == hits[0]["id"]
        impact = client.get("/api/graph/impact", params={"id": "data:column:customers.phone"}).json()
        assert any(i["kind"] == "endpoint" for i in impact["impacted"])
        assert client.get("/api/graph/node", params={"id": "nope"}).status_code == 404


def test_chat_streams_retrieval_tokens_and_checked_citations(indexed):
    settings, _ = indexed
    rt = build_runtime(settings, reranker=None, llm=FakeLLM())
    with TestClient(create_app(rt)) as client, client.stream(
        "POST", "/api/chat", json={"query": "where are customer phones stored?"}
    ) as response:
        events = _sse_events(response)
    names = [n for n, _ in events]
    assert names[0] == "retrieval" and names[-1] == "done" and "token" in names
    passages = events[0][1]["passages"]
    assert passages and passages[0]["handle"] == "S1"
    done = events[-1][1]
    assert done["model"] == "fake-model"
    # Expanded production discovery can legitimately supply S9; the fake citation stays outside its bounded pool.
    assert done["citations"]["unknown"] == ["S999"]
    assert done["citations"]["cited"][0]["passage_id"] == passages[0]["id"]


def test_chat_without_a_model_uses_extractive_fallback(indexed):
    settings, _ = indexed
    rt = build_runtime(settings, reranker=None, llm=None)
    with TestClient(create_app(rt)) as client, client.stream(
        "POST", "/api/chat", json={"query": "customer phone"}
    ) as response:
        events = _sse_events(response)
    text = "".join(p["text"] for n, p in events if n == "token")
    assert text.startswith("No language model is configured")
    assert events[-1][1]["citations"]["valid"] is True


class CarryRouter:
    """Stands in for the system router: keeps 'docs' whenever there is an earlier question."""

    def route_conversation(self, question, earlier):
        from eai.retrieval.router import Route
        if earlier:
            return Route(system="docs", carried_from=earlier[-1], carried_markers=["glossary"])
        return Route(system=None)


def test_chat_passes_earlier_user_questions_to_the_router(indexed):
    settings, _ = indexed
    rt = build_runtime(settings, reranker=None, llm=None)
    rt.router = CarryRouter()
    history = [{"role": "user", "content": "What does the glossary say?"},
               {"role": "assistant", "content": "an answer that must not count as a question"}]
    with TestClient(create_app(rt)) as client, client.stream(
        "POST", "/api/chat", json={"query": "customer phone", "history": history, "auto_scope": True}
    ) as response:
        events = _sse_events(response)
    retrieval = events[0][1]
    assert retrieval["scope"]["systems"] == ["docs"] and retrieval["scope"]["how"] == "guessed"
    assert retrieval["scope"]["carried_from"] == "What does the glossary say?"
    assert all(p["layer"] == "doc" for p in retrieval["passages"])


def test_grouped_citations_count_and_each_handle_is_checked():
    handles = {"S1": _p("a", "customers"), "S2": _p("b", "orders")}
    out = check_citations("Customers are in `customers` and orders in `orders` [S1, S2].\n"
                          "Totals come from a made-up place [S2; S7].\nSources: [S1], [S2]", handles)
    assert [c["handle"] for c in out["cited"]] == ["S1", "S2"] and out["unknown"] == ["S7"]
    assert out["coverage"] == 1.0 and out["valid"] is False
