"""Caption fonts: any Google Fonts family by name, or your own .ttf/.otf file, kept in ~/.kerf/fonts.

libass picks a font by the family name stored inside the file, so every face is read once (family,
weight, size metrics, which characters it has). Captions then ask for exactly that face, and words in a
script the chosen font lacks (Arabic, Hebrew, Devanagari, CJK...) fall back to a font made for it.
"""

from __future__ import annotations

import re
import shutil
import struct
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

FONTS_DIR = Path.home() / ".kerf" / "fonts"
CSS_API = "https://fonts.googleapis.com/css2"
_UA = "kerfcut"  # Google Fonts serves plain TrueType (what libass reads) to clients that are not browsers
_LEGACY = ("Montserrat.ttf", "Cairo.ttf")  # kerfcut 0.1 variable fonts, replaced by static weights
_FONT_EXT = (".ttf", ".otf", ".ttc")

# a script's own font, used when the chosen font has no letters for it
SCRIPT_FONTS = {
    "arabic": "Cairo", "hebrew": "Noto Sans Hebrew", "devanagari": "Noto Sans Devanagari",
    "bengali": "Noto Sans Bengali", "tamil": "Noto Sans Tamil", "thai": "Noto Sans Thai",
    "japanese": "Noto Sans JP", "korean": "Noto Sans KR", "chinese": "Noto Sans SC",
    "cyrillic": "Noto Sans", "greek": "Noto Sans", "latin": "Noto Sans",
}
_SCRIPT_RANGES = [
    ("arabic", ((0x0600, 0x06FF), (0x0750, 0x077F), (0x08A0, 0x08FF), (0xFB50, 0xFDFF), (0xFE70, 0xFEFF))),
    ("hebrew", ((0x0590, 0x05FF), (0xFB1D, 0xFB4F))),
    ("devanagari", ((0x0900, 0x097F),)),
    ("bengali", ((0x0980, 0x09FF),)),
    ("tamil", ((0x0B80, 0x0BFF),)),
    ("thai", ((0x0E00, 0x0E7F),)),
    ("japanese", ((0x3040, 0x30FF), (0x31F0, 0x31FF))),  # kana; kanji alone reads as chinese
    ("korean", ((0xAC00, 0xD7AF), (0x1100, 0x11FF), (0x3130, 0x318F))),
    ("chinese", ((0x4E00, 0x9FFF), (0x3400, 0x4DBF), (0xF900, 0xFAFF))),
    ("cyrillic", ((0x0400, 0x052F),)),
    ("greek", ((0x0370, 0x03FF), (0x1F00, 0x1FFF))),
]
_CASELESS = {"arabic", "hebrew", "devanagari", "bengali", "tamil", "thai", "japanese", "korean", "chinese"}
# libass sizes a font by its whole line box (OS/2 win ascent + descent). Fonts with tall boxes (Arabic,
# script fonts) look small at the same size, so sizes are normalised to Montserrat's proportions.
_REF_EM = 1000 / 1562
_WEIGHT_WORDS = re.compile(r"\s+(thin|hairline|extralight|ultralight|light|regular|book|medium|semibold|demibold|"
                           r"bold|extrabold|ultrabold|black|heavy)$", re.IGNORECASE)


class FontError(RuntimeError):
    pass


def script_of(text: str) -> str:
    """The writing system of a word: arabic, hebrew, japanese, ... or latin."""
    found = None
    for ch in text:
        cp = ord(ch)
        for name, ranges in _SCRIPT_RANGES:
            if any(a <= cp <= b for a, b in ranges):
                if name == "japanese":
                    return name
                found = found or name
                break
    return found or "latin"


def has_case(text: str) -> bool:
    return script_of(text) not in _CASELESS


# ---------------------------------------------------------------- reading font files

def _tables(data: bytes) -> dict[str, tuple[int, int]]:
    base = struct.unpack_from(">I", data, 12)[0] if data[:4] == b"ttcf" else 0  # collection: first font
    num = struct.unpack_from(">H", data, base + 4)[0]
    out = {}
    for i in range(num):
        tag, _, off, length = struct.unpack_from(">4sIII", data, base + 12 + 16 * i)
        out[tag.decode("latin-1")] = (off, length)
    return out


def _names(data: bytes, off: int) -> dict[int, str]:
    _, count, strings = struct.unpack_from(">HHH", data, off)
    best: dict[int, tuple[int, str]] = {}
    for i in range(count):
        pid, eid, lang, nid, length, noff = struct.unpack_from(">HHHHHH", data, off + 6 + 12 * i)
        raw = data[off + strings + noff: off + strings + noff + length]
        if pid == 3 and eid in (0, 1, 10):
            text, rank = raw.decode("utf-16-be", "replace"), (0 if lang == 0x409 else 1)
        elif pid == 0:
            text, rank = raw.decode("utf-16-be", "replace"), 2
        elif pid == 1 and eid == 0:
            text, rank = raw.decode("mac_roman", "replace"), 3
        else:
            continue
        if nid not in best or rank < best[nid][0]:
            best[nid] = (rank, text)
    return {k: v[1] for k, v in best.items()}


