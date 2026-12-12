"""SubRip (.srt): write caption groups, and read an edited file back (fixed spelling, merged lines...)."""

from __future__ import annotations

import re

from ..models import Word
from .group import Group, pick_highlight

_TIME = re.compile(r"(\d+):(\d{2}):(\d{2})[,.](\d{1,3})")


def _t(sec: float) -> str:
    ms = max(0, int(round(sec * 1000)))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def write_srt(groups: list[Group]) -> str:
    return "\n".join(f"{n}\n{_t(g.start)} --> {_t(g.end)}\n{g.text}\n" for n, g in enumerate(groups, 1))


def _sec(m: re.Match) -> float:
    h, mi, s, ms = m.groups()
    return int(h) * 3600 + int(mi) * 60 + int(s) + int(ms.ljust(3, "0")) / 1000


def read_srt(text: str) -> list[tuple[float, float, str]]:
    """Cues as (start, end, text); line breaks inside a cue become spaces."""
    cues = []
    for block in re.split(r"\n\s*\n", text.replace("\r\n", "\n").replace("﻿", "").strip()):
        lines = [x.strip() for x in block.split("\n") if x.strip()]
        for n, line in enumerate(lines):
            if "-->" in line:
                times = list(_TIME.finditer(line))
                if len(times) == 2:
                    body = " ".join(re.sub(r"<[^>]+>|\{[^}]*\}", "", x) for x in lines[n + 1:]).strip()
                    if body:
                        cues.append((_sec(times[0]), _sec(times[1]), body))
                break
    return cues


def groups_from_srt(text: str, reference: list[Word] | None = None, highlight: str = "auto") -> list[Group]:
    """One caption per cue, at the cue's times. Word timings come from `reference` (the words kerf wrote
    with the original captions) when a cue still has the same number of words, else they are spread over
    the cue by word length."""
    reference = reference or []
    groups = []
    for start, end, body in read_srt(text):
        toks = body.split()
        ref = [w for w in reference if start <= (w.start + w.end) / 2 < end]  # each word in exactly one cue
        if len(ref) == len(toks):
            words = [Word(t, max(start, w.start), min(end, w.end), w.prob) for t, w in zip(toks, ref)]
        else:
            weights = [len(t) + 1 for t in toks]
            words, t0 = [], start
            for tok, wt in zip(toks, weights):
                d = (end - start) * wt / sum(weights)
                words.append(Word(tok, round(t0, 3), round(t0 + d, 3)))
                t0 += d
        groups.append(Group(words, round(start, 3), round(end, 3), pick_highlight(words, highlight)))
    return groups
