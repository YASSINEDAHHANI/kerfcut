"""Local whisper.cpp (`whisper-cli`) with any GGML model, CPU or GPU build."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from ..models import Word
from .base import clean

BATCH = 60  # files per whisper-cli call: one model load each, and well under Windows' command-line limit


def _parse(js: Path) -> list[Word]:
    data = json.loads(js.read_text(encoding="utf-8", errors="replace"))
    words = []
    for seg in data.get("transcription", []):
        toks = seg.get("tokens") or [{}]
        words.append(Word(seg["text"].strip(), seg["offsets"]["from"] / 1000, seg["offsets"]["to"] / 1000,
                          float(toks[0].get("p", 1.0))))
    return clean(words)


class WhisperCpp:
    name = "whisper-cpp"

    def __init__(self, model: str, binary: str = "whisper-cli"):
        if not model:
            raise ValueError("whisper-cpp needs a model: --model PATH to a GGML .bin file, or an alias from "
                             "[asr.models] in ~/.config/kerf/config.toml (https://huggingface.co/ggerganov/whisper.cpp)")
        if not Path(model).is_file():
            raise ValueError(f"model '{model}' is neither a file nor an alias from [asr.models] "
                             "(`kerf doctor` lists your aliases)")
        self.model = model
        self.binary = shutil.which(binary) or binary
        if not Path(self.binary).exists():
            raise ValueError(f"whisper-cli not found ('{binary}'). Get a build from "
                             "https://github.com/ggml-org/whisper.cpp/releases or set asr.whisper_cpp_binary")

    def _args(self, language: str, prompt: str) -> list[str]:
        args = [self.binary, "-m", self.model, "-l", language or "auto", "-ml", "1", "-sow", "-ojf", "-np"]
        return args + (["--prompt", prompt] if prompt else [])

    def _run(self, args: list[str]) -> None:
        proc = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if proc.returncode != 0:
            raise RuntimeError(f"whisper-cli failed: {proc.stderr[-1500:]}")

    def transcribe(self, wav: Path, language: str = "auto", prompt: str = "") -> list[Word]:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "t"
            self._run(self._args(language, prompt) + ["-f", str(wav), "-of", str(out)])
            js = out.with_suffix(".json")
            if not js.exists():
                raise RuntimeError("whisper-cli wrote no transcript")
            return _parse(js)

    def transcribe_many(self, wavs: list[Path], language: str = "auto", prompt: str = "",
                        progress=None) -> list[list[Word]]:
        """All files in a few calls; whisper-cli writes `<file>.json` next to each input."""
        results: list[list[Word]] = []
        for i in range(0, len(wavs), BATCH):
            batch = wavs[i:i + BATCH]
            if progress:
                progress(f"  transcribing phrases {i + 1}-{i + len(batch)} of {len(wavs)}")
            outs = [Path(str(w) + ".json") for w in batch]
            for o in outs:
                o.unlink(missing_ok=True)
            args = self._args(language, prompt)
            for w in batch:
                args += ["-f", str(w)]
            self._run(args)
            results += [_parse(o) if o.exists() else [] for o in outs]
        return results
