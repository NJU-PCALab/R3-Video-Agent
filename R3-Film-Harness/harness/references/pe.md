# Enhancing a shot without writing a second script

Codex directs in the current session. The compiler translates the reviewed plan into H3 syntax. No additional model call. On a new film set `"pe":true`. Legacy plans keep their original prompts until a shot uses a distinct image override, a frame, an explicit offscreen voice, a camera instruction, sound cue or cut. If bringing over a legacy `setup`, put any indispensable visible fact into the shot. Enhanced mode deliberately omits the free-form setup. Keep the style one short, film-wide visual sentence and the clip's location sound in `sound`.

## Decide what the audience must see and hear

1. Read the preceding edit and the next scene's need. Pick the small observable result that makes the cut necessary. Put that proof in a shot where it is large enough to read. If it happens in one uninterrupted movement, stay with it.
2. Stage the actual references. Give every visible owner a canonical `@id`. A profile and a portrait of the same person never become two actors. An optional `refs` override maps an owner to one picture ID or an ordered list. Check persistent costume, screen side, hands and prop state. Use `frame` sparingly for a difficult spatial composition. It counts as a picture.
3. Write one restrained camera direction per setup. The cut must reveal something the last view could not. `cut_on` completes “Cut as ...”. Start `land_on` with the first thing visible in the next view. Both fields are optional. Avoid contradicting the reference geometry or doubling the motion. Use `fx` for a visible moment's effect. Silence is not an invitation to invent speech.
4. Give exact words once in `lines`. Use separate physical and performance language. Every offscreen speaker goes in the same shot's `offscreen` array and does not get a visible subject tag in that setup. A line assigned to an absent, undeclared speaker is ambiguous. A sigh, laugh or gasp goes into sound, outside quoted words. Check a multi-person exchange for swapped voices and a reaction for unintended mouth movement.
5. Protect delivery and verify temporal claims. Rehearse an exact count or handoff with a deliberate end state. A prompt saying “twice” is not proof of two contacts. Watch the native frames at the event and listen for corresponding impacts. Check the actual next cut. Prefer a single motivated insert or alternate take to an increasingly verbose list of prohibitions. Never claim movement from the static guide.

## Example of a motivated cut

```json
[
  {"s":3.5,"view":"At @shop, @yan reaches the curb and grips her handlebar.","camera":"Chest-height profile, locked.","cut_on":"her fingers freeze on the grip","fx":"A faint metal click behind her."},
  {"s":2,"land_on":"the brass bell trembling against the shutter of @shop","view":"A blue thread tightens around the clapper.","camera":"Static extreme close-up from the pavement."},
  {"s":3.5,"view":"@yan follows the thread toward the threshold and crouches.","lines":[["yan","里面有人吗？","cautiously"]]}
]
```

Here the bell is part of the base setting. Promote it to a separate prop only if its exact state recurs. A single offscreen reply can be written as `{"s":2,"view":"A light turns on under the door of @shop.","offscreen":["yan"],"lines":[["yan","等等。"]]}`. The view, physical action and ambient sound must make sense together. Never include raw H3 tags. Image and audio slots, [Shot N] headers, millisecond offsets and dialogue tags come from the same ordered plan.

## Verify the submission, not just the text

Use [marked assets](assets.md) and listen to the reference actually assigned. Inspect `plan` for camera conflicts and line order, then `prepare` for the exact real conditions, seed, clock and prompt. Check that a requested change made it into the diff. The Pika Ref2VA profile here allows 1–9 images and up to three PCM voice samples lasting 2–15 seconds each and at most 15 seconds together. Split overfull requests at a natural beat or use fewer compatible references. Leave narration or stage commentary out of render fields.

After an authorized pilot, use `inspect`, open the actual request under `takes` and compare against video and sound before claiming the cut, speaker, prop or action succeeded. `prepare` alone does not mean a submission occurred. An advisory is a reason to look closer, not a grade for the film. For a useful local correction, change one input, keep the comparison, and [record its outcome](long.md). See the [native reference guide](https://github.com/MiniMax-AI/MiniMax-H3/blob/main/skills/h3-prompt-writing/references/ref-en.txt).
