# kerfcut

**Cut the silences and the bad takes out of a talking-head recording, then caption it — with whatever models you have.**

A *kerf* is the strip of material a saw removes. `kerf` removes the parts of your recording nobody should see: dead air, false starts, "again, from the top", crew chatter. Then it captions what's left.

```bash
kerf run interview.mp4
# -> interview_clean.mp4            the clean cut
#    interview_clean_captioned.mp4  with captions burned in
#    interview_clean.ass / .srt     editable captions
#    interview_clean_cuts.md        every cut, with the reason
#    interview_clean_cuts.edl       import the cut into Premiere / Resolve
```

## Why another tool

| | silence cutters | kerfcut |
|---|---|---|
| Dead air | ✅ | ✅ |
| **False starts and repeated takes** | ❌ | ✅ keeps the last clean take |
| **Director / crew cues** ("cut", "again", "عاودها", "encore") | ❌ | ✅ |
| Captions | some | ✅ word-timed, 12 looks, 13 animations, any Google font, RTL-aware |
| Mixed-language speech (e.g. Arabic + French) | rarely | ✅ built for it |
| Runs offline | some | ✅ fully local, or any API |
| Coding agents | ❌ | ✅ skills for Claude Code, Copilot, Gemini, Antigravity, Codex, Cursor |

## How it works

```
video ──► audio energy ──► speech phrases ──► transcribe each phrase ──► pick takes ──► cut ──► captions
           (numpy)         (exact borders)    (one clip per phrase:       (rules, or an     (FFmpeg)  (ASS via libass,
                                               no word lands on the        LLM, + your fixes)          no browser)
                                               wrong take)
```

1. **Phrases come from the audio, not from the transcript.** Whisper's timestamps drift on long takes full of pauses and retakes; energy gives exact borders.
2. **Each phrase is transcribed on its own** (local models; APIs get phrases packed into ~20 s chunks), so a retake is never merged into the take before it.
3. **Takes are picked by rules first** (free): restarted sentences, cue words, off-mic voices. An optional language model reads a compact numbered list of phrases — a few hundred tokens per video — and returns which to keep.
4. **You stay in control:** `--keep 12 --drop 3-5` re-cuts instantly from the cached transcript.
5. **Captions reuse the same words**, moved onto the cut timeline. Nothing is transcribed twice, and re-running with a new caption look reuses the rendered cut.

## Install

```bash
pip install "git+https://github.com/YASSINEDAHHANI/kerfcut"   # core: numpy only
kerf fonts            # the built-in looks' fonts, from Google Fonts into ~/.kerf/fonts
kerf skills install   # optional: teach your coding agents to use kerf
kerf doctor           # check everything
```

Optional, in the same environment: `pip install faster-whisper` (local speech-to-text that downloads models by
name) and `pip install anthropic` (Claude take picker).

You also need **FFmpeg** on your PATH, and a speech model or a speech API.

## Speech models

kerfcut ships no models: they are hundreds of MB each. Pick one:

