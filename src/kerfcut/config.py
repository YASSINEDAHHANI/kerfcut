"""Configuration: built-in defaults <- kerf.toml (user, then project) <- CLI flags.

API keys are read from environment variables only, never written to config files.
"""

from __future__ import annotations

import copy
import os
import sys
from pathlib import Path

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib

DEFAULTS: dict = {
    "asr": {
        # whisper-cpp | faster-whisper | openai | groq | openai-compatible
        "provider": "whisper-cpp",
        "model": "",  # path to a GGML file (whisper-cpp) or a model name
        "language": "auto",
        "prompt": "",  # spelling hints: brand names, jargon
        "whisper_cpp_binary": "whisper-cli",
        "base_url": "",  # for openai-compatible
        "mode": "auto",  # phrase = one clip per phrase (keeps retakes), chunk = packed; auto = phrase when local
        "chunk_seconds": 20.0,  # chunk mode: islands are packed into chunks this long
        "models": {},  # aliases: {darija = "D:/models/ggml-medium-darija-q5_0.bin"} -> --model darija
    },
    "llm": {
        # none | ollama | lmstudio | openai | groq | openrouter | openai-compatible | anthropic | gemini
        "provider": "none",
        "model": "",
        "base_url": "",
        "effort": "low",  # anthropic only: low | medium | high
    },
    "cut": {
        "threshold_db": -32.0,  # speech/no-speech energy line (auto-raised if the room is noisy)
        "min_gap": 0.30,  # shorter dips stay inside one island
        "pre_pad": 0.07,  # kept before each phrase
        "post_pad": 0.10,  # kept after each phrase (trailing consonants)
        "merge_gap": 0.40,  # pauses up to this stay untouched
        "fps": 30,
        "cue_words": [
            # spoken production cues; a short phrase made of one of these is dropped (any language)
            "cut", "again", "one more time", "from the top", "sorry", "wait", "good", "perfect", "hmm",
            "encore", "on recommence", "pardon", "attends", "c'est bon", "parfait", "euh",
            "otra vez", "de nuevo", "perdón",
            "عاود", "عاودها", "رجع", "ارجع", "مرة أخرى", "عفوا", "مزيان", "صافي", "ممتاز", "يلاه", "احم",
        ],
    },
    "captions": {
        # a preset (glow, elegant, punchy, karaoke, box, clean, minimal) or one of your [styles.NAME].
        # Every look option (font, colors, sizes, position, animation...) comes from the style unless you
        # set it here or on the command line; `kerf styles` lists them.
        "style": "glow",
        "width": 0,  # 0 = the video's own size
        "height": 0,
        "fonts_dir": "",  # an extra folder of your own fonts (Google Fonts download automatically)
    },
    "memory": {
        # words you corrected once are right in every later video; `kerf words` lists them
        "enabled": True,
        "file": "",  # default ~/.config/kerf/words.txt; a project's kerf.toml can name a client's own file
    },
    "styles": {},  # your named looks: [styles.brand] base = "glow", font = "Poppins", accent = "#ff3366"
}

ENV_KEYS = {
    "openai": "OPENAI_API_KEY",
    "groq": "GROQ_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "openai-compatible": "KERF_API_KEY",
}

CONFIG_LOCATIONS = [
    Path.home() / ".config" / "kerf" / "config.toml",
    Path("kerf.toml"),
]


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load(path: str | None = None, overrides: dict | None = None) -> dict:
    cfg = copy.deepcopy(DEFAULTS)
    files = [Path(path)] if path else CONFIG_LOCATIONS
    for f in files:
        if f.is_file():
            with open(f, "rb") as fh:
                cfg = _merge(cfg, tomllib.load(fh))
        elif path:
            raise FileNotFoundError(f"config file not found: {f}")
    if overrides:
        cfg = _merge(cfg, {s: {k: v for k, v in d.items() if v is not None} for s, d in overrides.items()})
    aliases = cfg["asr"].get("models") or {}
    if cfg["asr"].get("model") in aliases:  # --model darija -> the file that alias names
        cfg["asr"]["model"] = str(aliases[cfg["asr"]["model"]])
    return cfg


def api_key(provider: str) -> str | None:
    env = ENV_KEYS.get(provider)
    return os.environ.get(env) if env else None
