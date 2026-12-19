"""Split timed words into caption groups and pick each group's keyword.

Hard breaks: a cut in the video, a pause, the end of a sentence. Between hard breaks, words are split into
balanced groups (4+1 becomes 3+2), so a caption is never a stranded single word unless that word stood alone.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from ..models import Word
from ..pipeline.takes import normalize

_SENTENCE_END = re.compile(r"[.!?؟。！？…]$")
_DIGIT = re.compile(r"\d")
_THOUSANDS_HEAD = re.compile(r"^[^\w\s]*[1-9]\d{0,2}(\u00a0\d{3})*$")
_THOUSANDS_TAIL = re.compile(r"^\d{3}(?!\d)\W*$")


def _fold(text: str) -> list[str]:
    """Lower case, Arabic letter variants unified, accents dropped, split at punctuation: "C'est" -> c, est."""
    return ["".join(c for c in unicodedata.normalize("NFKD", t) if not unicodedata.combining(c))
            for t in normalize(text)]


# words that never make a good keyword (en / fr / es / Arabic and Darija), compared folded; "don't" is
# checked as 'don' + 't', so the pieces of contractions are here too
STOPWORDS = {t for w in """
a an the and or but of to in on at for with from by as is are was were be been being am it its this that these
those you your i me my we our us he she his her they them their so just not no do does did if then than there
here what who how why when where which very really also can will would should could have has had only more
some all any each every about now even still too into out up down over get got much many because
don t s re ve ll m d isn aren wasn weren doesn didn haven hasn couldn wouldn shouldn
le la les l un une des de du d et ou a au aux en dans pour avec sur par est c ce cet cette ces qui que qu je j
tu il elle on nous vous ils elles mon ma mes ton ta tes son sa ses se s ne n pas plus tres bien mais comme
tout tous toute toutes aussi donc alors ont sont ete etre y
el los las lo una unos unas del y o con por para que es son se su sus mi tu al muy mas pero como esto esta
este eso hay ya tambien
في من على الى عن مع او و ف ب ل ك هو هي هم انا انت نتا نتي حنا هوما هاد هادي هادا هاديك هداك ديال ديالي
لي اللي الي باش غير ما لا يا كل شي واش اش علاش كيفاش فين هنا تما قد لقد ان اذا اذن ثم بل حتى
راه راها راني كاين كاينة غادي واحد هادشي داكشي شوية بحال حيت
""".split() for t in _fold(w)}

# a number expression is never split between two captions: '1 500 dh', 'mille cinq cents', 'الف و خمسمية درهم'
NUMBER_WORDS = {t for w in """
zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen
eighteen nineteen twenty thirty forty fifty sixty seventy eighty ninety hundred thousand million billion
deux trois quatre cinq sept huit neuf dix onze douze treize quatorze quinze seize vingt trente quarante
cinquante soixante cent cents mille million millions milliard
dos tres cuatro cinco seis siete ocho nueve diez veinte treinta cuarenta cincuenta sesenta setenta ochenta
noventa cien ciento doscientos trescientos cuatrocientos quinientos seiscientos setecientos ochocientos
novecientos mil millon millones
جوج زوج تلاتة ثلاثة ربعة اربعة خمسة ستة سبعة تمنية ثمانية تسعة عشرة عشرين تلاتين ثلاثين ربعين اربعين خمسين
ستين سبعين تمانين ثمانين تسعين مية مائة مئة ميتين مايتين تلتمية ربعمية خمسمية ستمية سبعمية تمنمية تسعمية
الف الاف الفين مليون ملايين مليار
تروا كاتر سانك سيس سات ويت نوف ديس سنت ميل
""".split() for t in _fold(w)}  # last line: French numbers as Darija speakers say them, in Arabic letters
UNITS = {t for w in """
dh dhs mad dirham dirhams euro euros eur dollar dollars usd pound pounds percent pourcent
درهم دراهم ريال ريالات دولار دولارات اورو يورو جنيه دينار ليرة
""".split() for t in _fold(w)}
_SYMBOLS = set("%$€£¥")
CONJ = {"و", "and", "et", "y", "or", "ou", "o"}


@dataclass
class Group:
    words: list[Word]
    start: float
    end: float
    highlight: list[int] = field(default_factory=list)  # indexes into words
    looks: dict[int, dict] = field(default_factory=dict)  # word index -> {"color": ..., "font": ...} set by hand

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words).replace(NBSP, " ")


NBSP = "\u00a0"


def join_numbers(words: list[Word]) -> list[Word]:
    """'5', '900' -> one word '5 900' (no-break space): highlighted whole, never split, and never shown as
    '900 5' inside a right-to-left caption."""
    out: list[Word] = []
    for w in words:
        prev = out[-1] if out else None
        if prev and _THOUSANDS_TAIL.match(w.text) and _THOUSANDS_HEAD.match(prev.text) and w.start - prev.end < 0.6:
            out[-1] = Word(prev.text + NBSP + w.text, prev.start, w.end, min(prev.prob, w.prob))
        else:
            out.append(w)
    return out


def _runs(words: list[Word], break_pause: float, cuts: list[float]) -> list[list[Word]]:
    runs: list[list[Word]] = []
    cur: list[Word] = []
    for w in words:
        if cur:
            prev = cur[-1]
            cut_between = any(prev.start < c <= w.start + 1e-6 for c in cuts)
            if cut_between or w.start - prev.end >= break_pause or _SENTENCE_END.search(prev.text):
                runs.append(cur)
                cur = []
        cur.append(w)
    if cur:
        runs.append(cur)
    return runs


def _numberish(w: Word) -> bool:
    if _DIGIT.search(w.text):
        return True
    toks = _fold(w.text)
    return bool(toks) and all(t in NUMBER_WORDS for t in toks)


def _unit(w: Word) -> bool:
    return any(ch in _SYMBOLS for ch in w.text) or any(t in UNITS for t in _fold(w.text))


def _conj(w: Word) -> bool:
    toks = _fold(w.text)
    return len(toks) == 1 and toks[0] in CONJ


def _glue(run: list[Word], k: int) -> float:
    """How bad a caption break between run[k] and run[k+1] is, in stranded-word units: very bad inside a
    number ('1 500 dh', 'الف و خمسمية'), bad after a function word left hanging ('of the', 'ديال')."""
    a, b = run[k], run[k + 1]
    after = run[k + 2] if k + 2 < len(run) else None
    before = run[k - 1] if k > 0 else None
    if _numberish(a) and (_numberish(b) or _unit(b) or (_conj(b) and after is not None and _numberish(after))):
        return 3.0
    if _conj(a) and _numberish(b) and before is not None and _numberish(before):
        return 3.0
    return 0.0 if _strong(a.text) else 0.5


def _balance(run: list[Word], max_words: int, max_chars: int) -> list[list[Word]]:
    """Fewest, most even groups within the limits (dynamic programming, like line breaking in TeX); a break
    inside a number or after a hanging function word costs extra."""
    n = len(run)
    if n <= 1:
        return [run] if run else []
    lens = [len(w.text) for w in run]
    glue = [_glue(run, k) * max_chars ** 2 for k in range(n - 1)] + [0.0]  # glue[j-1]: break after word j-1
    inf = float("inf")
    best = [0.0] + [inf] * n
    back = [0] * (n + 1)
    for j in range(1, n + 1):
        chars = -1
        for i in range(j - 1, -1, -1):
            chars += lens[i] + 1
            count = j - i
            if count > max_words or (count > 1 and chars > max_chars):
                break
            cost = (max_chars - chars) ** 2 + (max_chars ** 2 if count == 1 else 0) + glue[j - 1]
            if best[i] + cost < best[j]:
                best[j], back[j] = best[i] + cost, i
    out, j = [], n
    while j > 0:
        out.append(run[back[j]:j])
        j = back[j]
    return out[::-1]


def make_groups(words: list[Word], max_words: int = 4, max_chars: int = 24, break_pause: float = 0.35,
                hold: float = 0.6, total: float | None = None, cuts: list[float] | None = None,
                highlight: str = "auto", breaks: list[float] | None = None) -> list[Group]:
    """`cuts`: times where the video jumps (segment starts); `breaks`: pauses between phrases. A caption never
    spans either."""
    chunks: list[list[Word]] = []
    for run in _runs(join_numbers(words), break_pause, sorted((cuts or []) + (breaks or []))):
        chunks += _balance(run, max_words, max_chars)
    return timed_groups(chunks, hold, total, highlight)


def timed_groups(chunks: list[list[Word]], hold: float = 0.6, total: float | None = None,
                 highlight: str = "auto") -> list[Group]:
    out = []
    for i, g in enumerate(chunks):
        start = max(0.1, g[0].start) if i == 0 else g[0].start
        out.append(Group(g, round(start, 3), round(g[-1].end, 3), pick_highlight(g, highlight)))
    # hold each group until the next one when the gap is short; never overlap
    for a, b in zip(out, out[1:]):
        a.end = b.start if b.start - a.end < hold else min(a.end + 0.3, b.start)
    if out:
        out[-1].end = round(min(out[-1].end + 0.4, total) if total else out[-1].end + 0.4, 3)
    return out


def _strong(text: str) -> bool:
    """Worth highlighting: some piece of it is neither a stopword nor tiny ("c'est" is not, "l'homme" is)."""
    return any(t not in STOPWORDS and (len(t) >= 3 or any(ord(c) > 0x2E80 for c in t)) for t in _fold(text))


def pick_highlight(g: list[Word], mode: str = "auto") -> list[int]:
    """auto: a number (price, count) if there is one, else the last strong word, else the last word."""
    if mode == "none" or not g:
        return []
    nums = [i for i, w in enumerate(g) if _DIGIT.search(w.text)]
    if mode == "numbers":
        return nums[:1]
    if mode == "last":
        return [len(g) - 1]
    if nums:
        return nums[:1]
    strong = [i for i, w in enumerate(g) if _strong(w.text)]
    return [strong[-1]] if strong else [len(g) - 1]
