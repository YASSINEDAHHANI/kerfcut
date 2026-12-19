r"""Write captions as .ass (Advanced SubStation Alpha) for FFmpeg/libass: bidi and Arabic shaping,
per-word timing, glow, gradient keywords, boxes and a readability shade - no browser.

Layouts:
  hero     words before the keyword / the keyword big / words after it, each line its own event so the
           keyword's pop never moves the other lines; a gradient is painted in horizontal clipped slices
  inline   one block; the keyword keeps its place and takes the accent colour
  karaoke  every word on screen; the one being spoken lights up
  spotlight  every word on screen; a rounded box glides to the one being spoken

Motion follows the reading direction of each caption: from the right in Arabic or Hebrew, from the left in
French or English. A word that moves or grows is its own event holding the whole line with the other words
invisible: in a centred line a growing word stays on its own centre, so nothing else moves. Sweeps and
boxes need real word positions, which ruler.py measures with libass (its own \kf sweep always runs left to
right, in Arabic too).

Right-to-left text: libass lays out every override block as its own bidi paragraph (VSFilter
compatibility), and with the styles' Encoding at -1 each paragraph takes the direction of its first
strong letter. Every word carries its own tags, so a word that runs the other way than its caption is
prefixed with a direction mark: RLM for a number or Latin name in an Arabic line, LRM for an Arabic word in
a French line. Without it the words of a mixed line come out scrambled. A caption runs the way most of its
words do (in a tie, the way the video does), so an Arabic line that opens with a French word stays Arabic.
"""

from __future__ import annotations

import re
import unicodedata
from collections import namedtuple

from ..fonts import Face, FontBook, has_case, script_of
from .group import Group
from .style import Style, ass_alpha, ass_bgr, ass_full, gradient_at, readable_on

_DIGIT = re.compile(r"\d")
BANDS = 7  # slices that paint a gradient keyword
HERO_STEP = 0.85  # the line above the keyword sits this far up the keyword's line box
AFTER_STEP = 0.80  # the keyword sits this far up the line box of the words after it
RLM, LRM = "\u200f", "\u200e"
PER_WORD = {"pop", "slide", "wipe", "bounce", "zoom", "rise", "blur", "flip", "glitch"}  # words move one by one
MEASURED = {"wipe", "bounce", "zoom", "fill"}  # needs word positions, or line breaks that hold while words grow
GHOSTS = ("#22D3EE", "#FF2D78")  # glitch colours
HALO = "\\1a&HFF&\\3a&H40&\\4a&HFF&"  # a glow layer: only its soft outline shows
HIDE = "\\alpha&HFF&\\fscx100\\fscy100"
Span = namedtuple("Span", "x0 x1")


def first_strong(text: str) -> str | None:
    """'R' or 'L': the direction of the first strong letter in text (None for digits/punctuation only)."""
    for ch in text:
        b = unicodedata.bidirectional(ch)
        if b in ("R", "AL"):
            return "R"
        if b == "L":
            return "L"
    return None


def direction(words, default: bool = False) -> bool:
    """True when these words read from right to left: the way most of them do, `default` in a tie."""
    sides = [first_strong(w.text) for w in words]
    r, l = sides.count("R"), sides.count("L")
    return r > l if r != l else default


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


def _hidden(targets: str) -> str:
    """The same alpha tags, fully transparent."""
    return re.sub(r"&H[0-9A-F]{2}&", "&HFF&", targets)


