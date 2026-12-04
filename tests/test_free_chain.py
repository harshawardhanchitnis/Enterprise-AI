"""Gemini free tier and the cross-provider free model chain. No network: fake transports stand in for
OpenRouter and Google, and a fake catalogue for OpenRouter's model list."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest
import yaml

from eai.config import LLMConfig, load_settings
from eai.llm.client import (
    THINK_TOKENS,
    FreeModelChain,
    GeminiFreeLLM,
    LLMUnavailable,
    OpenRouterFreeLLM,
    make_llm,
    parse_chain,
)
from eai.llm.free_only import GEMINI_FREE_MODELS, Catalogue, FreeModelError, check_gemini_model

OR_FREE = "vendor/good-model:free"
GEMINI = "gemini-3.5-flash-lite"
ZERO = {"prompt": "0", "completion": "0"}


def catalogue() -> Catalogue:
    return Catalogue(fetch=lambda: [{"id": OR_FREE, "pricing": dict(ZERO)},
                                    {"id": "openrouter/free", "pricing": dict(ZERO)}])


class Fake:
    """Scripted chat server: each entry is (status, served model, cost or None); finish is the finish_reason."""

    def __init__(self, script, finish="stop"):
        self.script = list(script)
        self.finish = finish
        self.bodies: list[dict] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.bodies.append(body)
        status, served, cost = self.script.pop(0)
        if status != 200:
            return httpx.Response(status, json={"error": {"message": "scripted", "code": status}})
        usage = {"prompt_tokens": 9, "completion_tokens": 2, "total_tokens": 11}
        if cost is not None:
            usage["cost"] = cost
        if not body.get("stream"):
            return httpx.Response(200, json={
                "id": "x", "object": "chat.completion", "created": 1, "model": served,
                "choices": [{"index": 0, "message": {"role": "assistant", "content": f"from {served}"},
                             "finish_reason": self.finish}], "usage": usage})
        chunks = [{"id": "x", "object": "chat.completion.chunk", "created": 1, "model": served,
                   "choices": [{"index": 0, "delta": {"content": f"from {served}"}, "finish_reason": None}]},
                  {"id": "x", "object": "chat.completion.chunk", "created": 1, "model": served,
                   "choices": [{"index": 0, "delta": {}, "finish_reason": self.finish}], "usage": usage}]
        sse = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=sse.encode())


def _http(fake):
    return httpx.AsyncClient(transport=httpx.MockTransport(fake))


def openrouter(script):
    fake = Fake(script)
    return OpenRouterFreeLLM([OR_FREE], "test-key", catalogue=catalogue(), backoff=0, http_client=_http(fake)), fake


@pytest.fixture(autouse=True)
def _gemini_confirmed(monkeypatch):
    monkeypatch.setenv("GEMINI_FREE_TIER_CONFIRMED", "yes")


def gemini(script, model=GEMINI, finish="stop"):
    fake = Fake(script, finish)
    return GeminiFreeLLM([model], "test-key", backoff=0, http_client=_http(fake)), fake


def run_stream(llm):
    async def go():
        return "".join([t async for t in llm.stream([{"role": "user", "content": "q"}], 0.1, 50)])
    return asyncio.run(go())


def run_complete(llm):
    return asyncio.run(llm.complete([{"role": "user", "content": "q"}], 0.1, 50))


PATHS = pytest.mark.parametrize("run", [run_stream, run_complete], ids=["streaming", "non-streaming"])


# --------------------------------------------------------------------------- Gemini free tier

@pytest.mark.parametrize("bad", ["gemini-3.1-pro-preview", "gemini-4-argon", "gemini-2.5-pro", "gemini-2.5-flash",
                                 "gemini-3.1-flash-image", "models/gemini-3.5-flash-lite", "gpt-4.1-mini", "", None])
def test_only_free_tier_gemini_models_are_accepted(bad):
    with pytest.raises(FreeModelError):
        check_gemini_model(bad)
    assert check_gemini_model(GEMINI) == GEMINI and GEMINI in GEMINI_FREE_MODELS


@PATHS
def test_gemini_requests_never_carry_tools_or_grounding(run):
    llm, fake = gemini([(200, GEMINI, None)])
    assert run(llm) == f"from {GEMINI}"
    body = fake.bodies[0]
    assert body["model"] == GEMINI
    assert not {"tools", "tool_choice", "extra_body", "google_search", "web_search_options"} & set(body)
    assert llm.last_call["provider"] == "gemini" and llm.last_call["cost_reported"] is False
    assert "no billing account" in llm.last_call["billing"]


@PATHS
def test_answers_cut_off_by_the_token_limit_are_flagged(run):
    llm, _ = gemini([(200, GEMINI, None)], finish="length")
    run(llm)
    assert llm.last_call["truncated"] is True and llm.last_call["finish_reason"] == "length"
    whole, _ = gemini([(200, GEMINI, None)])
    run(whole)
    assert whole.last_call["truncated"] is False
    dropped, _ = gemini([(200, GEMINI, None)], finish=None)  # the provider closed the reply without an ending
    run(dropped)
    assert dropped.last_call["truncated"] is True


@PATHS
def test_reasoning_gemini_models_get_room_to_think_before_answering(run):
    """gemini-3.6-flash thinks before it answers and the thinking counts against max_tokens, so it gets
    THINK_TOKENS more; Flash-Lite does not reason and keeps the answer's own limit."""
    thinker, fake = gemini([(200, "gemini-3.6-flash", None)], model="gemini-3.6-flash")
    run(thinker)
    assert fake.bodies[0]["max_tokens"] == 50 + THINK_TOKENS
    lite, fake = gemini([(200, GEMINI, None)])
    run(lite)
    assert fake.bodies[0]["max_tokens"] == 50


