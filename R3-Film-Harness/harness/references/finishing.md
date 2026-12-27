# A question about a cut

After picture lock, follow [post-production](post.md) for selective trims, speed changes, scoring, listening checks and a reversible delivery loop. Retain this export and its journal as the source.


Start with the user's actual export. Keep the source clock and the finished film clock separate. The following examples use `F="$HARNESS/scripts/film.py"`, the film directory D, and a cut named `master`. Find available names in the film's `cuts` directory. Use a specific older cut when that is the one the user saw.

## Locate the concern

First identify the version actually watched. An accepted `post/NAME` uses the new clock, often shorter than either source. Use `post trace NAME FRAME` for its actual take and native frame. `audit` below is for ordinary `cuts` only. Do not substitute the latest single-take selection when tracing a composite.

- **A time.** `audit master --at 01:15.25` returns the take, source frame, retained span, original request digest, references, planned direction and any nearby audio hints. Use `--prompt` for the exact original prompt. Put multiple `--at` options on one command when checking several locations.
- **A phrase, clip or reference.** `audit master --find "short phrase" --find prop_id` searches planned dialogue in the actual sent bindings and exact speaker, image, sample, clip or take IDs. Skip the first eight hits with `--offset 8`. This search cannot establish what people actually said. When the phrase is missing from the request, start with a listening window.
- **An unbiased first listen.** `audit master --at 1806f --blind 2` creates a small JPEG of up to nine frames and an aligned mono WAV under `windows/`. The number is a radius of 0.25–6 seconds on each side. Use only this output first if a suggested transcript or expected action could bias perception. View the sheet in row order, listen, write down what is clear and what is uncertain. Then check the request. A sheet skips motion. Replay the movie and full mix or use [native frame inspection](review.md) when necessary.
- **Review with the user.** `audit master --scan --desk` creates `cuts/master/audit.html`. Run `plan` to link it from the film board. Append `#1806f` to open the exact frame. Click the retained intervals, advance one frame, compare the two plays and open the actual request. Edits and source recovery require a fresh snapshot. The page refers to original takes inside this project and contains creative material. Keep it private.

All command examples above follow `python3 -B "$F" "$D"`. Use zero-based frames, decimal seconds or a clock such as `1:15.250`. Frame 24 is exactly 1 second. Input and output intervals are half open. The desk labels the first and last **visible** frame. For a retained span `[120,144,50,74]`, finished frame 143 is original 73. Frame 144 belongs to the next span. A shot label follows the planned native time, even when its dialogue spills across a real cut.

## Repair without disturbing the selection

Look for the smallest change that preserves the reason for the next action. Try a cut or an existing alternative before authorizing a reshoot. Preview the full proposed selection with explicit trims, gain and crop on the **source**. Options start from the complete native take, not the previous cut. The clip needs an existing selection. Neighbors come from adjacent selected clips only.

```sh
python3 -B "$F" "$D" audition c02/TAKE --start 0.25 --end 4 --omit-frames 24 40 --seconds 1.5
# Open the returned trial page and watch both versions with sound.
python3 -B "$F" "$D" select c02/TAKE "The reference to the lock survives the cut" --trial TRIAL_ID
python3 -B "$F" "$D" audit master
python3 -B "$F" "$D" export revised
python3 -B "$F" "$D" audit revised --scan --desk
```

Use real IDs and bounds. The example assumes sufficient footage. `--seconds` is context per side. The two versions use the export encoder and identical neighboring edits. `--trial` adopts the exact verified variant including timing, sound gain and crop. It refuses a changed preview, take, target plan, selection or adjacent edit. Ordinary `select` stays available. To undo, reselect the earlier take with its earlier edit arguments and export under a new name. No trial writes a selection or overwrites a finished film.

## Keep just part of a reshoot

If a new take fixes one shot and loses another, use the recorded selections for both takes. Review the cuts and the complete original sound around each change. Preserve the agreed words and owner per line across the **combined** ranges. Check movement, speech and reactions at both ends by ear and eye. The tool cannot infer which words survived from the two prompts.

Keep a project-local `splices.json` with only affected clips. Each entry lists the editorial reason and ordered `[take_id, first_native_frame, exclusive_end]` parts. Replace the IDs with previously selected takes. The following replaces a first shot, keeping the old reaction starting at native frame 48.

```json
{"c02":{"why":"New angle shows hand contact. Original reply starts after the cut.","parts":[["fresh",6,54],["original",48,192]]}}
```

```sh
python3 -B "$F" "$D" export repaired --splices "$D/splices.json"
python3 -B "$F" "$D" post plan editions/repaired passA
```

The tool uses 24 fps and the matching sound. It checks each range against the latest selection of that take, including omissions. Split a range around a removed interval. Crops and gain follow that selection. Other clips keep their selected edits. The new `editions/repaired/conform.json` records the full timeline, original request digests and decode scan. Watch `film.mp4` there and recheck every new join before post. Keep this file and the splice plan. Regular `export` still creates a one-take-per-clip cut, so never use it to recreate this composite. Neither command mutates the journal.

## Verify the story on screen

For causal moments, give the relevant shot a unique `story.event` and reference it with `story.because` on the reaction. Leave the rest unannotated. Example snippets for a cause and its intended response:

```json
[
  {"story":{"event":"bell","change":"The bell rings inside the closed shop."}},
  {"story":{"event":"turn","because":["bell"],"change":"She turns back."}}
]
```

After hearing and seeing these beats on the selected versions:

```sh
python3 -B "$F" "$D" witness c01/TAKE bell shown "The bell strikes once" --at 4.12
python3 -B "$F" "$D" witness c01/TAKE turn partial "She stops, head stays forward" --at 6.45
python3 -B "$F" "$D" story --actual --clip c01
python3 -B "$F" "$D" story --cut revised
```

Use native seconds inside a retained frame. For `partial` or `missing`, name the window you actually reviewed in the note. A beat may land in a different clip. Use the actual source. The latest judgment for that event supersedes older ones. A changed selection or action needs a fresh look. A future event cannot justify an earlier reaction. Check order at the actual first use. `story --actual` is about the current picks. `story --cut NAME` checks the named timeline against today's goals, not an archival script. Neither statement changes the shot or blocks work. Use `observe` separately for specific persistent state required by `needs`. The last observation in screen time wins within the selected edit.

## Know what an audit establishes

- A normal audit checks the export, selected native receipts and original bindings, and reports direct changes and joins. It can also show removed or reordered coverage. A partial preview may skip unselected work. `current_selection` concerns the cut alone. Check `needs_reconciliation`, `input_review`, source availability, changed joins and editorial intention separately. Old projects may have no original manifest digest.
- `--scan` decodes video and sound, checks the media clock and reports possible black, frozen and quiet spans. Audio hints distinguish estimated word boundaries, voice activity and deleted windows. Cue counts are review leads. They do not prove timing errors, identity, completeness or artistic quality. For older inspections the reader can recover cached word estimates with matching video, transcript, activity and audio digest. It can decode the original audio to temporary storage, without changing the source project or running a model. Missing timestamps leave that question open. Never automatically reject or rerender on a cue.
- Use the zero-based frames in `review_first` with repeated `--at 123f` and a single `--blind 2` to triage up to four separate moments. Prioritize voice at a cut or an unexpected quiet mix over isolated word estimates. Nearby items are grouped for a first look. Check other relevant joins and watch the entire film for delivery.
- Exit 2 reports an unavailable source on an audit or targeted source trace. Search returns partial results with `sources_unavailable`. An invalid export or time fails with a diagnostic. A successful read cannot approve a movie. Report what you actually watched and heard.
