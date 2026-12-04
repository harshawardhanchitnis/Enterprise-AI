"""Chat model clients behind one interface, free models only.

* ``free`` (recommended): a chain of free models across providers, tried in order (``llm.models``,
  entries such as ``openrouter:vendor/model:free`` or ``gemini:gemini-3.5-flash-lite``). When one is
  rate-limited or unavailable after its bounded retries, the next one answers; a member that fails
  rests for a minute so later calls go straight to the next. Any sign of a charge stops the chain.
* ``openrouter``: OpenRouter ``:free`` models only (``free_only.py`` has the four checks).
* ``gemini``: Google's Gemini API, free-tier models only, for a key whose project has no billing.
* ``ollama``: a local model server (free, nothing leaves the machine).
* ``none`` (or no key for any member): no model; the answer service answers extractively.

Paid providers are not available in this project: ``openai`` is refused with a clear error.

Tool calling (``chat``, used by the agents) goes through the same checks, on the non-streaming path only:
``stream`` never sends tools. Only plain function declarations may be offered (``free_only.check_tools``):
no plugins, web search, grounding or other provider-run tools. On OpenRouter a request with tools also
sets ``provider.require_parameters``, so it is routed only to free endpoints that really run tools.
"""

from __future__ import annotations

import asyncio
import contextvars
import copy
import logging
import os
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Protocol

from eai.config import LLMConfig
from eai.llm.free_only import (
    FREE_ROUTER,
    GEMINI_CONFIRM_VAR,
    GEMINI_URL,
    OPENROUTER_URL,
    ZERO_MAX_PRICE,
    Catalogue,
    CatalogueUnavailable,
    FreeModelError,
    check_gemini_model,
    check_model_id,
    check_tool_choice,
    check_tools,
    gemini_free_tier_confirmed,
)
from eai.observability import model_usage, operation

log = logging.getLogger("eai")

OLLAMA_URL = "http://localhost:11434/v1"
REQUEST_TIMEOUT = 120.0  # seconds per request
# What the current model call is for ("answer", "verify", "code_analyst"...), set by the agents: a local model
# may reason before answering for some purposes only (EAI_OLLAMA_THINK=answer,verify), as that costs time.
PURPOSE: contextvars.ContextVar[str] = contextvars.ContextVar("eai_llm_purpose", default="")
THINK_TOKENS = 6000  # room for the hidden reasoning, which counts against max_tokens
THINK_TIMEOUT = 300.0
LOCAL_RETRIES = 2  # a malformed tool call (HTTP 500) or an empty turn from the local model is asked again
LOCAL_TIMEOUT = 300.0  # a local call with a long prompt may need more than two minutes; it costs nothing
PROVIDERS_WITH_KEYS = {"openrouter": "OPENROUTER_API_KEY", "gemini": "GEMINI_API_KEY"}


class ChatLLM(Protocol):
    name: str

    def stream(self, messages: list[dict], temperature: float, max_tokens: int) -> AsyncIterator[str]: ...


class LLMUnavailable(RuntimeError):
    """No verified free model could answer (rate limits, outages, a guardrail, an invalid key)."""


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str  # JSON text exactly as the model wrote it; the caller validates it against the tool's schema
    extra: dict = field(default_factory=dict)  # provider fields to send back unchanged (Gemini's thought signature)


@dataclass
class ChatTurn:
    """One model reply on the tool-calling path: text, function calls, or both."""

    content: str
    tool_calls: list[ToolCall]
    finish_reason: str | None = None

    def assistant_message(self) -> dict:
        """The reply as an OpenAI-format message, to append to the conversation before the tool results."""
        msg: dict = {"role": "assistant", "content": self.content or None}
        if self.tool_calls:
            msg["tool_calls"] = [{"id": c.id, "type": "function", "function": {"name": c.name, "arguments": c.arguments},
                                  **copy.deepcopy(c.extra)} for c in self.tool_calls]
        return msg


def _turn(response) -> ChatTurn:
    """Function calls and text from a chat completion; any other kind of tool call is refused."""
    if not response.choices:
        return ChatTurn("", [], None)
    choice = response.choices[0]
    message = choice.message
    calls = []
    for n, tc in enumerate(getattr(message, "tool_calls", None) or [], start=1):
        raw = tc.model_dump(exclude_none=True) if hasattr(tc, "model_dump") else dict(tc)
        if raw.get("type", "function") != "function" or not isinstance(raw.get("function"), dict):
            raise FreeModelError(f"The model returned a '{raw.get('type')}' tool call; only function calls are allowed.")
        extra = {k: v for k, v in raw.items() if k not in ("id", "type", "function", "index")}
        calls.append(ToolCall(id=raw.get("id") or f"call_{n}", name=raw["function"].get("name") or "",
                              arguments=raw["function"].get("arguments") or "{}", extra=extra))
    return ChatTurn(message.content or "", calls, choice.finish_reason)


