"""Google Gemini over its REST API (generateContent)."""

from __future__ import annotations

from ..http import post_json


class GeminiLLM:
    name = "gemini"

    def __init__(self, model: str, api_key: str | None):
        if not model:
            raise ValueError("llm.model is required for gemini")
        if not api_key:
            raise ValueError("gemini needs GEMINI_API_KEY in the environment")
        self.model, self.key = model, api_key

    def complete(self, system: str, user: str) -> str:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        data = post_json(url, {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
        }, {"x-goog-api-key": self.key})
        parts = data["candidates"][0]["content"].get("parts", [])
        return "".join(p.get("text", "") for p in parts)
