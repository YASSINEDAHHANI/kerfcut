"""Speech-to-text providers. Add one by implementing `ASRProvider.transcribe` and registering it here."""

from __future__ import annotations

from .. import config as _config
from .base import ASRProvider

PROVIDERS = ["whisper-cpp", "faster-whisper", "openai", "groq", "openai-compatible"]


def get_asr(cfg: dict) -> ASRProvider:
    a = cfg["asr"]
    p = a["provider"]
    if p == "whisper-cpp":
        from .whisper_cpp import WhisperCpp
        return WhisperCpp(a["model"], a["whisper_cpp_binary"])
    if p == "faster-whisper":
        from .faster_whisper import FasterWhisper
        return FasterWhisper(a["model"])
    if p in ("openai", "groq", "openai-compatible"):
        from .openai_compat import OpenAICompatASR
        return OpenAICompatASR(p, a["model"], a["base_url"], _config.api_key(p))
    raise ValueError(f"unknown asr.provider '{p}'. Choose one of: {', '.join(PROVIDERS)}")
