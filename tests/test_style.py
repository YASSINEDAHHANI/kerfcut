import copy

import pytest

from kerfcut import config
from kerfcut.captions.style import (PRESETS, ass_alpha, ass_bgr, ass_full, gradient_at, parse_color, parse_colors,
                                    resolve)
from kerfcut.cli import main


def test_colour_forms():
    assert parse_color("#fff") == (255, 255, 255, 255)
    assert parse_color("#FFCC00") == (255, 204, 0, 255)
    assert parse_color("ffcc0080") == (255, 204, 0, 128)
    assert parse_color("#0008") == (0, 0, 0, 136)
    assert parse_color("rgb(255, 204, 0)") == (255, 204, 0, 255)
    assert parse_color("rgba(0,0,0,0.5)") == parse_color("rgba(0,0,0,50%)") == (0, 0, 0, 128)
    assert parse_color("Yellow") == (255, 214, 10, 255)
    with pytest.raises(ValueError):
        parse_color("not-a-colour")
    assert parse_colors("#7dd3fc, #0ea5e9,rgb(2,132,199)") == ["#7dd3fc", "#0ea5e9", "rgb(2,132,199)"]
    with pytest.raises(ValueError):
        parse_colors("#000,#111,#222,#333,#444")


def test_ass_colour_helpers():
    assert ass_bgr("#C6F432") == "&H32F4C6&"
    assert ass_alpha("#000000B3") == "&H4C&"  # ASS alpha is transparency
    assert ass_full("#FFD60A") == "&H000AD6FF"
    assert gradient_at(["#000000", "#FFFFFF"], 0.5) == "#808080FF"


@pytest.mark.parametrize("name", list(PRESETS))
def test_presets_resolve(cfg, name):
    cfg["captions"]["style"] = name
    s = resolve(cfg)
    assert s.name == name and s.accent_stops


BRAND = """
[captions]
style = "brand"
size = 90

[styles.brand]
base = "punchy"
accent = "#ff3366"
size = 70
font = "Poppins:800"
"""


def test_resolution_order(tmp_path):
    p = tmp_path / "kerf.toml"
    p.write_text(BRAND, encoding="utf-8")
    s = resolve(config.load(str(p)))
    assert (s.layout, s.uppercase) == ("karaoke", True)  # from the preset it builds on
    assert s.accent == "#ff3366" and s.font == "Poppins:800"  # from [styles.brand]
    assert s.size == 90  # [captions] beats the named style
    s = resolve(config.load(str(p), overrides={"captions": {"size": 100, "accent": None}}))
    assert s.size == 100 and s.accent == "#ff3366"  # flags beat the file; unset flags change nothing


def test_style_errors_are_clear(cfg):
    cfg["captions"]["style"] = "nope"
    with pytest.raises(ValueError, match="unknown caption style 'nope'"):
        resolve(cfg)
    cfg["captions"]["style"] = "glow"
    for key, bad in (("bottom_margin", 300), ("accent", "#zzz"), ("position", "1.7"), ("animation", "spin"),
                     ("glow", "maybe")):
        c = copy.deepcopy(cfg)
        c["captions"][key] = bad
        with pytest.raises(ValueError, match="position" if key == "bottom_margin" else None):
            resolve(c)
    cfg["styles"] = {"loop": {"base": "loop"}}
    cfg["captions"]["style"] = "loop"
    with pytest.raises(ValueError, match="own base"):
        resolve(cfg)


def test_styles_command(tmp_path, capsys):
    p = tmp_path / "kerf.toml"
    p.write_text(BRAND, encoding="utf-8")
    assert main(["-c", str(p), "styles"]) == 0
    out = capsys.readouterr().out
    assert all(name in out for name in PRESETS) and "brand" in out and "accent" in out
    assert main(["-c", str(p), "styles", "brand"]) == 0
    assert "#ff3366" in capsys.readouterr().out
    assert main(["-c", str(p), "styles", "nope"]) == 1
