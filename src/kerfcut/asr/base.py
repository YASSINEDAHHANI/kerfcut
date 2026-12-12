from __future__ import annotations

from pathlib import Path
from typing import Protocol

from ..models import Word


class ASRProvider(Protocol):
    """Speech-to-text with word timestamps. Times are seconds from the start of `wav`."""

    name: str

    def transcribe(self, wav: Path, language: str = "auto", prompt: str = "") -> list[Word]: ...


# Providers that run on the user's machine: per-phrase transcription costs nothing extra there.
# Remote APIs bill per request (Groq has a 10 s minimum), so they get packed chunks by default.
LOCAL = {"whisper-cpp", "faster-whisper"}


def transcribe_many(asr: ASRProvider, wavs: list[Path], language: str = "auto", prompt: str = "",
                    progress=None) -> list[list[Word]]:
    """Transcribe several files; providers with a `transcribe_many` (one model load) use it."""
    if hasattr(asr, "transcribe_many"):
        return asr.transcribe_many(wavs, language, prompt, progress=progress)
    out = []
    for n, w in enumerate(wavs, 1):
        if progress and (n == 1 or n % 10 == 0 or n == len(wavs)):
            progress(f"  transcribing phrase {n}/{len(wavs)}")
        out.append(asr.transcribe(w, language, prompt))
    return out


NON_WORDS = {"", "[_BEG_]", "[BLANK_AUDIO]", "[MUSIC]", "♪", "(music)", "[Music]"}


def clean(words: list[Word]) -> list[Word]:
    """Drop empty and non-speech tokens; keep order."""
    return [w for w in words if w.text.strip() and w.text.strip() not in NON_WORDS]