# Google documents this value for function calls Gemini did not produce itself (another model's turn).
GEMINI_SKIP_SIGNATURE = "skip_thought_signature_validator"


def _signed(tc: dict) -> bool:
    return bool(((tc.get("extra_content") or {}).get("google") or {}).get("thought_signature"))


def _for_gemini(messages: list[dict]) -> list[dict]:
    """Gemini 3 rejects (HTTP 400) a function call sent back without its thought signature. Calls made by
    Gemini keep theirs; calls made by another model in the chain get the placeholder Google documents."""
    out = []
    for m in messages:
        if m.get("role") == "assistant" and m.get("tool_calls"):
            m = {**m, "tool_calls": [tc if _signed(tc) else
                                     {**tc, "extra_content": {"google": {"thought_signature": GEMINI_SKIP_SIGNATURE}}}
                                     for tc in m["tool_calls"]]}
        out.append(m)
    return out


def _for_openrouter(messages: list[dict]) -> list[dict]:
    """Provider-specific fields of earlier function calls (Gemini's signatures) are not sent to OpenRouter."""
    out = []
    for m in messages:
        if m.get("role") == "assistant" and m.get("tool_calls"):
            m = {**m, "tool_calls": [{k: v for k, v in tc.items() if k in ("id", "type", "function")}
                                     for tc in m["tool_calls"]]}
        out.append(m)
    return out


# ----------------------------------------------------------------------------------------------- shared

def _status(exc: Exception) -> int | None:
    return getattr(exc, "status_code", None)


def _classify(exc: Exception) -> str:
    """What to do after an error: retry the same model, move to the next verified model, or stop."""
    import openai

    if isinstance(exc, (openai.RateLimitError, openai.APITimeoutError, openai.APIConnectionError,
                        openai.InternalServerError)):
        return "retry"
    status = _status(exc)
    if status == 404:  # model removed, or no endpoint within the zero price ceiling
        return "next"
    if status == 403:  # a guardrail does not permit this model; another permitted free model may
        return "next"
    return "stop"  # 400 (e.g. price controls rejected: never resend without them), 401, 402 and the rest


MAX_RETRY_WAIT = 60.0  # seconds; a free tier's per-minute limit resets within a minute
# A rate limit that names no wait: free models are often busy upstream for tens of seconds, and two retries two
# seconds apart gave up on 3 of 35 agent-team questions on 1 Dec 2026 (the team then fell back to rules).
RATE_LIMIT_WAIT = 10.0


def _retry_delay(exc: Exception) -> float | None:
    """The wait a rate-limited response asks for (Retry-After header, or Google's RetryInfo 'retryDelay'),
    capped at a minute; None when it asks for nothing. The number of attempts stays bounded either way."""
    import re

    response = getattr(exc, "response", None)
    if response is None:
        return None
    try:
        header = response.headers.get("retry-after")
        if header:
            return min(max(float(header), 0.0), MAX_RETRY_WAIT)
        match = re.search(r'"retryDelay"\s*:\s*"(\d+(?:\.\d+)?)s"', response.text or "")
        if match:
            return min(float(match.group(1)), MAX_RETRY_WAIT)
    except (ValueError, TypeError, AttributeError):
        return None
    return None


def _describe(exc: Exception) -> str:
    status = _status(exc)
    hint = {401: "the API key was rejected", 402: "payment was requested; this project never pays",
            403: "not permitted (guardrail, budget or region)", 404: "model unavailable or no free endpoint",
            429: "rate limited"}.get(status or 0, "")
    text = f"{type(exc).__name__}{f' {status}' if status else ''}"
    if hint:
        return f"{text} ({hint})"
    detail = " ".join(str(exc).split())[:160]  # API error text and client errors; the key is never in them
    return f"{text}: {detail}" if detail else text


def _usage_dict(usage) -> dict | None:
    if usage is None:
        return None
    raw = usage.model_dump() if hasattr(usage, "model_dump") else dict(usage)
    keep = ("prompt_tokens", "completion_tokens", "total_tokens", "cost")
    return {k: raw.get(k) for k in keep if k in raw}


