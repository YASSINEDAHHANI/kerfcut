"""`kerf ui`: a local editor in the browser.

Python's own http.server on 127.0.0.1, no dependencies. The page reads kerf's files (transcript, plan,
captions, outputs) through a small JSON API, and every heavy step runs the regular `kerf` command in a
subprocess, so the UI and the CLI always produce the same files and share the same caches.

Safety: the server answers only on 127.0.0.1, only to requests whose Host is 127.0.0.1/localhost (blocks DNS
rebinding), and the API and media need a random token that only the served page knows.
"""

from __future__ import annotations

import json
import mimetypes
import os
import re
import secrets
import shutil
import signal
import string
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser
from dataclasses import fields
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

from .. import __version__, config, media
from ..captions.srt import _t as srt_time
from ..captions.srt import cues as srt_cues
from ..captions.srt import mark, read_marks
from ..captions.style import OPTIONS, PRESETS, ROTATING, Style, option_specs, parse_color
from ..captions.style import resolve as resolve_style
from ..memory import Memory
from ..models import Decision, Island, Word
from ..pipeline import takes

HERE = Path(__file__).parent
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi", ".mts"}
AUDIO_EXT = {".m4a", ".mp3", ".wav", ".aac", ".flac", ".ogg", ".opus"}
SERVE_EXT = VIDEO_EXT | AUDIO_EXT | {".png", ".jpg", ".jpeg", ".srt", ".ass", ".md", ".edl", ".txt", ".json"}
TEXT_EXT = {".srt", ".ass", ".md", ".edl", ".txt", ".json"}
PLAYABLE = {".mp4", ".m4v", ".webm", ".m4a", ".mp3", ".wav", ".ogg", ".mov"}

LANGUAGES = [("auto", "Detect automatically"), ("ar", "Arabic / Darija"), ("fr", "French"), ("en", "English"),
             ("es", "Spanish"), ("de", "German"), ("it", "Italian"), ("pt", "Portuguese"), ("tr", "Turkish"),
             ("nl", "Dutch"), ("ru", "Russian"), ("hi", "Hindi"), ("ja", "Japanese"), ("ko", "Korean"),
             ("zh", "Chinese")]

# offered in the font boxes next to the fonts already installed; any Google Fonts family works
POPULAR_FONTS = ["Montserrat", "Poppins", "Inter", "Roboto", "Open Sans", "Lato", "Oswald", "Bebas Neue", "Anton",
                 "Archivo Black", "Barlow", "DM Sans", "Rubik", "Space Grotesk", "Raleway", "Nunito",
                 "Playfair Display", "Lora", "Righteous", "Permanent Marker", "Bangers", "Luckiest Guy",
                 "Pacifico", "Allura", "Great Vibes", "Dancing Script", "Satisfy", "Caveat", "Kalam", "Lobster",
                 "Cairo", "Tajawal", "Almarai", "Changa", "Lalezar", "Amiri", "Aref Ruqaa", "Reem Kufi",
                 "Noto Sans", "Noto Kufi Arabic", "Noto Naskh Arabic"]

GROUPS = {  # how the caption options are grouped in the page
    "Text": ["font", "weight", "size", "color", "uppercase"],
    "Key word": ["highlight", "highlight_font", "highlight_weight", "highlight_size", "accent", "glow",
                 "glow_color", "glow_size"],
    "Numbers": ["number_font", "number_weight", "number_size"],
    "Outline, shadow and box": ["outline", "outline_color", "shadow", "shadow_color", "blur", "box", "box_color",
                                "box_padding", "shade"],
    "Layout and motion": ["layout", "position", "align", "safe_area", "animation"],
    "Timing": ["max_words", "max_chars", "break_pause"],
    "Arabic": ["font_arabic", "highlight_font_arabic", "highlight_size_arabic"],
}
COLOR_KEYS = {"color", "outline_color", "shadow_color", "box_color", "glow_color", "accent"}
FONT_KEYS = {"font", "highlight_font", "number_font", "font_arabic", "highlight_font_arabic"}
STYLE_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,30}$")


