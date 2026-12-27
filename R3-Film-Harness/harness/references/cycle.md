# One director pass per batch

This is the production path for narrative video. Use the installed local harness as the editorial owner, including for SSH renders. Start an existing project with `cycle status` before sending jobs. Projects created with `init` are managed immediately. Collect any legacy jobs first. Keep one ASCII story-family ID across adaptations.

    python3 -B "$F" "$D" cycle family orchard
    python3 -B "$F" "$D" cycle preview c01 c02 c03 c04
    python3 -B "$F" "$D" cycle shoot --gpu 0 c01 c02 c03 c04

Replace `orchard` in every example with the project's own stable family ID. Never reuse the example across unrelated stories. Read `family_registered` and `review_first` before sending. If a prerequisite is in the same batch, separate it. If evidence is missing, check the retained upstream take and use `observe` for the actual state, then preview again. These are planning hints. Also inspect undeclared dependencies such as the owner of a prop, eyeline and offscreen voices. For each plot-critical event use [witness](finishing.md) on the retained native frame before acting on the result. A batch note cannot fill in a missing witness.

For SSH, sync material with remote.py put / images / pull as usual, then use `cycle shoot --remote --gpu 0 c01 c02 c03 c04`. Keep the same trusted renderer profile for the entire batch. Use four independent clips, fewer for a pilot, dependency, remaining tail or repair. This is a ceiling, never a reason to shoot unnecessary material. Do not run another queue, rollout script or automatic selection on the side.

The command waits without another model, then returns a review packet. Let the tool block. If the host yields early, wait on that SAME terminal session with a long tool wait. Do not run status polls on a timer. A timeout, failure, final short batch or return of all four also merits attention. In a new active session use `cycle resume` rather than resubmit. Inspect `.direction/state.json` only when needed. If sending was interrupted reconcile the original ticket and batch log, use `cycle attach KEY` only for the verified pending job. A closed application cannot be woken by a CLI alone. The renderer finishes at most its current batch. No next batch before the director reviews.

## Actual review

Open each take's frames.jpg and listen.wav under takes/CLIP/TAKE. Check native footage and time windows for suspect cuts, lips, actions or sound. Compare to actual request.json and binding.json. Check neighboring joins. Read only relevant brief, prior trial and case reminders. A saved file, ASR match or edit score cannot replace this pass. Write a fresh JSON decision with every returned take, including unsuccessful ones. Use actual packet keys. The following example shows the format for the one-clip pilot. Replace the IDs and observations with the actual review. If the packet flags geometry, include the per-shot findings described below.

    {
      "batch":"0123456789abcdef",
      "clips":{
        "c01":{"take":"1111111111111111","use":"keep",
               "picture":"The bell moves in the insert and the courier turns back.",
               "sound":"The line plays once. One bell ring follows.",
               "decision":"Keep the reaction after the ring."}
      },
      "next":"Check the complete cut against the opening line and bell.",
      "replan":{}
    }

    python3 -B "$F" "$D" cycle decide decisions-for-batch.json

- **Revise**. Use keep for a valid new take, previous to retain an earlier selected take, or revise for a motivated repair. For an already selected clip start with `cycle revise c01 set_return "Background turns gray at 2s"`. Preserve accepted dialogue and keep the old take until a better one is reviewed. If a take is a repair, assign topic and outcome better, mixed or worse, even if rejected. A second attempt needs a real request difference. A deliberate new seed is allowed for a stochastic failure, never describe that as a changed prompt. Limit spending and do not chase cosmetic variation.
- **Replan**. Decide BEFORE changing future shots. Give a reason in next even if replan is empty. Only list uncommitted clips that must change. When recutting an existing rough film, add baselines mapping unselected clip IDs to the original take IDs being replaced. After deciding, modify the actual staging, reference or timing and inspect prepare --diff. Verify both the approved and returned renderer inputs. On SSH put the revised plan first. If material went missing give a recovery note and explicitly reconcile before scheduling replacements. Never retry blindly.
- **Remember**. Each decision closes a checkpoint. Paired attempts log measured request deltas and both media hashes. Review clips against the last decision, not just the original script. Use observe for witnessed facts, especially handoffs. The journal and review packets survive interrupted appends. Save the picture-locked cut and scan it. For a full narrative short, finish with [the post loop](post.md) before handing off. Wait for every outstanding repair or explicitly retain a verified alternative with a documented reason before delivery.
- **RSI**. The family setting indexes verified paired outcomes into the private local diagnostic store. An active method is distinct from a check-only reminder. Review pending evidence with evolve.py inbox. Use the independent method review for promotion or rollback. Missing history and unsupported comparisons stay local. Do not invoke an extra writing API.

To cancel an unproductive repair when a verified prior selection exists, use `cycle retain CLIP "reason"`. Full export waits for open decisions and changes, partial previews stay available.

Do not edit the decision journal, batch manifests or .direction state by hand. For a previous film without cycle state, verify the original receipts before adopting previous selections. Never call a previous batch reviewed retroactively.

## Physical continuity review

For every shot check that the head, torso and limbs form a coherent person throughout motion. Inspect the foreground edge, the surface supporting the person or prop, screen direction and the preceding and following views. Natural cropping or a desk hiding seated legs is fine. A body ending on a surface, passing through it or sliding independently of clothing is a reshoot or edit issue. If a wide set reference makes depth ambiguous, describe the actual seating plane, what passes in front of the waist, where the hands touch, and the intended side angle. Avoid forcing this framing into unrelated scenes.

A geometry entry in the review packet identifies shots that warrant closer inspection. Open geometry.jpg next to the original video, listen and scrub contact and release. It samples five native time points per flagged view, deduplicated, using nearby cut estimates. Check the actual transition if timing drifted. When the sheet cannot be decoded, inspect native.mp4. The trigger identifies risk only. It cannot detect a missing body from the prompt. Include a per-shot observation when retaining these takes, for example

    "geometry":{"1":{"status":"clear","evidence":"At 0.2, 1.6 and 3.1s the far rail masks the waist and both hands stay on the lid."}}

Use minor with a note for harmless differences. For a material defect choose revise or previous, never label it minor. Record the paired diagnostic under body_occlusion. Check the result again in the final sequence. Old unflagged packets remain readable.

## How to use retrieved evidence

1. In preview, compare each relevant `check_only` item to the proposed picture and
   sound. Use `inspect_set_binding` to check a later cast shot without an explicit
   location, and `inspect_portrait_background` for a cast-first close shot even
   when a location is present. Check the actual camera view before intervening.
   A deliberately isolated insert may be correct. A missing tag is not a pass.
2. In review, scrub across the actual transition and listen on both sides. Check
   `continuity` for an already completed action, `prop_state` for the physical
   state and owner, `sound_source` for misleading contact, and `eyeline` for a
   wrong-side shoulder or gaze. Keep unverified details explicit. Avoid a retake
   for a risk that never appears.
3. Revise only the defect. Test one variable when practical. If changing a line
   requires permission, keep it unchanged. Compare the new request with the first.
   If B fixes the reverse but hurts the opening, record mixed and audition a splice.
4. Replan only the dependent beats that contradict what was retained. Check what the
   witness actually saw or heard. Recheck audio, local props, identity, screen sides
   and causal order after the splice, retime and score. Remember the paired outcome
   under the closest accurate category. Use a new local topic for an unseen failure.
   Consult [accepted-cut transfer](evolve.md#accepted-cut-diagnostic-transfer) on delivery.
