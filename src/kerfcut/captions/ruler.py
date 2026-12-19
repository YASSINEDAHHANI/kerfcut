"""Where each caption word lands on screen, measured by rendering it with libass itself.

Sweeps and boxes need word positions, and only the renderer knows them (Arabic joining, kerning, font
fallback, line wrapping). Each word is drawn alone, in its place in the line, as one small grey frame.
"""

from __future__ import annotations

import math
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .. import media

FPS = 25  # whole centiseconds per frame: 4
BATCH = 400  # frames per ffmpeg call
ROWS = 4  # lines of text a caption can wrap to


@dataclass(frozen=True)
class Ink:
    """The drawn part of a word: x in frame px, y in px above the caption's bottom edge, row 0 = last line."""

    x0: float
    x1: float
    y0: float  # lower edge
    y1: float  # upper edge
    row: int


Run = tuple  # ((font tag, text, line height px), ...): the words of one line of a caption


def measure(header: str, pos, width: int, runs: list[Run], fonts_dir: str | Path) -> dict[Run, list[Ink]]:
    """`pos(y)` gives the tags that pin an event at height y, exactly as the real captions are pinned."""
    out: dict[Run, list[Ink | None]] = {}
    by_height: dict[int, list[Run]] = {}
    for r in runs:
        by_height.setdefault(math.ceil(max(px for _, _, px in r) / 40) * 40, []).append(r)
    for px, group in by_height.items():
        height = 4 * math.ceil(px * (ROWS + 0.5) / 4)
        frames = [(r, i) for r in group for i in range(len(r))]
        for a in range(0, len(frames), BATCH):
            part = frames[a:a + BATCH]
            for (r, _), ink in zip(part, _draw(header, pos, width, height, part, fonts_dir)):
                out.setdefault(r, []).append(ink)
    return {r: v for r, v in out.items() if all(v)}  # a line with a word that draws nothing is left out


def _draw(header: str, pos, width: int, height: int, frames, fonts_dir) -> list[Ink | None]:
    bottom = height - height // 10
    lines = [re.sub(r"PlayResY: \d+", f"PlayResY: {height}", header).rstrip("\n")]
    for n, (run, i) in enumerate(frames):
        text = " ".join(f"{{{tag}\\1c&HFFFFFF&\\alpha&H{'00' if j == i else 'FF'}&}}{t}"
                        for j, (tag, t, _) in enumerate(run))
        a, b = n * 100 // FPS, (n + 1) * 100 // FPS
        lines.append(f"Dialogue: 0,{_t(a)},{_t(b)},Plain,,0,0,0,,{{{pos(bottom)}\\bord0\\shad0}}{text}")
    w2, h2 = width // 4 * 2, height // 4 * 2  # half size: precise enough, and four times faster
    with tempfile.TemporaryDirectory(prefix="kerf-ruler-") as tmp:
        ass = Path(tmp) / "ruler.ass"
        ass.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
        stills = media.render_gray(ass, (w2, h2), len(frames), FPS, fonts_dir)
    sx, sy = width / w2, height / h2
    out: list[Ink | None] = []
    for (run, _), f in zip(frames, stills):
        on = f > 60
        cols, rows = np.flatnonzero(on.any(0)), np.flatnonzero(on.any(1))
        if not len(cols):
            out.append(None)
            continue
        y0, y1 = bottom - (rows[-1] + 1) * sy, bottom - rows[0] * sy
        line = max(p for _, _, p in run)
        out.append(Ink(float(cols[0] * sx), float((cols[-1] + 1) * sx), float(y0), float(y1),
                       max(0, int((y0 + y1) / 2 // line))))
    return out


def _t(cs: int) -> str:
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"
