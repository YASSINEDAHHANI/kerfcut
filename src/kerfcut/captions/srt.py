"""SubRip (.srt): write caption groups, and read an edited file back (fixed spelling, merged lines...)."""

from __future__ import annotations

import re

from ..models import Word
from .group import NBSP, Group, join_numbers, pick_highlight
from .style import parse_color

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


_MARKUP = re.compile(r"(<[^>]*>|\{[^}]*\})")
_ATTR = re.compile(r"""(color|face)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""", re.I)


def cues(text: str) -> list[tuple[float, float, str]]:
    """Cues as (start, end, text with its tags); line breaks inside a cue become spaces."""
    out = []
    for block in re.split(r"\n\s*\n", text.replace("\r\n", "\n").replace("\ufeff", "").strip()):
        lines = [x.strip() for x in block.split("\n") if x.strip()]
        for n, line in enumerate(lines):
            if "-->" in line:
                times = list(_TIME.finditer(line))
                if len(times) == 2:
                    out.append((_sec(times[0]), _sec(times[1]), " ".join(lines[n + 1:])))
                break
    return out


def read_marks(body: str) -> tuple[list[str], list[int], dict[int, dict]]:
    """A cue's words, its hand-picked keywords and each word's own look, from standard .srt tags:
    '<b>word</b>' makes a word the keyword, '<font color="#ff3366" face="Anton">word</font>' restyles it."""
    toks: list[str] = []
    bold: set[int] = set()
    looks: dict[int, dict] = {}
    fonts: list[dict] = []
    is_bold, fresh = False, True
    for part in _MARKUP.split(body):
        if _MARKUP.fullmatch(part):
            t = part.lower()
            if t.startswith("<font"):
                got = {m.group(1).lower(): next(g for g in m.groups()[1:] if g is not None).strip()
                       for m in _ATTR.finditer(part)}
                look = {}
                if got.get("face"):
                    look["font"] = got["face"]
                if got.get("color"):
                    try:
                        parse_color(got["color"])
                        look["color"] = got["color"]
                    except ValueError:
                        pass  # some other tool's notation: keep the style's colour
                fonts.append(look)
            elif t.startswith("</font"):
                fonts = fonts[:-1]
            elif t in ("<b>", "</b>"):
                is_bold = t == "<b>"
            continue
        for piece in re.findall(r"\s+|\S+", part):
            if piece.isspace():
                fresh = True
                continue
            if fresh or not toks:
                toks.append("")
            fresh = False
            toks[-1] += piece
            n = len(toks) - 1
            if is_bold:
                bold.add(n)
            look = {k: v for f in fonts for k, v in f.items()}
            if look:
                looks[n] = look
    if len(toks) > 1 and len(bold) == len(toks):  # a whole cue in bold is another tool's styling
        bold = set()
    return toks, sorted(bold), looks


def mark(words: list[str], keys: list[int], looks: dict[int, dict]) -> str:
    """The reverse of read_marks: one cue's text with its tags."""
    out = []
    for i, w in enumerate(words):
        look = looks.get(i) or {}
        attrs = "".join(f' {a}="{str(look[k]).replace(chr(34), "")}"' for k, a in (("color", "color"), ("font", "face"))
                        if look.get(k))
        w = f"<b>{w}</b>" if i in keys else w
        out.append(f"<font{attrs}>{w}</font>" if attrs else w)
    return " ".join(out)


def read_srt(text: str) -> list[tuple[float, float, str]]:
    """Cues as (start, end, plain text)."""
    plain = ((a, b, " ".join(read_marks(body)[0])) for a, b, body in cues(text))
    return [c for c in plain if c[2]]


def groups_from_srt(text: str, reference: list[Word] | None = None, highlight: str = "auto") -> list[Group]:
    """One caption per cue, at the cue's times. Word timings come from `reference` (the words kerf wrote
    with the original captions) when a cue still has the same number of words, else they are spread over
    the cue by word length."""
    reference = reference or []
    groups = []
    for start, end, body in cues(text):
        toks, bold, looks = read_marks(body)
        if not toks:
            continue
        ref = [w for w in reference if start <= (w.start + w.end) / 2 < end]  # each word in exactly one cue
        if len(ref) != len(toks):
            ref = [w for r in ref for w in _split(r)]
        if len(ref) == len(toks):
            words = [Word(t, max(start, w.start), min(end, w.end), w.prob) for t, w in zip(toks, ref)]
        else:
            words = _spread(toks, start, end)
        # '5 900' becomes one word; carry the hand-set marks over to the joined words
        joined = join_numbers(words)
        if len(joined) != len(words):
            at, n = {}, 0
            for j, w in enumerate(joined):
                for _ in w.text.split(NBSP):
                    at[n] = j
                    n += 1
            bold = sorted({at[i] for i in bold})
            looks = {at[i]: v for i, v in sorted(looks.items(), reverse=True)}
        groups.append(Group(joined, round(start, 3), round(end, 3), bold or pick_highlight(joined, highlight), looks))
    return groups


def _spread(toks: list[str], start: float, end: float) -> list[Word]:
    """Words laid over a time span by their length."""
    weights = [len(t) + 1 for t in toks]
    words, t0 = [], start
    for tok, wt in zip(toks, weights):
        d = (end - start) * wt / sum(weights)
        words.append(Word(tok, round(t0, 3), round(t0 + d, 3)))
        t0 += d
    return words


def _split(w: Word) -> list[Word]:
    return _spread(w.text.split(NBSP), w.start, w.end) if NBSP in w.text else [w]
