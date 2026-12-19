---
name: kerf-cutter
description: Cut silences, false starts, retakes and crew cues out of talking-head, UGC or voice-over recordings in any language with the `kerf` CLI (MP4 + Premiere/Resolve EDL), then optionally lay B-roll over the clean cut.
---

# Clean cuts with kerf

Never modify source files; kerf writes next to the video or into `-o FOLDER`. Captions: the kerf-captions skill.

## Spend few tokens

- Don't run `kerf doctor` or `--help` first, only if a command fails. Don't open `plan.json`,
  `transcript.json` or the `_cuts.md` log: the plan below prints what you need.
- Choosing takes by hand costs no tokens in `kerf ui VIDEO` (browser editor: hear, tick, render). Offer it when
  the user wants to choose.

## Steps

1. `kerf clean VIDEO --plan-only` prints the decisions and renders nothing: kept phrases in full, false starts
   shortened, the rest as ids. kerf keeps the last complete take of a repeated line and drops false starts, crew
   cues, off-mic voices and dead air (`--full` prints every phrase).
2. Read the KEEP lines as one text. Chatter before the first real line, or a line said twice, is what rules miss:
   fix by id with `--keep 12 --drop 0-3` (no new transcription; pass the same ids again when rendering).
3. `kerf clean VIDEO [--keep ... --drop ...]` renders `NAME_clean.mp4` and `NAME_clean_cuts.edl`. To caption it
   too, use `kerf run` with the same flags instead.

Language: `--language fr|en|ar|...` for one language, `auto` for mixed speech, `--model ALIAS` for a dialect
model. `--llm ollama|anthropic|openai` lets a model pick the takes in one small request; as an agent you can do
that yourself in step 2.

**B-roll** (only if asked): read `broll.md` in this skill's folder and follow it.

## Setup problems

`kerf` missing: `pip install "git+https://github.com/YASSINEDAHHANI/kerfcut"`. No speech model: ask for a
whisper.cpp GGML file (or get `ggml-large-v3-turbo-q5_0.bin` from https://huggingface.co/ggerganov/whisper.cpp) and
save it in `~/.config/kerf/config.toml`: `[asr] model = "turbo"`, `[asr.models] turbo = "path"`.

Finish with the output path, the old and new length, and anything you dropped by hand.