@PATHS
def test_gemini_reported_cost_stops(run):
    llm, _ = gemini([(200, GEMINI, 0.01)])
    with pytest.raises(FreeModelError):
        run(llm)


# --------------------------------------------------------------------------- the chain

@PATHS
def test_chain_falls_back_to_the_next_free_model(run):
    first, f1 = openrouter([(429, None, None), (429, None, None)])
    second, f2 = gemini([(200, GEMINI, None)])
    chain = FreeModelChain([first, second])
    assert run(chain) == f"from {GEMINI}"
    assert len(f1.bodies) == 2 and len(f2.bodies) == 1  # bounded retries on the first, then the next
    assert chain.last_call["provider"] == "gemini" and chain.last_call["chain_position"] == 2
    assert "rate limited" in chain.last_call["chain_skipped"][0]


def test_a_failed_member_rests_so_the_next_call_goes_straight_on():
    first, f1 = openrouter([(429, None, None), (429, None, None)])
    second, f2 = gemini([(200, GEMINI, None), (200, GEMINI, None)])
    chain = FreeModelChain([first, second], cooldown=60)
    run_complete(chain)
    run_complete(chain)
    assert len(f1.bodies) == 2 and len(f2.bodies) == 2  # the second call did not touch the resting member


@PATHS
def test_a_charge_from_any_member_stops_the_whole_chain(run):
    first, _ = openrouter([(200, OR_FREE, 0.002)])
    second, f2 = gemini([(200, GEMINI, None)])
    with pytest.raises(FreeModelError):
        run(FreeModelChain([first, second]))
    assert f2.bodies == []  # never "rescued" by another model after a free-only violation


@PATHS
def test_an_exhausted_chain_ends_in_a_clear_error(run):
    first, _ = openrouter([(429, None, None), (429, None, None)])
    second, _ = gemini([(401, None, None)])
    with pytest.raises(LLMUnavailable, match="No free model in the chain"):
        run(FreeModelChain([first, second]))


# --------------------------------------------------------------------------- configuration

def test_chain_entries_are_checked_per_provider():
    assert parse_chain([f"openrouter:{OR_FREE}", f"gemini:{GEMINI}", "openrouter:openrouter/free"]) == [
        ("openrouter", OR_FREE), ("gemini", GEMINI), ("openrouter", "openrouter/free")]
    for bad in (["openai:gpt-4.1-mini"], ["openrouter:openai/gpt-4.1-mini"], ["openrouter:openrouter/auto"],
                ["gemini:gemini-3.1-pro-preview"], ["openrouter:openrouter/free"], [GEMINI], [],
                [f"gemini:{GEMINI}", f"gemini:{GEMINI}"]):
        with pytest.raises(FreeModelError):
            parse_chain(bad)