def _codepoints(data: bytes) -> set[int]:
    off = _tables(data)["cmap"][0]
    _, n = struct.unpack_from(">HH", data, off)
    subs = []
    for i in range(n):
        pid, eid, soff = struct.unpack_from(">HHI", data, off + 4 + 8 * i)
        fmt = struct.unpack_from(">H", data, off + soff)[0]
        if (pid, eid) in ((3, 10), (0, 4), (0, 6)) and fmt == 12:
            subs.append((0, fmt, off + soff))
        elif (pid == 3 and eid == 1) or pid == 0:
            subs.append((1, fmt, off + soff))
    cps: set[int] = set()
    for _, fmt, so in sorted(subs):
        if fmt == 12:
            ngroups = struct.unpack_from(">I", data, so + 12)[0]
            for g in range(ngroups):
                a, b, _ = struct.unpack_from(">III", data, so + 16 + 12 * g)
                cps.update(range(a, b + 1))
            return cps
        if fmt == 4:
            seg2 = struct.unpack_from(">H", data, so + 6)[0]
            ends = struct.unpack_from(f">{seg2 // 2}H", data, so + 14)
            starts = struct.unpack_from(f">{seg2 // 2}H", data, so + 16 + seg2)
            for a, b in zip(starts, ends):
                if a != 0xFFFF:
                    cps.update(range(a, b + 1))
            return cps
    return cps


@dataclass
class Face:
    """One font file as libass sees it."""

    family: str  # name ID 1: what the caption file asks libass for
    weight: int = 400
    name: str = ""  # what people call it (typographic family, name ID 16)
    path: Path | None = None  # None: not on disk (offline); libass will substitute
    italic: bool = False
    em: float = 1.0  # size factor that makes this font look as big as Montserrat at the same size
    _cps: set[int] | None = field(default=None, repr=False)

    def covers(self, text: str) -> bool:
        """Has a glyph for every letter and digit of `text`."""
        if self.path is None:
            return script_of(text) in ("latin",)
        if self._cps is None:
            self._cps = _codepoints(self.path.read_bytes())
        return all(ord(ch) in self._cps for ch in text if unicodedata.category(ch)[0] in "LMN")


def read_face(path: str | Path) -> Face:
    path = Path(path)
    data = path.read_bytes()
    if data[:4] not in (b"\x00\x01\x00\x00", b"true", b"OTTO", b"ttcf"):
        raise FontError(f"{path.name} is not a TrueType/OpenType font")
    t = _tables(data)
    names = _names(data, t["name"][0]) if "name" in t else {}
    family = names.get(1) or path.stem
    weight, italic, em = 400, False, 1.0
    if "OS/2" in t:
        o = t["OS/2"][0]
        weight = struct.unpack_from(">H", data, o + 4)[0] or 400
        italic = bool(struct.unpack_from(">H", data, o + 62)[0] & 1)
        win_asc, win_desc = struct.unpack_from(">HH", data, o + 74)
        if "head" in t and win_asc + win_desc:
            upm = struct.unpack_from(">H", data, t["head"][0] + 18)[0]
            em = min(1.9, max(0.75, _REF_EM * (win_asc + win_desc) / upm))
    name = names.get(16) or _WEIGHT_WORDS.sub("", family)  # 'Tajawal ExtraBold' is still 'Tajawal'
    return Face(family=family, weight=weight, name=name, path=path, italic=italic, em=em)


# ---------------------------------------------------------------- finding and downloading

def _key(name: str) -> str:
    return re.sub(r"[\s_\-]+", "", name).lower()


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def parse_spec(spec: str, weight: int = 400) -> tuple[str, int]:
    """'Poppins:800' -> ('Poppins', 800); 'Poppins' -> ('Poppins', weight); paths pass through."""
    name, _, w = spec.rpartition(":")
    if name and w.isdigit() and len(name) > 1:
        return name.strip(), int(w)
    return spec.strip(), weight


def is_path(spec: str) -> bool:
    return spec.lower().endswith(_FONT_EXT) or ("/" in spec or "\\" in spec)


_SCAN: dict[Path, tuple[float, Face | None]] = {}


def faces(dirs: list[Path]) -> list[Face]:
    out = []
    for d in dirs:
        if not d.is_dir():
            continue
        for p in sorted(d.iterdir()):
            if p.suffix.lower() not in _FONT_EXT:
                continue
            mtime = p.stat().st_mtime
            if p not in _SCAN or _SCAN[p][0] != mtime:
                try:
                    _SCAN[p] = (mtime, read_face(p))
                except (FontError, KeyError, struct.error, OSError):
                    _SCAN[p] = (mtime, None)
            if _SCAN[p][1] is not None:
                out.append(_SCAN[p][1])
    return out


def find(name: str, weight: int, dirs: list[Path]) -> Face | None:
    key = _key(name)
    match = [f for f in faces(dirs) if not f.italic and key in (_key(f.name), _key(f.family))]
    exact = [f for f in match if f.weight == weight]
    return exact[0] if exact else None