class _GuardedLLM:
    """The bounded retry loop shared by the free-only clients; subclasses build requests and check responses."""

    provider = ""

    def __init__(self, models: list[str], api_key: str, base_url: str, attempts: int, backoff: float,
                 http_client=None):
        from openai import AsyncOpenAI

        self.models = models
        self.name = models[0]
        self.attempts = max(1, min(int(attempts), 3))
        self.backoff = backoff
        self.last_call: dict = {}
        # max_retries=0: the SDK's own retries are replaced by the bounded, verified loop below.
        # timeout: the library's default is 600 s, so one stalled request could block for ten minutes; a
        # timeout counts as a retryable failure and, after the bounded retries, moves the chain on.
        self._client = AsyncOpenAI(base_url=base_url, api_key=api_key, max_retries=0, http_client=http_client,
                                   timeout=REQUEST_TIMEOUT)

    def _request(self, model, messages, temperature, max_tokens, stream, tools=None, tool_choice=None,
                 light: bool = False) -> dict:
        raise NotImplementedError

    def _can_lighten(self, model: str | None) -> bool:
        """Whether the model can be asked again with less (or no) hidden reasoning when its first reply spent the
        whole output allowance thinking and wrote nothing."""
        return False

    def _settle(self, model: str, served: str | None, usage, attempts: list[str], finish: str | None = None) -> None:
        raise NotImplementedError

    @staticmethod
    def _ending(finish: str | None) -> dict:
        """finish_reason 'length' means the answer was cut off by max_tokens (hidden reasoning counts too); a reply
        that ends with no finish_reason at all stopped early on the provider's side."""
        return {"finish_reason": finish, "truncated": finish in (None, "length", "error")}

    def _plan(self):
        for model in self.models:
            for attempt in range(1, self.attempts + 1):
                yield model, attempt

    async def _after_error(self, exc, model, attempt, notes, skip, started=False) -> None:
        notes.append(f"{model} attempt {attempt}: {_describe(exc)}")
        if started:
            raise LLMUnavailable(f"The model stopped mid-answer: {_describe(exc)}.") from exc
        action = _classify(exc)
        if action == "stop":
            raise LLMUnavailable("Model call refused: " + "; ".join(notes)) from exc
        if action == "next":
            skip.add(model)
        elif attempt < self.attempts:
            asked = _retry_delay(exc)
            if asked is None and self.backoff > 0 and _status(exc) == 429:
                asked = min(max(self.backoff, RATE_LIMIT_WAIT) * attempt, MAX_RETRY_WAIT)
            await asyncio.sleep(self.backoff * attempt if asked is None else asked)

    async def stream(self, messages: list[dict], temperature: float, max_tokens: int) -> AsyncIterator[str]:
        wrote = False
        async for piece in self._stream_once(messages, temperature, max_tokens):
            wrote = True
            yield piece
        # Nothing written because the hidden reasoning used the whole allowance: ask once more, reasoning less.
        if not wrote and self.last_call.get("truncated") and self._can_lighten(self.last_call.get("requested")):
            async for piece in self._stream_once(messages, temperature, max_tokens, light=True):
                yield piece

    async def _stream_once(self, messages: list[dict], temperature: float, max_tokens: int,
                           light: bool = False) -> AsyncIterator[str]:
        notes: list[str] = []
        skip: set[str] = set()
        for model, attempt in self._plan():
            if model in skip:
                continue
            started = False
            try:
                with operation("model", provider=self.provider, model=model, purpose=PURPOSE.get(),
                               streaming=True, attempt=attempt) as record:
                    response = await self._client.chat.completions.create(
                        **self._request(model, messages, temperature, max_tokens, stream=True, light=light))
                    served, usage, finish = None, None, None
                    async for chunk in response:
                        served = getattr(chunk, "model", None) or served
                        if getattr(chunk, "usage", None) is not None:
                            usage = chunk.usage
                        if chunk.choices:
                            finish = chunk.choices[0].finish_reason or finish
                            if chunk.choices[0].delta and chunk.choices[0].delta.content:
                                started = True
                                yield chunk.choices[0].delta.content
                    model_usage(record.span, served, usage)
                    self._settle(model, served, usage, [*notes, f"{model} attempt {attempt}: ok"], finish)
                    return
            except CatalogueUnavailable as exc:  # nothing was sent: the model cannot be verified right now
                raise LLMUnavailable(str(exc)) from exc
            except FreeModelError:
                raise
            except Exception as exc:
                await self._after_error(exc, model, attempt, notes, skip, started)
        raise LLMUnavailable("No verified free model could answer: " + "; ".join(notes))

    async def _create(self, messages: list[dict], temperature: float, max_tokens: int, tools=None, tool_choice=None):
        """One non-streaming completion; asked once more with less hidden reasoning if the first one spent the whole
        output allowance thinking and wrote nothing (no text, no tool call)."""
        response = await self._create_once(messages, temperature, max_tokens, tools, tool_choice)
        message = response.choices[0].message if response.choices else None
        empty = message is None or not ((message.content or "").strip() or getattr(message, "tool_calls", None))
        if empty and self.last_call.get("truncated") and self._can_lighten(self.last_call.get("requested")):
            response = await self._create_once(messages, temperature, max_tokens, tools, tool_choice, light=True)
        return response

    async def _create_once(self, messages: list[dict], temperature: float, max_tokens: int, tools=None,
                           tool_choice=None, light: bool = False):
        """One non-streaming completion through the bounded, verified loop."""
        notes: list[str] = []
        skip: set[str] = set()
        for model, attempt in self._plan():
            if model in skip:
                continue
            try:
                with operation("model", provider=self.provider, model=model, purpose=PURPOSE.get(),
                               streaming=False, attempt=attempt) as record:
                    response = await self._client.chat.completions.create(
                        **self._request(model, messages, temperature, max_tokens, False, tools, tool_choice,
                                        light=light))
                    finish = response.choices[0].finish_reason if response.choices else None
                    model_usage(record.span, response.model, response.usage)
                    self._settle(model, getattr(response, "model", None), getattr(response, "usage", None),
                                 [*notes, f"{model} attempt {attempt}: ok"], finish)
                    return response
            except CatalogueUnavailable as exc:  # nothing was sent: the model cannot be verified right now
                raise LLMUnavailable(str(exc)) from exc
            except FreeModelError:
                raise
            except Exception as exc:
                await self._after_error(exc, model, attempt, notes, skip)
        raise LLMUnavailable("No verified free model could answer: " + "; ".join(notes))

    async def complete(self, messages: list[dict], temperature: float, max_tokens: int) -> str:
        response = await self._create(messages, temperature, max_tokens)
        return (response.choices[0].message.content or "") if response.choices else ""

    async def chat(self, messages: list[dict], temperature: float, max_tokens: int, tools: list[dict] | None = None,
                   tool_choice: str | dict = "auto") -> ChatTurn:
        """A reply that may call the offered functions. Tools are checked before anything is sent."""
        checked = check_tools(tools) if tools else None
        choice = check_tool_choice(tool_choice, checked) if checked else None
        return _turn(await self._create(messages, temperature, max_tokens, checked, choice))