def test_gemini_needs_the_free_tier_confirmation(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.delenv("GEMINI_FREE_TIER_CONFIRMED")
    with pytest.raises(FreeModelError, match="GEMINI_FREE_TIER_CONFIRMED"):
        GeminiFreeLLM([GEMINI], "test-key")
    cfg = LLMConfig(provider="free", models=[f"openrouter:{OR_FREE}", f"gemini:{GEMINI}"])
    assert [m.provider for m in make_llm(cfg, catalogue=catalogue()).members] == ["openrouter"]  # skipped
    monkeypatch.setenv("GEMINI_FREE_TIER_CONFIRMED", "yes")
    assert [m.provider for m in make_llm(cfg, catalogue=catalogue()).members] == ["openrouter", "gemini"]


def test_members_without_keys_are_skipped(monkeypatch):
    cfg = LLMConfig(provider="free", models=[f"openrouter:{OR_FREE}", f"gemini:{GEMINI}"])
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert make_llm(cfg, catalogue=catalogue()) is None
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    chain = make_llm(cfg, catalogue=catalogue())
    assert [m.provider for m in chain.members] == ["gemini"]
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    assert [m.provider for m in make_llm(cfg, catalogue=catalogue()).members] == ["openrouter", "gemini"]


def test_the_free_router_works_as_a_later_member_only(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    cfg = LLMConfig(provider="free", models=[f"openrouter:{OR_FREE}", f"gemini:{GEMINI}", "openrouter:openrouter/free"])
    chain = make_llm(cfg, catalogue=catalogue())
    assert [m.name for m in chain.members] == [OR_FREE, "openrouter/free"]
    # with the pinned members skipped (no Gemini key here), the random router may not end up answering first
    with pytest.raises(FreeModelError):
        make_llm(LLMConfig(provider="free", models=[f"gemini:{GEMINI}", "openrouter:openrouter/free"]),
                 catalogue=catalogue())


def test_an_explicit_chain_wins_over_per_provider_pins(monkeypatch, tmp_path):
    path = tmp_path / "settings.yaml"
    path.write_text(yaml.safe_dump({"llm": {"provider": "free", "models": [f"openrouter:{OR_FREE}"]}}), encoding="utf-8")
    monkeypatch.setenv("OPENROUTER_MODEL", "vendor/pinned:free")
    assert load_settings(path).llm.models == ["openrouter:vendor/pinned:free"]  # the pin replaces the entry
    monkeypatch.setenv("EAI_LLM_CHAIN", f"openrouter:{OR_FREE},gemini:{GEMINI}")
    assert load_settings(path).llm.models == [f"openrouter:{OR_FREE}", f"gemini:{GEMINI}"]  # used as written


def test_unsafe_overrides_of_the_chain_are_refused(monkeypatch, tmp_path):
    path = tmp_path / "settings.yaml"
    path.write_text(yaml.safe_dump({"llm": {"provider": "free",
                                            "models": [f"openrouter:{OR_FREE}", f"gemini:{GEMINI}"]}}),
                    encoding="utf-8")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    for var, value in (("GEMINI_MODEL", "gemini-3.1-pro-preview"), ("OPENROUTER_MODEL", "vendor/good-model"),
                       ("EAI_LLM_CHAIN", f"gemini:{GEMINI},openai:gpt-4.1-mini")):
        monkeypatch.setenv(var, value)
        with pytest.raises(FreeModelError):
            make_llm(load_settings(path).llm, catalogue=catalogue())
        monkeypatch.delenv(var)
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.8-flash")  # a free-tier model replaces the Gemini entry
    chain = make_llm(load_settings(path).llm, catalogue=catalogue())
    assert [m.name for m in chain.members] == [OR_FREE, "gemini-3.8-flash"]
    with pytest.raises(FreeModelError):
        make_llm(LLMConfig(provider="free", models=[f"gemini:{GEMINI}"], base_url="https://example.com/v1"))


def test_rate_limited_retries_wait_as_asked_but_never_long():
    from types import SimpleNamespace

    from eai.llm.client import MAX_RETRY_WAIT, _retry_delay

    def exc(headers=None, text=""):
        return SimpleNamespace(response=SimpleNamespace(headers=headers or {}, text=text))
    assert _retry_delay(exc({"retry-after": "7"})) == 7.0
    google = '[{"error": {"code": 429, "details": [{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "33s"}]}}]'
    assert _retry_delay(exc(text=google)) == 33.0
    assert _retry_delay(exc({"retry-after": "3600"})) == MAX_RETRY_WAIT
    assert _retry_delay(exc()) is None and _retry_delay(SimpleNamespace()) is None
