"""Tool calling on the free-only clients: only the project's own functions, with every free-only check intact.
No network: a fake transport stands in for OpenRouter and Google."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from eai.llm.client import (
    GEMINI_SKIP_SIGNATURE,
    ChatTurn,
    FreeModelChain,
    GeminiFreeLLM,
    LLMUnavailable,
    OpenRouterFreeLLM,
    ToolCall,
)
from eai.llm.free_only import Catalogue, FreeModelError, check_tool_choice, check_tools

OR_FREE = "vendor/good-model:free"
OR_FREE_2 = "vendor/other-model:free"
GEMINI = "gemini-3.5-flash-lite"
ZERO = {"prompt": "0", "completion": "0"}
SEARCH = {"type": "function", "function": {"name": "search", "description": "Search passages",
                                           "parameters": {"type": "object", "properties": {"query": {"type": "string"}},
                                                          "required": ["query"]}}}
SIGNATURE = {"extra_content": {"google": {"thought_signature": "sig-from-gemini"}}}


def catalogue(paid: tuple[str, ...] = ()) -> Catalogue:
    models = [{"id": m, "pricing": dict(ZERO)} for m in (OR_FREE, OR_FREE_2)]
    models += [{"id": m, "pricing": {"prompt": "0.000001", "completion": "0.000002"}} for m in paid]
    return Catalogue(fetch=lambda: models)


class Fake:
    """Scripted server. Each entry: (status, served model, cost or None, tool calls or None)."""

    def __init__(self, script):
        self.script = list(script)
        self.bodies: list[dict] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.bodies.append(body)
        status, served, cost, calls = self.script.pop(0)
        if status != 200:
            return httpx.Response(status, json={"error": {"message": "scripted", "code": status}})
        usage = {"prompt_tokens": 9, "completion_tokens": 2, "total_tokens": 11}
        if cost is not None:
            usage["cost"] = cost
        message = {"role": "assistant", "content": None if calls else "done"}
        if calls:
            message["tool_calls"] = calls
        if body.get("stream"):
            chunk = {"id": "x", "object": "chat.completion.chunk", "created": 1, "model": served,
                     "choices": [{"index": 0, "delta": {"content": "done"}, "finish_reason": "stop"}], "usage": usage}
            return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                  content=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode())
        return httpx.Response(200, json={"id": "x", "object": "chat.completion", "created": 1, "model": served,
                                         "choices": [{"index": 0, "message": message,
                                                      "finish_reason": "tool_calls" if calls else "stop"}],
                                         "usage": usage})


def call(name="search", args='{"query": "owners"}', cid="call_1", **extra) -> dict:
    return {"id": cid, "type": "function", "function": {"name": name, "arguments": args}, **extra}


def openrouter(script, models=(OR_FREE,), paid=()):
    fake = Fake(script)
    llm = OpenRouterFreeLLM(list(models), "test-key", catalogue=catalogue(paid), backoff=0,
                            http_client=httpx.AsyncClient(transport=httpx.MockTransport(fake)))
    return llm, fake


@pytest.fixture
def gemini(monkeypatch):
    monkeypatch.setenv("GEMINI_FREE_TIER_CONFIRMED", "yes")

    def make(script):
        fake = Fake(script)
        return GeminiFreeLLM([GEMINI], "test-key", backoff=0,
                             http_client=httpx.AsyncClient(transport=httpx.MockTransport(fake))), fake
    return make


def chat(llm, messages=None, tools=(SEARCH,), choice="auto") -> ChatTurn:
    return asyncio.run(llm.chat(messages or [{"role": "user", "content": "q"}], 0.1, 50, list(tools), choice))


# ------------------------------------------------------------------- which tools may be offered
@pytest.mark.parametrize("tools", [
    [{"type": "web_search"}],                                              # OpenRouter's paid search tool
    [{"type": "function", "function": {"name": "google_search"}}],          # named like Gemini grounding
    [{"type": "function", "function": {"name": "Web_Search"}}],
    [{"google_search": {}}],                                                # Gemini's grounding declaration
    [{**SEARCH, "plugins": [{"id": "web"}]}],                               # anything beside type and function
    [{"type": "function", "function": {**SEARCH["function"], "code_execution": {}}}],
    [SEARCH, SEARCH],                                                       # duplicate names
    [{"type": "function", "function": {"name": "bad name!"}}],
    [{"type": "function", "function": {"name": "f", "parameters": "not a schema"}}],
    [{"type": "function", "function": {"name": f"t{i}"}} for i in range(33)],
    [], "search",
])
def test_only_plain_function_tools_may_be_offered(tools):
    with pytest.raises(FreeModelError):
        check_tools(tools)


def test_tool_choice_is_checked():
    tools = check_tools([SEARCH])
    assert check_tool_choice("auto", tools) == "auto"
    assert check_tool_choice({"type": "function", "function": {"name": "search"}}, tools)["function"]["name"] == "search"
    for bad in ("any", {"type": "function", "function": {"name": "web_search"}}, {"type": "web_search"}):
        with pytest.raises(FreeModelError):
            check_tool_choice(bad, tools)


# ------------------------------------------------------------------- OpenRouter
def test_openrouter_tool_requests_keep_zero_prices_and_require_tool_support():
    llm, fake = openrouter([(200, OR_FREE, 0, [call()])])
    turn = chat(llm)
    assert turn.tool_calls == [ToolCall(id="call_1", name="search", arguments='{"query": "owners"}')]
    body = fake.bodies[0]
    assert body["tools"] == [SEARCH] and body["tool_choice"] == "auto"
    assert body["provider"] == {"max_price": {"prompt": 0, "completion": 0, "request": 0, "image": 0},
                                "require_parameters": True}
    assert not {"plugins", "web_search_options", "models", "route"} & set(body)
    assert llm.last_call["served_by"] == OR_FREE and llm.last_call["usage"]["cost"] == 0


@pytest.mark.parametrize("script, error", [
    ([(200, OR_FREE, 0.002, [call()])], FreeModelError),                   # a reported charge
    ([(200, "vendor/paid-model", 0, [call()])], FreeModelError),           # served by a priced model
    ([(200, OR_FREE, 0, [{"id": "c", "type": "web_search", "web_search": {}}])], FreeModelError),
    ([(404, None, None, None), (404, None, None, None)], LLMUnavailable),  # no free endpoint runs tools
])
def test_openrouter_tool_replies_are_checked_like_answers(script, error):
    llm, _ = openrouter(script, models=(OR_FREE, OR_FREE_2), paid=("vendor/paid-model",))
    with pytest.raises(error):
        chat(llm)


def test_invalid_tools_are_refused_before_any_request():
    llm, fake = openrouter([(200, OR_FREE, 0, None)])
    with pytest.raises(FreeModelError):
        chat(llm, tools=[{"type": "web_search"}])
    assert fake.bodies == []


def test_answer_paths_never_send_tools():
    llm, fake = openrouter([(200, OR_FREE, 0, None), (200, OR_FREE, 0, None)])
    asyncio.run(llm.complete([{"role": "user", "content": "q"}], 0.1, 50))

    async def stream():
        return [t async for t in llm.stream([{"role": "user", "content": "q"}], 0.1, 50)]
    asyncio.run(stream())
    for body in fake.bodies:
        assert "tools" not in body and "require_parameters" not in body["provider"]


def test_openrouter_does_not_receive_gemini_signatures():
    llm, fake = openrouter([(200, OR_FREE, 0, None)])
    history = [{"role": "user", "content": "q"},
               {"role": "assistant", "content": None, "tool_calls": [call(**SIGNATURE)]},
               {"role": "tool", "tool_call_id": "call_1", "content": "{}"}]
    chat(llm, history)
    assert "extra_content" not in fake.bodies[0]["messages"][1]["tool_calls"][0]


# ------------------------------------------------------------------- Gemini
def test_gemini_gets_function_tools_only_and_keeps_signatures(gemini):
    llm, fake = gemini([(200, GEMINI, None, [call(**SIGNATURE)]), (200, GEMINI, None, None)])
    turn = chat(llm)
    assert turn.tool_calls[0].extra == SIGNATURE  # kept, to be sent back with the result
    body = fake.bodies[0]
    assert body["tools"] == [SEARCH] and not {"extra_body", "google_search", "provider"} & set(body)
    history = [{"role": "user", "content": "q"}, turn.assistant_message(),
               {"role": "tool", "tool_call_id": "call_1", "content": "{}"}]
    chat(llm, history)
    assert fake.bodies[1]["messages"][1]["tool_calls"][0]["extra_content"] == SIGNATURE["extra_content"]


def test_calls_from_another_model_get_googles_placeholder_signature(gemini):
    llm, fake = gemini([(200, GEMINI, None, None)])
    history = [{"role": "user", "content": "q"}, {"role": "assistant", "content": None, "tool_calls": [call()]},
               {"role": "tool", "tool_call_id": "call_1", "content": "{}"}]
    chat(llm, history)
    sent = fake.bodies[0]["messages"][1]["tool_calls"][0]
    assert sent["extra_content"] == {"google": {"thought_signature": GEMINI_SKIP_SIGNATURE}}
    assert "extra_content" not in history[1]["tool_calls"][0]  # the caller's conversation is not changed


# ------------------------------------------------------------------- the chain
def test_chain_tool_calls_fall_back_to_the_next_free_model(gemini):
    first, f1 = openrouter([(429, None, None, None), (429, None, None, None)])
    second, f2 = gemini([(200, GEMINI, None, [call()])])
    chain = FreeModelChain([first, second])
    turn = chat(chain)
    assert turn.tool_calls[0].name == "search"
    assert chain.last_call["provider"] == "gemini" and chain.last_call["chain_position"] == 2
    assert len(f1.bodies) == 2 and all(b["provider"]["require_parameters"] for b in f1.bodies)


def test_chain_refuses_bad_tools_before_trying_any_member(gemini):
    first, f1 = openrouter([(200, OR_FREE, 0, None)])
    second, f2 = gemini([(200, GEMINI, None, None)])
    with pytest.raises(FreeModelError):
        chat(FreeModelChain([first, second]), tools=[{"type": "function", "function": {"name": "google_search"}}])
    assert f1.bodies == [] and f2.bodies == []
