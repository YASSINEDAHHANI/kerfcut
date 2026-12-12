"""Language-model providers for take selection. `none` means rule-based only (no model, no cost)."""

from __future__ import annotations

from .. import config as _config
from .base import LLMProvider

PROVIDERS = ["none", "ollama", "lmstudio", "openai", "groq", "openrouter", "openai-compatible", "anthropic", "gemini"]


def get_llm(cfg: dict) -> LLMProvider | None:
    c = cfg["llm"]
    p = c["provider"]
    if p in ("", "none"):
        return None
    if p == "anthropic":
        from .anthropic_llm import AnthropicLLM
        return AnthropicLLM(c["model"], c.get("effort", "low"))
    if p == "gemini":
        from .gemini import GeminiLLM
        return GeminiLLM(c["model"], _config.api_key("gemini"))
    if p in ("ollama", "lmstudio", "openai", "groq", "openrouter", "openai-compatible"):
        from .openai_compat import OpenAICompatLLM
        return OpenAICompatLLM(p, c["model"], c["base_url"], _config.api_key(p))
    raise ValueError(f"unknown llm.provider '{p}'. Choose one of: {', '.join(PROVIDERS)}")
