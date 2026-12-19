# Architecture

```
src/kerfcut/
├─ cli.py            commands, caching, wiring
├─ config.py         defaults <- kerf.toml <- flags; model aliases; keys from env only
├─ media.py          ffprobe / ffmpeg: extract audio, render the cut, burn subtitles, overlays, stills
├─ audio.py          10 ms RMS envelope, speech islands, onset snapping, phrase clips, chunk packing
├─ models.py         Word, Island, Decision, Segment
├─ fonts.py          Google Fonts download, TTF metadata (family, weight, metrics, coverage), script fallback
├─ memory.py         corrections memory: learned from an edited .srt, applied to every transcript
├─ agent_skills.py   copies skills/ into every coding agent's skills folder
├─ skills/           kerf-captions, kerf-cutter (SKILL.md each)
├─ ui/               `kerf ui`: stdlib HTTP server (server.py) + one self-contained page (index.html)
├─ asr/              speech-to-text providers -> list[Word] (seconds from the start of the wav)
├─ llm/              take pickers -> text (asked for a small JSON keep list)
├─ pipeline/
│  ├─ transcribe.py  islands -> phrase clips (local) or chunks (APIs) -> words in source time
│  ├─ takes.py       rules, optional LLM, manual overrides -> Decision per island
│  └─ plan.py        decisions -> frame-snapped segments, words on the output timeline, phrase breaks, cut log
├─ captions/
│  ├─ style.py       presets, [styles.NAME], option validation, colours and gradients
│  ├─ group.py       words -> captions (hard breaks, balanced split, glue) and each caption's keyword
│  ├─ ass.py         the .ass writer: hero / inline / karaoke / spotlight layouts and all motion, for libass
│  ├─ ruler.py       word positions on screen, measured by rendering them with libass
│  ├─ align.py       script spelling onto the spoken words
│  └─ srt.py         .srt out, and an edited .srt back in
└─ export/edl.py     CMX 3600 EDL
```

## Timelines

- **Source**: seconds in the original file. Islands, words and segments' `start`/`end`.
- **Output**: seconds in the cut. Segments' `out_start`/`out_end`, caption words.

`plan.map_words` and `plan.phrase_breaks` are the only places that convert between them.

## Captions

- **Grouping**: hard breaks at every cut, every pause between phrases (the middle of the energy-measured
  gap, which beats ASR word times), long pauses and sentence ends. Inside a stretch, a dynamic program picks
  the fewest, most even captions; breaking inside a number or after a function word costs extra.
- **Every event is pinned** with `\an` + `\pos`, so libass never pushes stacked layers apart (glow, gradient
  slices and the lines around a hero keyword are separate events).
- **Right-to-left**: libass lays out every override block as its own bidi paragraph; styles use
  `Encoding -1` (direction from the first strong letter) and, in an RTL caption, words with no RTL letter
  (numbers, Latin names) get an RLM.
- **Nothing in a shared line changes size** over time: a growing word would move the others. Only the hero
  keyword, alone in its event, pops.
- **Boxes** use BorderStyle 4 (one box behind the event); BorderStyle 3 boxes every run and shows seams.
- **Gradients** are painted as horizontal `\clip` bands over a transparent-fill layer.
- **Sizes** are normalised per font from its OS/2 line box, so a 74 px Cairo looks as big as a 74 px Montserrat.

## Caches

- Transcript: `<out>/NAME.kerf/transcript.json`, keyed by the file and the speech settings; re-cutting with
  `--keep/--drop` or re-captioning is free.
- Cut: `kerf run` reuses `NAME_clean.mp4` when the segments match the last plan and the file is complete.

## Adding a provider

Speech-to-text: a class with `name` and `transcribe(wav, language, prompt) -> list[Word]` (optionally
`transcribe_many` for batches), registered in `asr/__init__.py`.
Take picker: a class with `name` and `complete(system, user) -> str`, registered in `llm/__init__.py`.
Use `kerfcut.http` for REST APIs (no SDK dependency) unless the vendor's official SDK is the supported path.

## Cost model

- Rules mode: no model calls besides speech-to-text.
- LLM mode: one request per video. Input is one line per phrase (`id | time | dB | text`), roughly
  10-25 tokens each; output is a JSON keep list.
- Speech-to-text runs on speech only (silence is never sent).

## Corrections memory

- `captions --srt` compares the file with the last render's `.words.json`, caption by caption, and keeps the
  changed words (`Memory.learn`). The editor saves through the same command, so there is one place that learns.
- `transcribe_source` applies the fixes after reading the cache: `transcript.json` always holds what the speech
  model wrote, and a new fix needs no new transcription.
- Whole words only, longest match first, one pass. Not learned: amounts, changes longer than 3 words, words
  that don't resemble each other in the same alphabet, files where most words differ (translations).

## The editor (`kerf ui`)

- `ui/server.py` is `http.server` on 127.0.0.1. It reads kerf's own files (transcript.json, plan.json, the
  .srt, the outputs) and runs every heavy step as a `kerf` subprocess (`clean --plan-only`, `clean`, `run`,
  `captions --srt`, `preview`), so the page and the CLI make identical files and share caches. One job runs at
  a time; its output streams to the page's log, and Stop kills the whole process tree (FFmpeg included).
- Renders pass the cached transcript's exact speech settings, the page's keep/drop lists (`--llm none`: the
  choices are final) and only the caption options that differ from the chosen look.
- Safety: requests must carry Host 127.0.0.1/localhost (DNS rebinding) and a per-run random token that only
  the served page holds (API header, media query). Only media, image and caption files are ever served.
- `plan.json` keeps `rendered`: the segments of the last finished render. A `--plan-only` run (the page's
  analysis) never makes an old render look current.

## Caption motion

- A caption's direction is the direction of most of its words (tie: the whole video's). Words of the other
  direction get an RLM or LRM: libass treats each override block as its own bidi paragraph, and an unmarked
  mixed line comes out scrambled.
- A moving or growing word is its own event holding the whole line, the other words invisible. In a centred line
  a word that grows by d shifts the line start by d/2 and its own centre by 0, so it scales in place without any
  position being computed.
- Sweeps (`wipe`, `fill`) and the `spotlight` box do need positions. `ruler.py` draws each word alone in its line,
  one small grey frame per word, and reads the ink's extent. libass's own `\kf` sweep can't be used: it always runs
  left to right. Measured line breaks are written as `\N` with `\q2`, so a growing word never re-wraps the line.
- `write_ass` makes two passes when a ruler is given: the first only collects the lines to measure.
- `'a | b | c'` in a font or colour option: `Style.variant(n)` picks the value for the n-th caption.
