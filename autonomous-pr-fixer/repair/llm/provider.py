"""
Provider-independent model interface.

The agent talks to a `ChatModel`: a system prompt, a list of neutral `Message`s and the
tool specifications go in; text and native tool calls come out, with token usage. Each
provider adapter converts to and from its own wire format. Credentials are read by the
provider SDK from the environment and never pass through this module.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Protocol

# USD per million tokens (input, output), from https://platform.claude.com/docs/en/about-claude/pricing
# (read 2026-12-14; no prompt caching is used). Unknown models get no cost estimate rather than a
# guessed one, so the per-task cost cap does not apply to them: set LLM_INPUT_PRICE_PER_MTOK and
# LLM_OUTPUT_PRICE_PER_MTOK for those. The token budget applies to every model.
PRICES_PER_MTOK: Dict[str, tuple] = {
    "claude-opus-5-6": (4.0, 20.0),
    "claude-sonnet-5-6": (2.0, 10.0),
    "claude-opus-5-5": (4.0, 20.0),
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-haiku-5-5": (0.10, 0.50),
}
# Prompts above this many input tokens are billed at the long-context price (Claude Haiku 5.5).
LONG_PROMPT_TOKENS = 100_000
LONG_PROMPT_PRICES_PER_MTOK: Dict[str, tuple] = {
    "claude-haiku-5-5": (0.50, 2.50),
}


class LLMError(RuntimeError):
    """The model call failed (network, auth, rate limit, malformed response)."""


@dataclass
class ToolSpec:
    name: str
    description: str
    input_schema: Dict[str, Any]


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: Dict[str, Any]


@dataclass
class ToolResult:
    tool_call_id: str
    content: str
    is_error: bool = False


@dataclass
class Message:
    """One conversation turn. `assistant` turns may carry tool calls; `user` turns may carry tool results."""
    role: str  # "user" | "assistant"
    text: str = ""
    tool_calls: List[ToolCall] = field(default_factory=list)
    tool_results: List[ToolResult] = field(default_factory=list)
    raw: Any = None  # provider-native content of an assistant turn, replayed unchanged (e.g. thinking blocks)


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens


@dataclass
class ModelResponse:
    text: str
    tool_calls: List[ToolCall]
    usage: Usage
    stop_reason: str = ""
    model: str = ""
    latency_seconds: float = 0.0
    raw: Any = None


class ChatModel(Protocol):
    model: str

    def complete(self, system: str, messages: List[Message], tools: List[ToolSpec],
                 max_tokens: int) -> ModelResponse: ...


def estimate_cost(model: str, usage: Usage) -> Optional[float]:
    """USD cost of one call, or None when the model has no known price."""
    name = model.split("/")[-1]
    if name.endswith(":free"):  # free-tier model ids (e.g. OpenRouter): no charge
        return 0.0
    price = PRICES_PER_MTOK.get(name)
    if price is None:
        return None
    if usage.input_tokens > LONG_PROMPT_TOKENS:
        price = LONG_PROMPT_PRICES_PER_MTOK.get(name, price)
    return round(usage.input_tokens * price[0] / 1e6 + usage.output_tokens * price[1] / 1e6, 6)


def local_base_url() -> str:
    """The model server on this machine (LLM_BASE_URL, default: Ollama's port). Any other host is refused:
    `local` is accepted as free only because the request does not leave the machine."""
    import os
    from urllib.parse import urlsplit
    url = os.environ.get("LLM_BASE_URL", "").strip() or "http://127.0.0.1:11434/v1"
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or parts.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise LLMError("LLM_PROVIDER=local needs LLM_BASE_URL to point at this machine, e.g. http://127.0.0.1:11434/v1.")
    return url


def is_free_model(provider: str, model: str) -> bool:
    """True for models that are not billed: OpenRouter ':free' model ids, Google AI Studio (gemini) when
    LLM_FREE_TIER is not switched off, and a model server on this machine (local), except Ollama's '-cloud' models,
    which it forwards to a hosted service. A paid OpenRouter account is never charged for ':free' ids."""
    import os
    provider = provider.lower()
    if provider == "openrouter":
        return model.endswith(":free")
    if provider == "gemini":
        return os.environ.get("LLM_FREE_TIER", "true").strip().lower() not in ("0", "false", "no")
    if provider == "local":
        return bool(local_base_url()) and not model.lower().endswith("cloud")
    return False


def require_free_model(provider: str, model: str) -> None:
    """Refuse a billed model unless CERBERUS_FREE_MODELS_ONLY=0 is set explicitly (default: free models only)."""
    import os
    if os.environ.get("CERBERUS_FREE_MODELS_ONLY", "1").strip().lower() in ("0", "false", "no"):
        return
    if not is_free_model(provider, model):
        raise LLMError(f"Refusing billed model {provider}/{model}: Cerberus runs free models only "
                       "(OpenRouter ids ending in ':free', the Gemini free tier, or a local model). "
                       "Set CERBERUS_FREE_MODELS_ONLY=0 to allow paid models.")


def create_model(provider: str, model: str, effort: Optional[str] = None, server_fallbacks: bool = True,
                 min_interval: float = 0.0, temperature: Optional[float] = None,
                 seed: Optional[int] = None) -> ChatModel:
    provider = provider.lower()
    if provider == "anthropic":
        from repair.llm.anthropic import AnthropicChatModel
        return AnthropicChatModel(model, effort=effort, server_fallbacks=server_fallbacks)
    if provider == "gemini":
        import os
        from repair.llm.openai_compat import GEMINI_BASE_URL, OpenAICompatChatModel
        key_env = "GEMINI_API_KEY" if os.environ.get("GEMINI_API_KEY") else "GOOGLE_API_KEY"
        return OpenAICompatChatModel(model, GEMINI_BASE_URL, key_env, reasoning_effort=effort, min_interval=min_interval,
                                     temperature=temperature, seed=seed)
    if provider == "openrouter":
        from repair.llm.openai_compat import OPENROUTER_BASE_URL, OpenAICompatChatModel
        return OpenAICompatChatModel(model, OPENROUTER_BASE_URL, "OPENROUTER_API_KEY", min_interval=min_interval,
                                     temperature=temperature, seed=seed)
    if provider == "local":
        import httpx

        from repair.llm.openai_compat import OpenAICompatChatModel
        # No key is needed or sent. One reply can take many minutes on a CPU.
        return OpenAICompatChatModel(model, local_base_url(), "", api_key="local",
                                     # Without this a proxy set in the environment would receive the request.
                                     client=httpx.Client(timeout=1800.0, trust_env=False),
                                     temperature=temperature, seed=seed)
    if provider == "openai-compatible":
        # Any OpenAI-style chat-completions endpoint (e.g. Groq, Cerebras, Together, Mistral, DeepSeek):
        # LLM_BASE_URL is the API root (".../v1"), the key is read from LLM_API_KEY.
        import os
        from repair.llm.openai_compat import OpenAICompatChatModel
        base_url = os.environ.get("LLM_BASE_URL", "").strip()
        if not base_url.startswith("https://"):
            raise LLMError("LLM_PROVIDER=openai-compatible needs LLM_BASE_URL (https://...) to be set.")
        return OpenAICompatChatModel(model, base_url, "LLM_API_KEY", min_interval=min_interval,
                                     temperature=temperature, seed=seed)
    raise LLMError(f"Unsupported LLM_PROVIDER '{provider}'. "
                   "Supported: anthropic, gemini, openrouter, local, openai-compatible.")