# ----------------------------------------------------------------------------------------------- OpenRouter

def _reasoning_of(entry: object) -> dict | None:
    """A catalogue entry's reasoning details when the model reasons before answering ({} when it only lists the
    parameter), else None."""
    if not isinstance(entry, dict):
        return None
    info = entry.get("reasoning")
    if isinstance(info, dict):
        return info
    return {} if "reasoning" in (entry.get("supported_parameters") or []) else None


def _lightest_effort(thinking: dict) -> str | None:
    efforts = thinking.get("supported_efforts") or []
    return next((e for e in ("none", "minimal", "low") if e in efforts), None)


class OpenRouterFreeLLM(_GuardedLLM):
    """OpenRouter chat with free models only; see ``free_only.py`` for the four checks."""

    provider = "openrouter"

    def __init__(self, models: list[str], api_key: str, catalogue: Catalogue | None = None,
                 attempts: int = 2, backoff: float = 2.0, http_client=None, as_fallback: bool = False):
        """as_fallback: this client is a later member of a chain, so openrouter/free may be its only model."""
        if not models:
            raise FreeModelError("No model configured. Pin an exact ':free' model in OPENROUTER_MODEL.")
        checked = [check_model_id(models[0], allow_router=as_fallback)] + [
            check_model_id(m, allow_router=True) for m in models[1:]]
        self.catalogue = catalogue or Catalogue()
        try:  # a priced, unknown or refused model fails here, at start-up, not mid-conversation
            for model in checked:
                self.catalogue.verify(model)
        except CatalogueUnavailable as exc:
            # A network outage is not a price: start anyway. Every request verifies its model first, and none
            # is sent while the catalogue cannot be read (a chain moves on to its next verified member).
            log.warning("%s Starting without it; each request is verified first.", exc)
        super().__init__(checked, api_key, OPENROUTER_URL, attempts, backoff, http_client)

    def _request(self, model, messages, temperature, max_tokens, stream, tools=None, tool_choice=None,
                 light: bool = False) -> dict:
        entry = self.catalogue.verify(model)  # re-checked before every request (cached; refreshed every few minutes)
        provider: dict = {"max_price": dict(ZERO_MAX_PRICE)}
        body = {"model": model, "messages": _for_openrouter(messages), "temperature": temperature,
                "max_tokens": max_tokens, "stream": stream, "extra_body": {"provider": provider}}
        thinking = _reasoning_of(entry)
        if thinking is not None:
            # A model that reasons first counts its hidden reasoning against max_tokens: on 1 Dec 2026 free Nemotron
            # (default effort "high") spent all 3,072 tokens thinking on 9 of 79 chat answers and wrote nothing.
            # The answer keeps its own budget and the reasoning gets a capped THINK_TOKENS of its own, as for the
            # reasoning Gemini models; a retry after an empty reply asks for the lightest effort the model offers.
            lightest = _lightest_effort(thinking)
            if light and lightest:
                body["extra_body"]["reasoning"] = {"effort": lightest, "exclude": True}
            else:
                body["max_tokens"] = max_tokens + THINK_TOKENS
                body["extra_body"]["reasoning"] = ({"max_tokens": THINK_TOKENS, "exclude": True}
                                                   if thinking.get("supports_max_tokens") else {"exclude": True})
                body["timeout"] = THINK_TIMEOUT  # the reasoning comes first; REQUEST_TIMEOUT cut long replies off
        if tools:  # route only to endpoints that run tools; otherwise OpenRouter may silently drop them
            body["tools"], body["tool_choice"] = check_tools(tools), check_tool_choice(tool_choice, tools)
            provider["require_parameters"] = True
        return body

    def _can_lighten(self, model: str | None) -> bool:
        try:
            return bool(model) and _lightest_effort(_reasoning_of(self.catalogue.verify(model)) or {}) is not None
        except Exception:  # noqa: BLE001 - no retry when the catalogue cannot say
            return False

    def _settle(self, model: str, served: str | None, usage, attempts: list[str], finish: str | None = None) -> None:
        """Check the response's reported cost and serving model; record what happened."""
        used = _usage_dict(usage)
        cost = used.get("cost") if used else None
        if cost is not None:
            try:
                charged = float(cost) != 0
            except (TypeError, ValueError):
                charged = True
            if charged:
                raise FreeModelError(f"OpenRouter reports a cost of {cost} credits for '{served or model}'. "
                                     "Stopping: this project may not spend anything.")
        verified = None
        if served:
            verified = served in (model, model.removesuffix(":free")) or self.catalogue.is_free(served)
            if not verified and served in self.catalogue._current():
                raise FreeModelError(f"OpenRouter served the request with '{served}', which the catalogue lists "
                                     "with a price above zero. Stopping.")
        self.last_call = {"provider": self.provider, "requested": model, "served_by": served,
                          "served_by_verified_free": verified, "usage": used, "cost_reported": cost is not None,
                          **self._ending(finish), "attempts": attempts}


