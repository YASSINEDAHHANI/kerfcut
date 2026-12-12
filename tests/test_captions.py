import copy

import pytest

from kerfcut.captions import apply_script, groups_from_srt, make_groups, write_ass, write_srt
from kerfcut.captions.ass import BANDS, RLM
from kerfcut.captions.style import PRESETS, resolve
from kerfcut.models import Word

SIZE = (1080, 1920)


def words(text, step=0.3, start=0.0):
    return [Word(t, round(start + i * step, 3), round(start + i * step + step * 0.9, 3))
            for i, t in enumerate(text.split())]


def render(cfg, offline_fonts, name, text, total=None, **over):
    c = copy.deepcopy(cfg)
    c["captions"]["style"] = name
    c["captions"].update(over)
    st = resolve(c)
    groups = make_groups(words(text), st.max_words, st.max_chars, 9.0, highlight=st.highlight)
    return write_ass(groups, st, SIZE, offline_fonts(st), total)


def events(ass):
    return [line for line in ass.splitlines() if line.startswith("Dialogue:")]


def line_style(ass):
    return next(line for line in ass.splitlines() if line.startswith("Style: Line,")).split(",")


# ---------------------------------------------------------------- grouping

def test_groups_never_span_a_cut():
    g = make_groups(words("one two three four five six"), max_words=4, max_chars=40, break_pause=9,
                    cuts=[0.6])  # the video jumps where 'three' starts
    assert [x.text for x in g] == ["one two", "three four five six"]


def test_balanced_split_leaves_no_orphan():
    g = make_groups(words("we cut long silences for you"), max_words=4, max_chars=40, break_pause=9)
    assert [len(x.words) for x in g] == [3, 3]
    g = make_groups(words("this is the best tool"), max_words=4, max_chars=40, break_pause=9)
    assert [len(x.words) for x in g] == [3, 2]


def texts(text, max_words=4, max_chars=24):
    return [g.text for g in make_groups(words(text), max_words, max_chars, 9)]


def test_numbers_and_function_words_stay_attached():
    assert texts("الثمن ديو سيونس كور كومپلي هو الف و خمسميه درهم يعني غير كاتر سيونس") == [
        "الثمن ديو سيونس", "كور كومپلي هو", "الف و خمسميه درهم", "يعني غير كاتر سيونس"]
    assert "only 5 900 dirhams" in texts("the full package costs only 5 900 dirhams for you")
    assert "mille cinq cents euros" in texts("ça coûte mille cinq cents euros au lieu de deux mille")
    assert texts("we cut every silence for you", 4, 40) == ["we cut every silence", "for you"]  # not 'every |'


def test_single_word_caption_is_its_own_keyword():
    g = make_groups([Word("Incroyable!", 0.0, 0.5), Word("next", 2.0, 2.4)], break_pause=0.35)
    assert g[0].text == "Incroyable!" and g[0].highlight == [0]


def test_keyword_prefers_numbers_and_skips_stopwords():
    assert make_groups(words("it is only really expensive"), 5, 40)[0].highlight == [4]
    assert make_groups(words("only 3 left now"), 5, 40)[0].highlight == [1]
    assert make_groups(words("c'est très bien"), 5, 40)[0].highlight == [2]  # all stopwords: last word
    assert make_groups(words("l'homme est là"), 5, 40)[0].highlight == [0]  # 'homme' is a real word
    assert make_groups(words("الثمن ديال هادشي"), 5, 40)[0].highlight == [0]


# ---------------------------------------------------------------- the .ass writer

@pytest.mark.parametrize("name", list(PRESETS))
def test_every_preset_renders_pinned_events(cfg, offline_fonts, name):
    ass = render(cfg, offline_fonts, name, "this costs 5900 dirhams today", total=4.0)
    evs = events(ass)
    assert evs and all("\\pos(" in e for e in evs)  # pinned: libass never pushes layers apart
    assert line_style(ass)[-1] == "-1"  # Encoding -1: each run's direction comes from its letters


def test_fonts_follow_the_script(cfg, offline_fonts):
    ass = render(cfg, offline_fonts, "glow", "الثمن ديال séance")
    assert "\\fnCairo" in ass  # Arabic words take the Arabic font
    assert "\\fnAllura" in ass  # a Latin keyword takes the script font
    assert "\\fnAref Ruqaa" in render(cfg, offline_fonts, "glow", "كل séance بوحدها")  # Arabic keyword


