from kerfcut.captions import make_groups, write_srt
from kerfcut.export import write_edl
from kerfcut.media import cut_filter
from kerfcut.models import Decision, Word
from kerfcut.pipeline import plan

from conftest import make_island


def test_segments_merge_short_gaps_and_snap_to_frames(cfg):
    islands = [make_island(0, 1.00, 2.00, -8, "a b"), make_island(1, 2.30, 3.00, -8, "c d"),
               make_island(2, 5.00, 6.00, -8, "e f")]
    dec = [Decision(0, True), Decision(1, True), Decision(2, True)]
    segs = plan.build_segments(islands, dec, cfg, total=10)
    assert [s.island_ids for s in segs] == [[0, 1], [2]]  # 0.3 s gap kept, 2 s gap cut
    for s in segs:
        assert abs(s.start * 30 - round(s.start * 30)) < 1e-6
        assert abs(s.end * 30 - round(s.end * 30)) < 1e-6
    assert segs[1].out_start == segs[0].out_end


def test_words_move_to_output_timeline(cfg):
    islands = [make_island(0, 10.0, 11.0, -8, "hello"), make_island(1, 20.0, 21.0, -8, "world")]
    segs = plan.build_segments(islands, [Decision(0, True), Decision(1, True)], cfg, total=30)
    words = plan.map_words(islands, segs)
    assert words[0].start < 0.2 and 1.0 < words[1].start < 1.4


def test_groups_break_on_pause_and_pick_numbers():
    w = [Word("only", 0.0, 0.3), Word("5900", 0.35, 0.8), Word("dirhams", 0.85, 1.2),
         Word("call", 2.0, 2.3), Word("us", 2.35, 2.6)]
    g = make_groups(w, max_words=4, break_pause=0.35)
    assert [x.text for x in g] == ["only 5900 dirhams", "call us"]
    assert g[0].highlight == [1]
    assert g[0].end <= g[1].start


def test_captions_break_between_phrases(cfg):
    """Two phrases 0.38 s apart stay in one piece of the cut; the ASR end time blurs the pause to 0.26 s."""
    islands = [make_island(0, 1.00, 2.00, -8, "fda ma fali"), make_island(1, 2.38, 3.40, -8, "the price is")]
    segs = plan.build_segments(islands, [Decision(0, True), Decision(1, True)], cfg, total=10)
    assert len(segs) == 1
    words = plan.map_words(islands, segs)
    words[2] = Word(words[2].text, words[2].start, words[2].end + 0.12)
    g = make_groups(words, max_words=6, max_chars=40, break_pause=0.35, breaks=plan.phrase_breaks(islands, segs))
    assert [x.text for x in g] == ["fda ma fali", "the price is"]
    assert plan.phrase_breaks(islands) == [2.19]  # source timeline, for `kerf captions`


def test_srt_and_edl(cfg):
    groups = make_groups([Word("hi", 1.0, 1.5)])
    assert "00:00:01,000 --> " in write_srt(groups)
    islands = [make_island(0, 61.0, 62.0, -8, "x")]
    segs = plan.build_segments(islands, [Decision(0, True)], cfg, total=100)
    edl = write_edl(segs, "clip.mp4", 30)
    assert "00:01:00:27" in edl and "FROM CLIP NAME: clip.mp4" in edl


def test_cut_filter_has_seam_fades(cfg):
    islands = [make_island(0, 1.0, 2.0, -8, "a"), make_island(1, 5.0, 6.0, -8, "b")]
    segs = plan.build_segments(islands, [Decision(0, True), Decision(1, True)], cfg, total=10)
    f = cut_filter(segs, True, (1080, 1920), 30)
    assert f.count("afade=t=in") == 2 and "concat=n=2:v=1:a=1" in f