# ----------------------------------------------------------------------------------------------- Gemini

class GeminiFreeLLM(_GuardedLLM):
    """Google's Gemini API through its OpenAI-compatible endpoint, free-tier models only.

    Only the project's own function tools are ever sent, never search grounding or code execution (paid
    add-ons, and data sent elsewhere). Gemini reports token
    counts but no cost, so ``cost_reported`` is always False: the zero bill rests on the key's Google
    project having no billing account, which the README asks for and the threat model records.
    """

    provider = "gemini"

    def __init__(self, models: list[str], api_key: str, attempts: int = 2, backoff: float = 2.0,
                 http_client=None):
        if not models:
            raise FreeModelError("No Gemini model configured.")
        if not gemini_free_tier_confirmed():
            raise FreeModelError(f"Gemini is not used until {GEMINI_CONFIRM_VAR}=yes is set in .env, after checking in "
                                 "Google AI Studio that the key's project is on the Free tier (no billing account).")
        super().__init__([check_gemini_model(m) for m in models], api_key, GEMINI_URL, attempts, backoff,
                         http_client)

    @staticmethod
    def reasons(model: str) -> bool:
        """Gemini models that think before answering (all but Flash-Lite). Their hidden reasoning counts against
        max_tokens: on 24 Nov 2026 gemini-3.6-flash spent about 1,650 of 2,048 tokens thinking and the visible
        answer stopped at 390 tokens (finish_reason "length")."""
        return "flash-lite" not in model

    def _request(self, model, messages, temperature, max_tokens, stream, tools=None, tool_choice=None,
                 light: bool = False) -> dict:
        # The answer keeps its own budget; a reasoning model gets THINK_TOKENS more for the thinking it does first.
        limit = max_tokens + THINK_TOKENS if self.reasons(model) else max_tokens
        body = {"model": check_gemini_model(model), "messages": _for_gemini(messages), "temperature": temperature,
                "max_tokens": limit, "stream": stream}
        if stream:
            body["stream_options"] = {"include_usage": True}
        if tools:  # plain function declarations only: never Google Search grounding or code execution
            body["tools"], body["tool_choice"] = check_tools(tools), check_tool_choice(tool_choice, tools)
        return body

    def _settle(self, model: str, served: str | None, usage, attempts: list[str], finish: str | None = None) -> None:
        used = _usage_dict(usage)
        if used and used.get("cost"):
            raise FreeModelError(f"Gemini reported a cost of {used['cost']} for '{served or model}'. Stopping.")
        served_id = (served or "").removeprefix("models/") or None
        self.last_call = {"provider": self.provider, "requested": model, "served_by": served_id,
                          "served_by_verified_free": (served_id in (None, model)) or None, "usage": used,
                          "cost_reported": False, "billing": "Google free tier (no billing account on the project)",
                          **self._ending(finish), "attempts": attempts}