def _toml_value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    return json.dumps(str(v), ensure_ascii=False)  # JSON string escapes are valid TOML basic strings


def _same_path(a, b) -> bool:
    return bool(a) and bool(b) and os.path.normcase(os.path.normpath(str(a))) == os.path.normcase(os.path.normpath(str(b)))


def _alias(cfg: dict, model) -> str | None:
    """The [asr.models] name for a model file, if it has one."""
    return next((k for k, v in (cfg["asr"].get("models") or {}).items() if _same_path(v, model)), None)


def _kill(proc: subprocess.Popen) -> None:
    """Stop a kerf subprocess and the FFmpeg/whisper processes it started."""
    if proc.poll() is not None:
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
    else:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except OSError:
            proc.terminate()


class Job:
    """One `kerf ...` subprocess with its output lines."""

    def __init__(self, kind: str, label: str, argv: list[str], done=None):
        self.id = secrets.token_hex(4)
        self.kind, self.label, self.argv = kind, label, argv
        self.lines: list[str] = []
        self.code: int | None = None
        self.cancelled = False
        self.started = time.time()
        self.ended: float | None = None
        env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
        kw = {} if os.name == "nt" else {"start_new_session": True}
        self.proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     stdin=subprocess.DEVNULL, env=env, **kw)
        self._done = done
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        assert self.proc.stdout is not None
        for raw in self.proc.stdout:
            line = raw.decode("utf-8", "replace").rstrip()
            if line:
                self.lines.append(line)
        code = self.proc.wait()
        if self._done and code == 0 and not self.cancelled:
            try:
                self._done()
            except Exception as e:  # noqa: BLE001 - reported in the log
                self.lines.append(f"error: {e}")
                code = 1
        self.ended = time.time()
        self.code = code

    def cancel(self) -> None:
        self.cancelled = True
        _kill(self.proc)

    def view(self, since: int = 0) -> dict:
        return {"id": self.id, "kind": self.kind, "label": self.label, "running": self.code is None,
                "code": self.code, "cancelled": self.cancelled, "lines": self.lines[since:],
                "next": len(self.lines), "elapsed": round((self.ended or time.time()) - self.started, 1)}


class Session:
    """The video being edited and where its files are."""

    def __init__(self, video: Path, out: str | None):
        self.video = video.resolve()
        self.out_dir = Path(out).resolve() if out else self.video.parent
        self.work = self.out_dir / f"{self.video.stem}.kerf"
        self.base = self.out_dir / f"{self.video.stem}_clean"
        self.info = media.probe(self.video)

    def sib(self, suffix: str) -> Path:
        return self.base.with_name(self.base.name + suffix)

    def clean_video(self) -> Path | None:
        for ext in (".mp4", ".m4a"):
            p = self.sib(ext)
            if p.is_file():
                return p
        return None

    def transcript(self) -> tuple[list[Island], dict | None]:
        p = self.work / "transcript.json"
        if not p.is_file():
            return [], None
        data = json.loads(p.read_text(encoding="utf-8"))
        islands = [Island(i["id"], i["start"], i["end"], i["peak_db"], [Word(**w) for w in i["words"]])
                   for i in data["islands"]]
        return islands, data.get("key")

    def plan(self) -> dict | None:
        p = self.work / "plan.json"
        if not p.is_file():
            return None
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            return None
        return data if Path(data.get("source", "")).name == self.video.name else None


