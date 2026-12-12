"""Write captions as .ass (Advanced SubStation Alpha) for FFmpeg/libass: bidi and Arabic shaping,
per-word timing, glow, gradient keywords, boxes and a readability shade - no browser.

Layouts:
  hero     words before the keyword / the keyword big / words after it, each line its own event so the
           keyword's pop never moves the other lines; a gradient is painted in horizontal clipped slices
  inline   one block; the keyword keeps its place and takes the accent colour
  karaoke  every word on screen; the one being spoken lights up

Right-to-left text: libass lays out every override block as its own bidi paragraph (VSFilter
compatibility), and with the styles' Encoding at -1 each paragraph takes the direction of its first
strong letter. Every word carries its own tags, so in an Arabic or Hebrew caption a word with no RTL
letter (a number, a Latin name) is prefixed with an RLM; without it that word would turn back to
left-to-right and break the order of the line.
"""

from __future__ import annotations

import re
import unicodedata

from ..fonts import Face, FontBook, has_case, script_of
from .group import Group
from .style import Style, ass_alpha, ass_bgr, ass_full, gradient_at

_DIGIT = re.compile(r"\d")
BANDS = 7  # slices that paint a gradient keyword
HERO_STEP = 0.85  # the line above the keyword sits this far up the keyword's line box
AFTER_STEP = 0.80  # the keyword sits this far up the line box of the words after it
RLM = "‏"


def first_strong(text: str) -> str | None:
    """'R' or 'L': the direction of the first strong letter in text (None for digits/punctuation only)."""
    for ch in text:
        b = unicodedata.bidirectional(ch)
        if b in ("R", "AL"):
            return "R"
        if b == "L":
            return "L"
    return None


def _has_rtl(text: str) -> bool:
    return any(unicodedata.bidirectional(ch) in ("R", "AL") for ch in text)


def _t(sec: float) -> str:
    cs = max(0, int(round(sec * 100)))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _ms(sec: float) -> int:
    return max(0, int(round(sec * 1000)))


def _esc(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "(").replace("}", ")")


def _n(x: float) -> str:
    return f"{round(x, 1):g}"


class Frame:
    """Where captions sit on a W x H frame. Every caption is anchored by its bottom edge."""

    def __init__(self, style: Style, size: tuple[int, int]):
        self.style = style
        self.W, self.H = size
        self.k = min(self.W, self.H) / 1080
        self.portrait = self.H >= self.W
        side = round(self.W * 0.065)
        self.ml = side
        # vertical video: keep clear of the like/comment/share column on the right
        self.mr = round(self.W * 0.195) if style.safe_area == "tiktok" and self.portrait else side
        self.align = {"left": 1, "center": 2, "right": 3}[style.align]

    def bottom(self, block_h: float) -> float:
        p, H = self.style.position, self.H
        if isinstance(p, float):
            return p * H
        if p == "bottom":
            return H * (0.80 if self.portrait else 0.93)
        if p == "lower":
            return H * (0.64 if self.portrait else 0.88)
        if p == "middle":
            return H / 2 + block_h / 2
        return H * (0.14 if self.portrait else 0.07) + block_h  # top

    def mv(self, y_bottom: float) -> int:
        return max(0, round(self.H - y_bottom))

    def pos(self, y_bottom: float) -> str:
        """Pin an event by its bottom edge. Pinned events are exempt from libass's collision handling,
        which would otherwise push stacked layers (gradient slices, the lines around a keyword) apart."""
        x = {1: self.ml, 3: self.W - self.mr}.get(self.align, self.ml + (self.W - self.ml - self.mr) / 2)
        return f"\\an{self.align}\\pos({_n(x)},{_n(y_bottom)})"