# ----------------------------------------------------------------------------------------------- chain

class FreeModelChain:
    """Free models across providers, tried in order. Each member keeps its own checks and bounded retries;
    when one cannot answer, the next does, and the one that failed rests for ``cooldown`` seconds so the
    following calls go straight to the next. A free-only violation from any member stops the chain."""

    provider = "chain"

    def __init__(self, members: list, cooldown: float = 60.0):
        if not members:
            raise FreeModelError("The free model chain is empty.")
        self.members = members
        self.name = members[0].name
        self.cooldown = cooldown
        self.last_call: dict = {}
        self._resting_until: dict[int, float] = {}

    def _order(self) -> list[int]:
        now = time.monotonic()
        awake = [i for i in range(len(self.members)) if self._resting_until.get(i, 0) <= now]
        resting = [i for i in range(len(self.members)) if i not in awake]
        return awake + resting  # if every member is resting, try them all anyway, in order

    def _record(self, i: int, notes: list[str]) -> None:
        self.last_call = {**self.members[i].last_call, "chain_position": i + 1, "chain_skipped": notes}

    async def stream(self, messages: list[dict], temperature: float, max_tokens: int) -> AsyncIterator[str]:
        notes: list[str] = []
        for i in self._order():
            member, started = self.members[i], False
            try:
                async for token in member.stream(messages, temperature, max_tokens):
                    started = True
                    yield token
                self._record(i, notes)
                return
            except LLMUnavailable as exc:
                if started:
                    raise
                notes.append(f"{member.provider}:{member.name}: {exc}")
                self._resting_until[i] = time.monotonic() + self.cooldown
        raise LLMUnavailable("No free model in the chain could answer: " + " | ".join(notes))

    async def _each(self, call):
        notes: list[str] = []
        for i in self._order():
            member = self.members[i]
            try:
                result = await call(member)
                self._record(i, notes)
                return result
            except LLMUnavailable as exc:
                notes.append(f"{member.provider}:{member.name}: {exc}")
                self._resting_until[i] = time.monotonic() + self.cooldown
        raise LLMUnavailable("No free model in the chain could answer: " + " | ".join(notes))

    async def complete(self, messages: list[dict], temperature: float, max_tokens: int) -> str:
        return await self._each(lambda m: m.complete(messages, temperature, max_tokens))

    async def chat(self, messages: list[dict], temperature: float, max_tokens: int, tools: list[dict] | None = None,
                   tool_choice: str | dict = "auto") -> ChatTurn:
        """Tool calling across the chain. A conversation can move between providers mid-loop: each member
        prepares earlier function calls for its own API (Gemini's thought signatures)."""
        if tools:
            check_tool_choice(tool_choice, check_tools(tools))  # refuse before any member is tried
        return await self._each(lambda m: m.chat(messages, temperature, max_tokens, tools, tool_choice))


# ----------------------------------------------------------------------------------------------- Ollama