def test_gradient_keyword_is_painted_in_bands(cfg, offline_fonts):
    assert render(cfg, offline_fonts, "elegant", "we saved 5900 dirhams").count("\\clip(") == BANDS


def test_hero_keyword_pops_alone(cfg, offline_fonts):
    evs = events(render(cfg, offline_fonts, "glow", "this costs 5900 dirhams"))
    assert all("\\fscx" not in e for e in evs if ",Line," in e)
    assert any("\\fscx70" in e for e in evs if ",Plain," in e)


@pytest.mark.parametrize("name", ["box", "punchy", "karaoke", "clean"])
def test_shared_lines_never_change_size(cfg, offline_fonts, name):
    # a word growing inside a line would push every other word of that line around
    assert "\\fscx" not in render(cfg, offline_fonts, name, "this costs 5900 dirhams", animation="pop")


def test_box_is_one_box_per_caption(cfg, offline_fonts):
    ass = render(cfg, offline_fonts, "box", "this costs 5900 dirhams", animation="pop")
    assert line_style(ass)[15] == "4"  # BorderStyle 4: one box behind the event, no seams between words
    assert all("\\4a" not in e for e in events(ass))  # the words fade in, the box doesn't


def test_keyword_colour_stops_at_the_keyword(cfg, offline_fonts):
    ass = render(cfg, offline_fonts, "box", "this costs 5900 dirhams")
    assert "\\1c&HFFFFFF&" in events(ass)[0].split("5900", 1)[1]  # 'dirhams' is white again


def test_uppercase_leaves_caseless_scripts_alone(cfg, offline_fonts):
    ass = render(cfg, offline_fonts, "punchy", "price الثمن")
    assert "PRICE" in ass and "الثمن" in ass


def test_shade_is_drawn_behind_captions(cfg, offline_fonts):
    assert render(cfg, offline_fonts, "elegant", "we saved 5900 dirhams", total=5.0).count("\\p1") == 12
    assert "\\p1" not in render(cfg, offline_fonts, "glow", "we saved 5900 dirhams", total=5.0)


def test_rtl_captions_keep_numbers_and_latin_in_place(cfg, offline_fonts):
    line = events(render(cfg, offline_fonts, "box", "الثمن ديالو 5900 درهم"))[0]
    assert RLM + "5900" in line  # a number inside a right-to-left caption joins its direction
    assert RLM + "الثمن" not in line  # Arabic words need no mark
    assert RLM + "iPhone" in events(render(cfg, offline_fonts, "box", "شريت iPhone جديد"))[0]
    assert RLM not in render(cfg, offline_fonts, "box", "this costs 5900 dirhams")
    assert RLM not in render(cfg, offline_fonts, "glow", "الثمن 5900")  # a keyword alone in its event


# ---------------------------------------------------------------- script and edited subtitles

def test_script_fixes_spelling_keeps_ad_libs_and_timing():
    said = words("so i love kerf cut")
    fixed, n = apply_script(said, "HOST: I love KerfCut! [music]\nThanks for watching.")
    assert [w.text for w in fixed] == ["so", "I", "love", "KerfCut!"]
    assert (fixed[-1].start, fixed[-1].end) == (said[3].start, said[4].end)
    assert n == 2
    fixed, _ = apply_script(words("i love uh kerf cut"), "I love KerfCut!")
    assert [w.text for w in fixed] == ["I", "love", "uh", "KerfCut!"]  # the ad-lib stays as heard
    fixed, _ = apply_script(words("hello world"), "A take we cut. Hello, world!")
    assert [w.text for w in fixed] == ["Hello,", "world!"]


def test_edited_srt_comes_back_with_word_timings():
    ref = words("we cut silences for you", step=0.5)
    groups = make_groups(ref, max_words=3, max_chars=30, break_pause=9)
    assert [g.text for g in groups] == ["we cut silences", "for you"]
    edited = write_srt(groups).replace("silences", "silence").replace("for you", "4U")
    back = groups_from_srt(edited, ref)
    assert [g.text for g in back] == ["we cut silence", "4U"]
    assert [(w.start, w.end) for w in back[0].words][1:] == [(w.start, w.end) for w in ref[1:3]]
    assert (back[1].words[0].start, back[1].words[0].end) == (back[1].start, back[1].end)