def _get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": _UA})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def download(name: str, weight: int, dest: Path = FONTS_DIR) -> Path:
    """Fetch one weight of a Google Fonts family (falls back to its regular weight if that one is missing)."""
    dest.mkdir(parents=True, exist_ok=True)
    family = name.strip().replace(" ", "+")
    for query in (f"{family}:wght@{weight}", family):
        url = f"{CSS_API}?family={urllib.parse.quote(query, safe='+:@')}"
        try:
            css = _get(url).decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code == 400:  # unknown family, or a weight it doesn't have
                continue
            raise FontError(f"Google Fonts: HTTP {e.code} for '{name}'") from e
        except urllib.error.URLError as e:
            raise FontError(f"can't reach Google Fonts to get '{name}' ({e.reason})") from e
        m = re.search(r"url\((https://fonts\.gstatic\.com/[^)]+?\.(?:ttf|otf))\)", css)
        if not m:
            continue
        data = _get(m.group(1))
        if data[:4] not in (b"\x00\x01\x00\x00", b"true", b"OTTO"):
            raise FontError(f"'{name}': the download is not a font file")
        target = dest / f"{_slug(name)}-{weight}{Path(m.group(1)).suffix}"
        target.write_bytes(data)
        return target
    raise FontError(f"'{name}' is not a Google Fonts family (see https://fonts.google.com); "
                    "give the path to a .ttf/.otf file instead")


def ensure(spec: str, weight: int = 400, extra_dirs: list[Path] | None = None, allow_download: bool = True,
           dest: Path = FONTS_DIR) -> Face:
    """A usable face for a font name or file path, copied/downloaded into `dest` (the folder libass reads)."""
    name, weight = parse_spec(spec, weight)
    if is_path(name):
        src = Path(name).expanduser()
        if not src.is_file():
            raise FontError(f"font file not found: {src}")
        target = dest / src.name
        if not target.exists() or target.stat().st_size != src.stat().st_size:
            dest.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target)
        return read_face(target)
    for ext in (".ttf", ".otf"):
        quick = dest / f"{_slug(name)}-{weight}{ext}"
        if quick.is_file():
            return read_face(quick)
    found = find(name, weight, [dest] + list(extra_dirs or []))
    if found is not None:
        if found.path is not None and found.path.parent != dest:  # libass reads one folder: bring it in
            dest.mkdir(parents=True, exist_ok=True)
            shutil.copy2(found.path, dest / found.path.name)
            return read_face(dest / found.path.name)
        return found
    if not allow_download:
        return Face(family=name, weight=weight, name=name)
    return read_face(download(name, weight, dest))


def fonts_dir(cfg: dict) -> Path:
    """The folder libass reads fonts from (fonts named in a style are copied or downloaded here)."""
    FONTS_DIR.mkdir(parents=True, exist_ok=True)
    return FONTS_DIR


def user_dirs(cfg: dict) -> list[Path]:
    d = cfg.get("captions", {}).get("fonts_dir") or ""
    return [Path(d).expanduser()] if d else []


class FontBook:
    """Which face each caption word gets: the style's font when it has the letters, else its script's font.
    Faces are downloaded once and cached; offline, names are passed through for libass to substitute."""

    def __init__(self, specs: dict[str, tuple[str, int]], cfg: dict | None = None, download: bool = True,
                 progress=None, dest: Path = FONTS_DIR):
        self.specs = specs  # role -> (spec, weight); roles: line, hero, number and <role>_arabic
        self.extra = user_dirs(cfg or {})
        self.download = download
        self.progress = progress
        self.dest = dest
        self._faces: dict[tuple[str, int], Face] = {}

    def face(self, spec: str, weight: int) -> Face:
        k = parse_spec(spec, weight)
        if k not in self._faces:
            try:
                self._faces[k] = ensure(spec, weight, self.extra, self.download, self.dest)
            except FontError as e:
                if self.progress:
                    self.progress(f"note: {e}; using '{k[0]}' as named")
                self._faces[k] = Face(family=k[0], weight=k[1], name=k[0])
        return self._faces[k]

    def pick(self, role: str, text: str) -> Face:
        spec, weight = self.specs[role]
        pref = self.face(spec, weight)
        script = script_of(text)
        if pref.covers(text):
            return pref
        if f"{role}_{script}" in self.specs:
            s2, w2 = self.specs[f"{role}_{script}"]
            return self.face(s2, w2)
        fallback = self.face(SCRIPT_FONTS.get(script, "Noto Sans"), weight)
        return fallback if fallback.covers(text) or pref.path is None else pref


def install(specs: list[tuple[str, int]], dest: Path = FONTS_DIR, progress=print) -> Path:
    """Download the given faces (the built-in styles' fonts by default) unless already there."""
    dest.mkdir(parents=True, exist_ok=True)
    for legacy in _LEGACY:
        (dest / legacy).unlink(missing_ok=True)
    for spec, weight in specs:
        name, w = parse_spec(spec, weight)
        have = find(name, w, [dest])
        if have is not None:
            progress(f"  {name} {w}: already there")
            continue
        progress(f"  {name} {w}: downloading")
        ensure(name, w, dest=dest)
    return dest