class OllamaLLM:
    """A local model through Ollama's OpenAI-compatible endpoint: free, nothing leaves the machine."""

    provider = "ollama"

    def __init__(self, model: str, base_url: str, think_for: set[str] | None = None, think: bool = False):
        from openai import AsyncOpenAI

        self.name = model
        self.last_call: dict = {}
        self.think = think  # the person asked for reasoning on every call (the chat's reasoning switch)
        self.think_for = think_for if think_for is not None else {
            p.strip() for p in os.environ.get("EAI_OLLAMA_THINK", "").split(",") if p.strip()}
        self._client = AsyncOpenAI(base_url=base_url, api_key="ollama", max_retries=0,
                                   timeout=THINK_TIMEOUT if self.think_for or think else LOCAL_TIMEOUT)

    def _effort(self, max_tokens: int) -> tuple[str, int]:
        """Reasoning off, or on (with room for it) when asked for or the current purpose is one that may think."""
        if self.think or PURPOSE.get() in self.think_for:
            return "medium", max_tokens + THINK_TOKENS
        return "none", max_tokens

    def _record(self, served, usage, finish) -> None:
        self.last_call = {"provider": self.provider, "requested": self.name, "served_by": served or self.name,
                          "usage": _usage_dict(usage), "cost_reported": False,
                          "finish_reason": finish, "truncated": finish == "length"}

    async def stream(self, messages: list[dict], temperature: float, max_tokens: int) -> AsyncIterator[str]:
        self.last_call = {}
        served, usage, finish, started = None, None, None, False
        effort, max_tokens = (self._effort(max_tokens) if self.think else ("none", max_tokens))
        try:
            with operation("model", provider=self.provider, model=self.name, purpose=PURPOSE.get(),
                               streaming=True, attempt=1) as record:
                response = await self._client.chat.completions.create(
                    model=self.name, messages=messages, stream=True, temperature=temperature, max_tokens=max_tokens,
                    reasoning_effort=effort, stream_options={"include_usage": True})
                # Collect final usage from the stream chunks.
                async with response:
                    async for chunk in response:
                        served = chunk.model or served
                        usage = chunk.usage or usage
                        if chunk.choices:
                            choice = chunk.choices[0]
                            finish = choice.finish_reason or finish
                            if choice.delta and choice.delta.content:
                                started = True
                                yield choice.delta.content
                model_usage(record.span, served, usage)
                if not started:
                    raise LLMUnavailable("Ollama returned no answer text.")
                self._record(served, usage, finish)
        except Exception as exc:
            raise LLMUnavailable(f"Ollama request failed: {_describe(exc)}") from exc

    async def chat(self, messages: list[dict], temperature: float, max_tokens: int, tools: list[dict] | None = None,
                   tool_choice: str | dict = "auto") -> ChatTurn:
        self.last_call = {}
        checked = check_tools(tools) if tools else None
        choice = check_tool_choice(tool_choice, checked) if checked else None
        tool_params = {"tools": checked, "tool_choice": choice} if checked else {}
        effort, max_tokens = self._effort(max_tokens)
        for attempt in range(LOCAL_RETRIES + 1):
            # A local model now and then writes a tool call the server cannot parse (HTTP 500) or an empty
            # turn: the same request again, a little warmer, often comes back well formed. When it keeps writing
            # the same broken call, the last try offers no tools, so it reports in text from what it has.
            last = attempt == LOCAL_RETRIES
            params = {} if last and tool_params else tool_params
            try:
                with operation("model", provider=self.provider, model=self.name, purpose=PURPOSE.get(),
                               streaming=False, attempt=attempt + 1) as record:
                    response = await self._client.chat.completions.create(
                        model=self.name, messages=messages, temperature=temperature + 0.3 * attempt,
                        max_tokens=max_tokens, reasoning_effort=effort, **params)
                    model_usage(record.span, response.model, response.usage)
                    turn = _turn(response)
                    if not (turn.content or turn.tool_calls):
                        record.fail("empty_turn")
            except Exception as exc:
                if not last and "500" in str(exc):
                    continue
                raise LLMUnavailable(f"Ollama request failed: {_describe(exc)}") from exc
            if turn.content or turn.tool_calls:
                break
            if attempt == LOCAL_RETRIES:
                raise LLMUnavailable("Ollama returned neither answer text nor tool calls.")
        self._record(response.model, response.usage, turn.finish_reason)
        return turn

    async def complete(self, messages: list[dict], temperature: float, max_tokens: int) -> str:
        return (await self.chat(messages, temperature, max_tokens)).content


# ----------------------------------------------------------------------------------------------- factory

def parse_chain(entries: list[str]) -> list[tuple[str, str]]:
    """'provider:model' entries, each checked by its provider's free-only rules (prices are checked when
    the clients start). The first entry may not be the random openrouter/free router."""
    parsed: list[tuple[str, str]] = []
    for n, entry in enumerate(entries):
        provider, sep, model = str(entry).strip().partition(":")
        if not sep or provider not in PROVIDERS_WITH_KEYS:
            raise FreeModelError(f"Chain entry '{entry}' must be 'openrouter:<vendor/model:free>' or "
                                 f"'gemini:<model>'; paid providers are not available.")
        if provider == "openrouter":
            check_model_id(model, allow_router=n > 0)
        else:
            check_gemini_model(model)
        parsed.append((provider, model.strip()))
    if not parsed:
        raise FreeModelError("llm.models is empty: list at least one free model.")
    if len(set(parsed)) != len(parsed):
        raise FreeModelError(f"Duplicate entry in llm.models: {entries}.")
    return parsed


