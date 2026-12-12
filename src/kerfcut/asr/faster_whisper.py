"""Local faster-whisper (CTranslate2). `pip install faster-whisper` next to kerf. Downloads models by name."""

from __future__ import annotations

from pathlib import Path

from ..models import Word
from .base import clean


class FasterWhisper:
    name = "faster-whisper"

    def __init__(self, model: str = "large-v3-turbo"):
        try:
            from faster_whisper import WhisperModel
        except ImportError:
            raise ValueError("faster-whisper is not installed: pip install faster-whisper "
                             "(in the environment kerf runs from)") from None
        self._model = WhisperModel(model or "large-v3-turbo", device="auto", compute_type="auto")

    def transcribe(self, wav: Path, language: str = "auto", prompt: str = "") -> list[Word]:
        segments, _ = self._model.transcribe(
            str(wav), language=None if language in ("", "auto") else language,
            word_timestamps=True, initial_prompt=prompt or None, vad_filter=False)
        return clean([Word(w.word.strip(), w.start, w.end, w.probability)
                      for s in segments for w in (s.words or [])])
