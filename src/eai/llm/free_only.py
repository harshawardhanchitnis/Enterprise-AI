"""Free-only guard for OpenRouter: this project may never cause a charge for model inference.

Four independent checks, so no single mistake (a typo in a model ID, a library default, a fallback
list, a catalogue change) can lead to a paid call:

1. Model IDs: only an exact ``<vendor>/<model>:free`` ID may be used. ``openrouter/auto`` and other
   routers or variants (``:online`` web search, ``:nitro`` and the like) are refused. The free-models
   router ``openrouter/free`` is accepted only as a fallback, never as the pinned model.
2. Catalogue: before any request, the model must appear in OpenRouter's public model catalogue with
   every price field at zero. A missing model, a missing or empty price, a non-numeric price, or any
   price above zero is refused ("unknown" counts as "not free").
3. Request: every request carries ``provider.max_price`` with zero ceilings for every dimension the
   API documents (prompt, completion, request, image). OpenRouter then refuses to run the request
   rather than route it to a paid endpoint. The controls are sent as-is; if the API rejects them, the
   request fails and is never retried without them.
4. Response: the cost OpenRouter reports for each response must be zero, and the model it says served
   the request is recorded and checked against the catalogue.

Nothing here reads, prints or logs the API key.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable

OPENROUTER_URL = "https://openrouter.ai/api/v1"
FREE_ROUTER = "openrouter/free"
REFUSED_IDS = frozenset({"openrouter/auto"})
# The ceilings OpenRouter documents for provider.max_price (dollars per million tokens; per request; per image).
ZERO_MAX_PRICE = {"prompt": 0, "completion": 0, "request": 0, "image": 0}


class FreeModelError(RuntimeError):
    """A model, configuration or response that is not verifiably free. Never answered by trying a paid model."""


class CatalogueUnavailable(FreeModelError):
    """OpenRouter's catalogue could not be read, so no OpenRouter model can be verified right now. An
    availability problem, not a sign of cost: no OpenRouter request is sent, and a chain may move on to
    another independently verified free model."""


# --------------------------------------------------------------------------- Google Gemini (free tier)
#
# Google's free tier costs nothing as long as the key's Google Cloud project has NO billing account
# linked: over the limits, requests are refused (HTTP 429), not charged. Gemini responses report no
# cost, so unlike OpenRouter the price cannot be checked per request; the guarantee rests on the key's
# project, and the code adds what it can: only models Google lists with a free tier, only the project's
# own function tools (never search grounding or code execution, which are paid add-ons), bounded
# retries, and no paid fallback. Free-tier prompts may be used by
# Google to improve its products, so only the public demo estate may be sent.

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
# Text models with a Free tier at $0 input and output on Google's pricing page, checked 2026-11-08.
# Deprecated ones (gemini-2.5-pro, gemini-2.5-flash) and models without a free tier are left out.
GEMINI_FREE_MODELS = frozenset({"gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite",
                                "gemini-3.1-flash-lite", "gemini-3-flash-preview", "gemini-2.5-flash-lite"})
GEMINI_FREE_MODELS_CHECKED = "2026-11-08"


GEMINI_CONFIRM_VAR = "GEMINI_FREE_TIER_CONFIRMED"


def gemini_free_tier_confirmed() -> bool:
    """The person who owns the key has checked, in Google AI Studio, that its project is on the Free tier
    (no billing account). Gemini reports no cost, so code cannot see a billed project; without this
    confirmation no Gemini generation request is ever made."""
    import os

    return os.environ.get(GEMINI_CONFIRM_VAR, "").strip().lower() in ("yes", "true", "1")


def check_gemini_model(model_id: object) -> str:
    """Return the model ID if Google lists it with a free tier; raise otherwise."""
    if not isinstance(model_id, str) or not model_id.strip():
        raise FreeModelError("No Gemini model ID given.")
    mid = model_id.strip()
    if mid not in GEMINI_FREE_MODELS:
        raise FreeModelError(f"'{mid}' is not on the list of Gemini models with a free tier (checked "
                             f"{GEMINI_FREE_MODELS_CHECKED}): {', '.join(sorted(GEMINI_FREE_MODELS))}.")
    return mid


def check_model_id(model_id: object, allow_router: bool = False) -> str:
    """Return the model ID if it is an exact free variant (or the free router, where allowed); raise otherwise."""
    if not isinstance(model_id, str) or not model_id.strip():
        raise FreeModelError("No model ID given. Pin an exact ':free' model in OPENROUTER_MODEL.")
    mid = model_id.strip()
    if mid in REFUSED_IDS:
        raise FreeModelError(f"'{mid}' can choose paid models and is refused. Use an exact ':free' model ID.")
    if mid == FREE_ROUTER:
        if allow_router:
            return mid
        raise FreeModelError(f"'{FREE_ROUTER}' picks a different free model at random, so it cannot be the pinned "
                             "model; it is allowed only as a fallback.")
    vendor, _, rest = mid.partition("/")
    if not vendor or not rest or mid.count(":") != 1 or not mid.endswith(":free") or rest == ":free":
        raise FreeModelError(f"'{mid}' is not an exact free model ID. Only IDs of the form 'vendor/model:free' are "
                             "allowed; never drop the ':free' suffix or add another variant such as ':online'.")
    return mid


def is_zero_pricing(pricing: object) -> bool:
    """True only if pricing is a non-empty mapping whose every value is a number equal to zero."""
    if not isinstance(pricing, dict) or not pricing:
        return False
    for value in pricing.values():
        if isinstance(value, bool) or not isinstance(value, (int, float, str)):
            return False
        try:
            if float(value) != 0:
                return False
        except ValueError:
            return False
    return True


def fetch_catalogue(timeout: float = 30.0) -> list[dict]:
    """OpenRouter's public model list (no key is sent)."""
    import httpx

    response = httpx.get(f"{OPENROUTER_URL}/models", timeout=timeout,
                         headers={"User-Agent": "enterprise-ai-assistant/free-only-check"})
    response.raise_for_status()
    data = response.json().get("data")
    if not isinstance(data, list):
        raise FreeModelError("OpenRouter's model catalogue came back in an unexpected shape; cannot verify prices.")
    return data


