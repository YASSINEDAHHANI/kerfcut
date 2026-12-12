"""Any OpenAI-style /audio/transcriptions endpoint with word timestamps: OpenAI, Groq, or a local server."""

from __future__ import annotations

from pathlib import Path

from ..http import post_multipart
from ..models import Word
from .base import clean

PRESETS = {
    "openai": ("https://api.openai.com/v1", "whisper-1"),
    "groq": ("https://api.groq.com/openai/v1", "whisper-large-v3-turbo"),
}


class OpenAICompatASR:
    def __init__(self, provider: str, model: str = "", base_url: str = "", api_key: str | None = None):
        base, default_model = PRESETS.get(provider, ("", ""))
        self.name = provider
        self.base = (base_url or base).rstrip("/")
        self.model = model or default_model
        if not self.base:
            raise ValueError("openai-compatible ASR needs asr.base_url")
        if provider in PRESETS and not api_key:
            raise ValueError(f"{provider} needs an API key in the environment (see `kerf doctor`)")
        self.key = api_key

    def transcribe(self, wav: Path, language: str = "auto", prompt: str = "") -> list[Word]:
        fields = [("model", self.model), ("response_format", "verbose_json"),
                  ("timestamp_granularities[]", "word")]
        if language and language != "auto":
            fields.append(("language", language))
        if prompt:
            fields.append(("prompt", prompt))
        headers = {"Authorization": f"Bearer {self.key}"} if self.key else {}
        data = post_multipart(f"{self.base}/audio/transcriptions", fields, "file", wav, headers)
        return clean([Word(w["word"].strip(), float(w["start"]), float(w["end"])) for w in data.get("words", [])])
