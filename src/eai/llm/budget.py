"""A paid OpenRouter model under a hard spending cap, for explicitly approved checks only.

The project answers with free models, and every other client refuses a request that costs anything. This client
exists for one purpose the owner approved by name: measuring a paid model the IIT Bombay key allows, on
development questions, with a total cap in US dollars. It is offered in the model list only when
``EAI_BUDGET_MODELS`` lists the models and ``OPENROUTER_IITB_KEY`` is set, and it never becomes the default.

Every call is refused once the ledger (``data/budget/spend.json``, shared by all budget models) plus a reserve for
the next call would pass ``EAI_BUDGET_USD`` (default 1.0). The spend OpenRouter reports for each call is added to
the ledger; a call that reports no cost is charged the reserve, so the ledger can only overstate.
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from eai.llm.client import (
    OPENROUTER_URL,
    THINK_TOKENS,
    LLMUnavailable,
    _for_openrouter,
    _GuardedLLM,
    _usage_dict,
    check_tool_choice,
    check_tools,
)

RESERVE_USD = 0.02  # set aside before every call: more than one chat call has cost in the checks so far
_LOCK = threading.Lock()


class BudgetExceeded(LLMUnavailable):
    """The next call could pass the approved spending cap."""


class Ledger:
    def __init__(self, path: Path, cap_usd: float):
        self.path, self.cap = path, cap_usd

    def spent(self) -> float:
        try:
            return float(json.loads(self.path.read_text(encoding="utf-8")).get("spent_usd", 0.0))
        except (OSError, ValueError):
            return 0.0

    def reserve(self) -> None:
        if self.spent() + RESERVE_USD > self.cap:
            raise BudgetExceeded(f"Budget cap reached: ${self.spent():.4f} of ${self.cap:.2f} spent; no further paid "
                                 "calls are made.")

    def add(self, cost: float, model: str) -> None:
        with _LOCK:
            data = {"spent_usd": 0.0, "calls": 0, "by_model": {}}
            try:
                data.update(json.loads(self.path.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                pass
            data["spent_usd"] = round(float(data["spent_usd"]) + cost, 6)
            data["calls"] = int(data["calls"]) + 1
            data["by_model"][model] = round(float(data["by_model"].get(model, 0.0)) + cost, 6)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(data, indent=1), encoding="utf-8")


class BudgetOpenRouterLLM(_GuardedLLM):
    provider = "openrouter-budget"

    def __init__(self, model: str, api_key: str, ledger: Ledger, attempts: int = 2, backoff: float = 2.0):
        self.ledger = ledger
        super().__init__([model], api_key, OPENROUTER_URL, attempts, backoff)

    def _request(self, model, messages, temperature, max_tokens, stream, tools=None, tool_choice=None,
                 light: bool = False) -> dict:
        self.ledger.reserve()  # before anything is sent
        # Both approved models reason before they answer, and the reasoning counts against max_tokens: on 27 Nov
        # 2026 Claude Haiku 5.5 spent all 3,072 tokens thinking and wrote nothing. The answer keeps its own
        # budget; the reasoning gets a capped THINK_TOKENS of its own (as the reasoning Gemini models do).
        body = {"model": model, "messages": _for_openrouter(messages), "temperature": temperature,
                "max_tokens": max_tokens + THINK_TOKENS, "stream": stream,
                "extra_body": {"usage": {"include": True}, "provider": {"allow_fallbacks": False},
                               "reasoning": {"max_tokens": THINK_TOKENS, "exclude": True}}}
        if stream:
            body["stream_options"] = {"include_usage": True}
        if tools:
            body["tools"], body["tool_choice"] = check_tools(tools), check_tool_choice(tool_choice, tools)
        return body

    def _settle(self, model: str, served: str | None, usage, attempts: list[str], finish: str | None = None) -> None:
        used = _usage_dict(usage)
        cost = used.get("cost") if used else None
        try:
            charged = float(cost) if cost is not None else RESERVE_USD
        except (TypeError, ValueError):
            charged = RESERVE_USD
        self.ledger.add(charged, model)
        self.last_call = {"provider": self.provider, "requested": model, "served_by": served, "usage": used,
                          "cost_reported": cost is not None, "cost_usd": charged, **self._ending(finish),
                          "attempts": attempts}


def budget_models() -> list[str]:
    """The paid models the owner enabled for a check (EAI_BUDGET_MODELS), if the IIT Bombay key is set."""
    if not os.environ.get("OPENROUTER_IITB_KEY", "").strip():
        return []
    return [m.strip() for m in os.environ.get("EAI_BUDGET_MODELS", "").split(",") if m.strip()]


def budget_ledger() -> Ledger:
    """One ledger for the app and every evaluation run, whatever data folder a run uses, so the cap is shared.
    EAI_BUDGET_USD is the cap on the ledger's running total (not on one run)."""
    from eai.config import PROJECT_ROOT

    path = Path(os.environ.get("EAI_BUDGET_LEDGER") or PROJECT_ROOT / "data" / "budget" / "spend.json")
    return Ledger(path, float(os.environ.get("EAI_BUDGET_USD", "1.0")))


def budget_client(model: str, attempts: int = 2) -> BudgetOpenRouterLLM:
    """The capped client for an approved paid model; anything not listed in EAI_BUDGET_MODELS is refused."""
    from eai.llm.free_only import FreeModelError

    if model not in budget_models():
        raise FreeModelError(f"'{model}' is not an approved paid check model: list it in EAI_BUDGET_MODELS and set "
                             "OPENROUTER_IITB_KEY (the project otherwise uses free models only).")
    return BudgetOpenRouterLLM(model, os.environ["OPENROUTER_IITB_KEY"].strip(), budget_ledger(), attempts)
