# B-roll over a clean cut

Read this only when B-roll is asked for, after `kerf clean` has rendered `NAME_clean.mp4`. Word timings on the
clean timeline are in `<out>/NAME.kerf/plan.json` under `words` (text, start, end in output seconds): load them
with a script, don't print the file. A phrase's first word start is its speech onset to within about 10 ms.
Intermediate files go in `_work/`.

## 1. Mode and target size

Confirm the mode and size before cutting B-roll:

- **VO**: 100% B-roll over the clean voice-over, from 0.00 to the end.
- **UGC / talking head**: the clean A-roll stays the base video and audio; B-roll only where it proves a point.
- Size: 9:16 `1080x1920` (default for reels), 16:9 `1920x1080`, 4:5 `1080x1350`, 1:1 `1080x1080`, or an even
  custom `WxH`.

## 2. Chunks and cut points

1. Group words into complete thoughts of 1.5 s to 6.0 s; start a new chunk on a speaker change (script
   `NAME:` labels are never spoken).
2. For every chunk `i >= 2`, with `speech_onset_i` = the start of its first word:
   `cut_i = max(prev_speech_end + 0.05, speech_onset_i - 0.12)`, and check
   `0.00 <= speech_onset_i - cut_i <= 0.20` for every cut.

## 3. B-roll placement

- **VO**: every chunk gets a matched shot.
- **UGC (no rapid flashes)**:
  - Start a cutaway at the onset of a concrete example, product mention or demonstration and hold it until
    the thought ends; never cut back to the face mid-sentence.
  - Cutaways last at least 2.5 s (ideally 3-6 s).
  - Once back on the speaker, hold A-roll at least 3.0 s; never flash the face for 0.5-1.5 s between two
    B-roll shots - join them into one B-roll block instead.
  - Keep the hook (first 3-6 s) and the closing call to action on the speaker. Aim for 25-45% B-roll overall.

## 4. Inspect every B-roll clip

1. Look at it: `ffmpeg -i clip.mp4 -vf "fps=1,scale=320:-2,tile=4x6" _work/clip_%02d.jpg`, then view the sheets.
2. Motion: `ffmpeg -i clip.mp4 -vf "scale=192:-2,signalstats,metadata=print:key=lavfi.signalstats.YDIF:file=_work/clip_motion.txt" -f null -`
3. Relevance first: each shot must show what is being said at that moment and fit the target crop.
4. Classify: smooth motion (preferred); mild shake (allowed for a perfect match, tag `[STABILIZE]`);
   static, mean YDIF < 1.5 (tag `[ZOOM-IN]` or `[ZOOM-OUT]` for a slow zoom); reject heavy shake, whip pans,
   focus hunting, blur or hard cuts inside the range.
5. Reuse: never the same clip back to back or the same range twice in one video. Across a batch, log usage in
   `_work/usage_log.json`, prefer unused clips, and reuse a clip in at most 2-3 videos (different ranges).
   No good match: UGC stays on A-roll; VO uses the closest steady neutral shot, tagged `[GAP]`.

## 5. Plan, render, verify

1. Write `_work/NAME_plan.md` first: mode, size, then per chunk `cut_start`, `speech_onset`, `cut_end`, source
   (A-ROLL or clip + in-point), sentence, tags.
2. Frames per shot: `FRAMES = round(cut_end * 30) - round(cut_start * 30)`.
3. Render each shot (`W2 = 2*W`, `H2 = 2*H` for zooms):
   - Standard: `ffmpeg -ss IN -i clip.mp4 -an -vf "scale=W:H:force_original_aspect_ratio=increase,crop=W:H,setsar=1,fps=30" -frames:v FRAMES -c:v libx264 -crf 18 -pix_fmt yuv420p _work/NAME_001.mp4`
   - Zoom in (always `d=1`): `ffmpeg -ss IN -i clip.mp4 -an -vf "scale=W2:H2:force_original_aspect_ratio=increase,crop=W2:H2,zoompan=z='1+0.06*(in/FRAMES)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s=WxH:fps=30,setsar=1" -frames:v FRAMES -c:v libx264 -crf 18 -pix_fmt yuv420p _work/NAME_001.mp4`
   - Zoom out: the same with `z='1.06-0.06*(in/FRAMES)'`.
4. Join with the clean audio (from `NAME_clean.mp4` or `.m4a`):
   `ffmpeg -f concat -safe 0 -i _work/NAME_list.txt -i NAME_clean.mp4 -map 0:v -map 1:a -c:v copy -c:a aac -b:a 192k NAME_ready/NAME_broll.mp4`
5. Checks: size is `WxH` and duration matches the clean audio within one frame; every cut lands 0.00-0.20 s
   before its onset; in UGC no cutaway under 2.5 s and no face flash under 3.0 s; look at the middle frame of
   every shot (subject, crop, sharpness).

## Deliverables (`NAME_ready/`)

`NAME_broll.mp4` (or just `NAME_clean.mp4` when no B-roll was asked), `NAME_cutlist.md` (plan with tags),
and kerf's `NAME_clean_cuts.md` (every silence, stumble and retake removed) plus `NAME_clean_cuts.edl`.

## Gotchas

- B-roll before cleaning: always clean first.
- Rapid face flashes in UGC feel jittery: hold cutaways for the full thought and A-roll for 3 s or more.
- `zoompan` without `d=1` repeats the first frame for seconds.
- Don't trust raw ASR start times for cuts: use kerf's word times (energy-checked phrase borders).
