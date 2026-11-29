"""The models a person may choose per question: the configured default, each free model in the config's
chain (OpenRouter free IDs, Gemini free tier) and the chat models of the local Ollama server.

Only IDs this registry lists are accepted: a request cannot name an arbitrary model, so the free-only rules
still hold (``parse_chain`` checks every configured entry; each client checks prices when it starts). Keys
stay in the environment: a choice says whether its key is configured, never the key itself.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import urllib.request
from dataclasses import asdict, dataclass

from eai.config import Settings
from eai.llm.client import OLLAMA_URL, PROVIDERS_WITH_KEYS, OllamaLLM, make_member, parse_chain
from eai.llm.free_only import FREE_ROUTER, FreeModelError, gemini_free_tier_confirmed

log = logging.getLogger(__name__)

DEFAULT = "default"
_PROVIDER_LABEL = {"openrouter": "OpenRouter", "gemini": "Google Gemini", "ollama": "Local (Ollama)"}


@dataclass
class ModelChoice:
    id: str
    label: str
    provider: str
    local: bool
    available: bool
    reason: str = ""
    reasoning: bool = False  # the reasoning switch applies (local models)

    def public(self) -> dict:
        return asdict(self)


def _ollama_base(settings: Settings) -> str:
    if (settings.llm.provider or "").lower() == "ollama" and settings.llm.base_url:
        return settings.llm.base_url
    return os.environ.get("OLLAMA_BASE_URL") or OLLAMA_URL


def ollama_models(base_url: str, timeout: float = 1.5) -> list[str]:
    """Chat models installed on the local Ollama server (embedding models left out); [] when it is not running."""
    root = base_url.rstrip("/").removesuffix("/v1")
    try:
        with urllib.request.urlopen(root + "/api/tags", timeout=timeout) as res:  # noqa: S310 - local server only
            names = [m["name"] for m in json.load(res).get("models", [])]
    except (OSError, ValueError, KeyError):
        return []
    return sorted(n for n in names if "embed" not in n.lower())


class ModelRegistry:
    def __init__(self, settings: Settings, default_llm):
        self.settings = settings
        self.default_llm = default_llm
        self._clients: dict[tuple[str, bool], object] = {}
        self._lock = threading.Lock()

    def _chain(self) -> list[tuple[str, str]]:
        try:
            return parse_chain(self.settings.llm.models) if self.settings.llm.models else []
        except FreeModelError as exc:  # a bad entry is reported, never offered
            log.warning("llm.models not offered as choices: %s", exc)
            return []

    def choices(self) -> list[ModelChoice]:
        default_name = getattr(self.default_llm, "name", None) or "extractive answers, no model"
        default_local = getattr(self.default_llm, "provider", "") == "ollama"
        out = [ModelChoice(DEFAULT, f"Default · {default_name}", getattr(self.default_llm, "provider", "none"),
                           default_local, True, reasoning=default_local)]
        for name in ollama_models(_ollama_base(self.settings)):
            out.append(ModelChoice(f"ollama:{name}", f"{name} · local", "ollama", True, True, reasoning=True))
        for provider, model in self._chain():
            key_set = bool(os.environ.get(PROVIDERS_WITH_KEYS[provider], "").strip())
            reason = "" if key_set else f"{PROVIDERS_WITH_KEYS[provider]} is not set"
            if provider == "gemini" and key_set and not gemini_free_tier_confirmed():
                reason = "the Gemini key's free tier is not confirmed (GEMINI_FREE_TIER_CONFIRMED)"
            label = "a random free model" if model == FREE_ROUTER else model
            out.append(ModelChoice(f"{provider}:{model}", f"{label} · {_PROVIDER_LABEL[provider]} (free)", provider,
                                   False, not reason, reason))
        from eai.llm.budget import budget_ledger, budget_models

        if budget_models():  # an approved paid check only: listed by name in EAI_BUDGET_MODELS, capped in dollars
            cap = budget_ledger().cap
            for model in budget_models():
                out.append(ModelChoice(f"budget:{model}", f"{model} · IIT Bombay key (paid, capped at ${cap:.2f})",
                                       "openrouter-budget", False, True))
        return out

    def get(self, choice_id: str | None, think: bool = False):
        """The client for a listed choice; the default client for none. Unknown or unavailable IDs are refused."""
        if not choice_id or choice_id == DEFAULT:
            if think and getattr(self.default_llm, "provider", "") == "ollama":
                return self._client(f"ollama:{self.default_llm.name}", True)
            return self.default_llm
        listed = {c.id: c for c in self.choices()}
        choice = listed.get(choice_id)
        if choice is None:
            raise KeyError(f"Unknown model '{choice_id}'. Choose one of: {', '.join(listed)}")
        if not choice.available:
            raise KeyError(f"The model '{choice_id}' is not available: {choice.reason}.")
        return self._client(choice_id, think and choice.reasoning)

    def _client(self, choice_id: str, think: bool):
        key = (choice_id, think)
        with self._lock:
            if key not in self._clients:
                provider, _, model = choice_id.partition(":")
                if provider == "ollama":
                    self._clients[key] = OllamaLLM(model, _ollama_base(self.settings), think=think)
                elif provider == "budget":
                    from eai.llm.budget import budget_client

                    self._clients[key] = budget_client(model)
                else:
                    api_key = os.environ[PROVIDERS_WITH_KEYS[provider]].strip()
                    self._clients[key] = make_member(provider, model, api_key, self.settings.llm.retry_attempts,
                                                     as_fallback=model == FREE_ROUTER)
            return self._clients[key]
