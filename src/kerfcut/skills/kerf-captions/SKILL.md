---
name: kerf-captions
description: Caption or subtitle a video in any language (Arabic/Darija, French, English, mixed, RTL) with animated, styled, word-timed captions, a transparent overlay for Premiere/Resolve/Final Cut, or SRT/ASS. Local `kerf` CLI.
---

# Captions with kerf

Never modify source files; kerf writes next to the video or into `-o FOLDER`.

## Spend few tokens

- One command does the job: `kerf run VIDEO [flags]` (raw take: cut, then caption) or
  `kerf captions VIDEO --burn [flags]` (already edited). The transcript is cached: changing the look is quick.
- Don't run `kerf doctor`, `kerf styles` or `--help` first, only if a command fails.
- Never open `.ass`, `.words.json`, `plan.json` or `transcript.json`: long, and nothing you need is in them.
- To look at the result use `kerf check VIDEO_captioned.mp4` once (one small image), not extracted frames.
- If the user wants to try looks, fix many words or style single words: `kerf ui VIDEO` (browser editor, no
  tokens at all). Offer it.

## Look

Ask once, in one short message: which look, font, colours, position? If they don't care, use the default and go.

Looks (`--style`): `glow` (default: white line, big glowing script keyword), `elegant` (gradient keyword, dark
shade), `punchy` (uppercase, spoken word lights up), `karaoke`, `box`, `clean`, `minimal` (16:9), `spotlight`
(colour box glides to the spoken word), `fill` (sing-along sweep), `bouncy`, `mix` (font and colour change every
caption), `dreamy` (drifts into focus). Compare on their video: `kerf preview VIDEO --styles glow,mix,box`.

- Font, keyword font: `--font "Poppins:800"`, `--highlight-font Lobster` (any Google Font or a .ttf path).
  Arabic words: `--font-arabic Tajawal`, `--highlight-font-arabic Lalezar`.
- Text, keyword colour: `--color white`, `--accent "#ff3366"`; gradient: `--accent "#fde68a,#b45309"`.
- Several fonts or colours, captions take turns: `--accent "yellow | #ff3366 | sky"`.
- `--animation` pop, slide, wipe, bounce, zoom, rise, blur, flip, glitch, fill, reveal, fade or none. Motion
  follows the language by itself (Arabic from the right, French from the left).
- Bigger `--size 90`; higher `--position middle` (top, lower, bottom, or 0-1); one word at a time `--max-words 1`.
- `--box --box-color "#000000b3"`, `--no-glow`, `--uppercase`, darker background `--shade 0.5`.
- For Premiere, Resolve, Final Cut: `--overlay mov` (with `run`, add `--no-burn` to skip the MP4).

Rarer options: `kerf styles`. A look to keep: `[styles.brand]` with `base = "glow"` and the same option names
(with underscores) in `~/.config/kerf/config.toml`, then `--style brand`.

## Speech

`--language fr` (en, ar...) for one language, `--language auto` for mixed speech, `--model ALIAS` for a dialect
model (aliases are in `~/.config/kerf/config.toml`). `--prompt "names, brands"` helps spelling; `--script FILE`
gives the captions the script's exact spelling.

Fix words: edit only the wrong lines in `NAME.srt`, then `kerf captions NAME.mp4 --srt NAME.srt --burn` (no
transcription). There, `<b>word</b>` picks the keyword and `<font color="#ff3366" face="Anton">word</font>`
restyles a word.
kerf remembers corrected words for the next videos (`kerf words` lists them; `kerf words add "heard" "right"`,
`kerf words remove "heard"`), so don't ask the user to repeat a correction.

## Setup problems

- `kerf` missing: `pip install "git+https://github.com/YASSINEDAHHANI/kerfcut"`, then `kerf fonts`.
- No speech model: ask for a whisper.cpp GGML file (or get `ggml-large-v3-turbo-q5_0.bin` from
  https://huggingface.co/ggerganov/whisper.cpp) and save it in the config: `[asr] model = "turbo"`,
  `[asr.models] turbo = "path"`. Or `--asr groq` / `--asr openai` with the key in the environment, never in a file.

Finish with the output path and the flags you used, in two lines.
