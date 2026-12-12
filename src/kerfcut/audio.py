"""Energy analysis on 16 kHz mono WAV: envelope, speech islands, onset snapping, chunk packing.

Why islands: on long takes with retakes and pauses, whisper's whole-file word timestamps drift by
seconds. Splitting by energy first gives exact phrase boundaries, and transcribing short pieces
gives reliable words.
"""

from __future__ import annotations

import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .models import Island

HOP = 0.01  # 10 ms analysis frames


def read_wav(path: str | Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path)) as w:
        if w.getnchannels() != 1 or w.getsampwidth() != 2:
            raise ValueError("expected mono 16-bit WAV (use media.extract_wav)")
        sr = w.getframerate()
        x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    return x, sr


def write_wav(path: str | Path, x: np.ndarray, sr: int) -> Path:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(x.astype(np.int16).tobytes())
    return Path(path)


def envelope_db(x: np.ndarray, sr: int, smooth: int = 3) -> np.ndarray:
    """RMS level per 10 ms frame in dBFS, lightly smoothed so consonant dips don't split words."""
    hop = int(sr * HOP)
    n = len(x) // hop
    if n == 0:
        return np.zeros(0)
    f = x[: n * hop].astype(np.float32).reshape(n, hop) / 32768.0
    db = 20 * np.log10(np.sqrt((f ** 2).mean(axis=1) + 1e-12))
    if smooth > 1:
        db = np.convolve(db, np.ones(smooth) / smooth, mode="same")
    return db


def auto_threshold(db: np.ndarray, configured: float) -> float:
    """Raise the speech line in noisy rooms: at least 18 dB above the 10th-percentile noise floor."""
    if len(db) == 0:
        return configured
    floor = float(np.percentile(db, 10))
    return float(min(max(configured, floor + 18.0), -18.0))


def find_islands(db: np.ndarray, threshold: float, min_gap: float = 0.30, min_len: float = 0.12) -> list[Island]:
    on = db > threshold
    spans, i, n = [], 0, len(db)
    while i < n:
        if on[i]:
            j = i
            while j < n and on[j]:
                j += 1
            spans.append([i, j])
            i = j
        else:
            i += 1
    merged: list[list[int]] = []
    for a, b in spans:
        if merged and (a - merged[-1][1]) * HOP < min_gap:
            merged[-1][1] = b
        else:
            merged.append([a, b])
    out = []
    for a, b in merged:
        if (b - a) * HOP >= min_len:
            out.append(Island(id=len(out), start=round(a * HOP, 3), end=round(b * HOP, 3),
                              peak_db=round(float(db[a:b].max()), 1)))
    return out


def snap_onset(db: np.ndarray, t: float, threshold: float, window: float = 0.15) -> float:
    """First rise above the speech line within +-window of t."""
    a, b = max(1, int((t - window) / HOP)), min(len(db) - 1, int((t + window) / HOP))
    for i in range(a, b):
        if db[i] > threshold >= db[i - 1]:
            return i * HOP
    return t


def snap_offset(db: np.ndarray, t: float, threshold: float, window: float = 0.25) -> float:
    """End of the energy run that contains (or ends just before) t."""
    a, b = max(1, int((t - window) / HOP)), min(len(db) - 1, int((t + window) / HOP))
    last = None
    for i in range(a, b):
        if db[i] > threshold:
            last = i
        elif last is not None and i - last > 8:
            break
    return (last + 1) * HOP if last is not None else t


@dataclass
class ChunkPiece:
    island_id: int
    chunk_start: float  # where the island's padded audio starts inside the chunk
    src_start: float  # where that padded audio starts in the source
    length: float


@dataclass
class Chunk:
    path: Path
    pieces: list[ChunkPiece]


@dataclass
class PhraseClip:
    island_id: int
    path: Path
    src_start: float  # source time at the clip's t=0


def write_phrase_clips(x: np.ndarray, sr: int, islands: list[Island], work: Path, pad: float = 0.15,
                       min_seconds: float = 1.2) -> list[PhraseClip]:
    """One short WAV per island (padded, and filled with silence to `min_seconds`: whisper skips clips
    under 1 s). Transcribing phrases one by one keeps retakes: in a shared chunk the ASR language model
    tends to swallow a repeated line, which is exactly what take selection needs to see."""
    work.mkdir(parents=True, exist_ok=True)
    total = len(x) / sr
    clips = []
    for isl in islands:
        s, e = max(0.0, isl.start - pad), min(total, isl.end + pad)
        seg = x[int(s * sr): int(e * sr)]
        lead = max(0, int(min_seconds * sr) - len(seg)) // 2
        tail = max(0, int(min_seconds * sr) - len(seg) - lead)
        seg = np.concatenate([np.zeros(lead, np.int16), seg, np.zeros(tail, np.int16)])
        clips.append(PhraseClip(isl.id, write_wav(work / f"phrase{isl.id:04d}.wav", seg, sr), s - lead / sr))
    return clips


def pack_chunks(x: np.ndarray, sr: int, islands: list[Island], work: Path, max_seconds: float = 20.0,
                pad: float = 0.15, gap: float = 0.6, lead: float = 0.5) -> list[Chunk]:
    """Pack islands into few short WAVs (silence between them) so the model loads once per chunk,
    not once per phrase. Words are mapped back to islands by time afterwards."""
    work.mkdir(parents=True, exist_ok=True)
    total = len(x) / sr
    sil_gap, sil_lead = np.zeros(int(gap * sr), np.int16), np.zeros(int(lead * sr), np.int16)
    chunks, buf, pieces, cursor = [], [sil_lead], [], lead

    def flush():
        nonlocal buf, pieces, cursor
        if pieces:
            p = write_wav(work / f"chunk{len(chunks):03d}.wav", np.concatenate(buf + [sil_lead]), sr)
            chunks.append(Chunk(p, pieces))
        buf, pieces, cursor = [sil_lead], [], lead

    for isl in islands:
        s, e = max(0.0, isl.start - pad), min(total, isl.end + pad)
        if pieces and cursor + gap + (e - s) > max_seconds:
            flush()
        if pieces:  # silence only between pieces
            buf.append(sil_gap)
            cursor += gap
        seg = x[int(s * sr): int(e * sr)]
        pieces.append(ChunkPiece(isl.id, cursor, s, len(seg) / sr))
        buf.append(seg)
        cursor += len(seg) / sr
    flush()
    return chunks