def _rounded(w: float, h: float, r: float) -> str:
    """A rounded rectangle as an ASS drawing."""
    w, h, r = round(w), round(h), round(min(r, w / 2, h / 2))
    c = round(r * 0.45)  # Bezier handles that approximate a quarter circle
    return (f"m {r} 0 l {w - r} 0 b {w - c} 0 {w} {c} {w} {r} l {w} {h - r} b {w} {h - c} {w - c} {h} {w - r} {h} "
            f"l {r} {h} b {c} {h} 0 {h - c} 0 {h - r} l 0 {r} b 0 {c} {c} 0 {r} 0")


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
        self.x = {1: self.ml, 3: self.W - self.mr}.get(self.align, self.ml + (self.W - self.ml - self.mr) / 2)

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
        return f"\\an{self.align}\\pos({_n(self.x)},{_n(y_bottom)})"

    def glide(self, dx: float, dy: float, y_bottom: float, ms: int) -> str:
        """Like pos(), arriving from (dx, dy) away."""
        x, y = self.x, y_bottom
        return f"\\an{self.align}\\move({_n(x + dx)},{_n(y + dy)},{_n(x)},{_n(y)},0,{ms})"


class _Writer:
    def __init__(self, style: Style, size: tuple[int, int], fonts: FontBook, rtl: bool = False):
        self.s = self.style = style
        self.f, self.fonts = Frame(style, size), fonts
        self.fad = "\\fad(120,90)" if style.animation == "fade" else ""
        self.blur = f"\\blur{_n(style.blur * self.f.k)}" if style.blur else ""
        self.main_rtl = rtl  # the video's main direction, for evenly mixed captions and bare numbers
        self.rtl = False  # this caption reads from right to left
        self.side = -1  # where this caption's words come from: 1 = the right, -1 = the left
        self.inks: dict = {}  # measured runs (ruler.py)
        self.wanted: dict = {}  # runs whose positions were asked for and are not known

    # ------------------------------------------------------------ pieces

    def word(self, text: str, alone: bool = False) -> str:
        """A word as it goes into an event; `alone` = the only word of its event (needs no mark)."""
        text = text.upper() if self.s.uppercase and has_case(text) else text
        if not alone:
            side = first_strong(text)
            if self.rtl and side != "R":
                text = RLM + text
            elif not self.rtl and side == "R":
                text = LRM + text
        return _esc(text)

    def tag(self, face: Face, size: float) -> tuple[str, float]:
        """Font tag for a visual size; returns the libass size, which is also the line box height."""
        px = size * self.f.k * face.em
        return f"\\fn{face.family}\\fs{_n(px)}\\b{0 if face.weight == 400 else face.weight}\\i0", px

    def face(self, role: str, text: str, look: dict) -> Face:
        """The word's own font if it was given one that has its letters, else the style's."""
        if look.get("font"):
            own = self.fonts.face(look["font"], 400 if role == "hero" else self.s.weight)
            if own.path is None or own.covers(text):
                return own
        return self.fonts.pick(role, text)

    def measured(self, run: list[tuple[str, str, float]]):
        """Positions of a line's words, or None without a ruler (the caller then does something simpler)."""
        key = tuple(run)
        if key not in self.inks:
            self.wanted[key] = None
        return self.inks.get(key)

    def event(self, layer: int, start: float, end: float, lead: str, text: str, style: str = "Line") -> str:
        return f"Dialogue: {layer},{_t(start)},{_t(end)},{style},,0,0,0,,{{{lead}}}{text}"

    def dialogue(self, layer: int, g: Group, y: float, text: str, style: str = "Line") -> str:
        """One event for the whole caption, pinned with its bottom edge at y."""
        return self.event(layer, g.start, g.end, self.f.pos(y) + self.fad + self.blur, text, style)

    def solo(self, run, i: int, tags: str, ink=None) -> str:
        """A whole line with only word i visible (its tags added): the word sits exactly where it belongs."""
        return self.join([f"{{{tag}{tags if j == i else HIDE}}}{text}" for j, (tag, text, _) in enumerate(run)], ink)

    @staticmethod
    def join(parts: list[str], ink) -> str:
        """Words into a line; measured line breaks become fixed ones, so a growing word can't re-wrap it."""
        out = ("{\\q2}" if ink else "") + parts[0]  # q2: no automatic wrapping
        for j in range(1, len(parts)):
            out += ("\\N" if ink and ink[j].row != ink[j - 1].row else " ") + parts[j]
        return out

    # ------------------------------------------------------------ motion

    def entrance(self, kind: str, y: float, px: float, targets: str, ink=None, blur: float | None = None,
                 clip: tuple[float, float] | None = None, spill: float = 0.0, near: bool = False) -> tuple[str, str]:
        """How a word (or a whole line) arrives, in an event that starts at that moment.

        Returns the event's placement tags and the word's own tags. `targets` are its final alphas, `px` its
        size, `ink` its measured place, `clip` a (top, bottom) band it is limited to, `spill` how far its
        glow or outline reaches, `near` = a word is already standing on the side it comes from."""
        f, k = self.f, self.f.k
        b = self.style.blur * k if blur is None else blur
        hidden = _hidden(targets)
        soft = f"{hidden}\\t(0,110,{targets})"
        band = f"\\clip(0,{clip[0]:.0f},{f.W},{clip[1]:.0f})" if clip else ""
        if kind == "wipe" and ink is not None:
            x0, x1 = ink.x0 - spill - 8 * k, ink.x1 + spill + 8 * k
            return f.pos(y) + self.sweep(x0, x1, 260, *(clip or (0, f.H))), targets
        if kind in ("slide", "wipe"):
            return f.glide(self.side * px * (0.28 if near else 0.9), 0, y, 150 if near else 200) + band, soft
        if kind == "rise":
            return f.glide(0, 0.5 * px, y, 200) + band, soft
        if kind == "pop":
            fx = f"{hidden}\\fscx70\\fscy70\\t(0,240,{targets}\\fscx100\\fscy100)"
        elif kind == "bounce":
            fx = (f"{hidden}\\fscx40\\fscy40\\t(0,110,{targets}\\fscx116\\fscy116)"
                  f"\\t(110,200,\\fscx95\\fscy95)\\t(200,280,\\fscx100\\fscy100)")
        elif kind == "zoom":
            fx = (f"{hidden}\\fscx175\\fscy175\\blur{_n(b + 7 * k)}\\t(0,90,{targets})"
                  f"\\t(0,170,0.6,\\fscx100\\fscy100\\blur{_n(b)})")
        elif kind == "blur":
            fx = f"{hidden}\\blur{_n(b + 16 * k)}\\t(0,300,0.7,{targets}\\blur{_n(b)})"
        elif kind == "flip":
            fx = f"{hidden}\\frx90\\t(0,50,{targets})\\t(0,190,0.7,\\frx-16)\\t(190,280,\\frx0)"
        else:
            fx = soft if kind == "reveal" else targets
        return f.pos(y) + band, fx

    def sweep(self, x0: float, x1: float, ms: int, top: float, bottom: float) -> str:
        """Uncover x0..x1 in the reading direction."""
        edge = x1 if self.side > 0 else x0
        return (f"\\clip({edge:.0f},{top:.0f},{edge + 1:.0f},{bottom:.0f})"
                f"\\t(0,{ms},\\clip({x0:.0f},{top:.0f},{x1:.0f},{bottom:.0f}))")

    def ghosts(self, layer: int, start: float, y: float, render) -> list[str]:
        """The two colour copies of a glitch, snapping into the word. `render(tags)` draws it with them."""
        out = []
        for n, col in enumerate(GHOSTS):
            off = (1 if n else -1) * self.side * 13 * self.f.k
            tags = f"\\1c{ass_bgr(col)}\\bord0\\shad0\\blur0\\1a&H30&\\3a&HFF&\\4a&HFF&\\t(120,230,\\1a&HFF&)"
            out.append(self.event(layer, start, start + 0.23, self.f.glide(off, -off / 3, y, 230), render(tags),
                                  "Plain"))
        return out

    # ------------------------------------------------------------ lines of words

    def line(self, words, g: Group, y_of, hl: set[int] | None = None, offset: int = 0,
             glow: bool = False) -> list[str]:
        """Events for a run of words in the line font. `y_of(height)` gives its bottom edge; indexes in `hl`
        take the accent colour, words styled by hand their own."""
        s = self.s
        if not words:
            return []
        # a box (BorderStyle 4) takes its colour from the style and stays up while the words appear in it
        outline = "" if s.box else f"\\3a{ass_alpha(s.outline_color)}\\4a{ass_alpha(s.shadow_color)}"
        run, colors, targets = [], [], []
        for i, w in enumerate(words, offset):
            look = g.looks.get(i, {})
            tag, px = self.tag(self.face("line", w.text, look), s.size)
            col = look.get("color") or (s.accent_stops[0] if hl and i in hl else s.color)
            run.append((tag, self.word(w.text), px))
            colors.append(f"\\1c{ass_bgr(col)}")
            targets.append(f"\\1a{ass_alpha(col)}{outline}")
        y = y_of(max(px for _, _, px in run))
        gs = s.glow_size * self.f.k
        halos = {}
        for n in range(len(words)):
            if glow and hl and n + offset in hl:
                own = g.looks.get(n + offset, {}).get("color")
                rgb = own if own and not s.glow_color else s.glow_rgb
                halos[n] = f"\\bord{_n(gs * 0.65)}\\shad0\\blur{_n(gs)}\\3c{ass_bgr(rgb)}"

        if s.animation not in PER_WORD:  # the whole line in one event
            def when(n, fx):
                if s.animation != "reveal":
                    return fx
                t0 = _ms(words[n].start - g.start)
                return f"{_hidden(fx)}\\t({t0},{t0 + 120},{fx})"
            ev = [self.dialogue(0, g, y, self.solo(run, n, halo + when(n, HALO)), "Plain") for n, halo in halos.items()]
            parts = [f"{{{tag}{colors[n]}{when(n, targets[n])}}}{text}" for n, (tag, text, _) in enumerate(run)]
            return ev + [self.dialogue(2, g, y, " ".join(parts))]

        kind = "slide" if s.animation == "pop" else s.animation  # pop: the line glides in, the keyword pops
        ink = self.measured(run) if kind in MEASURED else None
        ev = []
        if s.box:
            text = self.join([f"{{{tag}\\1a&HFF&}}{t}" for tag, t, _ in run], ink)
            ev.append(self.event(0, g.start, g.end, self.f.pos(y) + "\\fad(90,0)", text))
        flat = "\\bord0\\shad0" if s.box else ""
        for n, w in enumerate(words):
            t0, spot, px = max(g.start, w.start), ink[n] if ink else None, run[n][2]
            if n in halos:
                place, fx = self.entrance(kind, y, px, HALO, spot, blur=gs, spill=3 * gs, near=n > 0)
                ev.append(self.event(0, t0, g.end, place, self.solo(run, n, halos[n] + fx, ink), "Plain"))
            if kind == "glitch":
                ev += self.ghosts(1, t0, y, lambda tags, n=n: self.solo(run, n, tags, ink))
            place, fx = self.entrance(kind, y, px, targets[n], spot, near=n > 0)
            ev.append(self.event(2, t0, g.end, place + self.blur, self.solo(run, n, flat + colors[n] + fx, ink),
                                 "Plain" if s.box else "Line"))
        return ev

    # ------------------------------------------------------------ layouts

    def group(self, g: Group, n: int = 0) -> list[str]:
        self.s = self.style.variant(n)
        self.fonts.specs = self.s.font_specs()
        self.rtl = direction(g.words, self.main_rtl)
        self.side = 1 if self.rtl else -1
        if self.s.layout == "hero" and g.highlight:
            return self.hero(g)
        if self.s.layout in ("karaoke", "spotlight"):
            return self.karaoke(g)
        hl = set(g.highlight) if self.s.layout != "hero" else set()
        return self.line(g.words, g, self.f.bottom, hl, glow=self.s.glow)

    def hero(self, g: Group) -> list[str]:
        s, f = self.s, self.f
        h = g.highlight[0]
        before, kw, after = g.words[:h], g.words[h], g.words[h + 1:]
        look = g.looks.get(h, {})
        is_num = bool(_DIGIT.search(kw.text))
        size = s.number_size if is_num else (
            s.highlight_size_arabic if script_of(kw.text) == "arabic" else s.highlight_size)
        tag, hpx = self.tag(self.face("number" if is_num else "hero", kw.text, look), size)

        def height(words, offset):
            return max((self.tag(self.face("line", w.text, g.looks.get(i, {})), s.size)[1]
                        for i, w in enumerate(words, offset)), default=0.0)

        bpx, apx = height(before, 0), height(after, h + 1)
        y_after = f.bottom(bpx * HERO_STEP + hpx * HERO_STEP + apx)
        y_kw = y_after - apx * AFTER_STEP if after else y_after
        y_before = y_kw - hpx * HERO_STEP
        ev = self.line(before, g, lambda _: y_before) + self.line(after, g, lambda _: y_after, offset=h + 1)

        word = self.word(kw.text, alone=True)
        kind = s.animation if s.animation in PER_WORD or s.animation == "reveal" else "none"
        start = g.start if kind == "none" else max(g.start, kw.start)
        ink = self.measured([(tag, word, hpx)]) if kind == "wipe" else None
        stops = [look["color"]] if look.get("color") else s.accent_stops
        gradient = len(stops) > 1

        def layer(n: int, tags: str, targets: str, blur: float, clip=None, spill: float = 0.0) -> None:
            place, fx = self.entrance(kind, y_kw, hpx, targets, ink[0] if ink else None, blur, clip, spill)
            ev.append(self.event(n, start, g.end, place + self.fad,
                                 f"{{{tag}{tags}\\blur{_n(blur)}{fx}}}{word}", "Plain"))

        if s.glow:
            gs = s.glow_size * f.k
            rgb = look["color"] if look.get("color") and not s.glow_color else s.glow_rgb
            layer(0, f"\\bord{_n(gs * 0.65)}\\3c{ass_bgr(rgb)}\\shad0", HALO, gs, spill=3 * gs)
        if kind == "glitch":
            ev += self.ghosts(1, start, y_kw, lambda tags: f"{{{tag}{tags}}}{word}")
        bord = s.outline * f.k * (0.6 if s.glow else 1.0)
        fill_a = "&HFF&" if gradient else ass_alpha(stops[0])
        layer(1, f"\\1c{ass_bgr(stops[0])}\\bord{_n(bord)}\\3c{ass_bgr(s.outline_color)}"
                 f"\\shad{_n(s.shadow * f.k * 0.7)}\\4c{ass_bgr(s.shadow_color)}",
              f"\\1a{fill_a}\\3a{ass_alpha(s.outline_color)}\\4a{ass_alpha(s.shadow_color)}", 0.6 if bord else 0)
        if gradient:
            # letters occupy roughly 26%-80% of the line box (above the descender space)
            z0, z1 = y_kw - 0.80 * hpx, y_kw - 0.26 * hpx
            for i in range(BANDS):
                a = z0 + (z1 - z0) * i / BANDS if i else y_kw - hpx - 60
                b = z0 + (z1 - z0) * (i + 1) / BANDS if i < BANDS - 1 else y_kw + 60
                col = gradient_at(stops, (i + 0.5) / BANDS)
                layer(2, f"\\1c{ass_bgr(col)}\\bord0\\shad0", f"\\1a{ass_alpha(col)}\\3a&HFF&\\4a&HFF&", 0,
                      clip=(a, b + 1))
        return ev

    def karaoke(self, g: Group) -> list[str]:
        """Every word on screen; the one being spoken lights up. How depends on the animation: a heavier
        outline (pop), a jump (bounce, zoom, glitch), a colour sweep (fill), a box behind it (spotlight
        layout). Any other motion brings the whole caption in, from the side it is read from."""
        s, f, kind = self.s, self.f, self.s.animation
        spotlight = s.layout == "spotlight"
        hl = set(g.highlight)
        outline = 0 if s.box else s.outline * f.k
        rest = f"\\bord{_n(outline)}"
        run, stays, acc, base = [], [], [], []
        for i, w in enumerate(g.words):
            own = g.looks.get(i, {})
            is_num = i in hl and bool(_DIGIT.search(w.text))
            tag, px = self.tag(self.face("number" if is_num else "line", w.text, own),
                               s.number_size if is_num else s.size)
            run.append((tag, self.word(w.text), px))
            acc.append(own.get("color") or s.accent_stops[0])
            stays.append(not spotlight and (i in hl or bool(own.get("color"))))  # always in its colour
            base.append(f"\\1c{ass_bgr(acc[-1] if i in hl or own.get('color') else s.color)}")
        lit = [f"\\1c{ass_bgr(c)}" for c in acc]
        top = max(px for _, _, px in run)
        y = f.bottom(top)
        times = []
        for w in g.words:
            a = _ms(w.start - g.start)
            times.append((a, max(a + 80, _ms(w.end - g.start))))
        ink = self.measured(run) if spotlight or kind in MEASURED else None
        shown = f"\\1a{ass_alpha(s.color)}"
        if not s.box:
            shown += f"\\3a{ass_alpha(s.outline_color)}\\4a{ass_alpha(s.shadow_color)}"
        flat = "\\shad0" if s.box else ""

        if kind == "fill" and ink and not spotlight:
            ev = [self.dialogue(1, g, y, self.join([f"{{{t}{b}{rest}}}{x}" for (t, x, _), b in zip(run, base)], ink))]
            for i, (a, b) in enumerate(times):
                if not stays[i]:
                    sweep = self.sweep(ink[i].x0 - outline, ink[i].x1 + outline, b - a, 0, f.H)
                    ev.append(self.event(2, g.start + a / 1000, g.end, f.pos(y) + self.blur + sweep,
                                         self.solo(run, i, rest + flat + lit[i] + shown, ink), "Plain"))
            return ev

        if kind in ("bounce", "zoom", "glitch") and not spotlight:  # the spoken word jumps: an event per word
            ev = []
            if s.box:
                ev.append(self.dialogue(0, g, y, self.join([f"{{{t}\\1a&HFF&}}{x}" for t, x, _ in run], ink)))
            peak = {"bounce": 118, "zoom": 130, "glitch": 100}[kind]
            for i, (a, b) in enumerate(times):
                land = a + 90 if kind == "bounce" else b
                jump = (f"\\t({a},{a + 90},{lit[i]}\\fscx{peak}\\fscy{peak})"
                        f"\\t({land},{land + 110},\\fscx100\\fscy100)\\t({b},{b + 90},{base[i]})")
                ev.append(self.event(1, g.start, g.end, f.pos(y) + self.blur,
                                     self.solo(run, i, base[i] + rest + flat + shown + jump, ink), "Plain"))
                if kind == "glitch":
                    ev += self.ghosts(2, g.start + a / 1000, y, lambda tags, i=i: self.solo(run, i, tags, ink))
            return ev

        boxes = self.spot(g, y, ink, times, acc) if spotlight and ink else []
        thick = f"\\bord{_n(outline + 3 * f.k)}" if kind == "pop" and not spotlight else rest
        parts = []
        for i, ((t, x, _), (a, b)) in enumerate(zip(run, times)):
            if stays[i]:
                parts.append(f"{{{t}{lit[i]}{rest}}}{x}")
                continue
            hot, back = lit[i] + thick, base[i] + rest
            if boxes:  # readable on the box, without outline; the box stays until the next word
                b = times[i + 1][0] if i + 1 < len(times) else _ms(g.end - g.start) + 100
                hot = f"\\1c{ass_bgr(readable_on(acc[i]))}\\bord0\\shad0"
                back += f"\\shad{_n(0 if s.box else s.shadow * f.k)}"
            parts.append(f"{{{t}{back}\\t({a},{a + 60},{hot})\\t({b},{b + 80},{back})}}{x}")
        if spotlight or kind not in ("slide", "wipe", "rise", "blur", "flip"):
            return boxes + [self.dialogue(1, g, y, self.join(parts, ink))]
        whole = Span(min(i.x0 for i in ink), max(i.x1 for i in ink)) if ink else None
        place, fx = self.entrance(kind, y, top, shown, whole, spill=outline)
        # the arrival tags open the event; nothing in the words touches them, so they hold for the whole line
        return [self.event(1, g.start, g.end, place + self.blur, f"{{{fx}}}" + self.join(parts, ink))]

    def spot(self, g: Group, y: float, ink, times, colors: list[str]) -> list[str]:
        """The spotlight: one rounded rectangle per spoken word, gliding over from the word before it."""
        pad = self.s.box_padding * self.f.k
        rows: dict[int, tuple[float, float]] = {}
        for w in ink:  # the same height for every word of a row
            lo, hi = rows.get(w.row, (w.y0, w.y1))
            rows[w.row] = (min(lo, w.y0), max(hi, w.y1))
        out = []
        for i, w in enumerate(ink):
            lo, hi = rows[w.row]
            wide, high = w.x1 - w.x0 + 2 * pad, hi - lo + 1.4 * pad
            cx, cy = (w.x0 + w.x1) / 2, y - (lo + hi) / 2
            t0 = g.start if i == 0 else g.start + times[i][0] / 1000
            t1 = g.start + times[i + 1][0] / 1000 if i + 1 < len(ink) else g.end
            place, grow = f"\\an5\\pos({_n(cx)},{_n(cy)})", "\\fscx80\\fscy80\\t(0,110,\\fscx100\\fscy100)"
            if i and ink[i - 1].row == w.row:
                p = ink[i - 1]
                place = f"\\an5\\move({_n((p.x0 + p.x1) / 2)},{_n(cy)},{_n(cx)},{_n(cy)},0,100)"
                grow = f"\\fscx{(p.x1 - p.x0 + 2 * pad) / wide * 100:.0f}\\t(0,100,\\fscx100)"
            if t1 > t0:
                out.append(self.event(0, t0, t1, place, f"{{\\p1\\bord0\\shad0\\blur0\\1c{ass_bgr(colors[i])}"
                                      f"\\1a{ass_alpha(colors[i])}{grow}}}{_rounded(wide, high, 0.24 * high)}{{\\p0}}",
                                      "Plain"))
        return out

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
        s, f = self.style.variant(0), self.f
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
              total: float | None = None, extra: list[str] | None = None, ruler=None) -> str:
    """`ruler`: ruler.measure with its fonts folder filled in. Without it, sweeps become slides and the
    spotlight a colour change."""
    words = [w for g in groups for w in g.words]
    w = _Writer(style, size, fonts, rtl=direction(words, first_strong(" ".join(x.text for x in words)) == "R"))
    if ruler:  # a first pass collects the lines to measure
        for n, g in enumerate(groups):
            w.group(g, n)
        if w.wanted:
            w.inks = ruler(w.header(), w.f.pos, w.f.W, list(w.wanted))
    lines = [w.header().rstrip("\n")]
    lines += w.shade(total if total is not None else (groups[-1].end if groups else 0.0))
    for n, g in enumerate(groups):
        lines += w.group(g, n)
    lines += extra or []
    return "\n".join(lines) + "\n"


def label_event(text: str, size: tuple[int, int], end: float = 60.0) -> str:
    """A small name tag in the top-left corner (style comparison sheets)."""
    k = min(size) / 1080
    return (f"Dialogue: 9,{_t(0)},{_t(end)},Plain,,0,0,0,,{{\\an7\\pos({_n(40 * k)},{_n(40 * k)})\\fnMontserrat"
            f"\\b700\\fs{_n(54 * k)}\\1c&HFFFFFF&\\3c&H000000&\\bord{_n(4 * k)}\\shad0\\alpha&H00&}}{_esc(text)}")
