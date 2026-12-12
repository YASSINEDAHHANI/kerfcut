import copy
import json
import struct
from pathlib import Path

import pytest

from kerfcut import config
from kerfcut.models import Island, Word

FIXTURES = Path(__file__).parent / "fixtures"


def make_island(iid, start, end, peak, text):
    toks = text.split()
    step = (end - start) / max(1, len(toks))
    words = [Word(t, round(start + k * step, 3), round(start + (k + 1) * step, 3)) for k, t in enumerate(toks)]
    return Island(iid, start, end, peak, words)


def tiny_ttf(family="Testy Bold", typo="Testy", weight=700, cps=range(0x20, 0x7F), upm=1000,
             win=(1109, 453)) -> bytes:
    """A minimal TrueType file with just the tables kerfcut reads: name, OS/2, head and a format 4 cmap."""
    def name_table():
        recs = [(1, family)] + ([(16, typo)] if typo else [])
        records, strings = b"", b""
        for nid, text in recs:
            raw = text.encode("utf-16-be")
            records += struct.pack(">HHHHHH", 3, 1, 0x409, nid, len(raw), len(strings))
            strings += raw
        return struct.pack(">HHH", 0, len(recs), 6 + 12 * len(recs)) + records + strings

    def os2():
        t = bytearray(96)
        struct.pack_into(">H", t, 4, weight)
        struct.pack_into(">HH", t, 74, *win)
        return bytes(t)

    def head():
        t = bytearray(54)
        struct.pack_into(">H", t, 18, upm)
        return bytes(t)

    def cmap():
        pts = sorted(set(cps))
        segs = []
        for cp in pts:
            if segs and cp == segs[-1][1] + 1:
                segs[-1][1] = cp
            else:
                segs.append([cp, cp])
        segs.append([0xFFFF, 0xFFFF])
        n = len(segs)
        body = struct.pack(">HHHH", 2 * n, 0, 0, 0)
        body += struct.pack(f">{n}H", *(b for a, b in segs)) + b"\0\0"
        body += struct.pack(f">{n}H", *(a for a, b in segs))
        body += struct.pack(f">{n}H", *([1] * n)) + struct.pack(f">{n}H", *([0] * n))
        sub = struct.pack(">HHH", 4, 6 + len(body), 0) + body
        return struct.pack(">HH", 0, 1) + struct.pack(">HHI", 3, 1, 12) + sub

    tables = {"OS/2": os2(), "cmap": cmap(), "head": head(), "name": name_table()}
    directory, body = b"", b""
    start = 12 + 16 * len(tables)
    for tag in sorted(tables):
        data = tables[tag]
        directory += struct.pack(">4sIII", tag.encode(), 0, start + len(body), len(data))
        body += data + b"\0" * (-len(data) % 4)
    return struct.pack(">IHHHH", 0x00010000, len(tables), 0, 0, 0) + directory + body


@pytest.fixture
def cfg():
    return copy.deepcopy(config.DEFAULTS)


@pytest.fixture
def offline_fonts(tmp_path):
    """FontBook factory that never downloads: fonts that aren't on disk are passed to libass by name."""
    from kerfcut.fonts import FontBook

    def make(style):
        return FontBook(style.font_specs(), {}, download=False, dest=tmp_path / "fonts")
    return make


@pytest.fixture
def darija():
    data = json.loads((FIXTURES / "darija_retakes.json").read_text(encoding="utf-8"))
    data["islands"] = [make_island(*row) for row in data["islands"]]
    return data
