"""Free-only OpenRouter guard: paid models, paid fallbacks, unknown or nonzero prices, unsafe overrides and
reported charges are all refused, on both the streaming and the non-streaming path. No network: a fake
transport stands in for OpenRouter and a fake catalogue for its model list."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest
import yaml

from eai.config import LLMConfig, load_settings
from eai.llm.client import LLMUnavailable, OpenRouterFreeLLM, make_llm
from eai.llm.free_only import ZERO_MAX_PRICE, Catalogue, FreeModelError, check_model_id, is_zero_pricing

FREE = "vendor/good-model:free"
FREE_2 = "vendor/other-model:free"
PAID = "vendor/good-model"
ZERO = {"prompt": "0", "completion": "0"}


def catalogue(**extra) -> Catalogue:
    models = [{"id": FREE, "pricing": dict(ZERO)}, {"id": FREE_2, "pricing": dict(ZERO)},
              {"id": "openrouter/free", "pricing": dict(ZERO)},
              {"id": PAID, "pricing": {"prompt": "0.0000002", "completion": "0.0000008"}}]
    models += [{"id": k, "pricing": v} for k, v in extra.items()]
    return Catalogue(fetch=lambda: models)


# --------------------------------------------------------------------------- IDs and prices

@pytest.mark.parametrize("bad", ["openai/gpt-4.1-mini", PAID, "openrouter/auto", "vendor/m:free:online",
                                 "vendor/m:online", "vendor/m:nitro", "m:free", "/m:free", "vendor/:free", "", None])
def test_only_exact_free_ids_are_accepted(bad):
    with pytest.raises(FreeModelError):
        check_model_id(bad)


def test_free_router_only_as_fallback():
    assert check_model_id(FREE) == FREE
    assert check_model_id("openrouter/free", allow_router=True) == "openrouter/free"
    with pytest.raises(FreeModelError):
        check_model_id("openrouter/free")  # never the pinned model: it picks a different model each time


@pytest.mark.parametrize("pricing,ok", [
    ({"prompt": "0", "completion": "0", "request": "0", "image": "0"}, True),
    ({"prompt": 0, "completion": 0.0}, True),
    ({"prompt": "0", "completion": "0.000001"}, False),
    ({"prompt": "0", "overrides": {"tier": "x"}}, False),  # non-numeric: unknown, so not free
    ({"prompt": "-1"}, False), ({"prompt": "free"}, False), ({}, False), (None, False), ({"prompt": True}, False),
])
def test_pricing_must_be_verifiably_zero(pricing, ok):
    assert is_zero_pricing(pricing) is ok


def test_catalogue_refuses_unknown_and_priced_models():
    cat = catalogue(**{"vendor/odd:free": {"prompt": "0", "completion": "0.5"}})
    assert cat.verify(FREE)["id"] == FREE
    for model in ("vendor/missing:free", PAID, "vendor/odd:free"):
        with pytest.raises(FreeModelError):
            cat.verify(model)


def test_unreachable_catalogue_refuses_every_model():
    def boom():
        raise httpx.ConnectError("offline")

    with pytest.raises(FreeModelError, match="catalogue"):
        Catalogue(fetch=boom).verify(FREE)


# --------------------------------------------------------------------------- configuration

def test_paid_providers_models_and_unsafe_overrides_are_refused(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key-not-real")
    with pytest.raises(FreeModelError):
        make_llm(LLMConfig(provider="openai", model="gpt-4.1-mini"))
    for cfg in (LLMConfig(provider="openrouter", model=PAID),
                LLMConfig(provider="openrouter", model="openrouter/auto"),
                LLMConfig(provider="openrouter", model="openrouter/free"),
                LLMConfig(provider="openrouter", model=FREE, fallback_models=[PAID]),
                LLMConfig(provider="openrouter", model=FREE, fallback_models=["openrouter/auto"]),
                LLMConfig(provider="openrouter", model=FREE, base_url="https://api.openai.com/v1")):
        with pytest.raises(FreeModelError):
            make_llm(cfg, catalogue=catalogue())
    # a free ID the catalogue prices above zero is refused when the client starts
    with pytest.raises(FreeModelError):
        make_llm(LLMConfig(provider="openrouter", model="vendor/odd:free"),
                 catalogue=catalogue(**{"vendor/odd:free": {"prompt": "1"}}))


def test_environment_overrides_are_checked_too(monkeypatch, tmp_path):
    path = tmp_path / "settings.yaml"
    path.write_text(yaml.safe_dump({"llm": {"provider": "openrouter", "model": FREE}}), encoding="utf-8")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key-not-real")
    for var, value in (("OPENROUTER_MODEL", PAID), ("EAI_LLM_MODEL", "openai/gpt-4.1-mini"),
                       ("OPENROUTER_FALLBACK_MODELS", f"{FREE_2},{PAID}"), ("EAI_LLM_PROVIDER", "openai")):
        monkeypatch.setenv(var, value)
        with pytest.raises(FreeModelError):
            make_llm(load_settings(path).llm, catalogue=catalogue())
        monkeypatch.delenv(var)
    assert make_llm(load_settings(path).llm, catalogue=catalogue()).name == FREE


def test_no_key_means_no_model(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    assert make_llm(LLMConfig(provider="openrouter", model=FREE), catalogue=catalogue()) is None
    with pytest.raises(FreeModelError):  # but a paid configuration is refused even without a key
        make_llm(LLMConfig(provider="openrouter", model=PAID))


# --------------------------------------------------------------------------- requests and responses

class FakeOpenRouter:
    """Answers chat requests from a script of (status, served model, cost) and records every request body."""

    def __init__(self, script):
        self.script = list(script)
        self.bodies: list[dict] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.bodies.append(body)
        status, served, cost = self.script.pop(0)
        if status != 200:
            return httpx.Response(status, json={"error": {"message": "scripted", "code": status}})
        usage = {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12}
        if cost is not None:
            usage["cost"] = cost
        if not body.get("stream"):
            return httpx.Response(200, json={
                "id": "gen-1", "object": "chat.completion", "created": 1, "model": served,
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "Owners [S1]."},
                             "finish_reason": "stop"}], "usage": usage})
        chunks = [{"id": "gen-1", "object": "chat.completion.chunk", "created": 1, "model": served,
                   "choices": [{"index": 0, "delta": {"role": "assistant", "content": part}, "finish_reason": None}]}
                  for part in ("Owners ", "[S1].")]
        chunks.append({"id": "gen-1", "object": "chat.completion.chunk", "created": 1, "model": served,
                       "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}], "usage": usage})
        sse = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=sse.encode())


def client(script, models=(FREE,)):
    fake = FakeOpenRouter(script)
    http = httpx.AsyncClient(transport=httpx.MockTransport(fake))
    llm = OpenRouterFreeLLM(list(models), "test-key-not-real", catalogue=catalogue(), backoff=0, http_client=http)
    return llm, fake


def run_stream(llm):
    async def go():
        return "".join([t async for t in llm.stream([{"role": "user", "content": "q"}], 0.1, 50)])
    return asyncio.run(go())


def run_complete(llm):
    return asyncio.run(llm.complete([{"role": "user", "content": "q"}], 0.1, 50))


@pytest.mark.parametrize("run", [run_stream, run_complete], ids=["streaming", "non-streaming"])
def test_requests_carry_zero_price_ceilings_and_nothing_paid(run):
    llm, fake = client([(200, FREE, 0)])
    assert run(llm) == "Owners [S1]."
    body = fake.bodies[0]
    assert body["model"] == FREE
    assert body["provider"]["max_price"] == ZERO_MAX_PRICE  # prompt, completion, request and image all at 0
    assert not {"models", "plugins", "route", "web_search_options"} & set(body)  # no paid fallbacks or tools
    assert llm.last_call["served_by"] == FREE and llm.last_call["served_by_verified_free"] is True
    assert llm.last_call["usage"]["cost"] == 0 and llm.last_call["cost_reported"] is True


@pytest.mark.parametrize("run", [run_stream, run_complete], ids=["streaming", "non-streaming"])
def test_a_reported_charge_stops(run):
    llm, _ = client([(200, FREE, 0.0004)])
    with pytest.raises(FreeModelError, match="cost"):
        run(llm)


@pytest.mark.parametrize("run", [run_stream, run_complete], ids=["streaming", "non-streaming"])
def test_a_paid_serving_model_stops(run):
    llm, _ = client([(200, "vendor/other-paid", 0)])
    llm.catalogue = Catalogue(fetch=lambda: [{"id": FREE, "pricing": ZERO},
                                             {"id": "vendor/other-paid", "pricing": {"prompt": "1"}}])
    with pytest.raises(FreeModelError, match="price above zero"):
        run(llm)


@pytest.mark.parametrize("run", [run_stream, run_complete], ids=["streaming", "non-streaming"])
def test_missing_cost_is_recorded_not_assumed_zero(run):
    llm, _ = client([(200, FREE, None)])
    run(llm)
    assert llm.last_call["cost_reported"] is False


@pytest.mark.parametrize("run", [run_stream, run_complete], ids=["streaming", "non-streaming"])
def test_rate_limits_retry_then_fall_back_only_to_verified_free_models(run):
    llm, fake = client([(429, None, None), (429, None, None), (200, FREE_2, 0)], models=(FREE, FREE_2))
    assert run(llm) == "Owners [S1]."
    assert [b["model"] for b in fake.bodies] == [FREE, FREE, FREE_2]  # bounded: two tries, then the fallback
    assert all(b["provider"]["max_price"] == ZERO_MAX_PRICE for b in fake.bodies)
    assert llm.last_call["served_by"] == FREE_2


@pytest.mark.parametrize("run", [run_stream, run_complete], ids=["streaming", "non-streaming"])
def test_exhausted_free_models_end_in_a_clear_error(run):
    llm, fake = client([(429, None, None)] * 2 + [(404, None, None)], models=(FREE, FREE_2))
    with pytest.raises(LLMUnavailable, match="No verified free model"):
        run(llm)
    assert len(fake.bodies) == 3


@pytest.mark.parametrize("status", [400, 401, 402])
@pytest.mark.parametrize("run", [run_stream, run_complete], ids=["streaming", "non-streaming"])
def test_refusals_stop_without_retrying_or_dropping_controls(run, status):
    llm, fake = client([(status, None, None)], models=(FREE, FREE_2))
    with pytest.raises(LLMUnavailable):
        run(llm)
    assert len(fake.bodies) == 1  # a rejected request is never resent without its price ceilings


def test_a_catalogue_outage_starts_the_client_but_sends_nothing_unverified():
    import asyncio

    from eai.llm.client import LLMUnavailable, OpenRouterFreeLLM
    from eai.llm.free_only import CatalogueUnavailable

    online = {"up": False}

    def fetch():
        if not online["up"]:
            raise httpx.ConnectError("offline")
        return [{"id": FREE, "pricing": {"prompt": "0", "completion": "0"}}]

    sent: list[dict] = []

    def server(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"id": "x", "object": "chat.completion", "created": 1, "model": FREE,
                                         "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"},
                                                      "finish_reason": "stop"}],
                                         "usage": {"prompt_tokens": 1, "completion_tokens": 1, "cost": 0}})

    llm = OpenRouterFreeLLM([FREE], "test-key", catalogue=Catalogue(fetch=fetch), backoff=0,
                            http_client=httpx.AsyncClient(transport=httpx.MockTransport(server)))
    messages = [{"role": "user", "content": "q"}]
    with pytest.raises(LLMUnavailable, match="catalogue"):  # a chain moves on; nothing reached the model
        asyncio.run(llm.complete(messages, 0.1, 10))
    assert sent == [] and issubclass(CatalogueUnavailable, FreeModelError)
    online["up"] = True  # the catalogue answers again: requests are verified and sent as usual
    assert asyncio.run(llm.complete(messages, 0.1, 10)) == "ok" and len(sent) == 1
    # a model the catalogue prices above zero still fails at start-up, outage or not
    priced = Catalogue(fetch=lambda: [{"id": FREE, "pricing": {"prompt": "0.000001", "completion": "0"}}])
    with pytest.raises(FreeModelError, match="not verifiably free"):
        OpenRouterFreeLLM([FREE], "test-key", catalogue=priced)


def test_a_local_tool_call_the_server_cannot_parse_is_asked_again_a_little_warmer():
    import asyncio
    from types import SimpleNamespace

    from eai.llm.client import LLMUnavailable, OllamaLLM

    class Completions:
        def __init__(self, failures):
            self.failures, self.temps = failures, []

        async def create(self, **kw):
            self.temps.append(kw["temperature"])
            if len(self.temps) <= self.failures:
                raise RuntimeError("Error code: 500 - qwen3.5 tool call parsing failed")
            msg = SimpleNamespace(content="ok", tool_calls=None)
            return SimpleNamespace(model="qwen", usage=None, choices=[SimpleNamespace(message=msg, finish_reason="stop")])

    llm = OllamaLLM("qwen", "http://127.0.0.1:11434/v1", think_for=set())
    llm._client = SimpleNamespace(chat=SimpleNamespace(completions=Completions(2)))
    turn = asyncio.run(llm.chat([{"role": "user", "content": "hi"}], 0.1, 50))
    assert turn.content == "ok" and [round(t, 2) for t in llm._client.chat.completions.temps] == [0.1, 0.4, 0.7]
    llm._client = SimpleNamespace(chat=SimpleNamespace(completions=Completions(3)))
    with pytest.raises(LLMUnavailable):
        asyncio.run(llm.chat([{"role": "user", "content": "hi"}], 0.1, 50))
