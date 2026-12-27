# Inspect evidence and finish the film

Read the actual saved request. Inspect timed frames, listen to the source where available and compare the dialogue to blind transcripts. A scene-score spike is a candidate cut, not proof. View both sides. A matching transcript cannot certify face, speaker or sync. Use denser frames around contacts and mouths. Verify the event, not just endpoint similarity. Check the handoff to adjacent takes with and without sound. Never claim to have heard something based on a still.

Use [the finished cut](finishing.md) when the user points at an exported time or line. Try `--blind` before reading the expected words. If there is enough original material, use `audition` before any paid correction. Avoid exposing a model to multiple full scripts when a local sample can settle the question.

Follow the [physical continuity pass](cycle.md#physical-continuity-review) even for takes with clean dialogue and the expected cut count. Compare the intended framing against the actual seating plane and inspect entry, contact and release.

Choose the lightest usable correction.

- **Keep or trim** when a flaw is harmless or can be removed without losing a word, cause, consequence or required endpoint. Tie audio and video trims together.
- **Revise** if the present beat failed. Isolate the cause in the real binding or wording. Change only relevant fields in the current clip, compare compiled prompts, then shoot a distinct take. Do not repeat an unchanged deterministic request. If a complex handoff keeps failing, shoot a simple insert or separate the listener. Preserve prior material.
- **Replan** if the selected output changes a fact a later shot relies on. Edit only uncommitted views, lines or shots. Preserve intended causality and locked facts. When the hand is never seen taking a gift, the next shot can show it still on the table. Do not write that the gift was received. Explicitly use a repair shot if that transfer matters.
- **Remember** writes the observation, intervention, scope and checked result into this project's log. Reuse a lesson only when the same problem and conditions recur. Speculation stays unverified. Never import a private face, voice or journal into another film.

After one failed correction, reconsider the shot instead of starting a long loop. A second correction needs new evidence. Bound GPU use to the user's request. Stop with a precise unresolved dependency if continuing risks losing work or silently changing the story.

Check the actual final export's duration, decode, word endings, conspicuous seams, blank frames and output format. Report any unverified review dimensions. Keep native files and earlier cuts intact.

## Check a brief physical event

Use `python3 -B "$F" "$D" contacts c01/TAKE 0 5` on a verified native 24 fps clip after pulling it locally. Choose a half-open interval of at most six seconds. The returned index opens an offline page with each frame numbered on the original clock, plus places to listen for sudden sound changes. Click any cell to seek to its source frame. Use the left and right arrows on a focused cell for individual frames, or a sound cue button to hear the corresponding passage. Look for the distinct approach, contact and release, and compare the time to what is actually heard. For repeated taps count distinct contact cycles. For a transfer, compare the hand that releases, the hand that receives and the state after the next cut. A short sound can correspond to zero, one or several visible events. Noise, speech, a sustained note and edits can all affect this signal. There is no automatic verdict.

If repeating motion will not stop, try staging a specific end state or letting an insert carry a single cause. When appropriate inspect edit handles at native speed before requesting more footage. Record a failed intervention too. A smaller number of detections, quieter mix or motionless actor is not evidence of success.
