"""Corrections memory: learned from hand-fixed captions, applied to every transcript."""

import pytest

from kerfcut import config
from kerfcut.cli import main
from kerfcut.memory import Memory, pairs_from_srt
from kerfcut.models import Word


def words(text):
    return [Word(t, float(n), n + 0.8) for n, t in enumerate(text.split())]


def said(memory, text):
    return " ".join(w.text for w in memory.apply(words(text)))


def learn(memory, *pairs):
    # the unchanged line stands for the rest of the video
    rest = "هاد الفيديو غادي يشرح ليكم كلشي على هاد الموضوع".split()
    return memory.learn([(a.split(), b.split()) for a, b in pairs] + [(rest, rest)])


@pytest.fixture
def mem(tmp_path):
    return Memory(tmp_path / "words.txt")


def test_a_corrected_word_is_right_next_time(mem):
    added, _ = learn(mem, ("بغيت كوميلي اليوم", "بغيت كومبلي اليوم"))
    assert added == [("كوميلي", "كومبلي")]
    mem.save()
    again = Memory(mem.path)
    assert again.fixes == mem.fixes
    assert said(again, "هادا كوميلي، صافي") == "هادا كومبلي، صافي"
    assert said(again, "وكوميلي الكوميلي") == "وكومبلي الكومبلي"  # with 'and' / 'the' attached


def test_change_of_alphabet_and_of_word_count(mem):
    learn(mem, ("هاد سولمون ديال ديبيلا سيون هنا", "هاد seulement ديال ديبيلاسيون هنا"))
    assert said(mem, "سولمون") == "seulement"
    assert said(mem, "وسولمون") == "وسولمون"  # an Arabic prefix can't hold a Latin word
    out = mem.apply(words("شي ديبيلا سيون مزيانة"))
    assert [(w.text, w.start, w.end) for w in out] == [("شي", 0, 0.8), ("ديبيلاسيون", 1, 2.8), ("مزيانة", 3, 3.8)]


def test_two_neighbours_fixed_at_once_are_two_fixes(mem):
    added, _ = learn(mem, ("عندي كوميلي بروديي زوين", "عندي كومبلي برودوي زوين"))
    assert added == [("كوميلي", "كومبلي"), ("بروديي", "برودوي")]


def test_amounts_and_rewriting_are_not_learned(mem):
    assert learn(mem, ("الثمن خمسمية درهم فقط", "الثمن ستمية درهم فقط"), ("غير 500 درهم", "غير 600 درهم"),
                 ("this is a good offer", "this is a fantastic offer")) == ([], [])
    assert mem.learn([("one two three four".split(), "un deux trois quatre".split())]) == ([], [])  # a translation


def test_short_words_need_their_neighbour(mem):
    added, _ = learn(mem, ("جلسة لي كور كاملة", "جلسة لو كور كاملة"))
    assert added == [("لي كور", "لو كور")]
    assert said(mem, "قال لي صاحبي") == "قال لي صاحبي"


def test_one_word_fixed_two_ways_depends_on_its_neighbour(mem):
    learn(mem, ("une sceance photo", "une séance photo"), ("une sceance finale", "une science finale"))
    assert said(mem, "sceance photo, sceance finale, sceance") == "séance photo, science finale, sceance"


def test_putting_a_word_back_forgets_the_fix(mem):
    learn(mem, ("بغيت كوميلي اليوم", "بغيت كومبلي اليوم"))
    assert learn(mem, ("بغيت وكومبلي اليوم", "بغيت وكوميلي اليوم")) == ([], [("كوميلي", "كومبلي")])
    assert not mem.fixes


def test_a_better_spelling_replaces_the_old_one(mem):
    learn(mem, ("بغيت كوميلي اليوم", "بغيت كومبلي اليوم"))
    learn(mem, ("بغيت كومبلي اليوم", "بغيت complet اليوم"))
    assert said(mem, "كوميلي كومبلي") == "complet complet"


def test_capitals(mem):
    learn(mem, ("on va a paris demain", "on va a Paris demain"), ("hello there again", "Hello there again"))
    assert mem.fixes == {("paris",): ("paris", "Paris")}
    mem.add("sceance", "séance")
    assert said(mem, "Sceance. SCEANCE") == "Séance. Séance"


def test_comparing_an_srt_with_the_last_render():
    srt = "1\n00:00:00,000 --> 00:00:02,000\n<b>كومبلي</b> 5 900\n\n2\n00:00:02,000 --> 00:00:03,000\nصافي\n"
    before = [Word("كوميلي", 0, 1), Word("5\u00a0900", 1, 2), Word("صافي", 2, 2.9)]
    assert pairs_from_srt(srt, before) == [(["كوميلي", "5", "900"], ["كومبلي", "5", "900"]), (["صافي"], ["صافي"])]


def test_words_command_and_switch(tmp_path, capsys):
    cfg, file = tmp_path / "kerf.toml", tmp_path / "client.txt"
    cfg.write_text(f"[memory]\nfile = '{file}'\n", encoding="utf-8")
    run = lambda *a: main(["-c", str(cfg), "words", *a])  # noqa: E731
    assert run("add", "سولمون", "سولمو") == 0 and run() == 0
    assert capsys.readouterr().out .replace("\u200e", "") == "سولمون -> سولمو\n"
    assert run("remove", "سولمون") == 0 and run("remove", "سولمون") == 2
    assert Memory.load(config.load(str(cfg))).path == file
    assert Memory.load(config.load(str(cfg), {"memory": {"enabled": False}})).path is None
