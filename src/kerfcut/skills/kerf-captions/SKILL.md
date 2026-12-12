---
name: kerf-captions
description: Add word-timed, styled captions to any video in any language - talking heads, reels, ads, interviews, voice-overs; Arabic or Darija, French, English, Spanish or mixed, right-to-left or left-to-right. Use when the user asks to caption or subtitle a video, highlight key words, pick a caption font, colour, style or position, make a transparent caption overlay for Premiere, Resolve or Final Cut, or export SRT/ASS. Runs locally with the kerf CLI (whisper.cpp or any speech API, FFmpeg and libass), no browser.
---

# Captions with kerf

Burn styled, word-timed captions into a video, or export them as a transparent overlay or as SRT/ASS.
Never modify source files: kerf writes next to the video, or into `-o FOLDER`.

## 0. Check the setup (once per session)

```bash
kerf doctor
```

- `kerf` not found: `pip install "git+https://github.com/YASSINEDAHHANI/kerfcut"`, then `kerf fonts`.
- `PROBLEM ... model`: ask the user where their speech model is (a whisper.cpp GGML `.bin`; if they have none,
  `ggml-large-v3-turbo-q5_0.bin` from https://huggingface.co/ggerganov/whisper.cpp suits any language) and
  offer to save it as an alias in `~/.config/kerf/config.toml`, then use `--model <alias>`:
  ```toml
  [asr]
  model = "turbo"
  [asr.models]
  turbo = "D:/models/ggml-large-v3-turbo-q5_0.bin"
  ```
  Speech APIs work too: `--asr groq` or `--asr openai`, with the key in the environment, never in a file.

## 1. Ask how the captions should look

Ask once, in one short message, with the defaults in brackets. If the user says "you choose" or skips an
item, use the default and keep going; don't block on it.

1. **Style** [glow]. `kerf styles` lists them all:
   - `glow`: small white line, the key word big below it in a glowing script font
   - `elegant`: soft white line, gradient script keyword, dark readability shade
   - `punchy`: bold uppercase, the spoken word lights up, numbers big
   - `karaoke`, `box` (text on a dark box), `clean` (plain subtitles), `minimal` (small, for 16:9)

   Best: show them on the user's own footage. `kerf preview VIDEO --styles glow,elegant,punchy,box` writes
   one comparison image; show it and let them pick.
2. **Font**: any Google Fonts family by name ("Poppins", "Bebas Neue", "Tajawal") or a `.ttf`/`.otf` path;
   add a weight with `:800`. The keyword has its own font (`--highlight-font`). Arabic words use
   `--font-arabic` (default Cairo) whenever the main font has no Arabic letters.
3. **Colours**: text [white]; keyword/accent [the style's], either one colour or 2-4 colours for a
   top-to-bottom gradient (`"#7dd3fc,#0ea5e9,#0284c7"`); outline; box. Hex, `#rrggbbaa` (the last pair is
   opacity), `rgb()`/`rgba()`, or names (yellow, lime, sky, pink...).
4. **Position** [lower]: top, middle, lower, bottom, or a number from 0 to 1. On vertical video the column
   stays clear of the right-hand buttons; `--safe-area none` centres it.
5. **Text**: uppercase [no]; words per caption [the style's]; keyword rule [auto = numbers, else the last
   strong word | last | numbers | none]; animation [pop | reveal | fade | none]. Captions always end at a
   cut and at a pause between phrases, so they never mix two takes or two sentences.
6. **Readability shade** [the style's]: a dark gradient behind the captions, 0 to 1.
7. **Output** [burned-in MP4]: add a transparent overlay (`--overlay mov` for Premiere, Resolve or Final Cut;
   `--overlay webm` for web tools), or ship only the SRT/ASS.

## 2. Speech model and language

| what is spoken | flags |
|---|---|
| one language | `--language fr` / `en` / `es` / `ar` ... with a multilingual model (large-v3-turbo) |
| several languages mixed (e.g. Darija + French) | `--language auto` with a multilingual model |
| a dialect with its own fine-tuned model (e.g. Moroccan Darija) | that model with its base language (`--language ar`) |

- `--prompt "Brand, product, people's names"` helps spelling.
- `--script script.txt`: if the user has the script, captions take its exact spelling, matched word by word
  to what was actually said (lines that were cut or skipped are ignored).

## 3. Preview, then render

```bash
kerf preview VIDEO --at 12 [style flags]   # one still with the real words spoken around 12 s
kerf captions VIDEO --burn [style flags]    # the video is already edited: caption it as it is
kerf run VIDEO [style flags]                # a raw take: cut silences and retakes, then caption the cut
```

Style flags: `--style NAME`, and every option that `kerf styles` lists is a flag of its own, written with
dashes: `--font --weight --size --color --accent --highlight-font --highlight-size --number-font --outline
--outline-color --shadow --blur --glow/--no-glow --glow-size --box/--no-box --box-color --box-padding --shade
--position --align --safe-area --uppercase/--no-uppercase --animation --max-words --max-chars --layout ...`,
plus `--overlay mov|webm`. `kerf styles NAME` prints every value a style ends up with.

Turn the user's own words into flags: "bigger" -> `--size` (+15-25%); "keyword in yellow" -> `--accent yellow`;
"move it up" -> `--position middle` or a number; "no glow" -> `--no-glow`; "white box" -> `--style box
--box-color "#ffffffe6" --color black --accent "#e11d48"`; "one word at a time" -> `--max-words 1`; "gold
gradient" -> `--accent "#fde68a,#f59e0b,#b45309"`.

Outputs: `NAME_captioned.mp4`, `NAME.ass`, `NAME.srt`, `NAME.words.json` (word timings),
`NAME_captions.mov` or `.webm` (overlay).

## 4. Check before handing over

- Look at 3-4 frames of the result (`ffmpeg -ss T -i NAME_captioned.mp4 -frames:v 1 frame.png`): text
  readable, inside the frame, keyword visible, not over the face.
- Wrong words and no script: edit `NAME.srt` (or ask the user to) and burn it again without transcribing:
  `kerf captions NAME.mp4 --srt NAME.srt --burn`.
- Tell the user the style and flags you used, so they can ask for changes in their own words.

## If the user would rather click

`kerf ui VIDEO` opens a local editor in the browser: pick a look, tweak any option with a live preview on
their own frame, fix caption words, and export. Suggest it when they want to try many looks themselves or fix
words by hand; it uses the same config, styles and caches as the commands.

## Reusable looks

A look the user wants again becomes a named style:

```toml
# ./kerf.toml (this project) or ~/.config/kerf/config.toml (every project)
[styles.brand]
base = "glow"
font = "Poppins:800"
accent = "#ff3366"
uppercase = true

[captions]
style = "brand"
```

## Rules

- Captions only: don't cut or re-edit the video unless asked (that is the kerf-cutter skill).
- Never modify source files. API keys live in environment variables only.
- Fonts download from Google Fonts into `~/.kerf/fonts` on first use; a font file path is copied there.
