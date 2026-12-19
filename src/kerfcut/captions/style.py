"""Caption looks: built-in presets, your own named styles, and every option one by one.

Resolution order (later wins): preset -> [styles.NAME] in kerf.toml (with `base = "preset"`) ->
[captions] keys in kerf.toml -> command-line flags. Sizes are in px for a 1080 px wide (or tall) frame
and scale with the video; fonts are any Google Fonts family or a .ttf/.otf path.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, fields, replace

# ---------------------------------------------------------------- colours

NAMED_COLORS = {
    "white": "#FFFFFF", "black": "#000000", "red": "#FF3B30", "green": "#34C759", "lime": "#C6F432",
    "yellow": "#FFD60A", "gold": "#FFC300", "orange": "#FF9500", "pink": "#FF2D78", "magenta": "#FF00FF",
    "purple": "#AF52DE", "violet": "#8B5CF6", "blue": "#0A84FF", "sky": "#7DD3FC", "cyan": "#22D3EE",
    "teal": "#14B8A6", "gray": "#8E8E93", "grey": "#8E8E93", "transparent": "#00000000",
}
_HEX = re.compile(r"^#?([0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")
_RGB = re.compile(r"^rgba?\(\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)\s*(?:,\s*([\d.]+%?)\s*)?\)$", re.I)


def parse_color(value: str) -> tuple[int, int, int, int]:
    """'#fff', '#ffcc00', '#ffcc0080' (last pair = opacity), 'rgb(255,204,0)', 'rgba(0,0,0,0.5)', 'yellow'
    -> (r, g, b, opacity 0-255)."""
    s = str(value).strip()
    s = NAMED_COLORS.get(s.lower(), s)
    m = _HEX.match(s)
    if m:
        h = m.group(1)
        if len(h) in (3, 4):
            h = "".join(c * 2 for c in h)
        r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
        return r, g, b, int(h[6:8], 16) if len(h) == 8 else 255
    m = _RGB.match(s)
    if m:
        r, g, b = (min(255, int(float(x))) for x in m.groups()[:3])
        a = m.group(4)
        if a is None:
            op = 255
        elif a.endswith("%"):
            op = round(float(a[:-1]) * 255 / 100)
        else:
            op = round(float(a) * 255) if float(a) <= 1 else int(float(a))
        return r, g, b, max(0, min(255, op))
    raise ValueError(f"not a colour: '{value}' (use #rrggbb, #rrggbbaa, rgb(...), rgba(...) or a name: "
                     f"{', '.join(sorted(NAMED_COLORS))})")


def parse_colors(value: str) -> list[str]:
    """'#7dd3fc,#0ea5e9,#0284c7' -> three colours (a top-to-bottom gradient); one colour -> [it]."""
    parts = re.findall(r"rgba?\([^)]*\)|[^,\s][^,]*", str(value))
    out = [p.strip() for p in parts if p.strip()]
    if not 1 <= len(out) <= 4:
        raise ValueError(f"accent takes 1 to 4 colours, got '{value}'")
    for c in out:
        parse_color(c)
    return out


def ass_bgr(value: str) -> str:
    r, g, b, _ = parse_color(value)
    return f"&H{b:02X}{g:02X}{r:02X}&"


def ass_alpha(value: str) -> str:
    """ASS alpha is transparency: 00 = solid, FF = invisible."""
    return f"&H{255 - parse_color(value)[3]:02X}&"


def ass_full(value: str) -> str:
    r, g, b, a = parse_color(value)
    return f"&H{255 - a:02X}{b:02X}{g:02X}{r:02X}"


def mix(a: str, b: str, t: float) -> str:
    ca, cb = parse_color(a), parse_color(b)
    r, g, bl, op = (round(x + (y - x) * t) for x, y in zip(ca, cb))
    return f"#{r:02X}{g:02X}{bl:02X}{op:02X}"


def gradient_at(stops: list[str], t: float) -> str:
    if len(stops) == 1:
        return stops[0]
    t = min(1.0, max(0.0, t)) * (len(stops) - 1)
    i = min(int(t), len(stops) - 2)
    return mix(stops[i], stops[i + 1], t - i)


def readable_on(value: str) -> str:
    """Black or white, whichever reads better on this colour."""
    r, g, b, _ = parse_color(value)
    return "#111111" if 0.299 * r + 0.587 * g + 0.114 * b > 140 else "#FFFFFF"


def alternatives(value) -> list[str]:
    """'yellow | #ff3366 | sky' -> the values that captions take in turn."""
    return [p.strip() for p in str(value).split("|") if p.strip()] or [""]


# ---------------------------------------------------------------- the style itself

# options that accept several values separated by '|': caption 1 takes the first, caption 2 the second...
ROTATING = ("font", "highlight_font", "number_font", "font_arabic", "highlight_font_arabic", "color", "accent",
            "glow_color")

@dataclass
class Style:
    name: str = "glow"
    layout: str = "hero"
    font: str = "Montserrat"
    weight: int = 700
    size: float = 74
    color: str = "#FFFFFF"
    uppercase: bool = False
    highlight: str = "auto"
    highlight_font: str = "Allura"
    highlight_weight: int = 400
    highlight_size: float = 190
    highlight_size_arabic: float = 150
    accent: str = "#C6F432"
    number_font: str = ""
    number_weight: int = 800
    number_size: float = 150
    outline: float = 2.5
    outline_color: str = "#0000009B"
    shadow: float = 3
    shadow_color: str = "#00000073"
    blur: float = 0
    glow: bool = True
    glow_color: str = ""
    glow_size: float = 14
    box: bool = False
    box_color: str = "#000000B3"
    box_padding: float = 14
    shade: float = 0.0
    position: str | float = "lower"
    align: str = "center"
    safe_area: str = "tiktok"
    animation: str = "pop"
    max_words: int = 4
    max_chars: int = 24
    break_pause: float = 0.35
    font_arabic: str = "Cairo"
    highlight_font_arabic: str = "Aref Ruqaa:700"

    def variant(self, n: int) -> Style:
        """The style for the n-th caption: each rotating option takes its n-th value."""
        turn = {k: alternatives(getattr(self, k)) for k in ROTATING if "|" in str(getattr(self, k))}
        return replace(self, **{k: v[n % len(v)] for k, v in turn.items()}) if turn else self

    @property
    def accent_stops(self) -> list[str]:
        return parse_colors(alternatives(self.accent)[0])

    @property
    def glow_rgb(self) -> str:
        stops = self.accent_stops
        return self.glow_color or stops[len(stops) // 2]

    def font_specs(self) -> dict[str, tuple[str, int]]:
        """role -> (font, weight) for the FontBook; *_arabic are used when a word is Arabic and the role's
        font has no Arabic letters."""
        s = self.variant(0)
        return {
            "line": (s.font, s.weight), "line_arabic": (s.font_arabic, s.weight),
            "hero": (s.highlight_font, s.highlight_weight),
            "hero_arabic": (s.highlight_font_arabic, 700),
            "number": (s.number_font or s.font, s.number_weight),
            "number_arabic": (s.font_arabic, s.number_weight),
        }


OPTIONS: dict[str, str] = {
    "layout": "hero (line + big keyword below) | inline (one block, keyword coloured) | karaoke (spoken word lights up) | "
              "spotlight (a rounded box glides to the spoken word)",
    "font": "caption font: any Google Fonts family or a .ttf/.otf path; 'Poppins:800' sets the weight too; "
            "'Anton | Lobster' rotates fonts from caption to caption",
    "weight": "font weight, 100-900",
    "size": "text size in px (1080 px frame)",
    "color": "text colour; 'white | yellow' rotates from caption to caption",
    "uppercase": "true/false",
    "highlight": "which word is the keyword: auto (numbers, else the last strong word) | last | numbers | none",
    "highlight_font": "keyword font (hero layout)",
    "highlight_weight": "keyword font weight",
    "highlight_size": "keyword size in px",
    "highlight_size_arabic": "keyword size when the keyword is Arabic",
    "accent": "keyword colour, or 2-4 colours for a top-to-bottom gradient: '#7dd3fc,#0ea5e9,#0284c7'; "
              "'yellow | #ff3366 | sky' rotates colours from caption to caption",
    "number_font": "font for numbers and prices (default: font)",
    "number_weight": "weight for numbers",
    "number_size": "size for numbers in px",
    "outline": "outline width in px (0 = none)",
    "outline_color": "outline colour (#rrggbbaa: last pair = opacity)",
    "shadow": "shadow distance in px (0 = none)",
    "shadow_color": "shadow colour",
    "blur": "softens outline and shadow edges, px",
    "glow": "glow around the keyword: true/false",
    "glow_color": "glow colour (default: accent)",
    "glow_size": "glow radius in px",
    "box": "background box behind the text: true/false",
    "box_color": "box colour, e.g. '#000000b3' (70% black)",
    "box_padding": "space between text and box edge, px",
    "shade": "dark gradient behind the captions for readability, 0 (off) to 1",
    "position": "top | middle | lower | bottom, or 0-1 (where the bottom of the captions sits)",
    "align": "center | left | right",
    "safe_area": "tiktok (clears the right-hand buttons on vertical video) | none",
    "animation": "how words arrive as they are spoken; movement follows the reading direction (Arabic and Hebrew "
                 "from the right, French and English from the left): pop (words glide in, the keyword pops) | "
                 "slide | wipe (uncovered by a sweep) | bounce | zoom (slams in) | rise (from below) | blur (comes "
                 "into focus) | flip | glitch (colour split) | fill (colour sweeps through each word, sing-along "
                 "style) | reveal (quiet fade per word) | fade (whole caption) | none",
    "max_words": "words per caption",
    "max_chars": "characters per caption",
    "break_pause": "a pause this long (s) starts a new caption",
    "font_arabic": "font for Arabic words when the main font has no Arabic",
    "highlight_font_arabic": "keyword font for Arabic keywords",
}
_INT = {"weight", "highlight_weight", "number_weight", "max_words", "max_chars"}
_FLOAT = {"size", "highlight_size", "highlight_size_arabic", "number_size", "outline", "shadow", "blur",
          "glow_size", "box_padding", "shade", "break_pause"}
_BOOL = {"uppercase", "glow", "box"}
_COLOR = {"color", "outline_color", "shadow_color", "box_color"}
_CHOICES = {
    "layout": ("hero", "inline", "karaoke", "spotlight"), "highlight": ("auto", "last", "numbers", "none"),
    "align": ("center", "left", "right"), "safe_area": ("tiktok", "none"),
    "animation": ("pop", "slide", "wipe", "bounce", "zoom", "rise", "blur", "flip", "glitch", "fill", "reveal",
                  "fade", "none"),
}
POSITIONS = ("top", "middle", "lower", "bottom")
NON_STYLE_KEYS = {"style", "width", "height", "fonts_dir"}  # other [captions] keys


def option_specs() -> list[tuple[str, str, tuple[str, ...] | None, str]]:
    """(key, kind, choices, help) for every option - the command line offers each one as --key-name."""
    return [(k, "int" if k in _INT else "float" if k in _FLOAT else "bool" if k in _BOOL else "str",
             _CHOICES.get(k), text) for k, text in OPTIONS.items()]

PRESETS: dict[str, tuple[str, dict]] = {
    "glow": ("small white line, the key word big below it in a glowing script font", {}),
    "elegant": ("soft white line, a gradient script keyword and a dark readability shade", {
        "weight": 600, "size": 58, "outline": 3, "outline_color": "#00000070", "blur": 4, "shadow": 2,
        "shadow_color": "#00000060", "highlight_size": 170, "highlight_size_arabic": 135,
        "accent": "#7DD3FC,#0EA5E9,#0284C7", "glow": False, "number_weight": 700, "number_size": 130,
        "shade": 0.6, "max_words": 5, "max_chars": 28}),
    "punchy": ("bold uppercase, the spoken word lights up, numbers big", {
        "layout": "karaoke", "weight": 800, "size": 80, "uppercase": True, "highlight": "numbers",
        "accent": "#FFD60A", "number_size": 112, "outline": 6, "outline_color": "#000000", "shadow": 3,
        "shadow_color": "#000000B3", "glow": False, "max_words": 3, "max_chars": 18}),
    "karaoke": ("all words on screen, the spoken one turns the accent colour", {
        "layout": "karaoke", "size": 66, "highlight": "none", "outline": 4, "outline_color": "#000000",
        "shadow": 2, "shadow_color": "#00000096", "glow": False}),
    "box": ("white text on a dark box, keyword in the accent colour", {
        "layout": "inline", "font": "Poppins", "size": 60, "box": True, "outline": 0, "shadow": 0,
        "accent": "#FFD60A", "glow": False, "animation": "fade"}),
    "clean": ("plain bold subtitles with an outline", {
        "layout": "inline", "size": 64, "highlight": "none", "outline": 4, "outline_color": "#000000",
        "shadow": 2, "shadow_color": "#00000096", "glow": False, "animation": "none", "max_words": 5,
        "max_chars": 30}),
    "minimal": ("small, soft-shadowed lines low in the frame, for documentary or 16:9", {
        "layout": "inline", "font": "Inter", "weight": 500, "size": 50, "highlight": "none", "outline": 2,
        "outline_color": "#00000080", "shadow": 2, "shadow_color": "#000000A0", "blur": 3, "glow": False,
        "animation": "fade",
        "max_words": 7, "max_chars": 42, "position": "bottom", "safe_area": "none"}),
    "spotlight": ("bold uppercase, a rounded colour box glides to the spoken word", {
        "layout": "spotlight", "weight": 800, "size": 72, "uppercase": True, "highlight": "none",
        "accent": "#7C3AED", "box_padding": 10, "outline": 5, "outline_color": "#000000", "shadow": 2, "shadow_color": "#000000B3",
        "glow": False, "max_words": 4, "max_chars": 20}),
    "fill": ("sing-along: the colour sweeps through each word as it is said", {
        "layout": "karaoke", "weight": 800, "size": 72, "highlight": "none", "accent": "#22D3EE", "outline": 5,
        "outline_color": "#000000", "shadow": 2, "shadow_color": "#000000B3", "glow": False, "animation": "fill"}),
    "bouncy": ("every word springs in, the keyword changes colour from caption to caption", {
        "layout": "inline", "weight": 800, "size": 80, "uppercase": True, "outline": 6, "outline_color": "#000000",
        "shadow": 3, "shadow_color": "#000000B3", "glow": False, "animation": "bounce", "max_words": 3,
        "max_chars": 18, "accent": "#FFD60A | #FF2D78 | #22D3EE | #34C759"}),
    "mix": ("keyword font and colour change from caption to caption", {
        "size": 64, "animation": "zoom", "glow": False, "outline": 4, "outline_color": "#000000A0",
        "highlight_font": "Anton | Lobster | Permanent Marker | Playfair Display:800",
        "highlight_font_arabic": "Lalezar:400 | Aref Ruqaa:700 | Rakkas:400 | Cairo:800", "highlight_size": 135,
        "highlight_size_arabic": 140, "accent": "#FFD60A | #FF5A5F | #7DD3FC,#0EA5E9 | #C6F432"}),
    "dreamy": ("soft white words that drift into focus", {
        "layout": "inline", "font": "Poppins", "weight": 600, "size": 62, "outline": 2, "outline_color": "#00000060",
        "shadow": 2, "shadow_color": "#00000080", "blur": 2, "accent": "#FDE68A", "glow": True, "glow_size": 12,
        "animation": "blur", "max_words": 5, "max_chars": 28}),
}


def _coerce(key: str, value):
    if key not in OPTIONS:
        hint = " (use `position` instead)" if key == "bottom_margin" else ""
        raise ValueError(f"unknown caption option '{key}'{hint}. See `kerf styles` for the list.")
    if key in _INT:
        return int(value)
    if key in _FLOAT:
        return float(value)
    if key in _BOOL:
        if isinstance(value, bool):
            return value
        v = str(value).strip().lower()
        if v in ("1", "true", "yes", "on"):
            return True
        if v in ("0", "false", "no", "off"):
            return False
        raise ValueError(f"{key}: expected true or false, got '{value}'")
    if key == "accent":
        for v in alternatives(value):
            parse_colors(v)
        return str(value)
    if key in _COLOR or key == "glow_color":
        if key == "glow_color" and not value:
            return ""
        for v in alternatives(value) if key in ROTATING else [str(value)]:
            parse_color(v)
        return str(value)
    if key in _CHOICES:
        v = str(value).strip().lower()
        if v not in _CHOICES[key]:
            raise ValueError(f"{key}: '{value}' is not one of {', '.join(_CHOICES[key])}")
        return v
    if key == "position":
        v = str(value).strip().lower()
        if v in POSITIONS:
            return v
        try:
            f = float(v)
        except ValueError:
            raise ValueError(f"position: use {', '.join(POSITIONS)} or a number from 0 to 1") from None
        if not 0.05 <= f <= 1.0:
            raise ValueError("position: a number from 0.05 (top) to 1 (bottom edge)")
        return f
    return str(value)


def _values(name: str, user: dict, depth: int = 0) -> dict:
    if depth > 8:
        raise ValueError("[styles]: 'base' chain is too deep (does a style use itself as base?)")
    if name in user:
        own = dict(user[name])
        base = own.pop("base", None) or (name if name in PRESETS else "glow")
        if base == name and name not in PRESETS:
            raise ValueError(f"[styles.{name}]: a style can't be its own base")
        vals = dict(PRESETS[name][1]) if base == name else _values(base, user, depth + 1)
        vals.update(own)
        return vals
    if name in PRESETS:
        return dict(PRESETS[name][1])
    raise ValueError(f"unknown caption style '{name}'. Built in: {', '.join(PRESETS)}"
                     + (f"; yours: {', '.join(sorted(user))}" if user else "") + ". See `kerf styles`.")


def resolve(cfg: dict) -> Style:
    """The caption style for this run: preset <- [styles.X] <- [captions] keys <- flags."""
    c = cfg.get("captions", {})
    name = str(c.get("style") or "glow")
    vals = _values(name, cfg.get("styles") or {})
    for k, v in c.items():
        if k in NON_STYLE_KEYS or v is None:
            continue
        vals[k] = v
    out = {k: _coerce(k, v) for k, v in vals.items()}
    return Style(name=name, **out)


def describe(style: Style) -> list[tuple[str, str]]:
    return [(f.name, str(getattr(style, f.name))) for f in fields(Style) if f.name != "name"]
