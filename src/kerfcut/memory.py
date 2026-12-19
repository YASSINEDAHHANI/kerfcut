"""Corrections memory: fix a misheard word once, and every later video gets it right.

It learns by comparing the words of the last render with the .srt that was corrected by hand, and it is applied
to every transcript when it is read (the cached transcript stays as the speech model wrote it). The file is one
'heard = right' line per fix, so it can be read, edited, shared, or kept per client.
"""

from __future__ import annotations

import os
import re
import unicodedata
from collections import defaultdict
from difflib import SequenceMatcher
from pathlib import Path

from .captions.group import NBSP, NUMBER_WORDS, STOPWORDS, UNITS, _fold
from .captions.srt import _spread, cues, read_marks
from .models import Word

DEFAULT_FILE = Path.home() / ".config" / "kerf" / "words.txt"
HEADER = "# kerf corrections, one per line: heard = right"
LRM = "\u200e"  # invisible: keeps 'heard = right' in that order on screen when both words are Arabic
MAX_HEARD, MAX_RIGHT = 3, 4  # longer changes are rewriting, not a misheard word

_MARKS = re.compile("[\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06ed\u0640\u200b-\u200f\u202a-\u202e\u2066-\u2069]")
_EDGE = re.compile(r"^([^\w]*)(.*?)([^\w]*)$", re.S)
_ARABIC = re.compile("[\u0600-\u06ff]")
_PREFIXES = ("وال", "فال", "بال", "ال", "و", "ف", "ب", "ل")  # 'and', 'the', 'with'... are written attached

Fix = tuple[str, str]


def _core(token: str) -> str:
    """A token without the punctuation around it."""
    return _EDGE.match(token).group(2)


def _key(token: str) -> str:
    return _MARKS.sub("", unicodedata.normalize("NFKC", _core(token))).casefold()


def _keys(text: str) -> tuple[str, ...]:
    return tuple(k for k in map(_key, text.split()) if k)


def _arabic(text: str) -> bool:
    return bool(_ARABIC.search(text))


def _alike(a: str, b: str) -> float:
    """How close two spellings are, 0-1. A word moved to another alphabet can't be compared: call it close."""
    if _arabic(a) != _arabic(b):
        return 1.0
    return SequenceMatcher(None, "".join(_fold(a)), "".join(_fold(b)), autojunk=False).ratio()


def _is_number(text: str) -> bool:
    return any(c.isdigit() for c in text) or any(t in NUMBER_WORDS or t in UNITS for t in _fold(text))


def _is_weak(text: str) -> bool:
    """Too short or too common to replace everywhere: only together with a neighbour."""
    return all(len(t) <= 2 or t in STOPWORDS for t in _fold(text))


def show(fix: Fix) -> str:
    return f"{fix[0]} {LRM}->{LRM} {fix[1]}"


class Memory:
    def __init__(self, path: Path | None = None):
        self.path = path
        self.fixes: dict[tuple[str, ...], Fix] = {}
        self.notes: list[str] = []
        if path and path.is_file():
            for line in path.read_text(encoding="utf-8-sig").splitlines():
                heard, eq, right = line.replace(LRM, "").partition("=")
                if line.lstrip().startswith("#"):
                    self.notes.append(line)
                elif eq and _keys(heard) and right.strip():
                    self.fixes[_keys(heard)] = (heard.strip(), right.strip())

    @classmethod
    def load(cls, cfg: dict) -> Memory:
        m = cfg.get("memory") or {}
        if not m.get("enabled", True):
            return cls(None)
        return cls(Path(m["file"]).expanduser() if m.get("file") else DEFAULT_FILE)

    def save(self) -> None:
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lines = (self.notes or [HEADER]) + [f"{a} {LRM}={LRM} {b}" for a, b in self.fixes.values()]
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.replace(tmp, self.path)

    def add(self, heard: str, right: str) -> Fix:
        heard, right = (" ".join(x.replace("=", " ").replace("#", " ").split()) for x in (heard, right))
        if not _keys(heard) or not _keys(right):
            raise ValueError("a correction needs the word as heard and the right word")
        if heard == right:
            raise ValueError("both words are the same")
        self.fixes[_keys(heard)] = (heard, right)
        return heard, right

    def remove(self, heard: str) -> bool:
        return self.fixes.pop(_keys(heard), None) is not None

    # ------------------------------------------------------------ applying

    def apply(self, words: list[Word]) -> list[Word]:
        """The words with every known fix made: longest match first, each word fixed at most once."""
        if not self.fixes:
            return words
        longest = max(map(len, self.fixes))
        keys = [_key(w.text) for w in words]
        out: list[Word] = []
        i = 0
        while i < len(words):
            n, right = 0, ""
            for size in range(min(longest, len(words) - i), 0, -1):
                fix = self.fixes.get(tuple(keys[i:i + size]))
                # punctuation between two words means they don't belong together
                if fix and not any(_EDGE.match(w.text).group(3) for w in words[i:i + size - 1]):
                    n, right = size, fix[1]
                    break
            if not n:
                n, right = 1, self._attached(keys[i])
            out += _replace(words[i:i + n], right) if right else words[i:i + n]
            i += n
        return out

    def _attached(self, key: str) -> str:
        """'وكوميلي' is fixed by what is known about 'كوميلي'."""
        for p in _PREFIXES:
            rest = key[len(p):]
            fix = self.fixes.get((rest,)) if key.startswith(p) and len(rest) >= 4 else None
            if fix and _arabic(fix[1].split()[0]) and not (p.endswith("ال") and fix[1].startswith("ال")):
                return p + fix[1]
        return ""

    # ------------------------------------------------------------ learning

    def learn(self, pairs: list[tuple[list[str], list[str]]]) -> tuple[list[Fix], list[Fix]]:
        """Learn from (words before, words after) of each caption. Returns (new fixes, forgotten fixes)."""
        same = sum(m.size for a, b in pairs for m in _matcher(a, b).get_matching_blocks())
        if same * 2 < sum(len(a) for a, _ in pairs):
            return [], []  # another text altogether (a translation, a new script), not corrections
        found = [c for a, b in pairs for c in _changes(a, b)]
        rights = defaultdict(set)
        for heard, right, _ in found:
            rights[_keys(heard)].add(_keys(right))
        added: dict[tuple, Fix] = {}
        forgotten: list[Fix] = []
        for heard, right, around in found:
            undone = self._undoes([(heard, right), *around])
            if undone:
                forgotten.append(self.fixes.pop(undone))
                added.pop(undone, None)
                continue
            if _is_weak(heard) or len(rights[_keys(heard)]) > 1:  # only sure about it next to this neighbour
                if not around:
                    continue
                heard, right = around[0]
            for k, (h, r) in list(self.fixes.items()):  # a better spelling of something already known
                if _keys(r) == _keys(heard) and k != _keys(right):
                    self.fixes[k] = (h, right)
            k = _keys(heard)
            if self.fixes.get(k, ("", ""))[1] != right:
                added[k] = self.add(heard, right)
        return list(added.values()), forgotten

    def _undoes(self, changes: list[Fix]) -> tuple[str, ...] | None:
        """The known fix that this change puts back to what was heard, if any."""
        for now, back in changes:
            a, b = _keys(now), _keys(back)
            tries = [(a, b)] + [((a[0][len(p):],), (b[0][len(p):],)) for p in _PREFIXES
                                if len(a) == len(b) == 1 and a[0].startswith(p) and b[0].startswith(p)]
            for shown, heard in tries:
                if heard in self.fixes and _keys(self.fixes[heard][1]) == shown and heard != shown:
                    return heard
        return None