class Catalogue:
    """Cached view of the catalogue, refreshed after ``ttl`` seconds so a model that stops being free is caught."""

    def __init__(self, fetch: Callable[[], list[dict]] = fetch_catalogue, ttl: float = 600.0):
        self._fetch = fetch
        self._ttl = ttl
        self._models: dict[str, dict] = {}
        self._loaded_at = 0.0

    def _current(self) -> dict[str, dict]:
        if not self._models or time.monotonic() - self._loaded_at > self._ttl:
            try:
                self._models = {m["id"]: m for m in self._fetch() if isinstance(m, dict) and "id" in m}
            except FreeModelError:
                raise
            except Exception as exc:  # network or parsing: without the catalogue nothing can be verified
                raise CatalogueUnavailable(f"Could not read OpenRouter's model catalogue to verify prices "
                                           f"({type(exc).__name__}); refusing to call a model.") from exc
            self._loaded_at = time.monotonic()
        return self._models

    def verify(self, model_id: str) -> dict:
        """The catalogue entry of a verifiably free model; raises FreeModelError otherwise."""
        model = self._current().get(model_id)
        if model is None:
            raise FreeModelError(f"'{model_id}' is not in OpenRouter's catalogue, so its price cannot be verified.")
        if not is_zero_pricing(model.get("pricing")):
            raise FreeModelError(f"'{model_id}' is not verifiably free: catalogue pricing is {model.get('pricing')!r}.")
        return model

    def is_free(self, model_id: str) -> bool:
        try:
            self.verify(model_id)
            return True
        except FreeModelError:
            return False


# --------------------------------------------------------------------------- tool calling
#
# Agents may offer a model the project's own functions (the MCP tools), and nothing else. Provider-run
# tools can cost money or send data elsewhere (OpenRouter's web search plugin, Gemini's Google Search
# grounding, code execution, URL context), so a request may carry only plain function declarations,
# checked here, and never a plugin or built-in tool.

MAX_TOOLS = 32
_TOOL_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]{0,63}$")
# Names of provider-run tools: refused even as function names, so no request can look like one.
BUILT_IN_TOOL_NAMES = frozenset({"google_search", "google_search_retrieval", "googlesearch", "code_execution",
                                 "url_context", "google_maps", "file_search", "web_search", "web_search_preview",
                                 "web", "computer_use", "image_generation", "retrieval"})
_FUNCTION_KEYS = frozenset({"name", "description", "parameters", "strict"})


def check_tools(tools: object) -> list[dict]:
    """Function tools only, well formed and none named like a provider-run tool; raise otherwise."""
    if not isinstance(tools, list) or not tools:
        raise FreeModelError("Tools must be a non-empty list of function declarations.")
    if len(tools) > MAX_TOOLS:
        raise FreeModelError(f"At most {MAX_TOOLS} tools may be offered in one request.")
    names: set[str] = set()
    for tool in tools:
        if not isinstance(tool, dict) or set(tool) != {"type", "function"} or tool.get("type") != "function":
            raise FreeModelError("Only plain function tools ({'type': 'function', 'function': {...}}) may be sent; "
                                 "provider-run tools, plugins and search grounding are refused.")
        fn = tool["function"]
        if not isinstance(fn, dict) or not set(fn) <= _FUNCTION_KEYS:
            raise FreeModelError(f"A function tool may only have the keys {sorted(_FUNCTION_KEYS)}.")
        name = fn.get("name")
        if not isinstance(name, str) or not _TOOL_NAME.match(name):
            raise FreeModelError(f"Invalid function tool name {name!r}.")
        if name.lower() in BUILT_IN_TOOL_NAMES:
            raise FreeModelError(f"'{name}' is the name of a provider-run tool and is refused.")
        if name in names:
            raise FreeModelError(f"Duplicate function tool '{name}'.")
        if not isinstance(fn.get("parameters", {}), dict):
            raise FreeModelError(f"Function tool '{name}' must declare its parameters as a JSON schema object.")
        names.add(name)
    return [{"type": "function", "function": dict(t["function"])} for t in tools]


def check_tool_choice(choice: object, tools: list[dict]) -> str | dict:
    """'auto', 'none', 'required', or one of the offered functions by name."""
    if choice in ("auto", "none", "required"):
        return choice
    names = {t["function"]["name"] for t in tools}
    if (isinstance(choice, dict) and choice.get("type") == "function" and isinstance(choice.get("function"), dict)
            and choice["function"].get("name") in names and set(choice) == {"type", "function"}):
        return {"type": "function", "function": {"name": choice["function"]["name"]}}
    raise FreeModelError(f"Invalid tool_choice {choice!r}: use auto, none, required or an offered function.")


def key_usage(api_key: str, timeout: float = 30.0) -> dict:
    """Usage counters of an OpenRouter key (credits used, free-model requests left today); never the key itself."""
    import httpx

    response = httpx.get(f"{OPENROUTER_URL}/key", timeout=timeout, headers={"Authorization": f"Bearer {api_key}"})
    response.raise_for_status()
    data = response.json().get("data", {})
    keep = ("usage", "usage_daily", "limit", "limit_remaining", "is_free_tier", "free_model_daily_requests")
    return {k: data.get(k) for k in keep}
