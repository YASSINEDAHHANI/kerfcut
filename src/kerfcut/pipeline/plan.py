"""Turn keep/drop decisions into frame-accurate segments, map words to the output timeline, write the log."""

from __future__ import annotations

import math

from ..models import Decision, Island, Segment, Word


def build_segments(islands: list[Island], decisions: list[Decision], cfg: dict, total: float) -> list[Segment]:
    c = cfg["cut"]
    fps = c["fps"]
    keep = {d.island_id for d in decisions if d.keep}
    kept = [i for i in islands if i.id in keep]
    segs: list[Segment] = []
    for isl in kept:
        s, e = max(0.0, isl.start - c["pre_pad"]), min(total, isl.end + c["post_pad"])
        prev = segs[-1] if segs else None
        # neighbours in the source with a short pause stay one continuous piece
        if prev and prev.island_ids[-1] == isl.id - 1 and isl.start - _end_of(islands, prev) <= c["merge_gap"]:
            prev.end = e
            prev.island_ids.append(isl.id)
        else:
            segs.append(Segment(s, e, [isl.id]))
    t = 0.0
    for sg in segs:
        sg.start = math.floor(sg.start * fps) / fps
        sg.end = min(math.ceil(sg.end * fps) / fps, total)
        sg.out_start = round(t, 4)
        t += sg.end - sg.start
        sg.out_end = round(t, 4)
    return segs


def _end_of(islands: list[Island], seg: Segment) -> float:
    return next(i.end for i in islands if i.id == seg.island_ids[-1])


def map_words(islands: list[Island], segments: list[Segment]) -> list[Word]:
    """Words of kept islands, moved onto the cut (output) timeline."""
    by_id = {i.id: i for i in islands}
    out = []
    for sg in segments:
        for iid in sg.island_ids:
            for w in by_id[iid].words:
                s = min(max(w.start, sg.start), sg.end)
                e = min(max(w.end, s + 0.05), sg.end)
                out.append(Word(w.text, round(sg.out_start + s - sg.start, 3),
                                round(sg.out_start + e - sg.start, 3), w.prob))
    return out


def phrase_breaks(islands: list[Island], segments: list[Segment] | None = None) -> list[float]:
    """Times between two phrases (the middle of the measured pause), on the cut timeline when segments are
    given, else on the source's. Captions end there: an energy-measured pause beats ASR word times."""
    if segments is None:
        spoken = [i for i in islands if i.words]
        return [round((a.end + b.start) / 2, 3) for a, b in zip(spoken, spoken[1:])]
    by_id = {i.id: i for i in islands}
    out = []
    for sg in segments:
        for a, b in zip(sg.island_ids, sg.island_ids[1:]):
            out.append(round(sg.out_start + (by_id[a].end + by_id[b].start) / 2 - sg.start, 3))
    return out


def cut_log(name: str, islands: list[Island], decisions: list[Decision], segments: list[Segment],
            total: float) -> str:
    dec = {d.island_id: d for d in decisions}
    out_len = segments[-1].out_end if segments else 0.0
    L = [f"# Cut log: {name}", "",
         f"{total:.2f} s -> {out_len:.2f} s ({total - out_len:.1f} s removed, {len(segments)} pieces).", "",
         "## Kept", "", "| # | Source | Output | Phrases | Text |", "|---|---|---|---|---|"]
    by_id = {i.id: i for i in islands}
    for n, sg in enumerate(segments, 1):
        text = " ".join(by_id[i].text for i in sg.island_ids)
        L.append(f"| {n} | {sg.start:.2f}-{sg.end:.2f} | {sg.out_start:.2f}-{sg.out_end:.2f} | "
                 f"{','.join(map(str, sg.island_ids))} | {text} |")
    L += ["", "## Removed", "", "| Phrase | Source | Heard | Why |", "|---|---|---|---|"]
    for i in islands:
        if not dec[i.id].keep:
            L.append(f"| {i.id} | {i.start:.2f}-{i.end:.2f} | {i.text} | {dec[i.id].reason} |")
    L += ["", "Fix a decision and re-run without re-transcribing: `kerf clean <video> --keep 12 --drop 3-5`."]
    return "\n".join(L) + "\n"
