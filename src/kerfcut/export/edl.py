"""CMX 3600 EDL of the kept ranges: imports into Premiere Pro, DaVinci Resolve and Final Cut (via converters)."""

from __future__ import annotations

from pathlib import Path

from ..models import Segment


def _tc(sec: float, fps: int) -> str:
    f = int(round(sec * fps))
    h, f = divmod(f, 3600 * fps)
    m, f = divmod(f, 60 * fps)
    s, f = divmod(f, fps)
    return f"{h:02d}:{m:02d}:{s:02d}:{f:02d}"


def write_edl(segments: list[Segment], source: str | Path, fps: int, title: str = "kerfcut") -> str:
    name = Path(source).name
    lines = [f"TITLE: {title}", "FCM: NON-DROP FRAME", ""]
    for n, s in enumerate(segments, 1):
        lines.append(f"{n:03d}  AX       AA/V  C        {_tc(s.start, fps)} {_tc(s.end, fps)} "
                     f"{_tc(s.out_start, fps)} {_tc(s.out_end, fps)}")
        lines.append(f"* FROM CLIP NAME: {name}")
        lines.append("")
    return "\n".join(lines)
