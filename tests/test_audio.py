import numpy as np

from kerfcut import audio

SR = 16000


def signal(bursts, total=6.0, noise_db=-50):
    rng = np.random.default_rng(0)
    x = rng.normal(0, 10 ** (noise_db / 20), int(total * SR))
    t = np.arange(len(x)) / SR
    for s, e in bursts:
        m = (t >= s) & (t < e)
        x[m] += 0.3 * np.sin(2 * np.pi * 220 * t[m])
    return (np.clip(x, -1, 1) * 32767).astype(np.int16)


def test_islands_follow_energy():
    x = signal([(0.5, 1.5), (1.7, 2.2), (3.5, 5.0)])
    db = audio.envelope_db(x, SR)
    th = audio.auto_threshold(db, -32)
    isl = audio.find_islands(db, th, min_gap=0.30)
    # the 0.2 s dip merges the first two bursts; the 1.3 s pause splits
    assert len(isl) == 2
    assert abs(isl[0].start - 0.5) < 0.05 and abs(isl[0].end - 2.2) < 0.05
    assert abs(isl[1].start - 3.5) < 0.05 and abs(isl[1].end - 5.0) < 0.05


def test_threshold_rises_in_noisy_room():
    x = signal([(1, 2)], noise_db=-30)
    db = audio.envelope_db(x, SR)
    assert audio.auto_threshold(db, -32) > -32


def test_pack_chunks_maps_back(tmp_path):
    x = signal([(0.5, 1.5), (8.0, 9.0)], total=12.0)
    db = audio.envelope_db(x, SR)
    isl = audio.find_islands(db, -32)
    chunks = audio.pack_chunks(x, SR, isl, tmp_path, max_seconds=20)
    assert len(chunks) == 1
    p0, p1 = chunks[0].pieces
    assert abs(p1.chunk_start - (p0.chunk_start + p0.length + 0.6)) < 1e-6  # one 0.6 s gap between pieces
    assert abs(p1.src_start - (isl[1].start - 0.15)) < 0.02
    x2, sr2 = audio.read_wav(chunks[0].path)
    # the 6.5 s pause is never sent: ~4.2 s of audio for a 12 s source
    assert sr2 == SR and len(x2) / SR < 4.5


def test_snap_onset():
    x = signal([(1.0, 2.0)])
    db = audio.envelope_db(x, SR)
    assert abs(audio.snap_onset(db, 1.08, -32) - 1.0) < 0.03