def make_reviewer(cfg: LLMConfig) -> ChatLLM | None:
    """The model that runs the source check when llm.review_model names one ("gemini:<model>",
    "openrouter:<vendor/model:free>" or "ollama:<model>"), under the same free-only rules; None: the answering
    model reviews its own answers."""
    entry = (cfg.review_model or "").strip()
    if not entry:
        return None
    provider, _, model = entry.partition(":")
    if provider == "ollama":
        return make_llm(LLMConfig(provider="ollama", model=model.strip(), base_url=cfg.base_url))
    from dataclasses import replace

    return make_llm(replace(cfg, provider="free", models=[entry], review_model=""))


def openrouter_models(cfg: LLMConfig) -> list[str]:
    """The pinned model and fallbacks, each checked as an ID (prices are checked when the client starts)."""
    models = [check_model_id(cfg.model)] + [check_model_id(m, allow_router=True) for m in cfg.fallback_models]
    if len(set(models)) != len(models):
        raise FreeModelError(f"Duplicate model in the OpenRouter model list: {models}.")
    return models


def make_member(provider: str, model: str, api_key: str, attempts: int = 2, catalogue: Catalogue | None = None,
                as_fallback: bool = False):
    if provider == "openrouter":
        return OpenRouterFreeLLM([model], api_key, catalogue=catalogue, attempts=attempts, as_fallback=as_fallback)
    return GeminiFreeLLM([model], api_key, attempts=attempts)


def make_llm(cfg: LLMConfig, catalogue: Catalogue | None = None) -> ChatLLM | None:
    provider = (cfg.provider or "none").lower()
    if provider == "none":
        return None
    if provider == "openai":
        raise FreeModelError("llm.provider 'openai' is a paid provider and is disabled: this project uses free "
                             "models only. Use 'free', 'openrouter', 'gemini', 'ollama' or 'none'.")
    if provider == "ollama":
        base_url = cfg.base_url or os.environ.get("OLLAMA_BASE_URL") or OLLAMA_URL
        return OllamaLLM(cfg.model, base_url)
    if provider == "budget":  # an approved paid check only (EAI_BUDGET_LLM), capped in dollars by its ledger
        from eai.llm.budget import budget_client

        return budget_client(cfg.model, cfg.retry_attempts)
    if provider not in ("free", "openrouter", "gemini"):
        raise ValueError(f"Unknown llm.provider '{cfg.provider}'. Use 'free', 'openrouter', 'gemini', 'ollama' "
                         "or 'none'.")
    if cfg.base_url:
        raise FreeModelError("llm.base_url may not be set for the free providers: their addresses are fixed so "
                             "the free-only checks always apply.")

    if provider == "free":
        chain = parse_chain(cfg.models)  # refuse a paid or unsafe configuration even before keys exist
        members, missing = [], []
        for position, (name, model) in enumerate(chain):
            key = os.environ.get(PROVIDERS_WITH_KEYS[name], "").strip()
            if not key:
                missing.append(f"{name}:{model}")
                continue
            if name == "gemini" and not gemini_free_tier_confirmed():
                missing.append(f"{name}:{model} (set {GEMINI_CONFIRM_VAR}=yes after checking the Free tier)")
                continue
            members.append(make_member(name, model, key, cfg.retry_attempts, catalogue, as_fallback=position > 0))
        if members and members[0].name == FREE_ROUTER:
            raise FreeModelError("With the earlier members skipped, openrouter/free would answer first; it picks a "
                                 "random model, so add a key for a pinned model or remove it from llm.models.")
        if missing:
            log.warning("Skipping free models not ready to use: %s", ", ".join(missing))
        if not members:
            log.warning("No API key for any free model; using the extractive fallback.")
            return None
        return FreeModelChain(members)

    if provider == "gemini":
        models = [check_gemini_model(cfg.model)] + [check_gemini_model(m) for m in cfg.fallback_models]
        key = os.environ.get("GEMINI_API_KEY", "").strip()
        if not key:
            log.warning("llm.provider is gemini but GEMINI_API_KEY is not set; using the extractive fallback.")
            return None
        return GeminiFreeLLM(models, key, attempts=cfg.retry_attempts)

    models = openrouter_models(cfg)  # refuse a paid or unsafe configuration even before a key exists
    api_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not api_key:
        log.warning("llm.provider is openrouter but OPENROUTER_API_KEY is not set; using the extractive fallback.")
        return None
    return OpenRouterFreeLLM(models, api_key, catalogue=catalogue, attempts=cfg.retry_attempts)


__all__ = ["FREE_ROUTER", "ChatLLM", "ChatTurn", "FreeModelChain", "GeminiFreeLLM", "LLMUnavailable",
           "OllamaLLM", "OpenRouterFreeLLM", "ToolCall", "make_llm", "make_member", "openrouter_models",
           "parse_chain"]
