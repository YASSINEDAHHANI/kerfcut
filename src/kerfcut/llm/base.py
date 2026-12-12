from __future__ import annotations

import json
import re
from typing import Protocol


class LLMProvider(Protocol):
    """One text completion. Used only for small, structured decisions (which takes to keep)."""

    name: str

    def complete(self, system: str, user: str) -> str: ...


def extract_json(text: str) -> dict:
    """Pull the first JSON object out of a model reply (tolerates code fences and prose)."""
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    raw = fenced.group(1) if fenced else text[text.find("{"): text.rfind("}") + 1]
    if not raw:
        raise ValueError(f"no JSON object in model reply: {text[:300]!r}")
    return json.loads(raw)
