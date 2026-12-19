"""Thin FFmpeg/FFprobe wrappers. Nothing here re-encodes more than once."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from .models import Segment


class MediaError(RuntimeError):
    pass


def need(binary: str) -> str:
    path = shutil.which(binary)
    if not path:
        raise MediaError(f"'{binary}' not found on PATH. Install FFmpeg: https://ffmpeg.org/download.html")
    return path


def run(args: list[str]) -> str:
    proc = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise MediaError(f"{Path(args[0]).name} failed ({proc.returncode}):\n{proc.stderr[-2000:]}")
    return proc.stdout


def probe(path: str | Path) -> dict:
    """Duration, size and frame rate of the first video stream (if any)."""
    out = run([need("ffprobe"), "-v", "error", "-show_entries",
               "stream=codec_type,width,height,r_frame_rate:format=duration", "-of", "json", str(path)])
    data = json.loads(out)
    info = {"duration": float(data["format"]["duration"]), "width": None, "height": None, "fps": None,
            "has_video": False, "has_audio": False}
    for s in data.get("streams", []):
        if s["codec_type"] == "video" and not info["has_video"]:
            num, den = (s.get("r_frame_rate") or "0/1").split("/")
            info.update(has_video=True, width=s.get("width"), height=s.get("height"),
                        fps=float(num) / float(den) if float(den) else None)
        elif s["codec_type"] == "audio":
            info["has_audio"] = True
    return info


def extract_wav(src: str | Path, dst: str | Path, rate: int = 16000) -> Path:
    """Mono 16-bit PCM WAV, the input every ASR provider accepts."""
    run([need("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y", "-i", str(src),
         "-vn", "-ac", "1", "-ar", str(rate), "-c:a", "pcm_s16le", str(dst)])
    return Path(dst)


def cut_filter(segments: list[Segment], has_video: bool, size: tuple[int, int] | None, fps: int) -> str:
    """filter_complex that trims every kept range and concatenates them, with 12 ms audio fades at each seam."""
    parts = []
    for i, s in enumerate(segments):
        if has_video:
            scale = (f",scale={size[0]}:{size[1]}:force_original_aspect_ratio=increase,"
                     f"crop={size[0]}:{size[1]},setsar=1") if size else ""
            parts.append(f"[0:v]trim=start={s.start:.4f}:end={s.end:.4f},setpts=PTS-STARTPTS{scale},fps={fps}[v{i}];")
        d = s.duration
        parts.append(f"[0:a]atrim=start={s.start:.4f}:end={s.end:.4f},asetpts=PTS-STARTPTS,"
                     f"afade=t=in:d=0.012,afade=t=out:st={max(0.0, d - 0.012):.4f}:d=0.012[a{i}];")
    n = len(segments)
    if has_video:
        parts.append("".join(f"[v{i}][a{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=1[v][a]")
    else:
        parts.append("".join(f"[a{i}]" for i in range(n)) + f"concat=n={n}:v=0:a=1[a]")
    return "\n".join(parts)


def render_cut(src: str | Path, dst: str | Path, segments: list[Segment], work: Path,
               fps: int = 30, size: tuple[int, int] | None = None, crf: int = 18) -> Path:
    info = probe(src)
    script = work / "cut_filter.txt"
    script.write_text(cut_filter(segments, info["has_video"], size, fps), encoding="utf-8")
    args = [need("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y", "-i", str(src)]
    # FFmpeg 7.1+ reads filter scripts with -/filter_complex; older builds use -filter_complex_script
    args += _filter_script_flag() + [str(script)]
    if info["has_video"]:
        args += ["-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-crf", str(crf), "-preset", "medium",
                 "-pix_fmt", "yuv420p", "-r", str(fps)]
    else:
        args += ["-map", "[a]"]
    args += ["-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(dst)]
    run(args)
    return Path(dst)


def _fesc(p: str | Path) -> str:
    """Filtergraph escaping for a path (Windows drive colons, quotes)."""
    return str(Path(p).resolve()).replace("\\", "/").replace(":", r"\:").replace("'", r"\'")


def _subs(ass: str | Path, fonts_dir: str | Path | None, alpha: bool = False) -> str:
    vf = f"subtitles='{_fesc(ass)}'" + (f":fontsdir='{_fesc(fonts_dir)}'" if fonts_dir else "")
    return vf + (":alpha=1" if alpha else "")


def burn_subtitles(src: str | Path, ass: str | Path, dst: str | Path, fonts_dir: str | Path | None = None,
                   crf: int = 18) -> Path:
    """Burn an .ass file into the video with libass (no browser, no GPU needed)."""
    run([need("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y", "-i", str(src), "-vf", _subs(ass, fonts_dir),
         "-c:v", "libx264", "-crf", str(crf), "-preset", "medium", "-pix_fmt", "yuv420p",
         "-c:a", "copy", "-movflags", "+faststart", str(dst)])
    return Path(dst)


OVERLAY_FORMATS = {
    # ProRes 4444 keeps alpha and opens in Premiere, Resolve, Final Cut and After Effects
    "mov": ["-c:v", "prores_ks", "-profile:v", "4444", "-pix_fmt", "yuva444p10le", "-vendor", "apl0"],
    # VP9 with alpha: small files for the web, CapCut, HyperFrames compositions
    "webm": ["-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p", "-b:v", "0", "-crf", "32", "-row-mt", "1"],
}


def render_overlay(ass: str | Path, dst: str | Path, size: tuple[int, int], duration: float, fps: float = 30,
                   fonts_dir: str | Path | None = None) -> Path:
    """Captions alone on a transparent background, to lay over the edit in any NLE."""
    fmt = Path(dst).suffix.lstrip(".").lower()
    if fmt not in OVERLAY_FORMATS:
        raise MediaError(f"overlay format must be one of: {', '.join(OVERLAY_FORMATS)}")
    w, h = size
    canvas = f"color=c=black@0.0:s={w}x{h}:r={fps:g}:d={duration:.3f},format=rgba"
    run([need("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", canvas,
         "-vf", _subs(ass, fonts_dir, alpha=True), *OVERLAY_FORMATS[fmt], str(dst)])
    return Path(dst)


def render_gray(ass: str | Path, size: tuple[int, int], frames: int, fps: int, fonts_dir: str | Path | None = None):
    """Subtitles on black as a (frames, h, w) uint8 array."""
    import numpy as np
    w, h = size
    proc = subprocess.run(
        [need("ffmpeg"), "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
         f"color=c=black:s={w}x{h}:r={fps}:d={(frames + 1) / fps:.3f}", "-vf", _subs(ass, fonts_dir),
         "-frames:v", str(frames), "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True)
    if proc.returncode or len(proc.stdout) != frames * w * h:
        raise MediaError(f"ffmpeg could not draw the captions:\n{proc.stderr.decode('utf-8', 'replace')[-1000:]}")
    return np.frombuffer(proc.stdout, np.uint8).reshape(frames, h, w)


def preview_clip(src: str | Path | None, ass: str | Path, dst: str | Path, at: float, duration: float,
                 size: tuple[int, int], width: int, fonts_dir: str | Path | None = None) -> Path:
    """A short silent clip of the moving captions over the video from `at`."""
    args = [need("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y"]
    if src is not None:
        args += ["-ss", f"{max(0.0, at):.3f}", "-i", str(src)]
    else:
        args += ["-f", "lavfi", "-i", f"color=c=0x3a3f47:s={size[0]}x{size[1]}:d={duration:.2f}:r=30"]
    run(args + ["-t", f"{duration:.2f}", "-an", "-vf", f"scale={width}:-2," + _subs(ass, fonts_dir), "-r", "30",
                "-c:v", "libx264", "-preset", "ultrafast", "-crf", "24", "-pix_fmt", "yuv420p",
                "-movflags", "+faststart", str(dst)])
    return Path(dst)


def preview_frame(src: str | Path | None, ass: str | Path, dst: str | Path, at: float, size: tuple[int, int],
                  fonts_dir: str | Path | None = None, width: int = 0) -> Path:
    """One still: the frame at `at` (or a grey card when there is no video) with the captions on it."""
    args = [need("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y"]
    if src is not None:
        args += ["-ss", f"{max(0.0, at):.3f}", "-i", str(src)]
    else:
        args += ["-f", "lavfi", "-i", f"color=c=0x3a3f47:s={size[0]}x{size[1]}:d=1"]
    # 0.1 s in: past the first frame, so a karaoke word is already lit
    vf = _subs(ass, fonts_dir) + (f",scale={width}:-2" if width else "")
    run(args + ["-vf", vf, "-ss", "0.1", "-frames:v", "1", str(dst)])
    return Path(dst)


def stack_images(images: list[Path], dst: str | Path, width: int = 480) -> Path:
    """Side by side, each scaled to `width` px (a style comparison sheet)."""
    args = [need("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y"]
    for im in images:
        args += ["-i", str(im)]
    scaled = "".join(f"[{i}:v]scale={width}:-2[s{i}];" for i in range(len(images)))
    graph = scaled + "".join(f"[s{i}]" for i in range(len(images))) + f"hstack=inputs={len(images)}"
    run(args + ["-filter_complex", graph if len(images) > 1 else f"[0:v]scale={width}:-2", "-frames:v", "1", str(dst)])
    return Path(dst)


def frame_sheet(src: str | Path, times: list[float], dst: str | Path, width: int) -> Path:
    """Stills at `times`, side by side in one image."""
    args = [need("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y"]
    for t in times:
        args += ["-ss", f"{max(0.0, t):.3f}", "-i", str(src)]
    n = len(times)
    graph = "".join(f"[{i}:v]trim=end_frame=1,scale={width}:-2[s{i}];" for i in range(n))
    graph += "".join(f"[s{i}]" for i in range(n)) + (f"hstack=inputs={n}" if n > 1 else "null")
    run(args + ["-filter_complex", graph, "-frames:v", "1", "-q:v", "4", str(dst)])
    return Path(dst)


_FLAG: list[str] | None = None


def _filter_script_flag() -> list[str]:
    global _FLAG
    if _FLAG is None:
        out = subprocess.run([need("ffmpeg"), "-hide_banner", "-h", "long"], capture_output=True, text=True,
                             encoding="utf-8", errors="replace").stdout
        _FLAG = ["-filter_complex_script"] if "-filter_complex_script" in out else ["-/filter_complex"]
    return _FLAG
