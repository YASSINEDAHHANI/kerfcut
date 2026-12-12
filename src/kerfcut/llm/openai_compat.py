"""Any OpenAI-style /chat/completions endpoint: OpenAI, Groq, OpenRouter, and local Ollama / LM Studio / llama.cpp."""

from __future__ import annotations

from ..http import post_json

PRESETS = {
    "openai": "https://api.openai.com/v1",
    "groq": "https://api.groq.com/openai/v1",
    "openrouter": "https://openrouter.ai/api/v1",
    "ollama": "http://localhost:11434/v1",
    "lmstudio": "http://localhost:1234/v1",
}
LOCAL = {"ollama", "lmstudio"}


class OpenAICompatLLM:
    def __init__(self, provider: str, model: str, base_url: str = "", api_key: str | None = None):
        self.name = provider
        self.base = (base_url or PRESETS.get(provider, "")).rstrip("/")
        if not self.base:
            raise ValueError("openai-compatible LLM needs llm.base_url")
        if not model:
            raise ValueError(f"llm.model is required for {provider} (e.g. an Ollama tag like 'qwen3:8b')")
        if provider not in LOCAL and provider != "openai-compatible" and not api_key:
            raise ValueError(f"{provider} needs an API key in the environment (see `kerf doctor`)")
        self.model, self.key = model, api_key

    def complete(self, system: str, user: str) -> str:
        headers = {"Authorization": f"Bearer {self.key}"} if self.key else {}
        data = post_json(f"{self.base}/chat/completions", {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        }, headers)
        return data["choices"][0]["message"]["content"] or ""