- **whisper.cpp** (local, free): install [whisper.cpp](https://github.com/ggml-org/whisper.cpp) (`whisper-cli` on
  your PATH) and download a GGML model from [huggingface.co/ggerganov/whisper.cpp](https://huggingface.co/ggerganov/whisper.cpp).
  `ggml-large-v3-turbo-q5_0.bin` (~550 MB) is the best all-round choice for any language; `ggml-small.bin` is
  faster on weak machines. Fine-tunes for a dialect or a field work too, once converted to GGML.
- **faster-whisper** (local): downloads models by name, e.g. `--asr faster-whisper --model large-v3-turbo`.
- **An API**, nothing to download: `--asr groq` or `--asr openai` with the key in the environment.

Then give your model files short names once (next section) and `kerf doctor` checks them.

## Bring your own models

**Speech-to-text** (`[asr] provider`)

| provider | where | notes |
|---|---|---|
| `whisper-cpp` | local | any GGML model, CPU or GPU build of [whisper.cpp](https://github.com/ggml-org/whisper.cpp) |
| `faster-whisper` | local | `pip install faster-whisper` |
| `openai` | API | `OPENAI_API_KEY` |
| `groq` | API | `GROQ_API_KEY`, fast and cheap |
| `openai-compatible` | any | your own server, `base_url` + optional `KERF_API_KEY` |

Give models short names once and use them anywhere with `--model NAME`:

```toml
# ~/.config/kerf/config.toml
[asr]
model = "turbo"
[asr.models]
turbo = "D:/models/ggml-large-v3-turbo-q5_0.bin"   # any language
darija = "D:/models/ggml-medium-darija-q5_0.bin"   # a dialect fine-tune: --model darija --language ar
```

**Take picker** (`[llm] provider`, optional)

| provider | where | notes |
|---|---|---|
| `none` | — | rules only, zero cost (default) |
| `ollama`, `lmstudio` | local | any model you've pulled |
| `anthropic` | API | official SDK; `ant auth login` or `ANTHROPIC_API_KEY` |
| `openai`, `groq`, `openrouter`, `gemini` | API | key from the environment |

Keys are only read from environment variables, never stored in config files.

## The editor: `kerf ui`

Prefer clicking? `kerf ui interview.mp4` opens a local editor in your browser:

- **Takes**: every phrase with why it was kept or dropped. Click to hear it, tick to keep or drop it, and
  *Play as cut* plays the original while skipping what you dropped, so you hear the edit before rendering.
- **Caption look**: pick a look, change any option (several fonts or colours, sizes, position, animation...) and see it move
  on your own video. *Save as my style* writes it to your config so `--style NAME` works on the command line too.
- **Text**: fix any word, choose each caption's keyword, give single words their own colour or font; the timing stays.
- **Export**: the cut, captions burned in, a transparent overlay for Premiere/Resolve/Final Cut, and the
  .srt/.ass/.edl files.

It runs on your computer (Python's built-in web server on 127.0.0.1, no extra install, nothing uploaded) and
drives the same `kerf` commands, so it shares their caches: changing the look never transcribes again.
`kerf ui` alone opens a file browser; `--port` and `--no-open` are there if you need them.

## Commands

| command | does |
|---|---|
| `kerf ui [VIDEO]` | the editor in your browser: takes, caption look, text fixes, export |
| `kerf doctor` | checks FFmpeg, providers, keys, fonts and agent skills |
| `kerf transcribe VIDEO` | lists the speech phrases with their ids and words |
| `kerf clean VIDEO` | cuts silences and bad takes (`--plan-only` to preview, `--keep/--drop` to fix) |
| `kerf captions VIDEO --burn` | captions a video as it is (`--srt FILE` to burn an edited .srt) |
| `kerf run VIDEO` | clean + captions in one go |
| `kerf preview VIDEO --styles glow,mix,box` | one image comparing looks on your own footage (`--styles all`; `--clip` for a moving preview of one) |
| `kerf check VIDEO` | one small image with several moments of a finished video |
| `kerf styles [NAME]` | lists the looks and every option, or one look's values |
| `kerf words [add \| remove]` | the corrections kerf remembers |
| `kerf fonts [add NAME \| list]` | installs fonts: any Google Fonts family, or a .ttf/.otf file |
| `kerf skills [install \| list \| uninstall]` | agent skills for every project |

## Captions

### Looks

| style | what it looks like |
|---|---|
| `glow` | small white line, the key word big below it in a glowing script font |
| `elegant` | soft white line, a gradient script keyword and a dark readability shade |
| `punchy` | bold uppercase, the spoken word lights up, numbers big |
| `karaoke` | all words on screen, the spoken one turns the accent colour |
| `box` | white text on a dark box, keyword in the accent colour |
| `clean` | plain bold subtitles with an outline |
| `minimal` | small, soft-shadowed lines low in the frame, for documentary or 16:9 |
| `spotlight` | bold uppercase, a rounded colour box glides to the spoken word |
| `fill` | sing-along: the colour sweeps through each word as it is said |
| `bouncy` | every word springs in, the keyword colour changes from caption to caption |
| `mix` | the keyword's font and colour change from caption to caption |
| `dreamy` | soft white words that drift into focus |

See them on your own video before choosing: `kerf preview talk.mp4 --styles glow,elegant,punchy,box`.

### Change anything

Every option is a flag, a `[captions]` key or part of a named look. `kerf styles` explains them all.

```bash
kerf run talk.mp4 --style punchy --font "Bebas Neue" --accent "#ff3366" --position middle
kerf captions talk.mp4 --burn --style elegant --accent "#fde68a,#f59e0b,#b45309"   # gradient keyword
kerf captions talk.mp4 --burn --font "Tajawal:800" --highlight-font "Aref Ruqaa" --no-glow --shade 0.5
```

- **Fonts**: any [Google Fonts](https://fonts.google.com) family by name (downloaded once into `~/.kerf/fonts`) or a path to your own `.ttf`/`.otf`; `"Poppins:800"` picks the weight. Words in a script the font lacks (Arabic, Hebrew, Devanagari, CJK…) switch to a font made for it, sized to match.
- **Colours**: `#rrggbb`, `#rrggbbaa` (last pair = opacity), `rgb()`/`rgba()`, or names (`yellow`, `lime`, `sky`, `pink`…). The keyword takes one colour or a 2-4 colour gradient.
- **Several fonts or colours**: separate them with a bar and captions take turns: `--accent "yellow | #ff3366 | sky"`, `--highlight-font "Anton | Lobster"`. Works for every font option and for `color`, `accent` and `glow_color`.
- **Layout**: `hero` (keyword big under the line), `inline`, `karaoke`; position `top | middle | lower | bottom` or 0-1; `--align`; vertical videos keep clear of the right-hand buttons (`--safe-area none` to centre).
- **Text**: uppercase, words and characters per caption, keyword rule (`auto` = numbers, else the last strong word), box, outline, shadow, glow, readability shade.

### Animations that follow the language

`--animation` picks how words arrive, in time with the voice: `pop`, `slide`, `wipe`, `bounce`, `zoom`, `rise`, `blur`, `flip`, `glitch`, `fill`, `reveal`, `fade` or `none`. Motion runs the way the caption is read: Arabic and Hebrew come in from the right, French and English from the left, caption by caption in a mixed video. A line that mixes both runs the way most of its words do. In the `karaoke` layout the same names animate the spoken word or bring in the whole line.

A look you want again becomes a named style:

```toml
# kerf.toml or ~/.config/kerf/config.toml
[styles.brand]
base = "glow"
font = "Poppins:800"
accent = "#ff3366"
uppercase = true

[captions]
style = "brand"   # or --style brand
```

Order of precedence: built-in look → `[styles.NAME]` → `[captions]` keys → command-line flags.

### Where captions break

A caption never spans a cut in the picture or a pause between phrases, and it never splits a number from itself or its currency ("1 500 dh", "mille cinq cents euros", "الف و خمسمية درهم"). Words are balanced across captions (4 + 1 becomes 3 + 2), so no word is left alone unless it was said alone.

### Right spelling

- `--script script.txt`: captions take the script's exact spelling, matched word by word to what was actually said; ad-libs stay as heard, unsaid lines are ignored.
- Or fix the `.srt` by hand and burn it again without transcribing: `kerf captions talk_clean.mp4 --srt talk_clean.srt --burn`. Word timings are kept wherever a caption keeps its word count.
- Corrections are remembered. Fix a misheard word once, in the editor's Text tab or in the `.srt`, and kerf gets it right in every later video, also with "and"/"the" attached in Arabic (والـ). Amounts and rewritten sentences are never learned, very short words are only replaced next to the same neighbour, and changing a word back makes kerf forget it. `kerf words` lists them (`add "heard" "right"`, `remove "heard"`); `--no-memory` skips it for one command. The list is a plain text file, `~/.config/kerf/words.txt`; to keep one per client, put `[memory]` `file = "D:/clients/acme/words.txt"` in that project's `kerf.toml`.
- Style single words in the `.srt`: `<b>word</b>` makes it the keyword, `<font color="#ff3366" face="Anton">word</font>` gives it its own colour and font. The editor's Text tab does this with clicks.

### Into your editor

`--overlay mov` writes the captions alone on a transparent background (ProRes 4444, for Premiere, Resolve and Final Cut); `--overlay webm` writes VP9 with alpha. The `.ass` and `.srt` files are always written too.

Arabic, Hebrew and other right-to-left scripts render in the right order, including numbers and Latin names inside an RTL line.

## Agent skills

`kerf skills install` copies two skills into every coding agent on the machine (Claude Code, the shared `~/.agents` folder, and Copilot, Gemini CLI, Antigravity, Codex or Cursor when installed):

- **kerf-captions** asks how the captions should look (style, font, colours, position, text, output), previews on your footage and renders.
- **kerf-cutter** cleans recordings, then plans B-roll for voice-over or talking-head edits with exact cut points.

Then just ask your agent: *"caption this video in yellow Bebas Neue"*, *"cut the bad takes out of take3.mp4"*.

### Using few tokens

kerf does the heavy work locally, so an agent only has to start it. To keep the cost down:

- `kerf ui` needs no agent and no tokens at all.
- Output is short when it goes to an agent or a pipe (kept phrases in full, the rest as ids); `--full` prints everything.
- Previews are small by default (540 px), and `kerf check` puts several moments of the result in one small image.
- The skills are short, and the B-roll manual is a separate file that is read only when B-roll is asked for.
- The optional language-model take picker sends only phrases worth a decision and gets back a list of ids.

## Status

Alpha. Built around a real Darija + French shoot with ~15 retakes in 3 minutes; designed for any language. See [docs/architecture.md](docs/architecture.md).

### Roadmap

- [ ] FCPXML / Premiere XML export with captions as a track
- [ ] Deepgram, ElevenLabs Scribe, AssemblyAI providers
- [ ] LLM-picked caption keywords; spoken numbers written as digits
- [ ] MCP server
- [x] Agent skills so coding agents can drive it
- [x] A local editor in the browser (`kerf ui`)

## License

MIT
