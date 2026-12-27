# Working with the film folder

Use Python 3.10+ and the standard library to plan. FFmpeg and FFprobe are needed for media inspection and export. Render on a provisioned Linux GPU host using the bundled adapters. No language model key or studio daemon is needed. Set `HARNESS` to the directory containing `HARNESS.md`. From the R3-Film-Harness checkout, run

```sh
HARNESS="$PWD/harness"
F="$HARNESS/scripts/film.py"
D="$HOME/films/courier-pilot"
python3 -B "$F" "$D" init
python3 -B "$F" "$D" doctor
```

`init` writes [a runnable 9 s example](../assets/example.json) only if the file does not exist. Replace the example with the user's project before shooting. `doctor` returning 2 means no usable local configuration was detected. It does not use the GPU. Read [the renderer setup](renderer.md) only for rendering. If an operator has registered a separate host, use the local machine for edits and the user's authorized host for inference. Never mix different films under a common output directory.

## Plan once

Write `film.json` with a title, target in seconds, visual style, named assets and ordered clips. Use stable ASCII IDs with digits, hyphens or underscores. Preserve the original brief separately. Edit the film file directly. Regenerate the human board after changes.

- Asset keys such as `yan` have kind cast, set or prop. Use a short English identity description in `look`, a speakable voice description in `voice` for cast, a Qwen prompt and a distinct integer seed. Default 1344 × 768. Width, height and steps are optional. Describe a single coherent view.
- Use each clip's `id`, integer `seed`, audience change in `beat`, editorial notes in `intent`, an optional short visual noun phrase in `setup`, and physical sounds in `sound`. The beat and intent remain on the board. Fresh init sets `pe:true`. Only legacy mode passes setup to the summary. See [shot enhancement](pe.md). Never paste the creative rationale into setup. A model can recite even ordinary English prose outside the speech tags. A shot has duration `s`, English image description `view`, and optional `lines`. A clip is 1–15 seconds. The renderer rounds to its native frame schedule. Choose cuts on the actual output.
- Each `@yan` in a view binds an image by first appearance. State when a speaker is offscreen. For each utterance use `["yan", "快进来！", "in a rush"]`. One line per utterance, with optional delivery. Never put H3 tags in the plan. Omit lines on silent beats. A sigh goes into sound. The language label defaults to Chinese.
- The optional clip field `"voices":{"yan":"yan"}` maps a speaker to a reviewed sample. Use null for the speaker on a first audition if a default exists. See [asset and voice choices](assets.md). Never invent an audio file. The same sample can be reused across that person's later clips.

```sh
python3 -B "$F" "$D" story
python3 -B "$F" "$D" story --turns
python3 -B "$F" "$D" plan
python3 -B "$F" "$D" status
```

For a short, `story --turns` gives a compact, read-only whole-film timeline. Use it before shooting. Timing describes planned windows only. See [short-form rehearsal](short-drama.md).

Open `board.html` directly. `board.json` is the planned prompt list. Do not claim to have submitted it. `status` reports files and the last known worker state, not process liveness.

## Bring the plan to the model

```sh
# Run only on a provisioned host with permission to use this GPU.
python3 -B "$F" "$D" images yan shop --gpu 0
# Inspect the actual images and mark the usable views before continuing.
python3 -B "$F" "$D" cycle family courier
python3 -B "$F" "$D" prepare c01
python3 -B "$F" "$D" cycle preview c01
# Review the bound request and any dependencies before shooting.
python3 -B "$F" "$D" cycle shoot --gpu 0 c01
python3 -B "$F" "$D" inspect c01
```

`prepare` binds real files and lists matching verified takes first. Compare the selected take, or use `prepare c01 --against TAKE --diff` to name a verified baseline and see full changes. If there is no selection or exact match and several options, choose explicitly. `comparison.json` and `comparison.diff` accompany the prepared request. It does not render. `render` uses the same binder and checks the media, preserving requests under `takes/ID/HASH/`. The renderer has no artistic authority. It never selects material. Use `inspect --asr c01` with the optional local speech worker. Review the contact sheet, sound and native video. Verify any blind transcription against voice activity and the original. An empty VAD with a verbose transcript can be an ASR hallucination.

For multiple takes use `c01/HASH` to inspect, extract a voice or select. Write the [review decision](cycle.md#actual-review) in the film folder. Set START and END only after listening. Trims are in seconds on the native source.

```sh
# Optional. Use only a confirmed, isolated window of speech.
python3 -B "$F" "$D" voice c01 yan "$START" "$END"
# After watching and listening, decide per cycle.md before any optional trim.
python3 -B "$F" "$D" cycle decide "$D/review.json"
python3 -B "$F" "$D" note remember c01 "Let the bell motivate the reverse." --evidence "c01, 4.1 s"
python3 -B "$F" "$D" export first --partial
python3 -B "$F" "$D" plan
```

For repairs use [cycle revise and decide](cycle.md). Verify the actual bound request changed before reshooting.

Use `export final` without `--partial` for picture lock. For short films continue through [post-production and delivery](post.md). Skip creative re-editing when a user asks to distribute a previously accepted edition. The cut follows film order and the last selection per ID. Revert by selecting a previous hash, then export under a fresh name. Refresh with `plan`. Avoid sharing the entire folder: a watch package needs the cut, or the HTML plus only its linked media. Keep raw requests and server paths private.

If interrupted, check the receipt, its hash, the lock and actual process before retrying. Repeating the same request reuses verified media. For an unconfirmed output inspect the worker log, source media and status. Preserve the directory. Do not start a competing generation or discard valid output.

## Finite detached rendering

Use [cycle](cycle.md). Wait inside the same command. Resume the same batch after connection loss. Reserve raw queue, wait and collect operations for troubleshooting a verified submission.

When returning, inspect the matching saved material first. If the process is inactive and the request is unchanged, submit the same IDs after resolving any uncertain partial output. Verified jobs are reused. A per-take lock also guards an orphaned worker. Late edits are for future jobs only. A batch does not review its own outputs, approve edits, issue new prompts or deliver a cut. Leave a concrete next review step in the film folder.

For precise framing of a middle setup use `select c01 "reason" --crop-window 24 72 0 0 896 512` on a compatible landscape take. Bounds refer to source frame numbers at 24 fps. The first bound is included, the second is excluded. Use the actual geometry and first/last frames of the setup.

Use `export opening --through c04` for a contiguous preview that stops after a named clip, even when later clips were shot early. For an unwanted internal repetition that can be removed as one edit, listen to both sides, locate a viable visual cut, then use `select c01 "reason" --omit-frames 72 186`. These are zero-based source frame numbers at 24 fps. This removes [72,186) from picture **and** sound, never one alone. Replay the resulting seam.

The optional asset field `name` sets a readable label on the board. For subtitles write `subtitles.json` next to an exported cut as an array of `[start_seconds, end_seconds, text]` rows. Use measured times after editing, keep them in order, and check against the audio. Run plan again. The board adds a switchable subtitle track in the browser, without changing the MP4.

If the native dialogue jumps between takes, measure loudness and true peak first. The optional `select --gain-db` value applies a constant gain to the original track. Leave headroom. Always specify the complete edit (trim, crop, omission, gain) when reselecting a take. Replay the join before delivery.

For larger projects, use [batch handoff and evidence-linked decisions](long.md) before reading whole journals or launching multiple shots.


## Finish or fix a cut

For a timecode use `audit NAME --at 00:06.5`. For dialogue, use `audit NAME --find "words"`. For comparing edits, tracing causal events and checking the real export see [finishing](finishing.md). The raw request, source media and latest plan can differ. Report the one you actually examined.
