"""Use the script's spelling for the words the speaker actually said; timings stay from speech-to-text.

The words of the clean cut are aligned to the script token by token. Matching stretches take the script's
text (spelling, accents, punctuation, brand names); short mismatched stretches that still look alike are
replaced and re-timed; ad-libs that aren't in the script stay as heard; script lines that weren't said
(cut takes, skipped lines) are ignored.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher

from ..models import Word
from ..pipeline.takes import normalize

_LABEL = re.compile(r"^\s*[A-Z][A-Z0-9 _.\-]{0,24}:\s*", re.M)  # 'NAME:' speaker labels are never spoken
_DIRECTION = re.compile(r"\[[^\]]*\]|\([^)]*\)")  # [music], (pause): stage directions
_EDGE = 100  # in a long unsaid stretch of script, only look this many tokens in from either end


def script_tokens(script: str) -> list[str]:
    return _DIRECTION.sub(" ", _LABEL.sub("", script)).split()


def _key(text: str) -> str:
    return "".join(normalize(text))


def _best_match(said: list[str], script: list[str], max_len: int) -> tuple[float, int, int, int, int]:
    """(similarity, i0, i1, j0, j1): said[i0:i1] is most like script[j0:j1].

    A mismatch block often also holds script lines that were never said (a cut take, a skipped line), so
    the script stretch can sit anywhere in it; up to two said words at either end may stay out (an ad-lib
    next to a misheard name). Ties keep the most said words."""
    n = len(said)
    js = range(len(script))
    if len(script) > 2 * _EDGE:
        js = [*range(_EDGE), *range(len(script) - _EDGE, len(script))]
    best = (0.0, 0, 0, 0, 0)
    for i0 in range(min(3, n)):
        for i1 in range(n, max(i0, n - 3), -1):
            target = "".join(said[i0:i1])
            for j0 in js:
                for j1 in range(j0 + 1, min(len(script), j0 + max_len) + 1):
                    r = SequenceMatcher(None, target, "".join(script[j0:j1]), autojunk=False).ratio()
                    if r > best[0] + 1e-9:
                        best = (r, i0, i1, j0, j1)
    return best


def _retime(span: list[Word], toks: list[str]) -> list[Word]:
    """Script tokens over the time the said words took: one to one, else spread by length."""
    if len(toks) == len(span):
        return [Word(t, w.start, w.end, w.prob) for w, t in zip(span, toks)]
    start, end = span[0].start, span[-1].end
    weights = [len(t) + 1 for t in toks]
    out, t0 = [], start
    for tok, wt in zip(toks, weights):
        d = (end - start) * wt / sum(weights)
        out.append(Word(tok, round(t0, 3), round(t0 + d, 3), min(w.prob for w in span)))
        t0 += d
    return out


def apply_script(words: list[Word], script: str, max_block: int = 6) -> tuple[list[Word], int]:
    """Returns the words with script spelling, and how many words changed."""
    toks = script_tokens(script)
    if not toks or not words:
        return list(words), 0
    a = [_key(w.text) for w in words]
    b = [_key(t) for t in toks]
    out: list[Word] = []
    changed = 0
    for op, a0, a1, b0, b1 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        span = words[a0:a1]
        if op == "equal":
            for w, t in zip(span, toks[b0:b1]):
                changed += w.text != t
                out.append(Word(t, w.start, w.end, w.prob))
            continue
        score = 0.0
        if op == "replace" and len(span) <= max_block:
            score, i0, i1, j0, j1 = _best_match(a[a0:a1], b[b0:b1], max_block)
        if score >= 0.5:
            new = toks[b0 + j0:b0 + j1]
            changed += len(new)
            out += span[:i0] + _retime(span[i0:i1], new) + span[i1:]
        else:  # 'delete': said but not scripted (keep); 'insert': scripted but not said (skip)
            out += span
    return out, changed