class _Writer:
    def __init__(self, style: Style, size: tuple[int, int], fonts: FontBook):
        self.s, self.f, self.fonts = style, Frame(style, size), fonts
        self.animated = style.animation in ("pop", "reveal")
        self.fad = "\\fad(120,90)" if style.animation == "fade" else ""
        self.blur = f"\\blur{_n(style.blur * self.f.k)}" if style.blur else ""
        self.rtl = False  # set per caption

    # ------------------------------------------------------------ pieces

    def word(self, text: str, alone: bool = False) -> str:
        """A word as it goes into an event; `alone` = the only word of its event (needs no RLM)."""
        text = text.upper() if self.s.uppercase and has_case(text) else text
        if self.rtl and not alone and not _has_rtl(text):
            text = RLM + text
        return _esc(text)

    def tag(self, face: Face, size: float) -> tuple[str, float]:
        """Font tag for a visual size; returns the libass size, which is also the line box height."""
        px = size * self.f.k * face.em
        return f"\\fn{face.family}\\fs{_n(px)}\\b{0 if face.weight == 400 else face.weight}\\i0", px

    def appear(self, t0: int, targets: str, pop: bool) -> str:
        """Hidden until t0, then fades in (and grows, for a pop) to the `targets` alphas."""
        hidden = re.sub(r"&H[0-9A-F]{2}&", "&HFF&", targets)
        if pop:
            return f"{{{hidden}\\fscx70\\fscy70\\t({t0},{t0 + 240},{targets}\\fscx100\\fscy100)}}"
        return f"{{{hidden}\\t({t0},{t0 + 120},{targets})}}"

    def line(self, words, g: Group, hl: set[int] | None = None, offset: int = 0) -> tuple[str, float]:
        """A run of words in the line font; indexes in `hl` take the accent colour.

        Override tags last to the end of the event, so the word after a keyword takes the line colour
        back. Nothing here changes size over time: one word growing would move every word of the line."""
        s = self.s
        if not words:
            return "", 0.0
        # a box (BorderStyle 4) takes its colour from the style and stays up while the words appear in it
        base = f"\\1a{ass_alpha(s.color)}" if s.box else \
            f"\\1a{ass_alpha(s.color)}\\3a{ass_alpha(s.outline_color)}\\4a{ass_alpha(s.shadow_color)}"
        acc = s.accent_stops[0]
        parts, top, prev_hl = [], 0.0, False
        for i, w in enumerate(words, offset):
            is_hl = hl is not None and i in hl
            tag, px = self.tag(self.fonts.pick("line", w.text), s.size)
            top = max(top, px)
            color, targets = "", base
            if is_hl:
                color = f"\\1c{ass_bgr(acc)}\\1a{ass_alpha(acc)}"
                targets = re.sub(r"\\1a&H[0-9A-F]{2}&", lambda _: f"\\1a{ass_alpha(acc)}", base)
            elif prev_hl:
                color = f"\\1c{ass_bgr(s.color)}\\1a{ass_alpha(s.color)}"
            prev_hl = is_hl
            anim = self.appear(_ms(w.start - g.start), targets, False) if self.animated else ""
            parts.append(f"{{{tag}{color}}}{anim}{self.word(w.text)}")
        return " ".join(parts), top

    def dialogue(self, layer: int, g: Group, y: float, text: str, style: str = "Line") -> str:
        """One event pinned with its bottom edge at y."""
        lead = f"{{{self.f.pos(y)}{self.fad}{self.blur}}}"
        return f"Dialogue: {layer},{_t(g.start)},{_t(g.end)},{style},,0,0,0,,{lead}{text}"

    # ------------------------------------------------------------ layouts

    def group(self, g: Group) -> list[str]:
        self.rtl = first_strong(" ".join(w.text for w in g.words)) == "R"
        if self.s.layout == "hero" and g.highlight:
            return self.hero(g)
        if self.s.layout == "karaoke":
            return self.karaoke(g)
        return self.inline(g, keyword=self.s.layout != "hero")

    def hero(self, g: Group) -> list[str]:
        s, f = self.s, self.f
        h = g.highlight[0]
        before, kw, after = g.words[:h], g.words[h], g.words[h + 1:]
        is_num = bool(_DIGIT.search(kw.text))
        face = self.fonts.pick("number" if is_num else "hero", kw.text)
        size = s.number_size if is_num else (
            s.highlight_size_arabic if script_of(kw.text) == "arabic" else s.highlight_size)
        tag, hpx = self.tag(face, size)
        btext, bpx = self.line(before, g)
        atext, apx = self.line(after, g)
        block = bpx * HERO_STEP + hpx * HERO_STEP + apx
        y_after = f.bottom(block)
        y_kw = y_after - apx * AFTER_STEP if after else y_after
        y_before = y_kw - hpx * HERO_STEP
        ev = []
        if before:
            ev.append(self.dialogue(2, g, y_before, btext))
        if after:
            ev.append(self.dialogue(2, g, y_after, atext))

        word = self.word(kw.text, alone=True)
        t0 = _ms(kw.start - g.start)
        pop = s.animation == "pop"
        stops = s.accent_stops
        gradient = len(stops) > 1
        mv = y_kw  # every keyword layer is pinned at the same spot

        def shown(targets: str) -> str:
            return self.appear(t0, targets, pop) if self.animated else f"{{{targets}}}"

        if s.glow:
            gs = s.glow_size * f.k
            ev.append(self.dialogue(0, g, mv, f"{{{tag}\\bord{_n(gs * 0.65)}\\blur{_n(gs)}\\3c{ass_bgr(s.glow_rgb)}"
                                              f"\\shad0}}" + shown("\\1a&HFF&\\3a&H40&\\4a&HFF&") + word, "Plain"))
        bord = s.outline * f.k * (0.6 if s.glow else 1.0)
        fill_a = "&HFF&" if gradient else ass_alpha(stops[0])
        crisp = (f"{{{tag}\\1c{ass_bgr(stops[0])}\\bord{_n(bord)}\\3c{ass_bgr(s.outline_color)}"
                 f"\\shad{_n(s.shadow * f.k * 0.7)}\\4c{ass_bgr(s.shadow_color)}\\blur{0.6 if bord else 0}}}")
        ev.append(self.dialogue(1, g, mv, crisp + shown(
            f"\\1a{fill_a}\\3a{ass_alpha(s.outline_color)}\\4a{ass_alpha(s.shadow_color)}") + word, "Plain"))
        if gradient:
            # letters occupy roughly 26%-80% of the line box (above the descender space)
            z0, z1 = y_kw - 0.80 * hpx, y_kw - 0.26 * hpx
            for i in range(BANDS):
                a = z0 + (z1 - z0) * i / BANDS if i else y_kw - hpx - 60
                b = z0 + (z1 - z0) * (i + 1) / BANDS if i < BANDS - 1 else y_kw + 60
                col = gradient_at(stops, (i + 0.5) / BANDS)
                clip = f"\\clip(0,{a:.0f},{f.W},{b + 1:.0f})"
                ev.append(self.dialogue(2, g, mv, f"{{{clip}{tag}\\1c{ass_bgr(col)}\\bord0\\shad0\\blur0}}"
                                        + shown(f"\\1a{ass_alpha(col)}\\3a&HFF&\\4a&HFF&") + word, "Plain"))
        return ev

    def inline(self, g: Group, keyword: bool = True) -> list[str]:
        s, f = self.s, self.f
        hl = set(g.highlight) if keyword else set()
        text, px = self.line(g.words, g, hl)
        mv = f.bottom(px)
        ev = [self.dialogue(1, g, mv, text)]
        if s.glow and hl:
            gs = s.glow_size * f.k
            parts = []
            for i, w in enumerate(g.words):
                tag, _ = self.tag(self.fonts.pick("line", w.text), s.size)
                if i in hl:
                    halo = f"\\bord{_n(gs * 0.65)}\\blur{_n(gs)}\\3c{ass_bgr(s.glow_rgb)}\\shad0"
                    t0 = _ms(w.start - g.start)
                    shown = self.appear(t0, "\\1a&HFF&\\3a&H40&\\4a&HFF&", False) \
                        if self.animated else "{\\1a&HFF&\\3a&H40&\\4a&HFF&}"
                    parts.append(f"{{{tag}{halo}}}{shown}{self.word(w.text)}")
                else:
                    parts.append(f"{{{tag}\\alpha&HFF&}}{self.word(w.text)}")
            ev.insert(0, self.dialogue(0, g, mv, " ".join(parts), "Plain"))
        return ev

    def karaoke(self, g: Group) -> list[str]:
        """Every word on screen; the one being spoken takes the accent colour and, for a pop, a heavier
        outline (growing it would push the rest of the line around)."""
        s, f = self.s, self.f
        acc, base = ass_bgr(s.accent_stops[0]), ass_bgr(s.color)
        rest = f"\\bord{_n(0 if s.box else s.outline * f.k)}"
        lit = f"\\bord{_n((0 if s.box else s.outline * f.k) + 3 * f.k)}" if s.animation == "pop" else rest
        hl = set(g.highlight)
        parts, top = [], 0.0
        for i, w in enumerate(g.words):
            is_num = i in hl and bool(_DIGIT.search(w.text))
            tag, px = self.tag(self.fonts.pick("number" if is_num else "line", w.text),
                               s.number_size if is_num else s.size)
            top = max(top, px)
            if i in hl:  # the keyword stays in the accent colour
                parts.append(f"{{{tag}\\1c{acc}{rest}}}{self.word(w.text)}")
                continue
            t0, t1 = _ms(w.start - g.start), _ms(w.end - g.start)
            parts.append(f"{{{tag}\\1c{base}{rest}\\t({t0},{t0 + 60},\\1c{acc}{lit})\\t({t1},{t1 + 80},\\1c{base}{rest})}}"
                         + self.word(w.text))
        return [self.dialogue(1, g, f.bottom(top), " ".join(parts))]

    # ------------------------------------------------------------ whole file

    def shade(self, total: float) -> list[str]:
        """A dark gradient behind the captions: stacked translucent bands, blurred together."""
        s, f = self.s, self.f
        if s.shade <= 0 or total <= 0:
            return []
        n = 12
        a = 1 - (1 - min(s.shade, 0.95)) ** (1 / n)
        alpha = f"&H{round((1 - a) * 255):02X}&"
        W, H = f.W, f.H
        y_cap = f.bottom(s.size * f.k * 3)
        at_top = s.position == "top" or (isinstance(s.position, float) and s.position < 0.4)
        out = []
        for i in range(n):
            if at_top:
                end = min(H, y_cap + 0.25 * H)
                y0, y1 = -80, end - end * i / n
            else:
                start = max(0.0, y_cap - 0.40 * H)
                y0, y1 = start + (H - start) * i / n, H + 80
            blur = max(8.0, (H - 0.6 * H) / n)
            box = f"m -80 {y0:.0f} l {W + 80} {y0:.0f} l {W + 80} {y1:.0f} l -80 {y1:.0f}"
            out.append(f"Dialogue: 0,{_t(0)},{_t(total)},Plain,,0,0,0,,"
                       f"{{\\an7\\pos(0,0)\\p1\\bord0\\shad0\\1c&H000000&\\1a{alpha}\\blur{_n(blur)}}}{box}{{\\p0}}")
        return out

    def header(self) -> str:
        s, f = self.s, self.f
        k = f.k
        face = self.fonts.face(s.font, s.weight)
        common = (f"{ass_full(s.color)},{ass_full(s.accent_stops[0])}")
        if s.box:
            # BorderStyle 4: one box (BackColour) behind the whole event, padded by the Shadow value.
            # BorderStyle 3 boxes every override run separately and the overlaps show as dark seams.
            line = f"{common},{ass_full(s.outline_color)},{ass_full(s.box_color)},0,0,0,0,100,100,0,0,4," \
                   f"0,{_n(s.box_padding * k)}"
        else:
            line = f"{common},{ass_full(s.outline_color)},{ass_full(s.shadow_color)},0,0,0,0,100,100,0,0,1," \
                   f"{_n(s.outline * k)},{_n(s.shadow * k)}"
        plain = f"{common},{ass_full(s.outline_color)},{ass_full(s.shadow_color)},0,0,0,0,100,100,0,0,1," \
                f"{_n(s.outline * k)},{_n(s.shadow * k)}"
        place = f"{f.align},{f.ml},{f.mr},{f.mv(f.bottom(0))},-1"  # Encoding -1: auto bidi direction
        return f"""[Script Info]
; written by kerfcut - style: {s.name}
ScriptType: v4.00+
PlayResX: {f.W}
PlayResY: {f.H}
WrapStyle: 0
ScaledBorderAndShadow: yes
YCbCr Matrix: TV.709

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Line,{face.family},{_n(s.size * k)},{line},{place}
Style: Plain,{face.family},{_n(s.size * k)},{plain},{place}

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def write_ass(groups: list[Group], style: Style, size: tuple[int, int], fonts: FontBook,
              total: float | None = None, extra: list[str] | None = None) -> str:
    w = _Writer(style, size, fonts)
    lines = [w.header().rstrip("\n")]
    lines += w.shade(total if total is not None else (groups[-1].end if groups else 0.0))
    for g in groups:
        lines += w.group(g)
    lines += extra or []
    return "\n".join(lines) + "\n"


def label_event(text: str, size: tuple[int, int], end: float = 60.0) -> str:
    """A small name tag in the top-left corner (style comparison sheets)."""
    k = min(size) / 1080
    return (f"Dialogue: 9,{_t(0)},{_t(end)},Plain,,0,0,0,,{{\\an7\\pos({_n(40 * k)},{_n(40 * k)})\\fnMontserrat"
            f"\\b700\\fs{_n(54 * k)}\\1c&HFFFFFF&\\3c&H000000&\\bord{_n(4 * k)}\\shad0\\alpha&H00&}}{_esc(text)}")
