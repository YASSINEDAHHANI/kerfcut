"""Find speech islands in the source and give each one its words, with source-timeline timestamps."""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np

from .. import audio
from ..asr.base import LOCAL, ASRProvider, transcribe_many
from ..models import Island, Word

_ENDS_SENTENCE = re.compile(r"[.!?؟。！？…]$")


def assign_piece(w: Word, pieces: list[audio.ChunkPiece], max_dist: float = 1.0) -> audio.ChunkPiece | None:
    """Which phrase a chunk word belongs to. ASR engines chain word times end-to-start, so a phrase's first
    or last word often spills into the silence around it: use the largest overlap, and for a word that sits
    wholly in a gap, sentence-final punctuation sends it back to the phrase before, otherwise forward."""
    best, overlap = None, 0.0
    end = max(w.end, w.start + 0.01)  # zero-length words (seen in whisper.cpp output) still overlap
    for p in pieces:
        o = min(end, p.chunk_start + p.length) - max(w.start, p.chunk_start)
        if o > overlap:
            best, overlap = p, o
    if best is not None:
        return best
    prev = next((p for p in reversed(pieces) if p.chunk_start + p.length <= w.start), None)
    nxt = next((p for p in pieces if p.chunk_start >= w.end), None)
    if prev and nxt:
        return prev if _ENDS_SENTENCE.search(w.text) else nxt
    near = prev or nxt
    if near is None:
        return None
    dist = w.start - (near.chunk_start + near.length) if near is prev else near.chunk_start - w.end
    return near if dist <= max_dist else None


def analyze(wav: Path, cfg: dict) -> tuple[np.ndarray, int, np.ndarray, float, list[Island]]:
    x, sr = audio.read_wav(wav)
    db = audio.envelope_db(x, sr)
    th = audio.auto_threshold(db, cfg["cut"]["threshold_db"])
    islands = audio.find_islands(db, th, cfg["cut"]["min_gap"])
    return x, sr, db, th, islands


def resolve_mode(cfg: dict, asr: ASRProvider) -> str:
    mode = cfg["asr"].get("mode", "auto")
    if mode == "auto":
        return "phrase" if asr.name in LOCAL else "chunk"
    if mode not in ("phrase", "chunk"):
        raise ValueError(f"asr.mode must be auto, phrase or chunk, not '{mode}'")
    return mode


def _place(isl: Island, w: Word, s: float, e: float) -> None:
    # keep spilled times inside the phrase so captions never start in the silence
    s = min(max(s, isl.start - 0.05), isl.end - 0.05)
    e = min(max(e, s + 0.05), isl.end + 0.15)
    isl.words.append(Word(w.text, round(s, 3), round(e, 3), w.prob))


def transcribe_islands(x: np.ndarray, sr: int, islands: list[Island], asr: ASRProvider, cfg: dict,
                       work: Path, progress=print) -> list[Island]:
    a = cfg["asr"]
    by_id = {i.id: i for i in islands}
    if resolve_mode(cfg, asr) == "phrase":
        clips = audio.write_phrase_clips(x, sr, islands, work / "phrases")
        results = transcribe_many(asr, [c.path for c in clips], a["language"], a["prompt"], progress)
        for clip, words in zip(clips, results):
            isl = by_id[clip.island_id]
            for w in words:
                _place(isl, w, clip.src_start + w.start, clip.src_start + w.end)
    else:
        chunks = audio.pack_chunks(x, sr, islands, work / "chunks", a["chunk_seconds"])
        for n, ch in enumerate(chunks, 1):
            progress(f"  transcribing chunk {n}/{len(chunks)} ({len(ch.pieces)} phrases)")
            for w in asr.transcribe(ch.path, a["language"], a["prompt"]):
                piece = assign_piece(w, ch.pieces)
                if piece is None:  # far from any phrase: lead-in/tail hallucination
                    continue
                _place(by_id[piece.island_id], w, piece.src_start + (w.start - piece.chunk_start),
                       piece.src_start + (w.end - piece.chunk_start))
    for isl in islands:
        isl.words.sort(key=lambda w: w.start)
        # whisper often chains words end-to-start; make starts monotonic inside each island
        for a_, b_ in zip(isl.words, isl.words[1:]):
            if b_.start < a_.start:
                b_.start = a_.start
    return islands
