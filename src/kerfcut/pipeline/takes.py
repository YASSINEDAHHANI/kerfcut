"""Decide which speech islands to keep: rules first (free), an optional language model, then manual overrides.

Rules (language-agnostic):
  - no words                         -> drop (noise, breath)
  - much quieter than the speaker    -> drop (crew / off-mic)
  - short island made of a cue word  -> drop ("cut", "again", "عاودها", "encore"...)
  - false start: a later island (within `window` s) restarts the same sentence
      -> drop the false start and everything between it and the last restart
"""

from __future__ import annotations

import json
import re
import unicodedata
from difflib import SequenceMatcher

from ..models import Decision, Island

_ARABIC_DIACRITICS = re.compile(r"[ؐ-ًؚ-ٰٟۖ-ۭـ]")
_PUNCT = re.compile(r"[^\w\s]", re.UNICODE)


def normalize(text: str) -> list[str]:
    t = unicodedata.normalize("NFKC", text).lower()
    t = _ARABIC_DIACRITICS.sub("", t)
    t = t.translate(str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ى": "ي", "ة": "ه", "ؤ": "و", "ئ": "ي"}))
    return _PUNCT.sub(" ", t).split()


def _same(a: str, b: str) -> bool:
    return a == b or (min(len(a), len(b)) >= 3 and SequenceMatcher(None, a, b).ratio() >= 0.75)


def _common_prefix(a: list[str], b: list[str], offset_max: int = 1) -> int:
    """Length of the shared opening, allowing either take to begin with one filler word ('so', 'وي', 'euh'),
    or both to begin with a word the ASR heard differently each time ('الا' / 'الو')."""
    best = 0
    ks = range(1, offset_max + 1)
    for oa, ob in [(0, 0)] + [(0, k) for k in ks] + [(k, 0) for k in ks] + [(k, k) for k in ks]:
        n = 0
        while n + oa < len(a) and n + ob < len(b) and _same(a[n + oa], b[n + ob]):
            n += 1
        best = max(best, n)
    return best


def _restarts(a_tokens: list[str], a_duration: float, b_tokens: list[str]) -> bool:
    """Does phrase B start the same sentence again? Needs 3 shared opening words, or 2 when A was a short
    attempt. A single shared word ('so', 'ok', a hallucinated 'music') is never enough."""
    lcp = _common_prefix(a_tokens, b_tokens)
    short_attempt = a_duration <= 2.5 or len(a_tokens) <= 3
    return lcp >= 3 or (lcp >= 2 and short_attempt)


def rule_decisions(islands: list[Island], cfg: dict, window: float = 90.0) -> list[Decision]:
    c = cfg["cut"]
    cues = [normalize(q) for q in c["cue_words"]]
    toks = {i.id: normalize(i.text) for i in islands}
    peaks = sorted(i.peak_db for i in islands if i.words) or [0.0]
    crew_line = peaks[len(peaks) // 2] - 8.0  # 8 dB under the median phrase peak
    dec = {i.id: Decision(i.id, True, "") for i in islands}

    def drop(iid, why):
        if dec[iid].keep:
            dec[iid] = Decision(iid, False, why)

    for isl in islands:
        t = toks[isl.id]
        if not t:
            drop(isl.id, "no speech")
        elif isl.peak_db < crew_line:
            drop(isl.id, f"off-mic ({isl.peak_db:.0f} dB vs speaker ~{crew_line + 8:.0f} dB)")
        elif len(t) <= 3 and any(q and all(any(_same(w, qw) for w in t) for qw in q) for q in cues):
            drop(isl.id, "production cue")

    # retakes are looked for among the speaker's own phrases only: off-mic speech (crew, or the ASR inventing
    # the same sentence twice over room noise) must never open or close a retake span
    order = [i for i in islands if toks[i.id] and dec[i.id].keep]
    # for each phrase: the last later phrase (within `window`) that restarts the same sentence
    retaken_by: dict[int, Island] = {}
    retakes_earlier: set[int] = set()
    for k, a in enumerate(order):
        for b in order[k + 1:]:
            if b.start - a.end > window:
                break
            if _restarts(toks[a.id], a.duration, toks[b.id]):
                retaken_by[a.id] = b
                retakes_earlier.add(b.id)
    # a phrase that is the final take of a line (retakes something earlier, never retaken itself) is protected:
    # when a whole passage is re-done, its first line's final take sits between older attempts of the next line
    final_takes = {i for i in retakes_earlier if i not in retaken_by}
    for k, a in enumerate(order):
        last = retaken_by.get(a.id)
        if last is None:
            continue
        drop(a.id, f"false start, retaken at {last.start:.1f}s (#{last.id})")
        for mid in order[k + 1:]:
            if mid.id == last.id:
                break
            same_line = (_common_prefix(toks[mid.id], toks[a.id]) >= 2
                         or _common_prefix(toks[mid.id], toks[last.id]) >= 2)
            if mid.id in final_takes and not same_line:
                continue  # the final take of a different line, re-done as part of a passage
            drop(mid.id, f"inside a retake (#{a.id} -> #{last.id})")
    return [dec[i.id] for i in islands]


SYSTEM_PROMPT = """You edit raw talking-head recordings. You get numbered speech phrases in order, \
each with time, loudness and a rough automatic transcript (it may contain errors). The recording \
contains false starts, repeated takes, crew or director remarks ("again", "cut", "go back", in any \
language), and chatter before and after the real content.

Choose the phrases that form ONE clean, complete delivery of the script, in order:
- For a line said several times, keep only the best complete take (usually the last full one).
- Drop false starts, stumbles, cues, off-mic chatter, and anything before the content starts or after it ends.
- Never keep two takes of the same line. Keep the original order.

Reply with JSON only: {"keep": [ids in order], "notes": {"id": "short reason for each dropped id"}}"""


def llm_decisions(islands: list[Island], llm, rules: list[Decision], script: str = "") -> list[Decision]:
    """One small request: a compact numbered table in, a keep list out."""
    from ..llm.base import extract_json

    rule_by = {d.island_id: d for d in rules}
    lines = []
    for i in islands:
        hint = "" if rule_by[i.id].keep else f"  [rules: {rule_by[i.id].reason}]"
        lines.append(f"{i.id} | {i.start:.1f}-{i.end:.1f}s | {i.peak_db:.0f}dB | {i.text or '(no words)'}{hint}")
    user = ("Phrases:\n" + "\n".join(lines) +
            (f"\n\nThe intended script (use it to pick takes):\n{script.strip()}" if script.strip() else ""))
    data = extract_json(llm.complete(SYSTEM_PROMPT, user))
    keep = {int(k) for k in data.get("keep", [])}
    notes = {int(k): str(v) for k, v in (data.get("notes") or {}).items()}
    return [Decision(i.id, i.id in keep, "" if i.id in keep else f"{llm.name}: {notes.get(i.id, 'not chosen')}")
            for i in islands]


def parse_ids(spec: str | None) -> set[int]:
    """'3,5,10-14' -> {3,5,10,11,12,13,14}"""
    out: set[int] = set()
    for part in (spec or "").replace(" ", "").split(","):
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            out.update(range(int(a), int(b) + 1))
        else:
            out.add(int(part))
    return out


def apply_overrides(decisions: list[Decision], keep: set[int], drop: set[int]) -> list[Decision]:
    """Force phrases in or out. A forced choice that matches the automatic one keeps its reason."""
    out = []
    for d in decisions:
        if d.island_id in keep and not d.keep:
            d = Decision(d.island_id, True, "kept manually")
        elif d.island_id in drop and d.island_id not in keep and d.keep:
            d = Decision(d.island_id, False, "dropped manually")
        out.append(d)
    return out


def decisions_json(decisions: list[Decision]) -> str:
    return json.dumps([d.__dict__ for d in decisions], ensure_ascii=False, indent=1)
