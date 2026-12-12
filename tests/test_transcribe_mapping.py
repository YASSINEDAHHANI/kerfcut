import numpy as np

from kerfcut.audio import ChunkPiece
from kerfcut.models import Island, Word
from kerfcut.pipeline.transcribe import assign_piece, resolve_mode, transcribe_islands

# real whisper.cpp output on a packed chunk (times chain end-to-start and spill into the gaps)
PIECES = [ChunkPiece(0, 0.50, 1.34, 1.40), ChunkPiece(1, 2.50, 3.23, 0.63), ChunkPiece(2, 3.73, 6.05, 2.76),
          ChunkPiece(3, 7.09, 11.35, 2.40), ChunkPiece(4, 10.09, 15.19, 4.07)]


def where(text, s, e):
    p = assign_piece(Word(text, s, e), PIECES)
    return None if p is None else p.island_id


def test_spilled_edge_words_stay_with_their_phrase():
    assert where("So", 0.00, 0.64) == 0  # starts in the lead-in silence
    assert where("Sorry.", 2.63, 3.87) == 1  # overlaps two phrases, mostly the first
    assert where("plan.", 6.09, 7.00) == 2  # centre is in the gap after its phrase
    assert where("week.", 9.63, 9.99) == 3  # wholly in a gap, sentence end -> previous phrase
    assert where("It", 9.99, 10.05) == 4  # wholly in a gap, no sentence end -> next phrase
    assert where("it", 9.08, 9.08) == 3  # zero-length word inside a phrase


def test_far_away_words_are_dropped():
    assert where("Thanks", 30.0, 30.5) is None


class FakeLocalASR:
    """Hears a retake in every clip; records how often the model would be loaded."""
    name = "whisper-cpp"

    def __init__(self):
        self.calls = 0

    def transcribe(self, wav, language="auto", prompt=""):
        raise AssertionError("phrase mode should batch through transcribe_many")

    def transcribe_many(self, wavs, language="auto", prompt="", progress=None):
        self.calls += 1
        return [[Word("again", 0.40, 0.70), Word("hello", 0.70, 1.00)] for _ in wavs]


def test_phrase_mode_one_batch_and_source_times(tmp_path, cfg):
    sr = 16000
    x = (np.random.default_rng(0).normal(0, 3000, sr * 10)).astype(np.int16)
    islands = [Island(0, 1.0, 2.0, -8.0), Island(1, 5.0, 5.4, -8.0)]  # the second is padded up to 1.2 s
    asr = FakeLocalASR()
    out = transcribe_islands(x, sr, islands, asr, cfg, tmp_path, progress=lambda *_: None)
    assert asr.calls == 1
    assert [w.text for w in out[0].words] == ["again", "hello"]
    # island 0: clip starts at 1.0 - 0.15 pad -> "again" at 0.85 + 0.40
    assert abs(out[0].words[0].start - 1.25) < 0.01
    # island 1: 0.7 s of audio centred in 1.2 s -> clip t=0 is 4.85 - 0.25; every word stays near the island
    assert all(4.95 <= w.start <= 5.35 for w in out[1].words)


def test_auto_mode_is_phrase_locally_and_chunk_for_apis(cfg):
    class Remote:
        name = "groq"

    assert resolve_mode(cfg, FakeLocalASR()) == "phrase"
    assert resolve_mode(cfg, Remote()) == "chunk"
