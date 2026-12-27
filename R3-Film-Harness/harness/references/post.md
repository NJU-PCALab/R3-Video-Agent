# Post-production and review

For a finished narrative short, keep the native-sound master and make a separate finishing pass. Respect requests for unchanged speed, original audio, an uncut export or a storyboard only. For an already accepted edition, use its verified bytes directly. Reapplying the mix or tempo will change the film. Codex handles the plan and review in the current session.

## Lock the source

Use the [film commands](run.md) with `F` pointing to `scripts/film.py` and `D` to the project. Editing uses Python, NumPy, FFmpeg and FFprobe. Enable libx264, AAC, atempo, alimiter and ebur128. Use the 24 fps master clock and 48 kHz stereo sound. Use `cuts/NAME` for a regular complete cut with `edit.json`. For a local repair assembled from multiple takes use `editions/NAME` and `conform.json`. Verify the source digest and preserve every contribution to a splice.

```sh
python3 -B "$F" "$D" post plan cuts/master passA --speed 1.25
```

Read `post/passA/guide.json`. Compare its chapter, motion, word timing, voice activity and quiet regions to the actual retained footage. Each native interval can have its own trim and omissions. Quiet and low-motion candidates can overlap. Protect action completion, legible evidence, expressions, breaths, footsteps and offscreen responses. Add missing speech windows manually. Check the whole interval before deleting even a short pause.

Start with repeated preparations and holds after a completed action. Inspect screen direction, hands, initial consonants and sound tails at the join. For a substantial reorder, return to the edit journal. Keep the causal chain intact.

## Set pacing and sound

Edit only `post/passA/plan.json` for this pass. Keep its generated `master`, `profile` and any `parent` records. The [profile](../assets/post.json) supplies starting points. Assign a single speed per interval. Put changes at breaths or cuts. Compare to uniform playback if a fast exchange or reaction feels wrong. Choose fresh timings for every film.

| Beat | Preset | Starting speed |
| --- | --- | --- |
| Dialogue | `dialogue` | 1.25× |
| Quick exchanges | `banter` | 1.34× |
| Transitions and repeated setup | `transition`, `pickup` | 1.46×, 1.50× |
| Reactions and transfers | `reaction`, `handoff` | 1.18×, 1.20× |
| Recognition and payoff | `reveal` | 1.14× |
| Original delivery or a brief critical action | `native` | 1.00× |

The following fields illustrate a longer cut. Adapt them to the actual master length. All picture intervals use master frames, inclusive of the start and exclusive of the end. Music offsets, durations and fade lengths are in seconds.

```json
{
  "speed": 1.25,
  "rates": [[0, 96, "banter"], [240, 360, "reveal"]],
  "omit": [{"start": 128, "end": 138, "why": "Cut to the listener after the hand leaves the cup."}],
  "protect": [[148, 207]],
  "extra_voice": [[165, 191]],
  "music": [
    {"file": "post/music/theme.wav", "at": 240, "offset": 0, "seconds": 6,
     "rms_db": -23, "duck_db": 9, "fade": [0.2, 0.6]}
  ]
}
```

- Keep `rates` and `omit` individually sorted. Numeric rates run from 1× to 2×. Unassigned frames use `speed`. Move omissions away from protected intervals. For a flagged speech edit, listen across the entire removal. Enter a specific `listened` observation only after verifying the cut. Never fill in boilerplate approvals.
- Listen to the existing audio before scoring. Place music for a reason and leave space for dialogue. Use an authorized local track, or use Sound for original instrumental music when requested and available. Audition cues before placing files inside the project. If a score is unavailable, use `"music": []` and identify the native-audio cut. Do not fetch tracks or silently substitute a generator. Keep tracks outside the harness.
- `at` is the master frame where a cue starts, or ends with `end_at: true`. The cue moves with the retimed picture and plays at its own speed. Check phrasing, fades, overlaps and available duration. Verify reused music by digest. Use a different file and update the record to replace a cue.
- Default ducking starts 150 ms before speech, bridges pauses of about 0.55 seconds and recovers over 400 ms. Start at 9 dB of attenuation and adjust per cue. Check the ends of words on small speakers. Missing timing evidence calls for a careful listen because uncertain intervals are treated as possible speech.