class App:
    def __init__(self, config_path: str | None, out: str | None):
        self.config_path = config_path
        self.out = out
        self.token = secrets.token_urlsafe(18)
        self.session: Session | None = None
        self.job: Job | None = None
        self.lock = threading.Lock()
        self.tmp = Path(tempfile.mkdtemp(prefix="kerf-ui-"))
        self._previews = 0

    # ------------------------------------------------------------ helpers

    def cfg(self) -> dict:
        return config.load(self.config_path)  # read again each time: styles saved from the page show up

    def kerf(self, *args: str) -> list[str]:
        return [sys.executable, "-m", "kerfcut", *(["-c", self.config_path] if self.config_path else []), *args]

    def media_url(self, path: Path) -> str:
        return f"/media?k={self.token}&p={quote(str(path))}&v={int(path.stat().st_mtime)}"

    def need_session(self) -> Session:
        if not self.session:
            raise ValueError("open a video first")
        return self.session

    def open(self, path: str) -> dict:
        p = Path(path.strip().strip('"')).expanduser()
        if not p.is_file():
            raise ValueError(f"no such file: {p}")
        if p.suffix.lower() not in VIDEO_EXT | AUDIO_EXT:
            raise ValueError(f"{p.name} doesn't look like a video or audio file")
        self.session = Session(p, self.out)
        return self.state()

    # ------------------------------------------------------------ read

    def config_view(self) -> dict:
        from .. import fonts
        from ..llm import PROVIDERS as LLM

        cfg = self.cfg()
        user = cfg.get("styles") or {}
        styles = [{"name": n, "desc": d, "yours": False} for n, (d, _) in PRESETS.items()]
        styles += [{"name": n, "desc": f"yours, based on {v.get('base') or (n if n in PRESETS else 'glow')}",
                    "yours": True} for n, v in user.items() if n not in PRESETS]
        group_of = {k: g for g, keys in GROUPS.items() for k in keys}
        options = [{"key": k, "kind": kind, "choices": list(ch) if ch else None, "help": text,
                    "group": group_of.get(k, "More"), "color": k in COLOR_KEYS, "font": k in FONT_KEYS, "many": k in ROTATING}
                   for k, kind, ch, text in option_specs()]
        installed = sorted({f.name for f in fonts.faces([fonts.FONTS_DIR] + fonts.user_dirs(cfg))})
        aliases = {k: str(v) for k, v in (cfg["asr"].get("models") or {}).items()}
        # config.load has already swapped an alias for its file: show the alias name again
        current = _alias(cfg, cfg["asr"].get("model")) or cfg["asr"].get("model")
        local_llm = {"none", "ollama", "lmstudio"}
        llms = [{"name": p, "ready": p in local_llm or bool(config.api_key(p)) or
                 (p == "openai-compatible" and bool(cfg["llm"].get("base_url")))} for p in LLM]
        return {
            "version": __version__, "styles": styles, "style": cfg["captions"].get("style") or "glow",
            "groups": list(GROUPS) + ["More"], "options": options,
            "fonts": installed + [f for f in POPULAR_FONTS if f not in installed],
            "asr": {"provider": cfg["asr"]["provider"], "model": current or "", "aliases": aliases,
                    "language": cfg["asr"]["language"], "prompt": cfg["asr"]["prompt"]},
            "llm": {"provider": cfg["llm"]["provider"] or "none", "providers": llms},
            "languages": LANGUAGES,
            "cut": {k: cfg["cut"][k] for k in ("pre_pad", "post_pad", "merge_gap")},
        }

    def style_values(self, name: str) -> dict:
        cfg = self.cfg()
        cfg["captions"]["style"] = name
        st = resolve_style(cfg)
        return {"name": name, "values": {f.name: getattr(st, f.name) for f in fields(Style) if f.name != "name"}}

    def state(self) -> dict:
        s = self.session
        if not s:
            return {"video": None}
        cfg = self.cfg()
        info = s.info
        islands, key = self.transcript()
        plan = s.plan()
        decisions: dict[int, Decision] = {}
        source = None
        if islands:
            ids = {i.id for i in islands}
            if plan and {d["island_id"] for d in plan.get("decisions", [])} == ids:
                decisions = {d["island_id"]: Decision(**d) for d in plan["decisions"]}
                source = "plan"
            else:
                decisions = {d.island_id: d for d in takes.rule_decisions(islands, cfg)}
                source = "rules"
        rendered = (plan or {}).get("rendered") or []
        outs = []
        for key_, label, suffix in [("cut", "Clean cut", ".mp4"), ("cut", "Clean cut (audio)", ".m4a"),
                                    ("captioned", "Captioned video", "_captioned.mp4"),
                                    ("overlay", "Transparent captions", "_captions.mov"),
                                    ("overlay", "Transparent captions", "_captions.webm"),
                                    ("srt", "Subtitles (.srt)", ".srt"), ("ass", "Styled captions (.ass)", ".ass"),
                                    ("edl", "Cut list for Premiere / Resolve (.edl)", "_cuts.edl"),
                                    ("log", "What was cut, and why (.md)", "_cuts.md")]:
            p = s.sib(suffix)
            if p.is_file():
                st = p.stat()
                outs.append({"key": key_, "label": label, "name": p.name, "path": str(p), "size": st.st_size,
                             "mtime": st.st_mtime, "url": self.media_url(p),
                             "playable": p.suffix.lower() in PLAYABLE and key_ in ("cut", "captioned")})
        return {
            "video": {"path": str(s.video), "name": s.video.name, "url": self.media_url(s.video),
                      "duration": info["duration"], "width": info.get("width"), "height": info.get("height"),
                      "has_video": info["has_video"], "fps": info.get("fps")},
            "out_dir": str(s.out_dir),
            "phrases": [{"id": i.id, "start": i.start, "end": i.end, "db": round(i.peak_db), "text": i.text,
                         "keep": decisions[i.id].keep if i.id in decisions else True,
                         "reason": decisions[i.id].reason if i.id in decisions else ""} for i in islands],
            "decided_by": source,
            "analysis": None if not key else {
                "provider": key.get("provider"), "language": key.get("language"),
                "model": _alias(cfg, key.get("model")) or Path(str(key.get("model") or "")).name or "default"},
            "rendered_ids": sorted({i for seg in rendered for i in seg.get("island_ids", [])}),
            "outputs": outs,
        }

    def transcript(self) -> tuple[list[Island], dict | None]:
        """The session's phrases as the kerf commands see them: with the remembered corrections."""
        islands, key = self.need_session().transcript()
        memory = Memory.load(config.load(self.config_path))
        for i in islands:
            i.words = memory.apply(i.words)
        return islands, key

    def words(self, body: dict | None = None) -> dict:
        """The corrections memory; `body` can add a fix or remove some."""
        memory = Memory.load(config.load(self.config_path))
        if body:
            if not memory.path:
                raise ValueError("the corrections memory is off in your config")
            for heard in body.get("remove") or []:
                memory.remove(str(heard))
            if body.get("heard") or body.get("right"):
                memory.add(str(body.get("heard") or ""), str(body.get("right") or ""))
            memory.save()
        return {"fixes": [list(f) for f in memory.fixes.values()], "file": str(memory.path or "")}

    def cues(self) -> dict:
        """The finished captions, with the words restyled by hand if the last render came from the Text tab."""
        s = self.need_session()

        def load(p: Path) -> list[dict]:
            if not p.is_file():
                return []
            out = []
            for a, b, body in srt_cues(p.read_text(encoding="utf-8-sig")):
                toks, keys, looks = read_marks(body)
                if toks:
                    out.append({"start": a, "end": b, "text": " ".join(toks), "keys": keys, "looks": looks})
            return out

        current, edited = load(s.sib(".srt")), load(s.sib("_edited.srt"))
        # the edited file only counts while it describes the captions on disk
        mine = bool(edited) and [c["text"] for c in edited] == [c["text"] for c in current]
        return {"cues": edited if mine else current, "edited": mine}

    @staticmethod
    def _cue_line(c: dict) -> str:
        words = str(c.get("text") or "").replace("<", "").replace(">", "").split()
        looks = {}
        for i, look in (c.get("looks") or {}).items():
            own = {k: str(v).strip() for k, v in look.items() if k in ("color", "font") and str(v or "").strip()}
            if "color" in own:
                parse_color(own["color"])
            if own and int(i) < len(words):
                looks[int(i)] = own
        return mark(words, [int(k) for k in c.get("keys") or []], looks)

    def ls(self, d: str) -> dict:
        if not d:
            d = str(self.session.video.parent) if self.session else str(Path.cwd())
        if d == "::drives" and os.name == "nt":
            drives = [f"{c}:\\" for c in string.ascii_uppercase if os.path.exists(f"{c}:\\")]
            return {"dir": "This PC", "parent": None,
                    "entries": [{"name": x, "path": x, "kind": "dir"} for x in drives]}
        p = Path(d).expanduser()
        if p.is_file():
            p = p.parent
        if not p.is_dir():
            raise ValueError(f"no such folder: {p}")
        entries = []
        try:
            items = list(p.iterdir())
        except OSError as e:
            raise ValueError(f"can't open {p}: {e.strerror}") from None
        for c in sorted(items, key=lambda c: c.name.lower()):
            if c.name.startswith((".", "$")) or c.name.endswith(".kerf"):
                continue
            try:
                if c.is_dir():
                    entries.append({"name": c.name, "path": str(c), "kind": "dir"})
                elif c.suffix.lower() in VIDEO_EXT | AUDIO_EXT:
                    entries.append({"name": c.name, "path": str(c), "size": c.stat().st_size,
                                    "kind": "video" if c.suffix.lower() in VIDEO_EXT else "audio"})
            except OSError:
                continue
        entries.sort(key=lambda e: e["kind"] != "dir")
        parent = str(p.parent) if p.parent != p else ("::drives" if os.name == "nt" else None)
        return {"dir": str(p), "parent": parent, "entries": entries}

    # ------------------------------------------------------------ jobs

    def _style_args(self, style: dict | None) -> list[str]:
        """Validated --style/--option flags from the page's {name, options}."""
        if not style:
            return []
        name = str(style.get("name") or "")
        opts = style.get("options") or {}
        kinds = {k: kind for k, kind, _, _ in option_specs()}
        for k in opts:
            if k not in OPTIONS:
                raise ValueError(f"unknown caption option '{k}'")
        cfg = self.cfg()
        if name:
            cfg["captions"]["style"] = name
        cfg["captions"].update(opts)
        resolve_style(cfg)  # a bad colour or number fails here with a clear message, before anything runs
        out = [f"--style={name}"] if name else []
        for k, v in opts.items():
            flag = "--" + k.replace("_", "-")
            if kinds[k] == "bool":
                out.append(flag if v in (True, "true", "1", 1) else "--no-" + k.replace("_", "-"))
            else:
                out.append(f"{flag}={v}")
        return out

    @staticmethod
    def _asr_args(key: dict | None) -> list[str]:
        """The exact speech settings of the cached transcript, so a render never transcribes again."""
        if not key:
            return []
        out = [f"--asr={key['provider']}", f"--language={key.get('language') or 'auto'}",
               f"--prompt={key.get('prompt') or ''}"]
        if key.get("model"):
            out.append(f"--model={key['model']}")
        return out

    def _takes_args(self, keep: list[int] | None) -> list[str]:
        s = self.need_session()
        islands, _ = s.transcript()
        if keep is None:
            return []
        keep_set = {int(i) for i in keep}
        ids = {i.id for i in islands}
        out = ["--llm=none"]  # the page's choices are final: no model call on render
        if keep_set & ids:
            out.append(f"--keep={takes.format_ids(keep_set & ids)}")
        if ids - keep_set:
            out.append(f"--drop={takes.format_ids(ids - keep_set)}")
        return out

    def start(self, body: dict) -> dict:
        s = self.need_session()
        kind = body.get("kind")
        with self.lock:
            if self.job and self.job.code is None:
                raise ValueError("another job is running: wait for it or stop it")
            out = ["-o", str(s.out_dir)]
            _, key = s.transcript()
            script = str(body.get("script") or "").strip().strip('"')
            if script and not Path(script).is_file():
                raise ValueError(f"script file not found: {script}")
            scr = [f"--script={script}"] if script else []
            overlay = body.get("overlay") or ""
            if overlay and overlay not in ("mov", "webm"):
                raise ValueError("overlay must be mov or webm")
            ov = [f"--overlay={overlay}"] if overlay else []
            done = None
            if kind == "analyze":
                a = body.get("asr") or {}
                argv = ["clean", str(s.video), *out, "--plan-only"]
                if a.get("model"):
                    argv.append(f"--model={a['model']}")
                argv += [f"--language={a.get('language') or 'auto'}", f"--prompt={a.get('prompt') or ''}",
                         f"--llm={a.get('llm') or 'none'}"]
                if a.get("fresh"):
                    argv.append("--fresh")
                label = "Finding phrases and takes"
                argv += scr
            elif kind == "cut":
                argv = ["clean", str(s.video), *out, *self._asr_args(key), *self._takes_args(body.get("keep"))]
                label = "Rendering the cut"
            elif kind == "captions":
                argv = ["run", str(s.video), *out, *self._asr_args(key), *self._takes_args(body.get("keep")),
                        *self._style_args(body.get("style")), *ov, *scr]
                if not body.get("burn", True):
                    argv.append("--no-burn")
                label = "Rendering the cut and captions"
                done = lambda: s.sib("_edited.srt").unlink(missing_ok=True)  # noqa: E731 - captions start afresh
            elif kind == "retext":
                clean = s.clean_video()
                if not clean:
                    raise ValueError("render the cut with captions first")
                cues = body.get("cues") or []
                if not cues:
                    raise ValueError("no captions to save")
                edited = s.sib("_edited.srt")
                edited.write_text("\n".join(
                    f"{n}\n{srt_time(float(c['start']))} --> {srt_time(float(c['end']))}\n"
                    f"{self._cue_line(c)}\n" for n, c in enumerate(cues, 1)
                    if str(c.get("text", "")).strip()), encoding="utf-8")
                argv = ["captions", str(clean), *out, f"--srt={edited}", *self._style_args(body.get("style")), *ov]
                if body.get("learn") is False:
                    argv.append("--no-memory")
                if body.get("burn", True) and clean.suffix == ".mp4":
                    argv.append("--burn")
                label = "Re-rendering captions with your text"
            else:
                raise ValueError(f"unknown job '{kind}'")
            self.job = Job(kind, label, self.kerf(*argv), done)
            return self.job.view()

    def preview(self, body: dict) -> dict:
        s = self.need_session()
        style_args = self._style_args(body.get("style"))
        at = max(0.0, float(body.get("at") or 0))
        target = s.video
        words: list[str] = []
        if body.get("on") == "clean" and s.clean_video() and s.info["has_video"]:
            target = s.clean_video()
            plan = s.plan() or {}
            words = [w["text"] for w in plan.get("words", []) if w["end"] >= at][:8]
        else:
            islands, _ = self.transcript()
            isl = next((i for i in islands if i.words and i.end >= at), None)
            if isl:
                words = [w.text for w in isl.words if w.end >= at] or [w.text for w in isl.words]
        self._previews += 1
        folder = self.tmp / f"p{self._previews}"
        folder.mkdir()
        for old in sorted(self.tmp.glob("p*"), key=lambda p: p.stat().st_mtime)[:-8]:
            shutil.rmtree(old, ignore_errors=True)
        argv = ["preview", str(target), "-o", str(folder), f"--at={at:.2f}", *style_args]
        if words:
            argv.append(f"--text={' '.join(words[:12])}")
        clip = bool(body.get("clip"))
        if clip:
            argv.append("--clip")
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        proc = subprocess.run(self.kerf(*argv), capture_output=True, env=env, timeout=180)
        png = folder / f"{target.stem}_preview.{'mp4' if clip else 'png'}"
        if proc.returncode or not png.is_file():
            err = proc.stderr.decode("utf-8", "replace").strip().splitlines()
            raise ValueError(err[-1] if err else "preview failed")
        return {"url": self.media_url(png), "clip": clip, "text": " ".join(words[:12])}

    def save_style(self, body: dict) -> dict:
        name = str(body.get("name") or "").strip()
        if not STYLE_NAME.match(name):
            raise ValueError("style names use letters, digits, - and _ (e.g. brand or my-reels)")
        cfg = self.cfg()
        if name in PRESETS or name in (cfg.get("styles") or {}):
            raise ValueError(f"there is already a style called '{name}': pick another name")
        base = str(body.get("base") or "glow")
        opts = body.get("options") or {}
        self._style_args({"name": base, "options": opts})  # validates everything
        path = Path(self.config_path) if self.config_path else config.CONFIG_LOCATIONS[0]
        path.parent.mkdir(parents=True, exist_ok=True)
        before = path.read_text(encoding="utf-8") if path.is_file() else ""
        block = [f"\n[styles.{name}]  # saved from kerf ui", f"base = {_toml_value(base)}"]
        kinds = {k: kind for k, kind, _, _ in option_specs()}
        for k, v in opts.items():
            if kinds[k] == "bool":
                v = v in (True, "true", "1", 1)
            elif kinds[k] == "int":
                v = int(v)
            elif kinds[k] == "float":
                v = float(v)
            block.append(f"{k} = {_toml_value(v)}")
        path.write_text(before.rstrip("\n") + ("\n" if before else "") + "\n".join(block) + "\n", encoding="utf-8")
        try:
            config.load(str(path))
        except Exception as e:  # noqa: BLE001 - never leave a broken config behind
            path.write_text(before, encoding="utf-8")
            raise ValueError(f"couldn't save the style: {e}") from None
        return {"saved": name, "file": str(path)}

    def reveal(self, path: str) -> dict:
        p = Path(path)
        if not p.exists():
            raise ValueError(f"no such file: {p}")
        if os.name == "nt":
            subprocess.Popen(["explorer", f"/select,{p}"])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", str(p)])
        else:
            subprocess.Popen(["xdg-open", str(p.parent)])
        return {"ok": True}

    def command(self, body: dict) -> dict:
        """The same edit as a command line, to learn the flags or script it."""
        s = self.need_session()
        _, key = s.transcript()
        asr = self._asr_args(key)
        alias = _alias(self.cfg(), (key or {}).get("model"))
        if alias:  # the short name reads better and still points at the same file
            asr = [a if not a.startswith("--model=") else f"--model={alias}" for a in asr]
        asr = [a for a in asr if a != "--prompt="]
        argv = ["kerf", "run", str(s.video), *asr, *self._takes_args(body.get("keep")),
                *self._style_args(body.get("style"))]
        if body.get("overlay"):
            argv.append(f"--overlay={body['overlay']}")
        if not body.get("burn", True):
            argv.append("--no-burn")
        quoted = [a if re.fullmatch(r"[\w./:=,#%+-]+", a) else '"' + a.replace('"', '\\"') + '"' for a in argv]
        return {"command": " ".join(quoted)}


