"""The capped paid client used only for an approved check, and the notice shown when a model writes no text."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from eai.answer.service import CUT_NOTE, NO_TEXT_CUT
from eai.api.main import create_app
from eai.llm.budget import RESERVE_USD, BudgetExceeded, BudgetOpenRouterLLM, Ledger, budget_models
from eai.llm.client import THINK_TOKENS, LLMUnavailable
from eai.runtime import build_runtime


def _client(tmp_path, cap=1.0) -> BudgetOpenRouterLLM:
    return BudgetOpenRouterLLM("anthropic/claude-haiku-5.5", "test-key-not-real", Ledger(tmp_path / "spend.json", cap))


def test_reasoning_gets_its_own_room_so_the_answer_keeps_its_budget(tmp_path):
    body = _client(tmp_path)._request("anthropic/claude-haiku-5.5", [{"role": "user", "content": "hi"}], 0.1, 3072,
                                      stream=True)
    assert body["max_tokens"] == 3072 + THINK_TOKENS
    extra = body["extra_body"]
    assert extra["reasoning"] == {"max_tokens": THINK_TOKENS, "exclude": True}
    assert extra["provider"] == {"allow_fallbacks": False} and extra["usage"] == {"include": True}
    assert body["stream_options"] == {"include_usage": True}


def test_no_call_is_sent_once_the_cap_could_be_passed(tmp_path):
    llm = _client(tmp_path, cap=0.05)
    llm.ledger.add(0.05 - RESERVE_USD / 2, "anthropic/claude-haiku-5.5")
    with pytest.raises(BudgetExceeded):
        llm._request("anthropic/claude-haiku-5.5", [{"role": "user", "content": "hi"}], 0.1, 100, stream=False)


def test_reported_cost_is_charged_and_a_missing_cost_charges_the_reserve(tmp_path):
    llm = _client(tmp_path)
    llm._settle("anthropic/claude-haiku-5.5", "anthropic/claude-haiku-5.5",
                {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15, "cost": 0.0012}, ["ok"], "stop")
    llm._settle("anthropic/claude-haiku-5.5", None, None, ["ok"], "length")
    data = json.loads((tmp_path / "spend.json").read_text(encoding="utf-8"))
    assert data["calls"] == 2 and data["spent_usd"] == pytest.approx(0.0012 + RESERVE_USD)
    assert llm.last_call["truncated"] and not llm.last_call["cost_reported"]


def test_budget_models_need_the_iit_bombay_key(monkeypatch):
    monkeypatch.setenv("EAI_BUDGET_MODELS", "anthropic/claude-haiku-5.5, deepseek/deepseek-v4-flash")
    monkeypatch.delenv("OPENROUTER_IITB_KEY", raising=False)
    assert budget_models() == []
    monkeypatch.setenv("OPENROUTER_IITB_KEY", "test-key-not-real")
    assert budget_models() == ["anthropic/claude-haiku-5.5", "deepseek/deepseek-v4-flash"]


def test_an_evaluation_run_can_use_only_an_approved_capped_model(monkeypatch, tmp_path):
    from eai.config import load_settings
    from eai.llm.client import make_llm
    from eai.llm.free_only import FreeModelError

    monkeypatch.setenv("OPENROUTER_IITB_KEY", "test-key-not-real")
    monkeypatch.setenv("EAI_BUDGET_MODELS", "anthropic/claude-haiku-5.5")
    monkeypatch.setenv("EAI_BUDGET_LEDGER", str(tmp_path / "shared.json"))
    monkeypatch.setenv("EAI_BUDGET_LLM", "anthropic/claude-haiku-5.5")
    monkeypatch.setenv("EAI_REVIEW_MODEL", "gemini:gemini-3.5-flash-lite")  # never a second, uncapped reviewer
    settings = load_settings()
    assert (settings.llm.provider, settings.llm.model, settings.llm.review_model) == \
        ("budget", "anthropic/claude-haiku-5.5", "")
    llm = make_llm(settings.llm)
    assert isinstance(llm, BudgetOpenRouterLLM) and llm.ledger.path == tmp_path / "shared.json"
    monkeypatch.setenv("EAI_BUDGET_LLM", "openai/gpt-5")  # not on the approved list
    with pytest.raises(FreeModelError):
        make_llm(load_settings().llm)


class SilentLLM:
    """Spends its whole output allowance thinking and streams no visible text."""

    name = "silent-model"
    provider = "openrouter-budget"

    def __init__(self):
        self.last_call = {}

    async def stream(self, messages, temperature, max_tokens):
        self.last_call = {"finish_reason": "length", "truncated": True}
        return
        yield  # an async generator that yields nothing


def _events(response) -> list[tuple[str, dict]]:
    events, name = [], None
    for line in response.iter_lines():
        if line.startswith("event:"):
            name = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            events.append((name, json.loads(line.split(":", 1)[1].strip())))
    return events


def test_a_model_that_writes_nothing_gets_a_plain_notice_not_a_blank_answer(indexed):
    settings, _ = indexed
    rt = build_runtime(settings, reranker=None, llm=SilentLLM())
    with TestClient(create_app(rt)) as client:
        with client.stream("POST", "/api/chat", json={"query": "where are customer phones stored?",
                                                      "answer_mode": "explain"}) as response:
            events = dict(_events(response))
    assert events["answer"]["final_text"] == NO_TEXT_CUT
    assert events["done"]["final_text"] == NO_TEXT_CUT


class DroppedLLM:
    """Its streamed reply stops in the middle of the first sentence; asked again, it answers or fails."""

    name = "dropped-model"
    provider = "openrouter"
    whole = "Customer phones are stored in the customers table, in the phone column [S1]."

    def __init__(self, recovers: bool):
        self.recovers, self.last_call, self.asked = recovers, {}, 0

    async def stream(self, messages, temperature, max_tokens):
        self.asked += 1
        yield "Customer phones are"
        self.last_call = {"finish_reason": None, "truncated": True}

    async def complete(self, messages, temperature, max_tokens):
        if "evidence" not in messages[-1]["content"] or not self.recovers:
            raise LLMUnavailable("not now")
        self.last_call = {"finish_reason": "stop", "truncated": False}
        return self.whole


@pytest.mark.parametrize("recovers", [True, False])
def test_an_answer_that_stops_early_is_asked_for_again_or_marked_as_cut(indexed, recovers):
    settings, _ = indexed
    llm = DroppedLLM(recovers)
    with TestClient(create_app(build_runtime(settings, reranker=None, llm=llm))) as client:
        for _ in range(2):
            with client.stream("POST", "/api/chat", json={"query": "where are customer phones stored?",
                                                          "answer_mode": "explain"}) as response:
                events = dict(_events(response))
            text = events["done"]["final_text"]
            assert text == events["answer"]["final_text"]
            assert text == (llm.whole if recovers else "Customer phones are" + CUT_NOTE)
    if not recovers:
        assert llm.asked == 2  # an unfinished answer is never saved and given again
