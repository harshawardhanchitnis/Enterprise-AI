"""Chat model clients behind one interface. OpenRouter, Ollama and OpenAI all speak the OpenAI
chat-completions protocol, so one client covers them; the model ID comes from the config.
Provider "none" (or a missing key) returns None, and the answer service falls back to an
extractive answer built only from the retrieved passages."""

from __future__ import annotations

import logging
import os
from collections.abc import AsyncIterator
from typing import Protocol

from eai.config import LLMConfig

log = logging.getLogger("eai")

PROVIDERS = {
    "openrouter": ("https://openrouter.ai/api/v1", "OPENROUTER_API_KEY"),
    "ollama": ("http://localhost:11434/v1", None),
    "openai": ("https://api.openai.com/v1", "OPENAI_API_KEY"),
}


class ChatLLM(Protocol):
    name: str

    def stream(self, messages: list[dict], temperature: float, max_tokens: int) -> AsyncIterator[str]: ...


class OpenAICompatibleLLM:
    def __init__(self, model: str, base_url: str, api_key: str):
        from openai import AsyncOpenAI

        self.name = model
        self._client = AsyncOpenAI(base_url=base_url, api_key=api_key)

    async def stream(self, messages: list[dict], temperature: float, max_tokens: int) -> AsyncIterator[str]:
        response = await self._client.chat.completions.create(
            model=self.name, messages=messages, stream=True, temperature=temperature, max_tokens=max_tokens,
        )
        async for chunk in response:
            if chunk.choices and chunk.choices[0].delta and chunk.choices[0].delta.content:
                yield chunk.choices[0].delta.content


def make_llm(cfg: LLMConfig) -> ChatLLM | None:
    provider = (cfg.provider or "none").lower()
    if provider == "none":
        return None
    if provider not in PROVIDERS:
        raise ValueError(f"Unknown llm.provider '{cfg.provider}'. Use one of {sorted(PROVIDERS)} or 'none'.")
    default_url, key_env = PROVIDERS[provider]
    base_url = cfg.base_url or (os.environ.get("OLLAMA_BASE_URL") if provider == "ollama" else None) or default_url
    api_key = os.environ.get(key_env, "") if key_env else "ollama"
    if key_env and not api_key:
        log.warning("llm.provider is %s but %s is not set; using the extractive fallback.", provider, key_env)
        return None
    return OpenAICompatibleLLM(cfg.model, base_url, api_key)
