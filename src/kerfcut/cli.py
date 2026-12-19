"""kerf: cut silences and bad takes, then caption the result.

  kerf doctor                        check tools, models, fonts, keys, skills
  kerf transcribe VIDEO              speech phrases with words (cached)
  kerf clean VIDEO                   cut silences + retakes -> VIDEO_clean.mp4, cut log, EDL
  kerf captions VIDEO                captions for a video as it is -> .ass/.srt (+ --burn, --overlay)
  kerf run VIDEO                     clean, then caption the clean cut (no second transcription)
  kerf preview VIDEO                 a still of the captions, a moving clip, or several styles side by side
  kerf check VIDEO                   one small image with several moments of a finished video
  kerf styles [NAME]                 caption looks and every option
  kerf ui [VIDEO]                    the editor in your browser: takes, caption look, text, export
  kerf words [add | remove]          corrections kerf remembers (it learns them when you fix captions)
  kerf fonts [add NAME | list]       caption fonts: any Google Fonts family, or your own files
  kerf skills [install | uninstall]  agent skills for Claude Code, Copilot, Gemini, Antigravity...
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import shutil
import sys
from pathlib import Path

from . import __version__, config, media
from .captions import apply_script, groups_from_srt, label_event, make_groups, read_srt, write_ass, write_srt
from .captions.style import OPTIONS, PRESETS, ROTATING, Style, alternatives, describe, option_specs
from .captions.style import resolve as resolve_style
from .export import write_edl
from .memory import Memory, pairs_from_srt, show
from .models import Island, Word, to_dict
from .pipeline import plan, takes
from .pipeline.transcribe import analyze, transcribe_islands


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- shared steps

def _work_dir(video: Path, out_dir: Path) -> Path:
    w = out_dir / f"{video.stem}.kerf"
    w.mkdir(parents=True, exist_ok=True)
    return w


def _cache_key(video: Path, cfg: dict) -> dict:
    st = video.stat()
    a = cfg["asr"]
    return {"size": st.st_size, "mtime": int(st.st_mtime), "provider": a["provider"], "model": a["model"],
            "language": a["language"], "prompt": a["prompt"], "mode": a["mode"],
            "threshold": cfg["cut"]["threshold_db"], "min_gap": cfg["cut"]["min_gap"]}


def transcribe_source(video: Path, cfg: dict, work: Path, fresh: bool = False):
    """Islands with words for `video`, with the remembered corrections made. The cache keeps the words as
    heard, so a new correction needs no new transcription."""
    islands, th = _hear(video, cfg, work, fresh)
    memory = Memory.load(cfg)
    n = 0
    for i in islands:
        fixed = memory.apply(i.words)
        n += [w.text for w in fixed] != [w.text for w in i.words]
        i.words = fixed
    if n:
        log(f"your remembered corrections fixed {n} phrase{'s' if n > 1 else ''}")
    return islands, th


def _hear(video: Path, cfg: dict, work: Path, fresh: bool):
    """Islands with words as the speech model wrote them, reusing the cache when nothing relevant changed."""
    wav = work / "source16k.wav"
    if not wav.exists() or fresh:
        log("extracting audio")
        media.extract_wav(video, wav)
    x, sr, db, th, islands = analyze(wav, cfg)
    cache = work / "transcript.json"
    key = _cache_key(video, cfg)
    if cache.exists() and not fresh:
        data = json.loads(cache.read_text(encoding="utf-8"))
        if data.get("key") == key:
            log(f"using cached transcript ({len(data['islands'])} phrases)")
            isl = [Island(i["id"], i["start"], i["end"], i["peak_db"], [Word(**w) for w in i["words"]])
                   for i in data["islands"]]
            return isl, th
    from .asr import get_asr
    asr = get_asr(cfg)
    log(f"{len(islands)} speech phrases (speech line {th:.0f} dB); transcribing with {asr.name}")
    islands = transcribe_islands(x, sr, islands, asr, cfg, work, progress=log)
    cache.write_text(json.dumps({"key": key, "islands": to_dict(islands)}, ensure_ascii=False, indent=1),
                     encoding="utf-8")
    return islands, th


def print_table(islands, decisions=None):
    dec = {d.island_id: d for d in decisions or []}
    for i in islands:
        d = dec.get(i.id)
        mark = "" if d is None else ("KEEP " if d.keep else "drop ")
        why = f"   <- {d.reason}" if d is not None and not d.keep else ""
        print(f"{mark}#{i.id:<3} {i.start:7.2f}-{i.end:7.2f}  {i.peak_db:5.0f} dB  {i.text}{why}")


def _brief(args) -> bool:
    """Short output for coding agents (and pipes), where every line costs tokens; --full for all of it."""
    return not getattr(args, "full", False) and not sys.stdout.isatty()


def print_brief_table(islands, decisions):
    """The same decisions in a fraction of the text: kept phrases whole, false starts shortened, the rest as ids."""
    dec = {d.island_id: d for d in decisions}
    noise: dict[str, list[int]] = {}
    for i in islands:
        d = dec[i.id]
        if d.keep:
            print(f"KEEP #{i.id} {i.start:.1f}s {i.text}")
        elif not i.text or re.match(r"production cue|off-mic|inside a retake", d.reason):
            why = d.reason if d.reason.startswith("inside") else re.sub(r" \(.*", "", d.reason)
            noise.setdefault(why, []).append(i.id)
        else:
            text = i.text if len(i.text) <= 34 else i.text[:32].rstrip() + "…"
            print(f"drop #{i.id} {text} <- {re.sub(r', retaken at .*?(?= [(]|$)', '', d.reason)}")
    for why, ids in noise.items():
        print(f"drop {takes.format_ids(ids)} <- {why}")


def _frame_size(cfg: dict, info: dict) -> tuple[int, int]:
    c = cfg["captions"]
    if c.get("width") and c.get("height"):
        return int(c["width"]), int(c["height"])
    if info.get("has_video") and info.get("width"):
        return int(info["width"]), int(info["height"])
    return 1080, 1920


def _sibling(base: Path, suffix: str) -> Path:
    """base + suffix, keeping dots in the name ('my.talk_clean' + '.ass')."""
    return base.with_name(base.name + suffix)


def _read_words(path: Path) -> list[Word]:
    if not path.is_file():
        return []
    return [Word(**w) for w in json.loads(path.read_text(encoding="utf-8"))]


def _script_text(args) -> str:
    p = getattr(args, "script", None)
    return Path(p).read_text(encoding="utf-8-sig") if p else ""


def _ruler(cfg: dict):
    """Measures word positions with libass, for the looks that need them."""
    from .captions.ruler import measure
    from .fonts import fonts_dir
    return lambda header, pos, width, runs: measure(header, pos, width, runs, fonts_dir(cfg))


def write_captions(groups, words, base: Path, cfg: dict, style: Style, total: float, size: tuple[int, int],
                   video: Path | None = None, burn: bool = False, overlay: str | None = None, fps: float = 30.0,
                   srt: bool = True) -> list[Path]:
    from .fonts import FontBook, fonts_dir
    fonts = FontBook(style.font_specs(), cfg, progress=log)
    ass = _sibling(base, ".ass")
    ass.write_text(write_ass(groups, style, size, fonts, total, ruler=_ruler(cfg)), encoding="utf-8-sig")
    out = [ass]
    if srt:
        out.append(_sibling(base, ".srt"))
        out[-1].write_text(write_srt(groups), encoding="utf-8")
    wj = _sibling(base, ".words.json")  # word timings: lets an edited .srt keep them
    wj.write_text(json.dumps(to_dict(words), ensure_ascii=False, indent=0), encoding="utf-8")
    out.append(wj)
    fd = fonts_dir(cfg)
    if burn and video:
        log("burning captions")
        out.append(media.burn_subtitles(video, ass, _sibling(base, "_captioned.mp4"), fd))
    if overlay:
        log(f"rendering the transparent overlay ({overlay})")
        out.append(media.render_overlay(ass, _sibling(base, f"_captions.{overlay}"), size, total, fps, fd))
    log(f"{len(groups)} captions, style '{style.name}'")
    return out


def captions_from_words(words: list[Word], base: Path, cfg: dict, total: float, size: tuple[int, int],
                        video: Path | None = None, burn: bool = False, overlay: str | None = None,
                        fps: float = 30.0, cuts: list[float] | None = None, script: str = "",
                        breaks: list[float] | None = None) -> list[Path]:
    style = resolve_style(cfg)
    if script:
        words, n = apply_script(words, script)
        log(f"script spelling applied to {n} words")
    groups = make_groups(words, style.max_words, style.max_chars, style.break_pause, total=total, cuts=cuts,
                         highlight=style.highlight, breaks=breaks)
    return write_captions(groups, words, base, cfg, style, total, size, video, burn, overlay, fps)


# ---------------------------------------------------------------- commands

def cmd_doctor(args, cfg) -> int:
    if _brief(args):
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = _doctor(args, cfg)
        a = cfg["asr"]
        if code:
            print("\n".join(x.strip() for x in buf.getvalue().splitlines() if "PROBLEM" in x or "MISSING" in x))
        else:
            print(f"ok: kerf {__version__}, {a['provider']}, model aliases: {', '.join(a.get('models') or {}) or '-'}, "
                  f"language {a['language']}, style {cfg['captions']['style']}")
        return code
    return _doctor(args, cfg)


def _doctor(args, cfg) -> int:
    ok = True
    print(f"kerfcut {__version__}")
    for b in ("ffmpeg", "ffprobe"):
        p = shutil.which(b)
        ok &= bool(p)
        print(f"  {'ok ' if p else 'MISSING'} {b}: {p or 'install FFmpeg and put it on PATH'}")
    a, l = cfg["asr"], cfg["llm"]
    print(f"\nspeech-to-text: {a['provider']}  model={a['model'] or '(default)'}  language={a['language']}")
    if a.get("models"):
        print(f"  model aliases: {', '.join(a['models'])}")
    try:
        from .asr import get_asr
        get_asr(cfg)
        print("  ok  provider ready")
    except Exception as e:  # noqa: BLE001 - report any setup problem
        ok = False
        print(f"  PROBLEM {e}")
    print(f"\ntake picker: {l['provider']}" + (f"  model={l['model']}" if l["model"] else ""))
    if l["provider"] in ("", "none"):
        print("  ok  rules only (no model, no cost)")
    else:
        try:
            from .llm import get_llm
            get_llm(cfg)
            print("  ok  provider ready")
        except Exception as e:  # noqa: BLE001
            ok = False
            print(f"  PROBLEM {e}")
    print("\nAPI keys found in the environment (values never shown):")
    for prov, env in config.ENV_KEYS.items():
        print(f"  {'set ' if config.api_key(prov) else '  - '} {env}")
    from . import fonts
    try:
        st = resolve_style(cfg)
        print(f"\ncaption style: {st.name}  font={st.font}  keyword={st.highlight_font}  accent={st.accent}")
    except ValueError as e:
        ok = False
        print(f"\ncaption style: PROBLEM {e}")
    have = fonts.faces([fonts.FONTS_DIR])
    print(f"  fonts in {fonts.FONTS_DIR}: {len(have)}" + ("" if have else "  (run `kerf fonts`)"))
    from . import agent_skills
    installed = [str(d) for d, names in agent_skills.status() if names]
    print(f"\nagent skills: {', '.join(installed) if installed else 'not installed (run `kerf skills install`)'}")
    return 0 if ok else 1


def cmd_transcribe(args, cfg) -> int:
    video = Path(args.video)
    work = _work_dir(video, Path(args.out or video.parent))
    islands, _ = transcribe_source(video, cfg, work, args.fresh)
    if _brief(args):
        for i in islands:
            if i.text:
                print(f"#{i.id} {i.start:.1f}s {i.text}")
    else:
        print_table(islands)
    return 0


def _decide(islands, cfg, args):
    rules = takes.rule_decisions(islands, cfg)
    decisions = rules
    from .llm import get_llm
    llm = get_llm(cfg)
    if llm is not None:
        log(f"asking {llm.name} to pick takes ({len(islands)} phrases)")
        decisions = takes.llm_decisions(islands, llm, rules, _script_text(args))
    return takes.apply_overrides(decisions, takes.parse_ids(args.keep), takes.parse_ids(args.drop))


def _complete(render: Path, source: Path, duration: float) -> bool:
    """An earlier render that is newer than its source and has the expected length (not cut short)."""
    if not render.is_file() or render.stat().st_mtime < source.stat().st_mtime:
        return False
    try:
        return abs(media.probe(render)["duration"] - duration) < 0.15
    except (media.MediaError, KeyError, ValueError):
        return False


def cmd_clean(args, cfg, then_caption: bool = False) -> int:
    video = Path(args.video)
    out_dir = Path(args.out or video.parent)
    work = _work_dir(video, out_dir)
    info = media.probe(video)
    islands, _ = transcribe_source(video, cfg, work, args.fresh)
    decisions = _decide(islands, cfg, args)
    segments = plan.build_segments(islands, decisions, cfg, info["duration"])
    if not segments:
        log("nothing to keep: every phrase was dropped. Check the table and use --keep.")
        print_table(islands, decisions)
        return 2
    base = out_dir / f"{video.stem}_clean"
    words = plan.map_words(islands, segments)
    rendered = None  # the segments of the last render (a --plan-only run doesn't change them)
    if (work / "plan.json").is_file():
        try:
            rendered = json.loads((work / "plan.json").read_text(encoding="utf-8")).get("rendered")
        except (OSError, ValueError):
            pass

    def save_plan(rendered_segments):
        (work / "plan.json").write_text(json.dumps({
            "source": str(video), "segments": to_dict(segments), "decisions": to_dict(decisions),
            "words": to_dict(words), "rendered": rendered_segments}, ensure_ascii=False, indent=1),
            encoding="utf-8")

    save_plan(rendered)
    Path(f"{base}_cuts.md").write_text(plan.cut_log(video.name, islands, decisions, segments, info["duration"]),
                                       encoding="utf-8")
    Path(f"{base}_cuts.edl").write_text(write_edl(segments, video, cfg["cut"]["fps"], video.stem), encoding="utf-8")
    if not _brief(args):
        print_table(islands, decisions)
    elif args.plan_only:
        print_brief_table(islands, decisions)
    total = segments[-1].out_end
    log(f"\n{info['duration']:.1f} s -> {total:.1f} s in {len(segments)} pieces")
    if args.plan_only:
        log(f"plan written: {base}_cuts.md (no video rendered)")
        return 0
    size = (info["width"], info["height"]) if info["has_video"] else None
    ext = ".mp4" if info["has_video"] else ".m4a"
    clean = base.with_name(base.name + ext)
    now = json.loads(json.dumps(to_dict(segments)))
    if not args.fresh and rendered == now and _complete(clean, video, total):
        log(f"same cut as last time: reusing {clean}")
    else:
        log("rendering the cut")
        save_plan(None)  # a render that stops halfway must not count as done
        clean = media.render_cut(video, clean, segments, work, cfg["cut"]["fps"], size)
        log(f"wrote {clean}")
    save_plan(now)
    if then_caption:
        cuts = [s.out_start for s in segments[1:]]  # a caption never spans a jump in the picture
        outs = captions_from_words(words, base, cfg, total, _frame_size(cfg, info),
                                   clean if info["has_video"] else None, burn=not args.no_burn,
                                   overlay=args.overlay, fps=cfg["cut"]["fps"], cuts=cuts, script=_script_text(args),
                                   breaks=plan.phrase_breaks(islands, segments))
        for o in outs:
            log(f"wrote {o}")
    return 0


def _learn(cfg: dict, text: str, before: list[Word]) -> None:
    """Remember what was corrected by hand in an .srt since the last render."""
    memory = Memory.load(cfg)
    if not memory.path:
        return
    added, forgotten = memory.learn(pairs_from_srt(text, before))
    if added or forgotten:
        memory.save()
    for verb, fixes in (("remembered", added), ("forgot", forgotten)):
        for fix in fixes[:8]:
            log(f"{verb}: {show(fix)}")
        if len(fixes) > 8:
            log(f"{verb} {len(fixes) - 8} more (`kerf words`)")


def cmd_words(args, cfg) -> int:
    memory = Memory.load(cfg)
    if not memory.path:
        log("the corrections memory is off ([memory] enabled = false)")
        return 2
    if args.action == "list":
        for fix in memory.fixes.values():
            print(show(fix))
        if not memory.fixes:
            log("nothing remembered yet: fix a word in the editor's Text tab or in an .srt and render again")
        log(f"file: {memory.path}")
        return 0
    if args.action == "add":
        if not args.heard or not args.right:
            log('usage: kerf words add "as heard" "right"')
            return 2
        memory.add(args.heard, args.right)
    elif not args.heard or not memory.remove(args.heard):
        log('not in the list. usage: kerf words remove "as heard"')
        return 2
    memory.save()
    log("saved")
    return 0


def cmd_captions(args, cfg) -> int:
    video = Path(args.video)
    out_dir = Path(args.out or video.parent)
    info = media.probe(video)
    size, fps = _frame_size(cfg, info), info["fps"] or 30.0
    base = out_dir / video.stem
    target = video if info["has_video"] else None
    if args.srt:  # an edited .srt: its text and timing, no transcription
        srt = Path(args.srt)
        style = resolve_style(cfg)
        ref = _read_words(_sibling(srt.with_suffix(""), ".words.json")) or _read_words(_sibling(base, ".words.json"))
        text = srt.read_text(encoding="utf-8-sig")
        groups = groups_from_srt(text, ref, style.highlight)
        if not groups:
            log(f"no captions found in {srt}")
            return 2
        _learn(cfg, text, ref)
        words = [w for g in groups for w in g.words]
        same = srt.resolve() == _sibling(base, ".srt").resolve()  # never overwrite the file being read
        outs = write_captions(groups, words, base, cfg, style, info["duration"], size, target, args.burn,
                              args.overlay, fps, srt=not same)
    else:
        work = _work_dir(video, out_dir)
        islands, _ = transcribe_source(video, cfg, work, args.fresh)
        words = [w for i in islands for w in i.words]
        outs = captions_from_words(words, base, cfg, info["duration"], size, target, args.burn, args.overlay, fps,
                                   script=_script_text(args), breaks=plan.phrase_breaks(islands))
    for o in outs:
        log(f"wrote {o}")
    return 0


def _preview_words(video: Path, out_dir: Path, at: float, text: str | None, memory: Memory) -> tuple[list[str], str]:
    if text:
        return text.split(), "your text"
    sources = [(out_dir / f"{video.stem}.kerf" / "transcript.json", "transcript")]
    if video.stem.endswith("_clean"):  # a kerf cut: its words are in the source's plan
        sources.append((out_dir / f"{video.stem[:-6]}.kerf" / "plan.json", "plan"))
    for path, kind in sources:
        if not path.is_file():
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        if kind == "transcript":
            said = next((i["words"] for i in data["islands"] if i["words"] and i["end"] >= at), None)
            if said:
                return [w.text for w in memory.apply([Word(**w) for w in said])], "transcript"
        else:
            words = [w["text"] for w in data["words"] if w["end"] >= at]
            if words:
                return words[:8], "transcript"
    return "Your captions will look like this".split(), "sample text"


def cmd_preview(args, cfg) -> int:
    from .fonts import FontBook, fonts_dir
    video = Path(args.video)
    out_dir = Path(args.out or video.parent)
    info = media.probe(video)
    size = _frame_size(cfg, info)
    at = args.at if args.at is not None else round(info["duration"] / 3, 2)
    toks, source = _preview_words(video, out_dir, at, args.text, Memory.load(cfg))
    if source == "sample text":
        log("no transcript yet: showing sample text (run `kerf transcribe VIDEO` first, or pass --text)")
    words = [Word(t, round(0.3 * n, 2), round(0.3 * n + 0.28, 2)) for n, t in enumerate(toks[:12])]
    names = [n.strip() for n in args.styles.split(",") if n.strip()] if args.styles else [cfg["captions"]["style"]]
    if args.styles == "all":
        names = list(PRESETS)
    if args.clip and len(names) > 1:
        raise ValueError("--clip shows one style at a time")
    work = _work_dir(video, out_dir)
    fd = fonts_dir(cfg)
    stills = []
    for name in names:
        c2 = copy.deepcopy(cfg)
        c2["captions"]["style"] = name
        style = resolve_style(c2)
        groups = make_groups(words, style.max_words, style.max_chars, 99.0, highlight=style.highlight)
        if not args.clip:
            style.animation = "none"  # the settled look
            groups = groups[:1]
            groups[0].start, groups[0].end = 0.0, 30.0
        fonts = FontBook(style.font_specs(), c2, progress=log)
        ass = work / f"preview_{name}.ass"
        extra = [label_event(name, size)] if len(names) > 1 else []
        ass.write_text(write_ass(groups, style, size, fonts, 30.0, extra, _ruler(cfg)), encoding="utf-8-sig")
        if args.clip:
            mp4 = out_dir / f"{video.stem}_preview.mp4"
            length = min(groups[-1].end + 0.5, 6.0)
            at = max(0.0, min(at, info["duration"] - length))
            media.preview_clip(video if info["has_video"] else None, ass, mp4, at, length, size, args.width, fd)
            print(mp4)
            return 0
        png = out_dir / (f"{video.stem}_preview.png" if len(names) == 1 else f"{video.stem}_preview_{name}.png")
        media.preview_frame(video if info["has_video"] else None, ass, png, at, size, fd, args.width)
        stills.append(png)
    if len(stills) > 1:
        sheet = media.stack_images(stills, out_dir / f"{video.stem}_styles.png", max(180, min(360, 2160 // len(stills))))
        for p in stills:
            p.unlink(missing_ok=True)
        stills = [sheet]
    print(stills[0])
    return 0


def cmd_check(args, cfg) -> int:
    """Several moments of a finished video in one small image: one look instead of many full-size frames."""
    video = Path(args.video)
    info = media.probe(video)
    if not info["has_video"]:
        raise ValueError(f"{video.name} has no picture")
    n = max(1, min(args.frames, 12))
    times = [info["duration"] * (i + 0.5) / n for i in range(n)]
    cues = _sibling(video.with_suffix(""), ".srt")
    srt = cues if cues.is_file() else video.with_name(re.sub(r"_captioned$", "", video.stem) + ".srt")
    if srt.is_file():  # late in a caption: all its words are on screen
        spans = read_srt(srt.read_text(encoding="utf-8-sig"))
        if spans:
            picked = [spans[min(len(spans) - 1, int(len(spans) * (i + 0.5) / n))] for i in range(n)]
            times = [a + (b - a) * 0.85 for a, b, _ in picked]
    out = media.frame_sheet(video, times, Path(args.out or video.parent) / f"{video.stem}_check.jpg", args.width)
    print(out)
    return 0


def preset_font_specs() -> list[tuple[str, int]]:
    seen: list[tuple[str, int]] = []
    for name in PRESETS:
        st = resolve_style({"captions": {"style": name}, "styles": {}})
        for n in range(max(len(alternatives(getattr(st, k))) for k in ROTATING)):
            for spec in st.variant(n).font_specs().values():
                if spec not in seen:
                    seen.append(spec)
    return seen


def cmd_styles(args, cfg) -> int:
    user = cfg.get("styles") or {}
    if args.name:
        c2 = copy.deepcopy(cfg)
        c2["captions"]["style"] = args.name
        st = resolve_style(c2)
        print(f"style '{args.name}'" + (" (yours)" if args.name in user else "") + ", with your config and flags applied:")
        for k, v in describe(st):
            print(f"  {k:22} {v}")
        return 0
    print("Built-in styles:")
    for name, (desc, _) in PRESETS.items():
        print(f"  {name:9} {desc}")
    if user:
        print("\nYour styles (kerf.toml [styles.NAME]):")
        for name, vals in user.items():
            print(f"  {name:9} based on {vals.get('base') or (name if name in PRESETS else 'glow')}")
    print("\nOptions - in kerf.toml under [captions] or [styles.NAME], or as --flag-name on the command line:")
    for k, text in OPTIONS.items():
        print(f"  {k:22} {text}")
    print("\nSee them on your video:  kerf preview VIDEO --styles glow,elegant,punchy,box")
    print("Every value of one style: kerf styles glow")
    return 0


def cmd_fonts(args, cfg) -> int:
    from . import fonts
    if args.action == "list":
        found = fonts.faces([fonts.FONTS_DIR] + fonts.user_dirs(cfg))
        for f in sorted(found, key=lambda f: (f.name.lower(), f.weight)):
            print(f"  {f.name:26} {f.weight}  (asks libass for '{f.family}')  {f.path.name if f.path else ''}")
        if not found:
            print("  none yet: run `kerf fonts`")
        return 0
    if args.action == "add":
        if not args.name:
            log('usage: kerf fonts add "Font Name" [--weight 700]   or   kerf fonts add path/to/font.ttf')
            return 2
        face = fonts.ensure(args.name, args.weight or 400, fonts.user_dirs(cfg))
        log(f"ready: {face.name} {face.weight} -> {face.path}")
        return 0
    log(f"fonts -> {fonts.install(preset_font_specs(), progress=log)}")
    return 0


def cmd_skills(args, cfg) -> int:
    from . import agent_skills
    if args.action == "uninstall":
        for p in agent_skills.uninstall():
            log(f"removed {p}")
        return 0
    if args.action == "list":
        for dest, names in agent_skills.status():
            print(f"  {dest}: {', '.join(names) if names else '-'}")
        return 0
    for p in agent_skills.install(extra=args.to):
        log(f"installed {p}")
    log("Start a new session of your agent (Claude Code, Copilot, Gemini, Antigravity...) to load them.")
    return 0


# ---------------------------------------------------------------- argument parsing

STYLE_FLAGS = ["style"] + list(OPTIONS)  # every caption option is also a --flag


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="kerf", description="Cut silences and bad takes, then caption the result.")
    p.add_argument("--version", action="version", version=f"kerfcut {__version__}")
    p.add_argument("-c", "--config", help="path to a kerf.toml (default: ./kerf.toml, ~/.config/kerf/config.toml)")
    sub = p.add_subparsers(dest="cmd", required=True)
    on_off = argparse.BooleanOptionalAction

    def full(sp):
        sp.add_argument("--full", action="store_true",
                        help="print everything (output is short when it goes to a coding agent or a pipe)")

    def common(sp, asr=True):
        sp.add_argument("video")
        sp.add_argument("-o", "--out", help="output folder (default: next to the video)")
        sp.add_argument("--fresh", action="store_true", help="ignore the cached transcript")
        sp.add_argument("--no-memory", action="store_true", help="don't use or learn remembered corrections")
        full(sp)
        if asr:
            sp.add_argument("--asr", help="speech-to-text provider (whisper-cpp, faster-whisper, openai, groq, ...)")
            sp.add_argument("--model", help="speech model: a GGML path, an alias from [asr.models], or a name")
            sp.add_argument("--language", help="language code (en, fr, ar, es...) or auto")
            sp.add_argument("--prompt", help="spelling hints for names and jargon")

    def cutting(sp):
        sp.add_argument("--llm", help="take picker: none, ollama, anthropic, openai, gemini, groq, openrouter, lmstudio")
        sp.add_argument("--llm-model", help="model name for the take picker")
        sp.add_argument("--keep", help="phrase ids to force-keep, e.g. 12,15-17")
        sp.add_argument("--drop", help="phrase ids to force-drop, e.g. 0-6,40")
        sp.add_argument("--plan-only", action="store_true", help="write the plan and log, render nothing")

    def scripted(sp):
        sp.add_argument("--script", help="text file with the intended script: picks takes (with --llm) and "
                                         "gives captions its exact spelling")

    def styling(sp):
        g = sp.add_argument_group("caption look (each overrides the style; `kerf styles` explains them all)")
        g.add_argument("--style", help=", ".join(PRESETS) + ", or your [styles.NAME]")
        for key, kind, choices, text in option_specs():
            flag, text = "--" + key.replace("_", "-"), text.replace("%", "%%")
            if kind == "bool":
                g.add_argument(flag, dest=key, action=on_off, default=None, help=text)
            else:
                g.add_argument(flag, dest=key, type={"int": int, "float": float}.get(kind), choices=choices,
                               metavar=None if choices else kind.upper(), help=text)

    def outputs(sp):
        sp.add_argument("--overlay", nargs="?", const="mov", choices=["mov", "webm"],
                        help="also write the captions alone on a transparent background (mov: ProRes 4444 for "
                             "Premiere/Resolve/Final Cut; webm: VP9 alpha)")

    full(sub.add_parser("doctor", help="check tools, models, fonts, API keys and skills"))
    common(sub.add_parser("transcribe", help="list speech phrases with their words"))
    sp = sub.add_parser("clean", help="cut silences and bad takes")
    common(sp)
    cutting(sp)
    scripted(sp)
    sp = sub.add_parser("captions", help="caption a video as it is")
    common(sp)
    scripted(sp)
    styling(sp)
    outputs(sp)
    sp.add_argument("--burn", action="store_true", help="also render a video with the captions burned in")
    sp.add_argument("--srt", help="use this (edited) .srt for the text and timing instead of transcribing")
    sp = sub.add_parser("run", help="clean, then caption the clean cut")
    common(sp)
    cutting(sp)
    scripted(sp)
    styling(sp)
    outputs(sp)
    sp.add_argument("--no-burn", action="store_true", help="write .ass/.srt only, no captioned video")
    sp = sub.add_parser("preview", help="a still of the captions on a frame of the video")
    sp.add_argument("video")
    sp.add_argument("-o", "--out", help="output folder (default: next to the video)")
    sp.add_argument("--at", type=float, help="time in seconds (default: a third of the way in)")
    sp.add_argument("--text", help="words to show (default: what is said there, from the cached transcript)")
    sp.add_argument("--styles", help="several styles side by side, e.g. glow,elegant,punchy,box, or all")
    sp.add_argument("--clip", action="store_true", help="a few seconds of video instead of a still: see it move")
    sp.add_argument("--width", type=int, default=540, help="width of the preview in px (default 540; 0 = full size)")
    styling(sp)
    sp = sub.add_parser("check", help="one small image with several moments of a finished video")
    sp.add_argument("video")
    sp.add_argument("-o", "--out", help="output folder (default: next to the video)")
    sp.add_argument("--frames", type=int, default=5, help="how many moments (default 5)")
    sp.add_argument("--width", type=int, default=216, help="width of each one in px (default 216)")
    sp = sub.add_parser("styles", help="list caption styles and options, or show one style's values")
    sp.add_argument("name", nargs="?")
    sp = sub.add_parser("fonts", help="install the styles' fonts, add any Google Fonts family, or list fonts")
    sp.add_argument("action", nargs="?", choices=["install", "add", "list"], default="install")
    sp.add_argument("name", nargs="?", help="font family (or a .ttf/.otf path) for `add`")
    sp.add_argument("--weight", type=int, help="weight for `add` (default 400)")
    sp = sub.add_parser("words", help="the corrections kerf remembers: list, add or remove")
    sp.add_argument("action", nargs="?", choices=["list", "add", "remove"], default="list")
    sp.add_argument("heard", nargs="?", help="the word or words as the speech model writes them")
    sp.add_argument("right", nargs="?", help="what they should be")
    sp = sub.add_parser("ui", help="open the kerf editor in your browser (local, nothing is uploaded)")
    sp.add_argument("video", nargs="?", help="a video to open right away")
    sp.add_argument("-o", "--out", help="output folder (default: next to each video)")
    sp.add_argument("--port", type=int, default=8765, help="local port (default 8765; the next free one if taken)")
    sp.add_argument("--no-open", action="store_true", help="don't open the browser, just print the address")
    sp = sub.add_parser("skills", help="install kerfcut's agent skills for every project")
    sp.add_argument("action", nargs="?", choices=["install", "uninstall", "list"], default="install")
    sp.add_argument("--to", action="append", help="also install into this skills folder (repeatable)")
    return p


NO_VIDEO = {"doctor", "fonts", "styles", "skills", "words"}


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # Arabic/CJK text on Windows consoles
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    if getattr(args, "clip", False) and not args.width:
        args.width = 540
    g = lambda name: getattr(args, name, None)  # noqa: E731
    overrides = {
        "asr": {"provider": g("asr"), "model": g("model"), "language": g("language"), "prompt": g("prompt")},
        "llm": {"provider": g("llm"), "model": g("llm_model")},
        "captions": {k: g(k) for k in STYLE_FLAGS},
        "memory": {"enabled": False if g("no_memory") else None},
    }
    try:
        cfg = config.load(args.config, overrides)
        if args.cmd == "ui":
            from .ui import serve
            return serve(cfg, args.config, args.video, args.out, args.port, open_browser=not args.no_open)
        if args.cmd in NO_VIDEO:
            return {"doctor": cmd_doctor, "fonts": cmd_fonts, "styles": cmd_styles, "skills": cmd_skills,
                    "words": cmd_words}[args.cmd](args, cfg)
        if not Path(args.video).is_file():
            log(f"no such file: {args.video}")
            return 2
        return {"transcribe": cmd_transcribe, "clean": cmd_clean, "captions": cmd_captions, "preview": cmd_preview,
                "check": cmd_check,
                "run": lambda a, c: cmd_clean(a, c, then_caption=True)}[args.cmd](args, cfg)
    except (media.MediaError, ValueError, RuntimeError, FileNotFoundError) as e:
        log(f"error: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