def _replace(words: list[Word], right: str) -> list[Word]:
    """`words` respelled as `right`: same time span, the punctuation around them kept."""
    before, after = _EDGE.match(words[0].text).group(1), _EDGE.match(words[-1].text).group(3)
    if _core(words[0].text)[:1].isupper() and right[:1].islower():
        right = right[0].upper() + right[1:]
    toks = (before + right + after).split()
    if len(toks) == len(words):
        return [Word(t, w.start, w.end, w.prob) for t, w in zip(toks, words)]
    return _spread(toks, words[0].start, words[-1].end)


def _matcher(a: list[str], b: list[str]) -> SequenceMatcher:
    return SequenceMatcher(None, [_key(t) for t in a], [_key(t) for t in b], autojunk=False)


def _changes(old: list[str], new: list[str]) -> list[tuple[str, str, list[Fix]]]:
    """Corrected words in one caption: (heard, right, the same change with the next or previous word)."""
    out = []

    def note(i1, i2, j1, j2):
        a, b = " ".join(map(_core, old[i1:i2])), " ".join(map(_core, new[j1:j2]))
        if not _keys(a) or not _keys(b) or a == b:
            return
        if _is_number(a) and _fold(a) != _fold(b):
            return  # an amount is this video's fact: never change another video's price
        if _alike(a, b) < 0.35:
            return  # other words, not another spelling
        around = []
        if i2 < len(old) and j2 < len(new) and _key(old[i2]) == _key(new[j2]) != "":
            around.append((f"{a} {_core(old[i2])}", f"{b} {_core(new[j2])}"))
        if i1 and j1 and _key(old[i1 - 1]) == _key(new[j1 - 1]) != "":
            around.append((f"{_core(old[i1 - 1])} {a}", f"{_core(new[j1 - 1])} {b}"))
        out.append((a, b, around))

    for tag, i1, i2, j1, j2 in _matcher(old, new).get_opcodes():
        if tag == "equal":
            for i, j in zip(range(i1, i2), range(j1, j2)):
                a, b = _core(old[i]), _core(new[j])  # 'paris' -> 'Paris', but not a capital that opens a caption
                if j and a != b and a.casefold() == b.casefold() and not _is_weak(a):
                    note(i, i + 1, j, j + 1)
        elif tag == "replace":
            n, m = i2 - i1, j2 - j1
            if n == m and all(_alike(a, b) >= 0.5 for a, b in zip(old[i1:i2], new[j1:j2])):
                for d in range(n):
                    note(i1 + d, i1 + d + 1, j1 + d, j1 + d + 1)
            elif n <= MAX_HEARD and m <= MAX_RIGHT:
                note(i1, i2, j1, j2)
    return out


def pairs_from_srt(text: str, before: list[Word]) -> list[tuple[list[str], list[str]]]:
    """What each caption said at the last render, and what the corrected .srt says now."""
    pairs = []
    for start, end, body in cues(text):
        toks = read_marks(body)[0]
        old = [t for w in before if start <= (w.start + w.end) / 2 < end for t in w.text.split(NBSP)]
        if old and toks:
            pairs.append((old, toks))
    return pairs
