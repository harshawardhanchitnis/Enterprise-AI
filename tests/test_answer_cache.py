"""Saved answers: a repeated first question is answered again with no model calls, and only when safe."""

import json
import time

from fastapi.testclient import TestClient

from eai.answer.cache import AnswerCache, normalise

SUPPORTED = {"valid": True, "cited": [], "unknown": [], "support": {"status": "supported", "problems": []}}


def test_only_reviewed_answers_are_saved_and_they_expire(tmp_path):
    cache = AnswerCache(tmp_path / "c.db", days=7, version="v1")
    key = cache.key("Where are orders stored?", sources=["shop"], model="default")
    assert key == cache.key("  where ARE orders   stored ", sources=["shop"], model="default")  # spacing, case, "?"
    assert key != cache.key("Where are orders stored?", sources=["other"], model="default")
    assert key != AnswerCache(tmp_path / "d.db", 7, "v2").key("Where are orders stored?", sources=["shop"],
                                                               model="default")  # a new index or prompt
    unreviewed = {"final_text": "In orders [S1].", "citations": {"support": {"status": "unchecked"}}}
    flagged = {"final_text": "In orders [S1].", "citations": {"support": {"status": "unsupported"}}}
    blocked = {"final_text": "Refused.", "blocked": True, "citations": SUPPORTED}
    for payload in (unreviewed, flagged, blocked, {"final_text": "", "citations": SUPPORTED}):
        assert not cache.put(key, {}, payload) and cache.get(key) is None
    assert cache.put(key, {"passages": []}, {"final_text": "In orders [S1].", "citations": SUPPORTED,
                                             "conversation_id": "c1", "llm_call": {"tokens": 5}})
    retrieval, payload, _ = cache.get(key)
    assert payload["final_text"] == "In orders [S1]." and "conversation_id" not in payload and "llm_call" not in payload
    cache.days = 1 / 86400 / 10  # a tenth of a second
    time.sleep(0.2)
    assert cache.get(key) is None
    assert AnswerCache(tmp_path / "off.db", days=0, version="v1").put(key, {}, {"final_text": "x", "citations": SUPPORTED}) is False
    assert normalise("What feeds bi.v_sales?") == "what feeds bi.v_sales"


def test_a_repeated_first_question_makes_no_model_calls(indexed):
    from eai.api.main import create_app
    from eai.runtime import build_runtime

    settings, _ = indexed
    runtime = build_runtime(settings, reranker=None, llm=None)
    calls = []

    async def fake_stream(question, *args, **kwargs):
        calls.append(question)
        yield "retrieval", {"passages": [], "mode": "hybrid", "scope": {"systems": None, "how": "all"}}
        yield "token", {"text": "Orders are stored in the orders table [S1]."}
        yield "done", {"final_text": "Orders are stored in the orders table [S1].", "citations": SUPPORTED,
                       "model": "test-model", "prompt": "answer_quick@v1", "elapsed_ms": 900}

    runtime.answers.stream = fake_stream

    def ask(client, question, conversation=None, **settings_sent):
        body = {"query": question, **({"conversation_id": conversation} if conversation else {}), **settings_sent}
        text = client.post("/api/chat", json=body).text
        return [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")][-1]

    with TestClient(create_app(runtime)) as client:
        client.app.state.answer_cache.clear()  # the indexed fixture's data folder is shared with other tests
        first = ask(client, "Where are orders stored, for the cache test?")
        assert len(calls) == 1 and not first.get("cached")
        again = ask(client, "where are orders stored, for the cache test")
        assert len(calls) == 1 and again["cached"] and again["final_text"] == first["final_text"]
        assert again["conversation_id"] != first["conversation_id"]  # a new conversation of its own
        # The web app names the default search settings; the saved answer is still found.
        named = ask(client, "Where are orders stored, for the cache test?",
                    mode=settings.retrieval.default_mode, top_k=settings.retrieval.top_k)
        assert len(calls) == 1 and named["cached"]
        stored = client.get(f"/api/history/{again['conversation_id']}").json()["messages"][1]
        assert stored["content"] == first["final_text"] and stored["meta"]["cached"]
        ask(client, "Where are orders stored, for the cache test?",
            conversation=first["conversation_id"])  # a follow-up: never a saved answer
        assert len(calls) == 2
        client.app.state.answer_cache.clear()