## Render and review

```sh
python3 -B "$F" "$D" post render passA
python3 -B "$F" "$D" post inspect passA
python3 -B "$F" "$D" post trace passA 144
```

Every pass starts from the locked source. In `post/passA/result/`, `report.json` stores the plan, durations, chapter mapping, mix, scan flags and hashes. Use `trace` on an actual output frame to locate the master, native take and original frame. The private `review.html` switches between master and result, including the complete removed interval. It depends on relative paths. Treat `review_notes` about uniform speed, absent music or untrimmed footage as prompts to listen.

Watch and listen to the full MP4. Review at least 0.2 seconds on both sides of each edit and the entire action. Check emphasis, pitch, final syllables, lips, masking, level changes, transitions and music. Initial listening targets are −16 to −14 LUFS and a true peak at or below −1 dBTP. Check silence, freeze and black-frame candidates against the intended scene.

Record specific findings. Replace the shell variables with the observations from this pass.

```sh
python3 -B "$F" "$D" post review passA revise --picture "$PICTURE" --sound "$SOUND" --pacing "$PACING"
python3 -B "$F" "$D" post next passA passB
```

Use `revise` for a change, `compare` for an alternative and `accept` for delivery. Sign each pass once. Edit the child plan, render, inspect and review it in the same way. Keep the previous verified file for rollback. Stop when further edits have no clear benefit. If a wrong line or missing action requires a new take, preserve the best native version and confirm that a reshoot is authorized. Record changes and outcomes locally. Handle [cross-film review](evolve.md) separately.

## Delivery copies

Use the name of the accepted pass. The first command makes a clean copy. Only use the second when branding is requested.

```sh
python3 -B "$F" "$D" post deliver passB clean
python3 -B "$F" "$D" post deliver passB social --brand
```

Outputs go to `post/passB/exports/ID/`. A branded copy uses Pillow, NumPy, a local bold font and FFmpeg to draw the ASCII wordmark `R3 Film Harness` at the upper right. Supply `--font` for a specific typeface. Check frame count, dimensions, frame rate, audio hash and stream lengths. Inspect the first, last and brightest frames and close shots for collisions with faces or props. Keep `receipt.json` private.

For a requested cover, use approved frames as reference. Check identity, costume, object details, exact title, series name, credit, aspect ratio and thumbnail crop. Check superscript typography when the artwork calls for R³. Supply a separate image. Base captions on verified dialogue and sources. Publishing to a social account requires separate permission.

## Verify and resume

```sh
python3 -B "$F" "$D" post check passB
python3 -B "$F" "$D" post check passB --release social
python3 -B "$F" "$D" plan
python3 -B "$F" "$D" brief --save
```

Use `--release` only for an existing copy. Verification revisits receipts, native sources, requests, timeline, music, retained intervals, chapters and decoded media. An export check also verifies audio, dimensions and the recorded branding checks. Preserve accepted files if an input goes missing. Restore that input before considering a reshoot.

Open the refreshed `board.html` for the accepted post cut. Consult `accepted_post` separately from `board_next`. Multiple takes may contribute to a single clip. Trace a post frame to its actual source before reacting to a plan difference. In `post check`, `requests` counts referenced slots, including repeated pictures, and compares speaker assignments, dialogue tags and shot order. It consolidates repeated lines across repairs. A line in a request may still be truncated in the edit. Always listen to the delivery copy.

References for the editing approach include the HyperFrames [sound guide](https://github.com/heygen-com/hyperframes/blob/main/skills/hyperframes/references/sound.md) and [audio envelopes](https://github.com/heygen-com/hyperframes/blob/main/skills/media-use/references/operations.md), and [Auto-Editor](https://github.com/WyattBlue/auto-editor) for pause and motion analysis.