class Handler(BaseHTTPRequestHandler):
    server_version = "kerf-ui"
    app: App
    hosts: set[str]

    def log_message(self, fmt, *args):  # keep the terminal quiet
        pass

    # ------------------------------------------------------------ plumbing

    def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, data, code: int = 200) -> None:
        self._send(code, json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _guard(self) -> bool:
        if self.headers.get("Host", "") not in self.hosts:
            self._send(403, b"forbidden", "text/plain")
            return False
        return True

    def _api_allowed(self) -> bool:
        if not secrets.compare_digest(self.headers.get("X-Kerf-Token", ""), self.app.token):
            self._json({"error": "reload the page (the editor was restarted)"}, 403)
            return False
        return True

    def _run(self, fn) -> None:
        try:
            self._json(fn())
        except (ValueError, FileNotFoundError, media.MediaError, subprocess.TimeoutExpired) as e:
            self._json({"error": str(e)}, 400)
        except Exception as e:  # noqa: BLE001 - shown in the page instead of a dead request
            self._json({"error": f"{type(e).__name__}: {e}"}, 500)

    def _file(self, path: Path, download: bool) -> None:
        if not path.is_file() or path.suffix.lower() not in SERVE_EXT:
            self._send(404, b"not found", "text/plain")
            return
        size = path.stat().st_size
        ext = path.suffix.lower()
        ctype = "text/plain; charset=utf-8" if ext in TEXT_EXT else (
            mimetypes.guess_type(path.name)[0] or "application/octet-stream")
        if ext == ".mov":
            ctype = "video/mp4"  # lets browsers try H.264 .mov files; ProRes simply won't play
        start, end, code = 0, size - 1, 200
        m = re.match(r"bytes=(\d*)-(\d*)$", self.headers.get("Range", "").strip())
        if m and size:
            if m.group(1):
                start = int(m.group(1))
                end = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
            elif m.group(2):
                start = max(0, size - int(m.group(2)))
            if start > end or start >= size:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
            code = 206
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Cache-Control", "no-store")
        if code == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        if download:
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(path.name)}")
        self.end_headers()
        if self.command == "HEAD":
            return
        try:
            with open(path, "rb") as fh:
                fh.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = fh.read(min(262144, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except (ConnectionError, OSError):
            pass  # the browser stopped reading (seeking in a video does this all the time)

    # ------------------------------------------------------------ routes

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if not self._guard():
            return
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        app = self.app
        if u.path in ("/", "/index.html"):
            page = (HERE / "index.html").read_text(encoding="utf-8").replace("__KERF_TOKEN__", app.token)
            self._send(200, page.encode("utf-8"), "text/html; charset=utf-8")
        elif u.path == "/media":
            if not secrets.compare_digest(q.get("k", ""), app.token):
                self._send(403, b"forbidden", "text/plain")
                return
            self._file(Path(q.get("p", "")), q.get("dl") == "1")
        elif u.path.startswith("/api/"):
            if not self._api_allowed():
                return
            route = u.path[5:]
            if route == "config":
                self._run(app.config_view)
            elif route == "state":
                self._run(app.state)
            elif route == "style":
                self._run(lambda: app.style_values(q.get("name", "glow")))
            elif route == "cues":
                self._run(app.cues)
            elif route == "words":
                self._run(app.words)
            elif route == "ls":
                self._run(lambda: app.ls(q.get("dir", "")))
            elif route == "job":
                self._run(lambda: app.job.view(int(q.get("since", 0))) if app.job else {"id": None})
            else:
                self._json({"error": "not found"}, 404)
        else:
            self._send(404, b"not found", "text/plain")

    def do_POST(self):
        if not self._guard() or not self._api_allowed():
            return
        n = int(self.headers.get("Content-Length") or 0)
        if n > 20_000_000:
            self._json({"error": "request too large"}, 413)
            return
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            self._json({"error": "bad JSON"}, 400)
            return
        app = self.app
        route = urlparse(self.path).path[5:]
        routes = {
            "open": lambda: app.open(str(body.get("path", ""))),
            "job": lambda: app.start(body),
            "cancel": lambda: (app.job.cancel() if app.job else None) or {"ok": True},
            "preview": lambda: app.preview(body),
            "save-style": lambda: app.save_style(body),
            "reveal": lambda: app.reveal(str(body.get("path", ""))),
            "command": lambda: app.command(body),
            "words": lambda: app.words(body),
        }
        if route in routes:
            self._run(routes[route])
        else:
            self._json({"error": "not found"}, 404)


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"  # on Windows it would let two servers share a port

    def handle_error(self, request, client_address) -> None:
        if not isinstance(sys.exc_info()[1], ConnectionError):  # a closed tab is not an error
            super().handle_error(request, client_address)


def make_server(app: App, port: int) -> tuple[ThreadingHTTPServer, int]:
    last: OSError | None = None
    for p in [port + n for n in range(20)] + [0]:
        try:
            httpd = _Server(("127.0.0.1", p), Handler)
        except OSError as e:
            last = e
            continue
        real = httpd.server_address[1]
        handler = type("BoundHandler", (Handler,), {"app": app,
                                                     "hosts": {f"127.0.0.1:{real}", f"localhost:{real}"}})
        httpd.RequestHandlerClass = handler
        return httpd, real
    raise RuntimeError(f"no free port for the editor: {last}")


def serve(cfg: dict, config_path: str | None, video: str | None, out: str | None, port: int = 8765,
          open_browser: bool = True) -> int:
    app = App(config_path, out)
    if video:
        app.open(video)
    httpd, real = make_server(app, port)
    url = f"http://127.0.0.1:{real}/"
    print(f"kerf ui: {url}   (local only; Ctrl+C to stop)", flush=True)
    if open_browser:
        threading.Timer(0.3, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if app.job and app.job.code is None:
            app.job.cancel()
        httpd.server_close()
        shutil.rmtree(app.tmp, ignore_errors=True)
    return 0


__all__ = ["serve", "App", "make_server"]
